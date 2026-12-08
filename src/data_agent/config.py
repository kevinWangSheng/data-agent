"""The layered product config (`.scratch/product-config/spec.md` "配置文件与分层", "分节";
ADR-0011; decisions.md Q1, Q2, Q8).

`load_effective_config` merges, key by key (a later layer replaces a key whole; lists are not
concatenated):

    code defaults (`SCHEMA`)
    < `~/.data-agent/config.toml` (under `environ["HOME"]`)
    < `<workspace>/.data-agent/config.toml`
      (or, in their place, the explicit files, later ones winning; or `DATA_AGENT_CONFIG` alone)
    < the environment (`DATA_AGENT_MODEL` -> `roles.main`, `DATA_AGENT_BASE_URL` ->
      `models.<main model>.base_url`)
    < `cli_overrides`

and `[policy]` over all of them: the first file that sets a policy key holds it, and
`policy.network = false` locks `sandbox.network` to false. A command-line value against a policy
is refused, a later file's is not taken.

The deployment mode is `[server].mode`, or `DATA_AGENT_MODE` when no file sets it (cloud-deploy
spec Q7, decisions.md Q8). In `cloud` two more keys are held as a policy holds them, unless a
file says otherwise: `policy.dbt_target` at `scratch`, and `sandbox.network` at false unless a
file sets it true, so a single run never goes past the config (`cloud_locks`).

Every file is checked on its own against `SCHEMA` before it is merged, so an error names the file
and the dotted key (`ConfigFileError`): an unknown section or key, a value of the wrong type, a
plaintext secret, or a `${VAR}` reference to an unset variable. No message holds a value.

`${VAR}` references are expanded in `EffectiveConfig.value`; `EffectiveConfig.text` (and `raw`)
keeps them as written. The one exception is `[mcp.servers.*]`: its values stay as written in
`value` too, because `data_agent.external_mcp` expands them by its own rules (only
`DATA_AGENT_MCP_*` variables, only in `env` and `headers`; ticket 116).

A `[skills].dirs`, `[instructions].files` or `[sources.*].docs` value may be a git value
(`git+<url>[@<ref>][#<path>]`, ticket 154): checked here, kept as written (`EffectiveConfig.git`)
until `resolve_git` replaces it with the local path of its pull (`data_agent.git_sources`), which
the commands do before anything reads the config.

Relative paths count from the directory of the file that sets them; the effective config holds
them absolute, so its text means the same wherever it is written (a web run's directory).

The sections' types are defined here (keys, types, defaults); what each section does is the
business of the code that reads it (tickets 144-148).
"""

import dataclasses
import hashlib
import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from data_agent.git_sources import DIRECTORY, FILE, GitValueError, Kind, is_git_value, parse

# The choices of `dbt_execute.TARGETS`, `sandbox.BACKENDS` and `tracing.TRACE_TIERS`, written out:
# those modules import `run_config`, which imports this one (tests/test_config.py keeps them equal).
TARGETS = ("scratch", "task")
BACKENDS = ("docker", "local")
TRACE_TIERS = ("full", "structure")
# `[prompts].task_file_note`'s choices (`agent.saves_task_file`).
TASK_FILE_NOTES = ("always", "with_verifiers")
# `gateway.MAX_ROWS`, written out for the same reason: a data source's `max_rows` cannot pass it.
MAX_ROWS = 10_000

CONFIG_DIR = ".data-agent"
CONFIG_FILE = "config.toml"
CONFIG_ENV = "DATA_AGENT_CONFIG"
MODEL_ENV = "DATA_AGENT_MODEL"
BASE_URL_ENV = "DATA_AGENT_BASE_URL"
# The deployment mode when no file sets `[server].mode` (cloud-deploy ticket 153).
MODE_ENV = "DATA_AGENT_MODE"
MODES = ("local", "cloud")
CLOUD = "cloud"
# What cloud mode holds, as a policy holds a key (`cloud_locks`): the "policy key" of its locks.
MODE_KEY = "server.mode"
# The `version` event's `config` when no file is read (decisions.md Q8).
DEFAULT_NAME = "default"
DEFAULT_SOURCE = "default"
# The local plugin the built-in Skill directory is (`skills/.claude-plugin/`, ticket 147).
BUILTIN_PLUGIN = "data-agent"
CLI = "cli"
POLICY = "policy"
# The sources of a value the settings store or a message's override gives (data_agent.settings,
# ticket 158): its layer, `override` for a message's.
STORE_SOURCES = ("org", "workspace", "channel", "user", "override")

