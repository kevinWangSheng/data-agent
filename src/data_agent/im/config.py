"""The IM platforms and the environment a run gets (.scratch/im/spec.md "配置"; contract items 4
and 8 of ticket 130). The platforms are the config's `[im.<platform>]` tables (`load_section`,
ticket 143); `load_config` still reads the old `--im` file's format.

The tables are the config's `[im.<platform>]` (shown here as the old file wrote them, without
the `im.`); the bot starts on each platform the config has a table for:

    [slack]
    bot_token_env = "DATA_AGENT_SLACK_BOT_TOKEN"
    app_token_env = "DATA_AGENT_SLACK_APP_TOKEN"
    allowed_users = ["U012ABCDEF"]

    [telegram]
    bot_token_env = "DATA_AGENT_TELEGRAM_BOT_TOKEN"
    allowed_users = [123456789]

    [discord]
    bot_token_env = "DATA_AGENT_DISCORD_BOT_TOKEN"
    allowed_users = ["123456789012345678"]

Several Slack workspaces (settings ticket 161, spec S5): one bot per workspace, each with its
team id and its own tokens' variables; `[im.slack]` then keeps only `allowed_users`, the one
list for every workspace:

    [slack]
    allowed_users = ["U012ABCDEF"]

    [slack.workspaces.acme]
    team_id = "T0ACME001"
    bot_token_env = "DATA_AGENT_SLACK_ACME_BOT_TOKEN"
    app_token_env = "DATA_AGENT_SLACK_ACME_APP_TOKEN"

The result keeps one entry per platform: `slack`'s `PlatformConfig.workspaces` are the
workspaces' bots (data_agent.im.service starts one each), and its own tokens are the first
workspace's, for what needs one bot of the platform (the sign-in's permission check).

`load_config` raises `ImConfigError`, its text naming the platform (the table), when:

- a table is not one of `PLATFORMS`, or the file has no table at all;
- a key of `TOKEN_KEYS[platform]` is missing, or names a variable that is not set (or is blank);
- a variable's name does not start with the platform's own prefix, `DATA_AGENT_<PLATFORM>_`
  (`PREFIXES`): neither another secret (`DATA_AGENT_API_KEY`) nor another platform's token;
- `allowed_users` is missing or empty;
- any other key is in the table;
- a workspace of `[im.slack.workspaces]` lacks its `team_id`, or has a token key wrong as above
  (missing, of another prefix, its variable not set), or another workspace's team id; or
  `[im.slack]` has its own token keys beside `workspaces`.

No error text, log line or `repr` carries a token's value. Without `[sources.*]` the platforms are
still accepted; each turn is then refused (`Refused(400)`) and the bot says so in the thread.
"""

import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PLATFORMS = ("slack", "telegram", "discord")
# The keys naming a token's variable, per platform.
TOKEN_KEYS = {
    "slack": ("bot_token_env", "app_token_env"),
    "telegram": ("bot_token_env",),
    "discord": ("bot_token_env",),
}
PREFIXES = {platform: f"DATA_AGENT_{platform.upper()}_" for platform in PLATFORMS}


class ImConfigError(ValueError):
    """The `--im` file is wrong; the text names the platform."""


@dataclass(frozen=True)
class PlatformConfig:
    platform: str
    # User ids as strings (Telegram's numbers too), as `Incoming.user_id` has them.
    allowed_users: frozenset[str]
    # The token keys of the file (`bot_token_env`, ...) and the variables they name.
    token_envs: Mapping[str, str]
    # The same keys and the variables' values, for the platform implementation only.
    tokens: Mapping[str, str] = field(repr=False)
    # A Slack workspace's bot (`[im.slack.workspaces.<name>]`): its team id and name.
    workspace_id: str | None = None
    workspace_name: str | None = None
    # Slack's bots, one per workspace, when the config lists workspaces.
    workspaces: tuple["PlatformConfig", ...] = ()

    def bots(self) -> tuple["PlatformConfig", ...]:
        """The bots to start for this platform: each workspace's, else this one."""
        return self.workspaces or (self,)


def load_config(path: Path, environ: Mapping[str, str]) -> dict[str, PlatformConfig]:
    """Each platform the file has a table for, by name; the tokens read from `environ`."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ImConfigError(f"--im file {path}: cannot read it: {exc.strerror}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ImConfigError(f"--im file {path}: not valid TOML: {exc}") from None
    return load_tables(data, environ, f"--im file {path}")


def load_section(
    section: Mapping[str, Any], environ: Mapping[str, str]
) -> dict[str, PlatformConfig]:
    """As `load_config`, for the config's `[im]` section (data_agent.config, ticket 143): its
    `[im.<platform>]` tables, keys and checks as the file's."""
    return load_tables(section, environ, "config", "im.")


