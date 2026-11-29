"""The effective settings of a run (.scratch/settings/spec.md "设置的两类键 (S7)", "作用域与权限",
"临时覆盖 (S4)"; ticket 158), resolved once when it starts:

    code defaults < the config's files < the store (org < workspace < channel, or
    org < workspace < user) < a message's or a thread's overrides

with `[policy]` over everything. A value the store or an override gives outside the policy (the
network the policy turns off, a disabled model, a budget over `policy.max_budget_usd`), or a
`chat.sources`/`chat.mcp` naming what the deployment has not, is refused (`SettingsError`
naming the key), never changed to the allowed value (decisions.md Q8).

Two refinements of that order:

- The process's own values, the environment's (`DATA_AGENT_MODEL`) and the command line's, stay
  over the store as they stay over the files (ticket 143's order). A web run's process applies
  them again over the file it is given (`Launcher.config_args`), so resolving them the same way
  here keeps what `config show` says and what a run does the same.
- A person's own layer counts only for the behaviour keys (`config.is_behaviour_key`): a person
  may store an access or spend key, but it opens nothing (spec "个人层只影响私聊里的行为类").

The result is an `EffectiveConfig` of its own (`Settings.config`): the layers' values, each key's
source (`org`, `workspace`, `channel`, `user`, `override` beside ticket 143's), its text and hash
made again, so everything that reads a run's config reads it unchanged.
"""

import hashlib
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from data_agent.config import (
    BASE_URL_ENV,
    CLI,
    DEFAULT_SOURCE,
    POLICY,
    EffectiveConfig,
    Key,
    expand,
    file_of,
    file_value,
    holds_git_value,
    is_behaviour_key,
    is_settings_key,
    parts_of,
    starts_with,
    toml_text,
)
from data_agent.settings.store import (
    ORG,
    SettingsError,
    Store,
    checked_value,
    dotted,
    parse_scope,
)

OVERRIDE = "override"
# The selections a message's override may only narrow (S4: 数据源和 MCP 只能从本频道已开放的里挑).
SELECTIONS = ("chat.sources", "chat.mcp")
# What a thread keeps from its start (S4): its Skills and its instructions.
PINNED: tuple[tuple[str, ...], ...] = (("skills",), ("instructions",))


@dataclass(frozen=True)
class Where:
    """Where a run is: scope ids (store.parse_scope). With a channel the chain is org <
    workspace < channel, the person left out (S2); without one (a direct chat, a run from the
    web), org < workspace < user. A channel's workspace is in its id, so a channel alone brings
    its workspace."""

    workspace: str | None = None
    channel: str | None = None
    user: str | None = None

    def __post_init__(self) -> None:
        for kind in ("workspace", "channel", "user"):
            scope = getattr(self, kind)
            if scope is not None and parse_scope(scope).kind != kind:
                raise SettingsError(f"{scope!r} is no {kind} scope")
        if self.workspace is not None and self.channel is not None:
            inside = parse_scope(self.channel).workspace_scope()
            if inside != self.workspace:
                raise SettingsError(f"channel {self.channel} is not in {self.workspace}")

    def chain(self) -> list[tuple[str, str]]:
        """(layer, scope id), lowest first."""
        layers = [("org", ORG)]
        workspace = self.workspace
        if workspace is None and self.channel is not None:
            workspace = parse_scope(self.channel).workspace_scope()
        if workspace is not None:
            layers.append(("workspace", workspace))
        if self.channel is not None:
            layers.append(("channel", self.channel))
        elif self.user is not None:
            layers.append(("user", self.user))
        return layers


@dataclass(frozen=True)
class Mismatch:
    """A settings key the files and the store's org layer give different values (as written)."""

    key: str
    file: Any
    db: Any


@dataclass(frozen=True)
class Pinned:
    """A thread's Skills and instructions as they were when it started: (key parts, value as
    written, source). Opaque to callers; `to_json`/`from_json` for the session index."""

    entries: tuple[tuple[tuple[str, ...], Any, str], ...] = ()

    def to_json(self) -> list[list[Any]]:
        return [[list(parts), value, source] for parts, value, source in self.entries]

    @classmethod
    def from_json(cls, data: Sequence[Sequence[Any]]) -> "Pinned":
        return cls(tuple((tuple(parts), value, str(source)) for parts, value, source in data))