# A key whose value is a secret: it may only be a `${VAR}` reference (spec Q1). Matched on the
# key's last part, case-insensitively and with `-` read as `_`, so an MCP server's
# `env.DATA_AGENT_MCP_GH_TOKEN` and a `headers.X-Api-Key` count.
SECRET_SUFFIXES = ("api_key", "apikey", "token", "password", "secret")
# A key whose value carries a secret beside other text (`Bearer ${VAR}`): it must reference one.
CREDENTIAL_KEYS = ("authorization", "proxy_authorization", "cookie")
# What a gitleaks rule catches in any value: the repo's own (`.gitleaks.toml` `deepseek-api-key`;
# its IPv4 rule is about the repo, not secrets) and the shapes of the default rules for the
# credentials a config of ours is likeliest to hold (GitHub, Slack, Anthropic and OpenAI keys,
# AWS access keys, private keys).
SECRET_VALUES = (
    re.compile(r"\bsk-[0-9a-f]{32}\b"),
    re.compile(r"\b(?:gh[pousr]_[0-9A-Za-z]{36}|github_pat_\w{82})\b"),
    re.compile(r"\bxox[abposr]-[0-9A-Za-z-]{10,}"),
    re.compile(r"\bxapp-\d-[0-9A-Za-z-]{10,}"),
    re.compile(r"\bsk-ant-[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bsk-(?:proj-)?[0-9A-Za-z_-]{40,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)
REFERENCE = re.compile(r"\$\{([^}]*)\}")
WHOLE_REFERENCE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")
VARIABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# A key TOML takes unquoted.
BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
# Values kept as written in `value`, for the code reading them to expand (module docstring).
UNEXPANDED = ("mcp", "servers")
# `[server].refresh`: a whole number of seconds, minutes, hours or days (`duration_seconds`).
DURATION = re.compile(r"([1-9][0-9]*)([smhd])")
DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
# The keys whose values may be git values (ticket 154, `resolve_git`), each with what its path
# must be in a pull (a run reads instructions as files); `*` is a source's name.
GIT_KEY_KINDS: tuple[tuple[tuple[str, ...], Kind], ...] = (
    (("skills", "dirs"), DIRECTORY),
    (("instructions", "files"), FILE),
    (("sources", "*", "docs"), DIRECTORY),
)
GIT_KEYS = tuple(pattern for pattern, _ in GIT_KEY_KINDS)


class ConfigFileError(ValueError):
    """A config file that cannot be loaded. `path` is the file, `key` the dotted key (or the
    `${VAR}` variable's key) at fault; the message names both and never holds a secret's value."""

    def __init__(self, message: str, path: Path | None = None, key: str | None = None) -> None:
        super().__init__(message)
        self.path = path
        self.key = key


# --- The schema ---------------------------------------------------------------------------


class Unset:
    """No default: the key has no value until a layer sets it."""

    def __repr__(self) -> str:
        return "UNSET"


UNSET: Any = Unset()


@dataclass(frozen=True)
class Leaf:
    """A value. `kind`: bool, int, number, str, path, enum, list[str], list[path], users (IM
    user ids: strings or integers), duration (`DURATION`, kept as written)."""

    kind: str
    default: Any = UNSET
    choices: tuple[str, ...] = ()
    # A number's range (ticket 144): above 0 when `positive`; `minimum`/`maximum` inclusive.
    positive: bool = False
    minimum: float | None = None
    maximum: float | None = None


@dataclass(frozen=True)
class Table:
    """A table with these keys only. With `entries`, each of its tables is an entry that may
    not be empty (`[im.<platform>]`), as a `Named` table's are."""

    keys: Mapping[str, "Node"]
    entries: bool = False


@dataclass(frozen=True)
class Named:
    """A table of entries by name (`[sources.<name>]`), each one `entry`. With `free_names` any
    key is a name (an MCP server's `env` variables, its `headers`)."""

    entry: "Node"
    free_names: bool = False


Node = Leaf | Table | Named

STRINGS = Named(Leaf("str"), free_names=True)
MODEL = Table(
    {
        "base_url": Leaf("str"),
        "api_key": Leaf("str"),
        # Per million tokens (spec Q2): all three or none; none, the spend is unknown
        # (`agent.ModelSettings`, ticket 145).
        "input_price": Leaf("number"),
        "cache_read_price": Leaf("number"),
        "output_price": Leaf("number"),
        "context_window": Leaf("int"),
        "compact_window": Leaf("int"),
        "efforts": Leaf("list[str]"),
    }
)
# The code defaults' `[models.*]` (spec Q2), which `agent.PRICES` is built from. Prices: ADR-0001
# Update (official pages, 2026-10-05), upper end of each range so spend is never understated.
# DeepSeek bills cache writes as plain input. deepseek-v4-pro has no published cache-read price
# there, so cache reads are charged at its input price. Efforts: the values DeepSeek's Anthropic
# format takes as `output_config.effort` (`agent.EFFORTS`; tests/test_config.py keeps them equal).
DEFAULT_BASE_URL = "https://api.deepseek.com/anthropic"
DEEPSEEK_EFFORTS = ["low", "high", "max"]
DEFAULT_MODELS: dict[str, dict[str, Any]] = {
    "deepseek-flash": {
        "base_url": DEFAULT_BASE_URL,
        "input_price": 0.30,
        "cache_read_price": 0.006,
        "output_price": 1.2,
        "efforts": DEEPSEEK_EFFORTS,
    },
    "deepseek-v4-pro": {
        "base_url": DEFAULT_BASE_URL,
        "input_price": 1.32,
        "cache_read_price": 1.32,
        "output_price": 3.96,
        "efforts": DEEPSEEK_EFFORTS,
    },
}
PRICE_KEYS = ("input_price", "cache_read_price", "output_price")
SOURCE = Table(
    {
        "kind": Leaf("enum", choices=("duckdb", "postgres")),
        "path": Leaf("path"),
        # The variable holding the connection string: a name, not a secret (decisions.md Q8).
        "env": Leaf("str"),
        "dbt_project": Leaf("path"),
        "description": Leaf("str"),
        "docs": Leaf("path"),
        # Ticket 169: the docs directory's files in full in the system prompt when it holds no
        # more than the limit (`agent.prompt_docs`, whose defaults are off and 100 KB).
        "docs_in_prompt": Leaf("bool"),
        "docs_in_prompt_max_bytes": Leaf("int", minimum=1),
        "schemas": Table({"include": Leaf("list[str]"), "exclude": Leaf("list[str]")}),
        "query_timeout_seconds": Leaf("number", positive=True),
        "max_rows": Leaf("int", minimum=1, maximum=MAX_ROWS),
        "duckdb": Table({"memory_limit": Leaf("str"), "max_temp_directory_size": Leaf("str")}),
        "dbt_timeout_seconds": Leaf("number", positive=True),
        # Ticket 170: the trial_write tool, off unless one of these is set. The variable holding
        # a write URL (a name, as `env`), or the address of a trial-write service that holds the
        # credential itself (no credential in it: `cli.trial_writer` refuses one).
        "trial_write_env": Leaf("str"),
        "trial_write_url": Leaf("str"),
    }
)
# Ticket 116's fields (`external_mcp.FIELDS`), which `external_mcp` checks further.
MCP_SERVER = Table(
    {
        "type": Leaf("str"),
        "command": Leaf("str"),
        "args": Leaf("list[str]"),
        "env": STRINGS,
        "url": Leaf("str"),
        "headers": STRINGS,
        "allowedTools": Leaf("list[str]"),
    }
)


def im_platform(*token_keys: str, **extra: Node) -> Table:
    # The token keys hold the variable's name (`im.config.TOKEN_KEYS`), not the token.
    return Table(
        {**{key: Leaf("str") for key in token_keys}, "allowed_users": Leaf("users"), **extra}
    )


SCHEMA = Table(
    {
        "layers": Table(
            {
                "skill": Leaf("bool", True),
                "verifiers": Leaf("bool", True),
                "context": Leaf("bool", True),
            }
        ),
        "models": Named(MODEL),
        "roles": Table(
            {
                "main": Leaf("str", "deepseek-flash"),
                "small": Leaf("str"),
                "classify": Leaf("str"),
                "verifier": Leaf("str"),
            }
        ),
        "limits": Table(
            {
                "max_budget_usd": Leaf("number", 1.0, positive=True),
                "max_turns": Table(
                    {
                        "dbt": Leaf("int", 200, minimum=1),
                        "query": Leaf("int", 50, minimum=1),
                        "large": Leaf("int", 75, minimum=1),
                    }
                ),
                "agent_timeout_sec": Leaf("number", positive=True),
                # Checked against the main model's `efforts` by `data-agent run`
                # (`cli.model_settings`), not here.
                "effort": Leaf("str"),
            }
        ),
        "sandbox": Table(
            {
                "backend": Leaf("enum", choices=BACKENDS),
                "image": Leaf("str"),
                "cpus": Leaf("number", positive=True),
                "memory": Leaf("str"),
                "network": Leaf("bool"),
                # sandbox_exec's `timeout_seconds` is a whole number of seconds from 1.
                "exec_max_seconds": Leaf("number", minimum=1),
            }
        ),
        "sources": Named(SOURCE),
        "skills": Table(
            {
                "dirs": Leaf("list[path]", []),
                "disabled": Leaf("list[str]", []),
                # Unset: the task type's workflow Skill (ticket 147).
                "preload": Leaf("list[str]"),
                "tool": Leaf("bool", True),
            }
        ),
        # `text`: a scope's own instructions, after the files' (ticket 158).
        "instructions": Table({"files": Leaf("list[path]", []), "text": Leaf("str")}),
        "mcp": Table(
            {
                "servers": Named(MCP_SERVER),
                "file": Leaf("path"),
                "claude_code_config": Leaf("bool", False),
            }
        ),
        "plugins": Table({"dirs": Leaf("list[path]", []), "enabled": Leaf("list[str]", [])}),
        # What a scope opens of the deployment's (ticket 158): the `[sources.*]` and the
        # `[mcp.servers.*]` names a run may use. Unset: all of them.
        # `require_mention`: whether a channel's bot answers only when mentioned (ticket 161;
        # unset: the IM triggers' default), a behaviour key settings ticket 159 needs first.
        "chat": Table(
            {
                "sources": Leaf("list[str]"),
                "mcp": Leaf("list[str]"),
                "require_mention": Leaf("bool"),
            }
        ),
        # The prompt fragments a config may replace (ticket 148, spec "分节" `[prompts]`). Unset,
        # the product's own (`agent.PRODUCT_ANSWER_RULE`, no `dbt_rule`, the task file note on
        # every dbt run); the evaluations' config files set what their runs had before.
        "prompts": Table(
            {
                # The end of a query run's task prompt: how the final answer is written.
                "answer_rule": Leaf("str"),
                # One more sentence of a dbt run's command paragraph (data-eng-bench's `DB_TYPE`).
                "dbt_rule": Leaf("str"),
                # When a dbt run's task prompt names the saved task file: on every run, or only
                # with the verifier layer on (the evaluations, as before ticket 148).
                "task_file_note": Leaf("enum", choices=TASK_FILE_NOTES),
            }
        ),
        "im": Table(
            {
                # `team_id`: the Slack workspace the bot is in, whose people sign in to the web
                # UI (settings ticket 159). `workspaces`: one bot per Slack workspace, each its
                # team id and its tokens' variables (settings ticket 161, spec S5).
                "slack": im_platform(
                    "bot_token_env",
                    "app_token_env",
                    team_id=Leaf("str"),
                    workspaces=Named(
                        Table(
                            {
                                "team_id": Leaf("str"),
                                "bot_token_env": Leaf("str"),
                                "app_token_env": Leaf("str"),
                            }
                        )
                    ),
                ),
                "telegram": im_platform("bot_token_env"),
                "discord": im_platform("bot_token_env"),
            },
            entries=True,
        ),
        "trace": Table({"base_url": Leaf("str"), "tier": Leaf("enum", choices=TRACE_TIERS)}),
        "server": Table(
            {
                "host": Leaf("str", "127.0.0.1"),
                "port": Leaf("int", 8765, minimum=1, maximum=65535),
                "runs_dir": Leaf("path"),
                "mode": Leaf("enum", "local", choices=MODES),
                # How often a server pulls its git values again (ticket 154); unset, never.
                "refresh": Leaf("duration"),
                # The git token, a `${VAR}` reference, given to git through GIT_ASKPASS only.
                "git_token": Leaf("str"),
                # The settings store (ticket 158): `data-agent web` opens it, by default
                # `<runs_dir>/settings.sqlite`; `data-agent run` only where a file writes it.
                "db_path": Leaf("path"),
                # The organisation's admins, `<platform>:<user id>` (`slack:U0ROOT001`).
                "org_admins": Leaf("list[str]"),
                # Where browsers reach the server (`https://data-agent.example`); Sign in with
                # Slack's callback is `<public_url>/auth/slack/callback` (settings ticket 159).
                "public_url": Leaf("str"),
            }
        ),
        "policy": Table(
            {
                "disabled_models": Leaf("list[str]"),
                "network": Leaf("bool"),
                "dbt_target": Leaf("enum", choices=TARGETS),
                # The most any `limits.max_budget_usd` may be (ticket 158).
                "max_budget_usd": Leaf("number", positive=True),
                # A channel's behaviour keys for the workspace's admins only, not its members
                # (spec S1; settings ticket 159).
                "behavior_admins_only": Leaf("bool"),
            }
        ),
        # Memory (.scratch/memory/spec.md "开关与生效条件", ADR-0013): a deployment key, off unless
        # a file turns it on. On, the server's conversation turns get a snapshot (`--memory-dir`);
        # every other run, the evaluations' included, has it off.
        "memory": Table({"enabled": Leaf("bool", False)}),
    }
)


def default_leaves() -> dict[str, Any]:
    """The code defaults, as dotted keys to values."""
    leaves: dict[str, Any] = {}

    def walk(node: Node, prefix: tuple[str, ...]) -> None:
        if isinstance(node, Leaf):
            if node.default is not UNSET:
                default = node.default
                leaves[Key(prefix)] = list(default) if isinstance(default, list) else default
        elif isinstance(node, Table):
            for key, child in node.keys.items():
                walk(child, (*prefix, key))

    walk(SCHEMA, ())
    for name, entry in DEFAULT_MODELS.items():
        for key, value in entry.items():
            leaves[Key(("models", name, key))] = list(value) if isinstance(value, list) else value
    # In schema order: `[models.*]` after `[layers]`.
    return {key: leaves[key] for key in in_section_order(leaves)}


def in_section_order(keys: Iterable[str]) -> list[str]:
    """Dotted keys by their section's place in `SCHEMA`, in their own order within a section."""
    order = list(SCHEMA.keys)
    return sorted(keys, key=lambda key: order.index(key.split(".", 1)[0]))


class Key(str):
    """A dotted key (`sources.shop.kind`) that keeps its parts: a name may hold a dot
    (`[models."gpt-4.1"]`), so splitting the string would not give them back. Equal to, and
    found in a dict by, its dotted string."""

    parts: tuple[str, ...]

    def __new__(cls, parts: Sequence[str]) -> "Key":
        key = super().__new__(cls, ".".join(parts))
        key.parts = tuple(parts)
        return key


def parts_of(key: str) -> tuple[str, ...]:
    """A key's parts: a `Key`'s own, else the dotted string split (a key written in code)."""
    return key.parts if isinstance(key, Key) else tuple(key.split("."))


def node_at(key: str) -> Leaf | None:
    """The leaf a dotted key names, None when there is none."""
    node: Node = SCHEMA
    for part in parts_of(key):
        if isinstance(node, Table):
            if part not in node.keys:
                return None
            node = node.keys[part]
        elif isinstance(node, Named):
            node = node.entry
        else:
            return None
    return node if isinstance(node, Leaf) else None


# The two kinds of key (.scratch/settings/spec.md "设置的两类键 (S7)", ticket 158). Settings keys
# are stored per scope in the settings store (data_agent.settings) over the files; every other key
# is a deployment key, the files' and the environment's only. Matched on a key's leading parts.
SETTINGS_KEYS: tuple[tuple[str, ...], ...] = (
    ("roles",),
    ("mcp",),
    ("skills",),
    ("plugins",),
    ("sandbox", "network"),
    ("limits",),
    ("chat",),
    ("instructions",),
)
# The settings keys about how the agent behaves, not what it may reach or spend: the only ones a
# person's own layer counts for (spec "作用域与权限": 个人层只影响私聊里的行为类).
BEHAVIOUR_KEYS: tuple[tuple[str, ...], ...] = (
    ("instructions",),
    ("limits", "effort"),
    ("chat", "require_mention"),
)


def is_settings_key(key: str) -> bool:
    """Whether `key` is a settings key (S7) the schema has."""
    return node_at(key) is not None and starts_with(parts_of(key), SETTINGS_KEYS)


def is_behaviour_key(key: str) -> bool:
    return is_settings_key(key) and starts_with(parts_of(key), BEHAVIOUR_KEYS)


def starts_with(parts: Sequence[str], prefixes: Iterable[tuple[str, ...]]) -> bool:
    return any(tuple(parts[: len(prefix)]) == prefix for prefix in prefixes)


# --- One file -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Origin:
    """Where a layer's values come from, for the messages."""

    label: str
    path: Path | None = None
    # The directory relative paths count from.
    base: Path | None = None

    def error(self, key: str | None, reason: str) -> ConfigFileError:
        where = f"{self.label}: {key}" if key else self.label
        return ConfigFileError(f"{where}: {reason}", self.path, key)


def read_file(path: Path) -> dict[str, Any]:
    import tomllib

    origin = Origin(str(path), path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise origin.error(None, "config file not found") from None
    except OSError as exc:
        raise origin.error(None, f"cannot read it: {exc.strerror}") from None
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        # tomllib's message names a line and column, never a value.
        raise origin.error(None, f"not valid TOML: {exc}") from None


def file_leaves(data: Mapping[str, Any], origin: Origin, environ: Mapping[str, str]) -> dict:
    """The file's values as dotted keys to raw values (paths absolute), checked against
    `SCHEMA`; ConfigFileError on the first problem."""
    leaves: dict[str, Any] = {}
    walk_table(SCHEMA, data, (), origin, environ, leaves)
    return leaves


def walk_table(
    node: Table | Named,
    data: Any,
    prefix: tuple[str, ...],
    origin: Origin,
    environ: Mapping[str, str],
    leaves: dict[str, Any],
) -> None:
    if not isinstance(data, dict):
        raise origin.error(Key(prefix), "must be a table")
    for key, value in data.items():
        dotted = Key((*prefix, key))
        if isinstance(node, Table):
            if key not in node.keys:
                raise origin.error(dotted, "unknown key" if prefix else "unknown section")
            child = node.keys[key]
        else:
            if not key:
                raise origin.error(dotted, "a name may not be empty")
            child = node.entry
        if isinstance(child, Leaf):
            check_secret(dotted, value, origin)
            leaves[dotted] = leaf_value(child, dotted, value, origin, environ)
        else:
            # An entry by name (`[sources.shop]`, `[mcp.servers.gh]`) or an IM platform with no
            # key would leave no trace once flattened, as if it were not there.
            if value == {} and (
                isinstance(node, Named) or (isinstance(node, Table) and node.entries)
            ):
                raise origin.error(dotted, "an empty table; give its keys or leave it out")
            walk_table(child, value, dotted.parts, origin, environ, leaves)


def key_name(key: str) -> str:
    return parts_of(key)[-1].lower().replace("-", "_")


def is_secret_key(key: str) -> bool:
    return key_name(key).endswith(SECRET_SUFFIXES)


def check_secret(key: str, value: Any, origin: Origin) -> None:
    """A plaintext secret is refused before any other check, its value never repeated."""
    hint = "a secret is written as a ${VAR} reference to an environment variable"
    if is_secret_key(key) and not (isinstance(value, str) and WHOLE_REFERENCE.fullmatch(value)):
        raise origin.error(key, f"looks like a plaintext secret; {hint}")
    if key_name(key) in CREDENTIAL_KEYS and not (
        isinstance(value, str) and REFERENCE.search(value)
    ):
        raise origin.error(key, f"holds a credential without a reference; {hint}")
    for text in strings_in(value):
        if any(pattern.search(text) for pattern in SECRET_VALUES):
            raise origin.error(key, f"holds what looks like an API key; {hint}")


def strings_in(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from strings_in(item)


def leaf_value(leaf: Leaf, key: str, value: Any, origin: Origin, environ: Mapping[str, str]) -> Any:
    """The raw value (references as written, paths absolute); ConfigFileError naming the type
    expected, never the value."""
    kind = leaf.kind
    if kind == "bool":
        if not isinstance(value, bool):
            raise origin.error(key, "must be true or false")
        return value
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise origin.error(key, "must be an integer")
        check_range(leaf, key, value, origin)
        return value
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise origin.error(key, "must be a number")
        check_range(leaf, key, value, origin)
        return float(value)
    if kind == "enum":
        if not isinstance(value, str) or value not in leaf.choices:
            raise origin.error(key, f"must be one of {', '.join(leaf.choices)}")
        return value
    if kind == "str":
        if not isinstance(value, str):
            raise origin.error(key, "must be a string")
        check_references(key, value, origin, environ)
        return value
    if kind == "path":
        return path_value(key, value, origin)
    if kind == "duration":
        if not isinstance(value, str) or not DURATION.fullmatch(value):
            raise origin.error(key, 'must be a whole number and a unit: s, m, h or d ("30m", "1h")')
        return value
    if kind == "users":
        if not isinstance(value, list) or not all(
            isinstance(item, str | int) and not isinstance(item, bool) for item in value
        ):
            raise origin.error(key, "must be a list of user ids (strings or integers)")
        for item in value:
            if isinstance(item, str):
                check_references(key, item, origin, environ)
        return list(value)
    if not isinstance(value, list):
        raise origin.error(key, "must be a list")
    if kind == "list[str]":
        if not all(isinstance(item, str) for item in value):
            raise origin.error(key, "must be a list of strings")
        for item in value:
            check_references(key, item, origin, environ)
        return list(value)
    assert kind == "list[path]", kind
    return [path_value(key, item, origin) for item in value]


def check_range(leaf: Leaf, key: str, value: float, origin: Origin) -> None:
    """ConfigFileError naming the range a number must be in (ticket 144)."""
    if leaf.positive and not value > 0:
        raise origin.error(key, "must be greater than 0")
    low, high = leaf.minimum, leaf.maximum
    if (low is not None and value < low) or (high is not None and value > high):
        bounds = (
            f"from {low:g} to {high:g}"
            if low is not None and high is not None
            else f"at least {low:g}"
            if low is not None
            else f"at most {high:g}"
        )
        raise origin.error(key, f"must be {bounds}")


def path_value(key: str, value: Any, origin: Origin) -> str:
    if not isinstance(value, str) or not value:
        raise origin.error(key, "must be a non-empty path")
    if is_git_value(value):
        return git_value(key, value, origin)
    if "${" in value:
        raise origin.error(key, "a path may not hold a ${VAR} reference")
    path = Path(value).expanduser()
    if not path.is_absolute():
        if origin.base is None:
            raise origin.error(key, "must be an absolute path")
        path = origin.base / path
    return str(path)


def is_git_key(key: str) -> bool:
    return git_kind(key) is not None


def holds_git_value(key: str, value: Any) -> bool:
    """Whether `value` on `key` is, or lists, a git value of a key that takes them."""
    return is_git_key(key) and any(map(is_git_value, as_list(value)))


def git_kind(key: str) -> Kind | None:
    """What the path of a git value on `key` must be (`GIT_KEY_KINDS`), None when `key` takes
    no git value."""
    parts = parts_of(key)
    return next(
        (
            kind
            for pattern, kind in GIT_KEY_KINDS
            if len(parts) == len(pattern)
            and all(p in ("*", part) for p, part in zip(pattern, parts, strict=True))
        ),
        None,
    )


def git_value(key: str, value: str, origin: Origin) -> str:
    """A git value as written, checked (`git_sources.parse`), on one of `GIT_KEYS` only."""
    if not is_git_key(key):
        raise origin.error(
            key,
            "a git value is taken only in skills.dirs, instructions.files and sources.<name>.docs",
        )
    try:
        parse(value)
    except GitValueError as exc:
        raise origin.error(key, f"not a git value git+<url>[@<ref>][#<path>]: {exc}") from None
    return value


def duration_seconds(value: str) -> float:
    """A `duration` value (`"30m"`) in seconds."""
    match = DURATION.fullmatch(value)
    if match is None:
        raise ValueError(f"not a duration: {value!r}")
    return float(int(match.group(1)) * DURATION_UNITS[match.group(2)])


def check_references(key: str, value: str, origin: Origin, environ: Mapping[str, str]) -> None:
    for match in REFERENCE.finditer(value):
        name = match.group(1)
        if not VARIABLE_NAME.fullmatch(name):
            raise origin.error(key, "a reference is written ${VARIABLE_NAME}")
        if not environ.get(name):
            raise origin.error(key, f"the variable {name} it references is not set")
    if "${" in REFERENCE.sub("", value):
        raise origin.error(key, "an unclosed ${ reference")


def expand(key: str, value: Any, environ: Mapping[str, str]) -> Any:
    """`value` with its references expanded (checked set by `check_references`), except under
    `UNEXPANDED`; paths as `Path`."""
    if parts_of(key)[:2] == UNEXPANDED:
        return value
    leaf = node_at(key)
    kind = leaf.kind if leaf is not None else ""
    # A git value stays a string until `resolve_git` replaces it: `Path` would fold its `//`.
    if kind == "path":
        return value if is_git_value(value) else Path(value)
    if kind == "list[path]":
        return [item if is_git_value(item) else Path(item) for item in value]
    if isinstance(value, str):
        return REFERENCE.sub(lambda match: environ[match.group(1)], value)
    if isinstance(value, list):
        return [expand(key, item, environ) for item in value]
    return value


# --- The effective config -----------------------------------------------------------------


@dataclass(frozen=True)
class EffectiveConfig:
    """The merged config of a run. Keys are dotted (`limits.max_turns.dbt`)."""

    # The files merged, in merge order.
    files: tuple[Path, ...] = ()
    # The effective config as TOML, `${VAR}` references as written, and its sha256 (hex).
    text: str = ""
    sha256: str = ""
    # Resolved values (references expanded) and as written, by dotted key.
    values: Mapping[str, Any] = field(default_factory=dict[str, Any], repr=False)
    sources: Mapping[str, str] = field(default_factory=dict[str, str])
    raw: Mapping[str, Any] = field(default_factory=dict[str, Any])
    # A file's value the environment replaced, as written, and the file: `roles.main` under
    # `DATA_AGENT_MODEL` (decisions.md "145 实测后定" 4: the run warns, `config show` marks it).
    overridden: Mapping[str, tuple[Any, str]] = field(default_factory=dict[str, tuple[Any, str]])
    # The keys holding a git value, as written (ticket 154): `raw` and `values` hold the local
    # paths once `resolve_git` has replaced them, the git values until then.
    git: Mapping[str, Any] = field(default_factory=dict[str, Any])
    # A file's value under the environment's, as written, and the file, the environment's equal
    # one too: what the files give, for the settings store's seeding (ticket 158, `file_value`).
    under_env: Mapping[str, tuple[Any, str]] = field(default_factory=dict[str, tuple[Any, str]])

    def value(self, key: str) -> Any | None:
        """The key's effective value; for a table (`mcp.servers`, `sources.shop`) its keys as
        nested dicts; None when unset."""
        return lookup(self.values, key)

    def raw_value(self, key: str) -> Any | None:
        """As `value`, every `${VAR}` reference as written."""
        return lookup(self.raw, key)

    def written(self) -> dict[str, Any]:
        """`raw` without the code defaults: the values a file, the environment, the command line
        or the policy gave."""
        return {key: value for key, value in self.raw.items() if self.source(key) != DEFAULT_SOURCE}

    def source(self, key: str) -> str | None:
        """Where the key's value came from: `default`, a file's path, `env:<VAR>`, `cli` or
        `policy`; None when unset."""
        return self.sources.get(key)

    def names(self, section: str) -> list[str]:
        """The entries of a named section (`sources`, `models`, `im`), in order."""
        found: list[str] = []
        for key in self.values:
            parts = parts_of(key)
            if parts[0] == section and len(parts) > 1 and parts[1] not in found:
                found.append(parts[1])
        return found

    def name(self) -> str:
        """The `version` event's `config`: the last file's name without `.toml`, or `default`
        (decisions.md Q8)."""
        return self.files[-1].stem if self.files else DEFAULT_NAME


def lookup(leaves: Mapping[str, Any], key: str) -> Any | None:
    """The leaf `key` names, else the table (`subtree`). A `Key` is matched by its parts: as a
    string `sources."shop.path"` equals `sources.shop.path`, which is `[sources.shop]`'s `path`."""
    if isinstance(key, Key):
        found = next((value for at, value in leaves.items() if parts_of(at) == key.parts), None)
        if found is not None:
            return found
    elif key in leaves:
        return leaves[key]
    return subtree(leaves, key)


def subtree(leaves: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    """The leaves under `key` (a table: `sources.shop`, `mcp.servers`) as nested dicts, None when
    there are none. Matched by key parts, never a string prefix, so `sources.shop` holds none of
    `sources."shop.archive"`."""
    found: dict[str, Any] = {}
    for dotted, value in leaves.items():
        depth = table_depth(parts_of(dotted), key)
        if depth is None:
            continue
        node = found
        *parents, last = parts_of(dotted)[depth:]
        for part in parents:
            node = node.setdefault(part, {})
        node[last] = value
    return found or None


def table_depth(parts: Sequence[str], key: str) -> int | None:
    """How many of a leaf's `parts` the table `key` takes, None when the leaf is not under it. A
    `Key` matches its own parts; a dotted string, the leading parts that join to it (a name may
    hold a dot: `sources.a.b` is `[sources."a.b"]`)."""
    if isinstance(key, Key):
        depth = len(key.parts)
        return depth if len(parts) > depth and tuple(parts[:depth]) == key.parts else None
    return next((n for n in range(1, len(parts)) if ".".join(parts[:n]) == key), None)


def config_files(
    paths: Sequence[Path], environ: Mapping[str, str], workspace: Path | None
) -> list[Path]:
    """The files to merge, in order: explicit ones must exist (`read_file`), the user-level and
    project-level ones only when they do."""
    if paths:
        return list(paths)
    if environ.get(CONFIG_ENV):
        return [Path(environ[CONFIG_ENV])]
    found: list[Path] = []
    if environ.get("HOME"):
        found.append(Path(environ["HOME"]) / CONFIG_DIR / CONFIG_FILE)
    if workspace is not None:
        found.append(workspace / CONFIG_DIR / CONFIG_FILE)
    return [path for path in found if path.is_file()]


def load_effective_config(
    paths: Sequence[Path],
    environ: Mapping[str, str],
    cli_overrides: Mapping[str, Any],
    workspace: Path | None = None,
) -> EffectiveConfig:
    """The effective config (module docstring): code defaults < `~/.data-agent/config.toml`
    (under `environ["HOME"]`) < `<workspace>/.data-agent/config.toml` < environment <
    `cli_overrides`, with `[policy]` over all; or, given `paths` (or `DATA_AGENT_CONFIG`), those
    files only, later ones winning. ConfigFileError on any error."""
    files = config_files(paths, environ, workspace)
    raw: dict[str, Any] = {}
    sources: dict[str, str] = {}
    for key, value in default_leaves().items():
        raw[key], sources[key] = value, DEFAULT_SOURCE
    # policy key -> (raw value, the file that set it)
    policy: dict[str, tuple[Any, Path]] = {}
    for path in files:
        origin = Origin(str(path), path, path.resolve().parent)
        for key, value in file_leaves(read_file(path), origin, environ).items():
            if key.startswith("policy.") and key in policy:
                continue
            if key.startswith("policy."):
                policy[key] = (value, path)
            raw[key], sources[key] = value, str(path)
    env_origin = Origin("environment")
    if environ.get(MODE_ENV) and sources[MODE_KEY] == DEFAULT_SOURCE:
        # Under the files, unlike the other variables: a file's `[server].mode` wins.
        raw[MODE_KEY] = leaf_value(
            Leaf("enum", choices=MODES), MODE_ENV, environ[MODE_ENV], env_origin, {}
        )
        sources[MODE_KEY] = f"env:{MODE_ENV}"
    overridden: dict[str, tuple[Any, str]] = {}
    if environ.get(MODEL_ENV):
        if sources["roles.main"] != DEFAULT_SOURCE:
            overridden["roles.main"] = (raw["roles.main"], sources["roles.main"])
        raw["roles.main"] = leaf_value(
            Leaf("str"), "roles.main", environ[MODEL_ENV], env_origin, {}
        )
        sources["roles.main"] = f"env:{MODEL_ENV}"
    if environ.get(BASE_URL_ENV):
        # The model the role names once its references are expanded; the URL kept a reference
        # in the text (`config show`, the files runs get), as it may carry a credential.
        main = expand("roles.main", raw["roles.main"], environ)
        key = Key(("models", main, "base_url"))
        raw[key], sources[key] = f"${{{BASE_URL_ENV}}}", f"env:{BASE_URL_ENV}"
    locked = locks(policy)
    if raw[MODE_KEY] == CLOUD:
        locked = cloud_locks(raw, sources[MODE_KEY]) | locked
    cli_origin = Origin("command line")
    for key, value in cli_overrides.items():
        key = Key(key.split("."))
        leaf = node_at(key)
        if leaf is None:
            raise cli_origin.error(key, "unknown key")
        check_secret(key, value, cli_origin)
        value = leaf_value(leaf, key, value, cli_origin, environ)
        if key in locked and value != locked[key][0]:
            raise lock_error(key, *locked[key])
        raw[key], sources[key] = value, CLI
    for key, (value, _, _) in locked.items():
        raw[key], sources[key] = value, POLICY
    # Only what the environment's value still holds: a command-line override replaced both.
    under_env = {key: was for key, was in overridden.items() if sources[key] == f"env:{MODEL_ENV}"}
    # The ones the environment changes are warned of (`overridden`).
    overridden = {key: was for key, was in under_env.items() if was[0] != raw[key]}
    values = {key: expand(key, value, environ) for key, value in raw.items()}
    check_skill_keys(values, sources)
    text = toml_text(raw)
    return EffectiveConfig(
        files=tuple(files),
        text=text,
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        values=values,
        sources=sources,
        raw=raw,
        overridden=overridden,
        under_env=under_env,
        git={
            key: value
            for key, value in raw.items()
            if is_git_key(key) and any(map(is_git_value, as_list(value)))
        },
    )


def as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else [value]


def resolve_git(config: EffectiveConfig, resolve: Callable[[str], str | None]) -> EffectiveConfig:
    """`config` with each git value (`config.git`, as written) replaced by the local path
    `resolve` gives it (`git_sources.GitSources.resolve`; None leaves the value as written), in
    `raw`, `values` and the text alike, so a run's config file holds the path (ticket 154).
    Called again after a refresh, it starts from the values as written. The `[skills]`
    directories are checked again (`check_skill_keys`)."""
    if not config.git:
        return config
    raw = dict(config.raw)
    values = dict(config.values)
    for key, written in config.git.items():
        resolved = [
            (resolve(item) or item) if is_git_value(item) else item for item in as_list(written)
        ]
        raw[key] = resolved if isinstance(written, list) else resolved[0]
        values[key] = expand(key, raw[key], {})
    check_skill_keys(values, config.sources)
    text = toml_text(raw)
    return dataclasses.replace(
        config,
        text=text,
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        values=values,
        raw=raw,
    )


def with_pulls(config: EffectiveConfig, pulled: EffectiveConfig) -> EffectiveConfig:
    """`config`, the settings store's layers over `pulled` (`settings.resolve`), with each git
    value `pulled` has pulled replaced by that pull's path (`resolve_git`), and its git values
    as written kept in `git` for `config show`. `resolve` ignores the store's git values (the
    copies its org layer was seeded with, `file_value`; decisions.md "主会话定" 15), so a git key
    holds the files' value: `pulled`'s paths, which keep their git values as written here. A
    git value `pulled` has none of stays as written."""
    paths = {
        item: path
        for key, written in pulled.git.items()
        for item, path in zip(as_list(written), as_list(pulled.raw.get(key)), strict=False)
        if is_git_value(item)
    }
    git: dict[str, Any] = {}
    for key, value in config.raw.items():
        if not is_git_key(key):
            continue
        if holds_git_value(key, value):
            git[key] = value
        elif key in pulled.git and value == pulled.raw.get(key):
            # The files' value, which `pulled` already holds the paths of.
            git[key] = pulled.git[key]
    if not git:
        return config
    return resolve_git(dataclasses.replace(config, git=git), paths.get)


def check_skill_keys(values: Mapping[str, Any], sources: Mapping[str, str]) -> None:
    """`[skills]` and `[plugins]` beyond their types (ticket 147): each directory is there (a
    comma in its path is refused: the docker sandbox mounts it with `--mount`, whose fields
    commas separate), and no Skill is both preloaded and disabled."""

    def error(key: str, reason: str) -> ConfigFileError:
        source = sources.get(key, DEFAULT_SOURCE)
        path = None if source in (DEFAULT_SOURCE, CLI) or source.startswith("env:") else source
        return ConfigFileError(f"{source}: {key}: {reason}", Path(path) if path else None, key)

    for key in ("skills.dirs", "plugins.dirs"):
        for item in values.get(key) or ():
            if is_git_value(item):
                # Checked once `resolve_git` has made it a directory.
                continue
            if "," in str(item):
                raise error(key, f"a directory's path may not hold a comma: {item}")
            if not Path(item).is_dir():
                raise error(key, f"no directory {item}")
    # A preloaded Skill is a built-in one; disabled may name it with its plugin too.
    disabled = {
        name.removeprefix(f"{BUILTIN_PLUGIN}:") for name in values.get("skills.disabled") or ()
    }
    both = sorted(set(values.get("skills.preload") or ()) & disabled)
    if both:
        raise error("skills.preload", f"{', '.join(both)} is also in skills.disabled")


def is_cloud(config: EffectiveConfig) -> bool:
    """Whether the config is cloud mode's: `[server].mode`, or `DATA_AGENT_MODE` (ticket 153)."""
    return config.value(MODE_KEY) == CLOUD


# A held key: (its value, the policy key that holds it, the file that sets that key; None when
# the environment does: `DATA_AGENT_MODE`).
Lock = tuple[Any, str, Path | None]


def locks(policy: Mapping[str, tuple[Any, Path]]) -> dict[str, Lock]:
    """The keys the policy holds: key -> (value, the policy key, its file)."""
    held: dict[str, Lock] = {key: (value, key, path) for key, (value, path) in policy.items()}
    network = policy.get("policy.network")
    if network is not None and network[0] is False:
        held["sandbox.network"] = (False, "policy.network", network[1])
    return held


def cloud_locks(raw: Mapping[str, Any], mode_source: str) -> dict[str, Lock]:
    """What cloud mode holds before the command line is merged (spec Q7): `policy.dbt_target`
    at `scratch` unless a file sets it, and `sandbox.network` at false unless a file sets it
    true. A file's `[policy]` lock wins over these (`load_effective_config`)."""
    path = file_of(mode_source)
    held: dict[str, Lock] = {}
    if "policy.dbt_target" not in raw:
        held["policy.dbt_target"] = ("scratch", MODE_KEY, path)
    if raw.get("sandbox.network") is not True:
        held["sandbox.network"] = (False, MODE_KEY, path)
    return held


def lock_error(key: str, value: Any, policy_key: str, path: Path | None) -> ConfigFileError:
    """A command-line value against a held key. Names the key; the held value is a policy's,
    never a secret."""
    if policy_key == MODE_KEY:
        where = path if path is not None else f"environment: {MODE_ENV}"
        return ConfigFileError(
            f'{where}: server.mode = "cloud" holds {key} at {toml_value(value)}: a single run '
            "cannot change it on the command line; set it in a config file",
            path,
            key,
        )
    return ConfigFileError(
        f"{path}: {policy_key}: the policy does not allow {key} to be changed on the command line",
        path,
        policy_key,
    )


def default_config() -> EffectiveConfig:
    """The code defaults alone: no file, no environment."""
    return load_effective_config((), {}, {})


# --- The context files a run reads -------------------------------------------------------


def check_context(config: EffectiveConfig) -> None:
    """ConfigFileError naming the file that sets it when an `[instructions].files` entry is not a
    file or a `[sources.<name>].docs` is not a directory (ticket 148). Checked where a run reads
    them, not on load: the MCP server, the web server and the evaluation hosts load the same
    config without reading these files."""
    key = "instructions.files"
    for path in config.value(key) or ():
        if not Path(path).is_file():
            raise ConfigFileError(
                f"{config.source(key)}: {key}: no instructions file {path}",
                file_of(config.source(key)),
                key,
            )
    for name in config.names("sources"):
        docs_key = Key(("sources", name, "docs"))
        docs = config.value(docs_key)
        if docs is not None and not Path(docs).is_dir():
            raise ConfigFileError(
                f"{config.source(docs_key)}: {docs_key}: no docs directory {docs}",
                file_of(config.source(docs_key)),
                docs_key,
            )


def file_of(source: str | None) -> Path | None:
    """The file a key's `source` names; None for the defaults, the environment and the command
    line."""
    if (
        source is None
        or source in (DEFAULT_SOURCE, CLI, POLICY, *STORE_SOURCES)
        or source.startswith("env:")
    ):
        return None
    return Path(source)


def file_value(config: EffectiveConfig, key: str) -> Any:
    """The value the config's files give `key`, as written, even where the environment
    overrides it (`roles.main` under `DATA_AGENT_MODEL`); None when no file sets it. What the
    settings store seeds from and takes back (ticket 158); a key's git values as written, not
    the paths a pull replaced them with (`resolve_git`)."""
    if key in config.git:
        return config.git[key]
    if key in config.under_env:
        return config.under_env[key][0]
    if file_of(config.source(key)) is not None:
        return config.raw_value(key)
    return None


# --- TOML ---------------------------------------------------------------------------------


def toml_string(value: str) -> str:
    """A TOML basic string. A JSON string with its non-ASCII characters left as they are is one
    (`\\"`, `\\\\`, `\\n`, `\\u00XX` mean the same in both), once DEL, which TOML does not allow
    unescaped, is escaped too."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def toml_key(part: str) -> str:
    return part if BARE_KEY.fullmatch(part) else toml_string(part)


def toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, Path):
        return toml_string(str(value))
    if isinstance(value, str):
        return toml_string(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    raise TypeError(f"no TOML for {type(value).__name__}")


def toml_text(leaves: Mapping[str, Any]) -> str:
    """Dotted keys to values as a TOML document: each table's keys, then its subtables, in the
    order the keys first name them. That is the order `tomllib` reads the document back in, so
    the text of a config loaded from this text is this text."""
    tree: dict[str, Any] = {}
    for key, value in leaves.items():
        *table, last = parts_of(key)
        node = tree
        for part in table:
            node = node.setdefault(part, {})
        node[last] = TomlLeaf(value)
    blocks: list[str] = []

    def emit(node: Mapping[str, Any], path: list[str]) -> None:
        lines = [
            f"{toml_key(k)} = {toml_value(v.value)}"
            for k, v in node.items()
            if isinstance(v, TomlLeaf)
        ]
        if lines and path:
            header = ".".join(toml_key(part) for part in path)
            blocks.append(f"[{header}]\n" + "\n".join(lines) + "\n")
        for key, child in node.items():
            if not isinstance(child, TomlLeaf):
                emit(child, [*path, key])

    emit(tree, [])
    return "\n".join(blocks)


@dataclass(frozen=True)
class TomlLeaf:
    """A leaf of `toml_text`'s tree (a value may itself be a dict-free list or scalar)."""

    value: Any