def load_tables(
    data: Mapping[str, Any], environ: Mapping[str, str], where: str, prefix: str = ""
) -> dict[str, PlatformConfig]:
    configs: dict[str, PlatformConfig] = {}
    for name, table in data.items():
        if name not in PLATFORMS:
            raise ImConfigError(
                f"{where}: [{prefix}{name}] is no platform; the platforms are "
                + ", ".join(PLATFORMS)
            )
        if not isinstance(table, dict):
            raise ImConfigError(f"{where}: {name} must be a table ([{prefix}{name}])")
        configs[name] = read_table(f"{where}, [{prefix}{name}]", name, table, environ)
    if not configs:
        raise ImConfigError(f"{where}: no platform table; give one of " + ", ".join(PLATFORMS))
    return configs


def read_table(
    where: str, platform: str, table: dict[str, Any], environ: Mapping[str, str]
) -> PlatformConfig:
    keys = TOKEN_KEYS[platform]
    workspaces = table.get("workspaces") if platform == "slack" else None
    known = {*keys, "allowed_users", *(("workspaces",) if platform == "slack" else ())}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ImConfigError(f"{where}: unknown keys {', '.join(unknown)}")
    allowed = allowed_users(where, table)
    if workspaces is not None:
        if any(key in table for key in keys):
            raise ImConfigError(
                f"{where}: with workspaces, each workspace names its own tokens' variables; "
                f"take {', '.join(key for key in keys if key in table)} out of the table"
            )
        bots = read_workspaces(where, platform, workspaces, allowed, environ)
        first = bots[0]
        return PlatformConfig(platform, allowed, first.token_envs, first.tokens, workspaces=bots)
    token_envs, tokens = read_tokens(where, platform, table, environ)
    return PlatformConfig(platform, allowed, token_envs, tokens)


def read_workspaces(
    where: str,
    platform: str,
    workspaces: Any,
    allowed: frozenset[str],
    environ: Mapping[str, str],
) -> tuple[PlatformConfig, ...]:
    if not isinstance(workspaces, dict) or not workspaces:
        raise ImConfigError(f"{where}: workspaces must hold at least one workspace table")
    bots: list[PlatformConfig] = []
    for name, entry in workspaces.items():
        here = f"{where.removesuffix(']')}.workspaces.{name}]"
        if not isinstance(entry, dict):
            raise ImConfigError(f"{here}: must be a table")
        unknown = sorted(set(entry) - {*TOKEN_KEYS[platform], "team_id"})
        if unknown:
            raise ImConfigError(f"{here}: unknown keys {', '.join(unknown)}")
        team = entry.get("team_id")
        if not isinstance(team, str) or not team.strip():
            raise ImConfigError(f"{here}: team_id must give the workspace's team id (T...)")
        team = team.strip()
        if any(bot.workspace_id == team for bot in bots):
            raise ImConfigError(f"{here}: another workspace has the team id {team}")
        token_envs, tokens = read_tokens(here, platform, entry, environ)
        bots.append(PlatformConfig(platform, allowed, token_envs, tokens, team, str(name)))
    return tuple(bots)


def read_tokens(
    where: str, platform: str, table: Mapping[str, Any], environ: Mapping[str, str]
) -> tuple[dict[str, str], dict[str, str]]:
    prefix = PREFIXES[platform]
    token_envs: dict[str, str] = {}
    tokens: dict[str, str] = {}
    for key in TOKEN_KEYS[platform]:
        variable = table.get(key)
        if not isinstance(variable, str) or not variable:
            raise ImConfigError(f"{where}: {key} must name the variable holding the token")
        if not variable.startswith(prefix) or variable == prefix:
            # Not echoed: it may be a token written where its variable's name goes.
            raise ImConfigError(
                f"{where}: {key} must name a variable starting with {prefix} (the name, "
                "never the token)"
            )
        value = environ.get(variable, "")
        if not value.strip():
            raise ImConfigError(f"{where}: the variable {variable} ({key}) is not set")
        token_envs[key] = variable
        tokens[key] = value
    return token_envs, tokens


def allowed_users(where: str, table: Mapping[str, Any]) -> frozenset[str]:
    users = table.get("allowed_users")
    if not isinstance(users, list) or not users:
        raise ImConfigError(f"{where}: allowed_users must list at least one user id")
    allowed: set[str] = set()
    for user in users:
        # A bool is an int to Python, never a user id.
        if isinstance(user, bool) or not isinstance(user, str | int) or not str(user).strip():
            raise ImConfigError(f"{where}: allowed_users has {user!r}, not a user id")
        allowed.add(str(user).strip())
    return frozenset(allowed)


def run_env(environ: Mapping[str, str], configs: Iterable[PlatformConfig]) -> dict[str, str]:
    """The environment a run starts with: `environ` without the variables the configs name for
    their tokens, everything else as it is. `serve_web`'s `start_run` gives it to `Popen` as
    `env=` when `--im` is given, so no run, and no event file, ever holds an IM token."""
    names = {
        variable
        for config in configs
        for bot in (config, *config.workspaces)
        for variable in bot.token_envs.values()
    }
    return {name: value for name, value in environ.items() if name not in names}