@dataclass(frozen=True)
class Settings:
    """A run's effective settings."""

    config: EffectiveConfig
    mismatches: tuple[Mismatch, ...] = field(default=())

    def value(self, key: str) -> Any:
        return self.config.value(key)

    def source(self, key: str) -> str | None:
        """`default`, `file`, `org`, `workspace`, `channel`, `user`, `override` or `policy`
        (and `env:<VAR>` or `cli`, the process's own); None when unset."""
        source = self.config.source(key)
        if source is not None and file_of(source) is not None:
            return "file"
        return source

    def pin(self) -> Pinned:
        return Pinned(
            tuple(
                (parts_of(key), value, self.config.sources[key])
                for key, value in self.config.raw.items()
                if starts_with(parts_of(key), PINNED)
            )
        )


def resolve(
    config: EffectiveConfig,
    store: Store | None,
    where: Where | None = None,
    overrides: Mapping[str, Any] | None = None,
    pinned: Pinned | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> Settings:
    """The settings of a run at `where` (module docstring); `store` None: the files alone.
    SettingsError naming the key on a value the policy does not allow."""
    environ = os.environ if environ is None else environ
    where = Where() if where is None else where
    raw: dict[str, Any] = dict(config.raw)
    sources: dict[str, str] = dict(config.sources)
    overridden = dict(config.overridden)
    held = {key for key, source in sources.items() if source == POLICY}
    process = {key for key, source in sources.items() if source == CLI or source.startswith("env:")}
    changed: set[str] = set()
    mismatches: list[Mismatch] = []

    def take(key: Key, value: Any, layer: str, scope: str) -> None:
        if key in held:
            if value != raw.get(key):
                raise SettingsError(
                    f"{key}: {scope} sets it, but the config's [policy] locks it "
                    f"({config.source(key) or POLICY})",
                    key,
                )
            return
        if key in process and layer != OVERRIDE:
            # Under the process's own value, as a file's would be.
            overridden[key] = (value, layer)
            return
        raw[key], sources[key] = value, layer
        overridden.pop(key, None)
        changed.add(key)

    def expanded(key: str) -> Any:
        """The key's value now, its references expanded: the loader's for an unchanged key; None
        when unset."""
        if key not in raw:
            return None
        if key not in changed and key in config.values:
            return config.values[key]
        try:
            return expand(key, raw[key], environ)
        except KeyError as exc:
            raise SettingsError(
                f"{key}: the variable {exc.args[0]} it references is not set", key
            ) from None

    if store is not None:
        for key, value in store.overrides(ORG).items():
            written = file_value(config, key)
            if written is not None and written != value and not holds_git_value(key, value):
                mismatches.append(Mismatch(str(key), written, value))
        for layer, scope in where.chain():
            for key, value in store.overrides(scope).items():
                if not is_settings_key(key) or (layer == "user" and not is_behaviour_key(key)):
                    continue
                if holds_git_value(key, value):
                    # A git value is the files' always (decisions.md "主会话定" 15): the store's is
                    # the copy it was seeded with (`Store.set` takes none), stale once the files
                    # change it, and the server pulls only the files'.
                    continue
                take(dotted(key), value, layer, scope)
    if pinned is not None:
        for key in [key for key in raw if starts_with(parts_of(key), PINNED)]:
            del raw[key], sources[key]
            changed.discard(key)
            overridden.pop(key, None)
        for parts, value, source in pinned.entries:
            key = Key(parts)
            raw[key], sources[key] = value, source
            changed.add(key)
    for key, value in (overrides or {}).items():
        key = dotted(key)
        value = checked_value(key, value, environ, OVERRIDE)
        if str(key) in SELECTIONS:
            # A message picks from what its scope opens, never opens more (S4).
            opened_here = expanded(key)
            asked = expand(key, value, environ)
            outside = [
                name for name in asked if opened_here is not None and name not in opened_here
            ]
            if outside:
                raise SettingsError(
                    f"{key}: {', '.join(outside)} is not open here; choose from "
                    f"{', '.join(opened_here or []) or 'nothing'}",
                    key,
                )
        take(key, value, OVERRIDE, OVERRIDE)
    check_policy(config, raw, sources, changed, expanded)
    if environ.get(BASE_URL_ENV) and "roles.main" in changed:
        # The environment's endpoint is the main model's (the loader's rule), the one picked here;
        # after the policy, which it would otherwise show a model the config lacks.
        key = Key(("models", expanded("roles.main"), "base_url"))
        raw[key], sources[key] = f"${{{BASE_URL_ENV}}}", f"env:{BASE_URL_ENV}"
        changed.add(key)
    values = {key: expanded(key) for key in raw}
    overridden = {key: was for key, was in overridden.items() if sources[key].startswith("env:")}
    return Settings(rebuilt(config, raw, values, sources, overridden), tuple(mismatches))


def check_policy(
    config: EffectiveConfig,
    raw: dict[str, Any],
    sources: dict[str, str],
    changed: set[str],
    expanded: Callable[[str], Any],
) -> None:
    """`[policy]` over the store's and the overrides' values (the locked keys are `take`'s): no
    disabled model, no budget over the policy's, no source or server the deployment lacks. A
    selection names what its references expand to (`expanded`)."""
    disabled = config.value("policy.disabled_models") or []
    registered = names(raw, ("models",))
    for key in changed:
        if parts_of(key)[0] != "roles":
            continue
        model = expanded(key)
        if model not in registered:
            # A setting picks among the models the deployment registers (S7).
            raise SettingsError(
                f"{key}: no model {model!r}; the deployment has {', '.join(registered)}", key
            )
        if model in disabled:
            raise SettingsError(
                f"{key}: the model {model} is disabled by policy.disabled_models "
                f"({config.source('policy.disabled_models')})",
                key,
            )
    cap = config.value("policy.max_budget_usd")
    budget_key = "limits.max_budget_usd"
    budget = raw.get(budget_key)
    if cap is not None and budget is not None and budget > cap:
        if sources[budget_key] != DEFAULT_SOURCE:
            raise SettingsError(
                f"{budget_key}: {budget:g} is over policy.max_budget_usd ({cap:g}, "
                f"{config.source('policy.max_budget_usd')})",
                budget_key,
            )
        # The code's default over the policy's cap: the cap is the most a run may spend.
        raw[budget_key], sources[budget_key] = cap, POLICY
        changed.add(budget_key)
    sources_named = names(raw, ("sources",))
    for name in expanded("chat.sources") or []:
        if name not in sources_named:
            raise SettingsError(
                f"chat.sources: no data source {name!r}; the deployment has "
                f"{', '.join(sources_named) or 'none'}",
                "chat.sources",
            )
    # A server of `[mcp].file` or of the user's Claude Code config is checked when the run
    # reads them (`cli.open_servers`); here only the inline ones.
    if raw.get("mcp.file") is None and not raw.get("mcp.claude_code_config"):
        servers = names(raw, ("mcp", "servers"))
        for name in expanded("chat.mcp") or []:
            if name not in servers:
                raise SettingsError(
                    f"chat.mcp: no MCP server {name!r}; the deployment has "
                    f"{', '.join(servers) or 'none'}",
                    "chat.mcp",
                )


def names(raw: Mapping[str, Any], table: tuple[str, ...]) -> list[str]:
    """The entries of a named table (`sources`, `mcp.servers`) the keys hold, in order."""
    found: list[str] = []
    for key in raw:
        parts = parts_of(key)
        if len(parts) > len(table) and parts[: len(table)] == table:
            name = parts[len(table)]
            if name not in found:
                found.append(name)
    return found


def rebuilt(
    config: EffectiveConfig,
    raw: Mapping[str, Any],
    values: Mapping[str, Any],
    sources: Mapping[str, str],
    overridden: Mapping[str, tuple[Any, str]],
) -> EffectiveConfig:
    text = toml_text(raw)
    return EffectiveConfig(
        files=config.files,
        text=text,
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        values=dict(values),
        sources=dict(sources),
        raw=dict(raw),
        overridden=dict(overridden),
    )


def opened(config: EffectiveConfig) -> EffectiveConfig:
    """`config` with only what its `chat.sources` and `chat.mcp` open: the closed sources'
    `[sources.*]` and the closed servers' `[mcp.servers.*]` left out, so no part of a run (its
    data server, its dictionary, its prompt, its MCP servers) is given them. Unset, all are
    open; `config` itself when nothing is closed."""
    open_sources = config.value("chat.sources")
    open_servers = config.value("chat.mcp")

    def closed(key: str) -> bool:
        parts = parts_of(key)
        if open_sources is not None and parts[0] == "sources" and len(parts) > 1:
            return parts[1] not in open_sources
        if open_servers is not None and parts[:2] == ("mcp", "servers") and len(parts) > 2:
            return parts[2] not in open_servers
        return False

    if not any(closed(key) for key in config.raw):
        return config
    keep = [key for key in config.raw if not closed(key)]
    return rebuilt(
        config,
        {key: config.raw[key] for key in keep},
        {key: config.values[key] for key in keep},
        {key: config.sources[key] for key in keep},
        {key: was for key, was in config.overridden.items() if key in keep},
    )
