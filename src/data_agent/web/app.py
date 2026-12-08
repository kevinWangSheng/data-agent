"""Entry point of the web backend: the FastAPI app behind `data-agent web`.

Signature fixed by ticket 73 (the acceptance tests in tests/acceptance/test_web_api.py build the
app through it); tickets 77 and 78 implement it.
"""

import dataclasses
import hmac
import json
import logging
import tomllib
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Protocol

import anyio
from anyio import to_thread
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from pydantic import BaseModel, ConfigDict
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Receive, Scope, Send

from data_agent.config import (
    POLICY,
    SCHEMA,
    EffectiveConfig,
    Key,
    Leaf,
    Node,
    Table,
    default_config,
    file_value,
    in_section_order,
    is_behaviour_key,
    is_settings_key,
    node_at,
    parts_of,
    resolve_git,
    toml_key,
)
from data_agent.git_sources import GitSources
from data_agent.settings import memory
from data_agent.settings.access import ADMIN, Access, Identity, slack_person, slack_workspace
from data_agent.settings.login import (
    CALLBACK_PATH,
    COOKIE,
    LOGIN_PATH,
    LOGOUT_PATH,
    MAX_AGE,
    STATE_COOKIE,
    STATE_SECONDS,
    TOKEN_PATH,
    Login,
    SignInFailed,
    States,
    same_token,
    sign,
    slack_identity,
    verify,
)
from data_agent.settings.resolve import Settings, Where, resolve
from data_agent.settings.store import (
    ORG,
    SettingsError,
    Store,
    checked_value,
    is_secret,
    parse_scope,
)
from data_agent.web.conversations import Conversations
from data_agent.web.launcher import TASK_TYPES, Launcher, Refused, StartRun
from data_agent.web.runs import RunsDir, Viewing, is_chat_platform

# Re-exported: the acceptance tests (ticket 73) import DataSource from this module.
from data_agent.web.sources import DataSource as DataSource
from data_agent.web.sources import config_sources

log = logging.getLogger(__name__)

# The built web UI: a wheel carries it (hatch_build.py); a checkout gets it from
# `pnpm --dir web build:local`.
UI_DIR = Path(__file__).parent / "static"
NOT_BUILT = (
    "The web UI is not built into this install. In a checkout, build it with "
    "`pnpm --dir web install && pnpm --dir web build:local`; a wheel built where pnpm is on PATH "
    "carries it. The API under /api works without it.\n"
)

# How often a stream looks for new events, and how long it stays silent before a keepalive.
POLL_SECONDS = 0.25
KEEPALIVE_SECONDS = 15.0


class Submit(BaseModel):
    """A run from the run form. It picks no config (ticket 144): the run gets the server's, and
    a request still naming one (`config`, or any other field) is refused (422), never quietly
    run with another (decisions.md Q8)."""

    model_config = ConfigDict(extra="forbid")

    task: str
    task_type: str
    data_source: str
    # Unset: as the server's switch is (`data-agent web --no-network`, ticket 140).
    network: bool | None = None


class NewConversation(BaseModel):
    """Empty: a conversation is not made for a task type or a data source."""


class Message(BaseModel):
    text: str
    network: bool | None = None


class Service(Protocol):
    """Something running beside the app for as long as it serves (the IM bot); neither method
    raises."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...


def config_summary(config: EffectiveConfig, network: bool) -> dict[str, Any]:
    """What the run form shows of the server's config: its name, layers, main model, effort,
    limits and the network switch. Names and numbers only: no path, URL or variable."""

    def value(key: str) -> Any:
        return config.value(key)

    return {
        "name": config.name(),
        "layers": {
            name: bool(value(f"layers.{name}")) for name in ("skill", "verifiers", "context")
        },
        "model": value("roles.main"),
        "effort": value("limits.effort"),
        "max_budget_usd": value("limits.max_budget_usd"),
        "max_turns": {
            kind: value(f"limits.max_turns.{kind}") for kind in ("query", "dbt", "large")
        },
        "agent_timeout_sec": value("limits.agent_timeout_sec"),
        "network": network,
    }


def refresh_git(git: GitSources, launcher: Launcher, conversations: Conversations) -> None:
    """Pulls the server's git values again (`GitSources.refresh`: a failed pull keeps the
    previous one and logs an error) and switches the runs started from now on to the new paths:
    the config every run gets a file of and the sources' `docs`. A run going on keeps the paths
    its file names. The pulls no value points to any more are removed only while no run goes."""
    git.refresh()
    try:
        config = resolve_git(launcher.config, git.resolve)
        sources = config_sources(config)
    except ValueError as exc:
        log.error("git values pulled again but not taken: %s", exc)
        return
    with launcher.lock:
        launcher.config = config
        launcher.sources = {source.name: source for source in sources}
        conversations.sources = list(sources)
        if launcher.active() is None:
            git.prune()


# What a refused `/api` request gets (cloud-deploy ticket 153). Never the token, nor what was sent.
UNAUTHORIZED = (
    "this server needs Authorization: Bearer <DATA_AGENT_ADMIN_TOKEN> on every /api request"
)


SIGN_IN = "sign in (a session cookie) or send Authorization: Bearer <DATA_AGENT_ADMIN_TOKEN>"
# Who a request is without a credential to check (local mode, settings detail 12).
LOCAL = ADMIN
# What the sign-in page asks first (settings ticket 160): which ways in this server has.
METHODS_PATH = "/auth/methods"

# What a request about a run the person may not see gets (S8, contract 9 of ticket 157): 403,
# nothing of the run.
NOT_SHOWN = "you may not see this run"
# A chat platform's conversation on the web (S8): looked at, never added to or stopped there.
READ_ONLY = "this conversation is a chat platform's: the web only shows it; reply in its thread"


def authorized(headers: Mapping[str, str], admin_token: str) -> bool:
    """Whether a request's headers carry the admin token: `Authorization: Bearer <token>`, the
    scheme in any case, the token compared whole in constant time. An empty token lets no one
    in."""
    scheme, _, given = headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        return False
    return same_token(given, admin_token)


def identity_of(
    headers: Mapping[str, str], admin_token: str, login: Login | None = None
) -> Identity | None:
    """Who a request is; None when it carries no good credential. The one place a request's
    credential is checked: the admin token as a bearer (`authorized`), the organisation admin;
    with `login` (cloud mode, settings ticket 159), else the session cookie (`login.verify`), of
    a Slack workspace the config still lists."""
    if authorized(headers, admin_token):
        return ADMIN
    if login is None:
        return None
    value = cookie_parser(headers.get("cookie", "")).get(COOKIE)
    if not value:
        return None
    identity = verify(value, login.session_key, admin_token)
    if identity is None or identity.org_admin:
        return identity
    teams = login.slack.teams if login.slack is not None else frozenset[str]()
    if identity.workspace not in {slack_workspace(team) for team in teams}:
        return None
    return identity


def is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


class RequireToken:
    """ASGI middleware: every `/api` request without a credential (`identity_of`) is answered
    401 before any route, body or id is looked at; one with it carries its `Identity` as
    `request.state.identity`. `/healthz`, `/auth/*`, the UI's page and `/assets/*` are served
    without a credential (the sign-in page must open, settings 159 and 160)."""

    def __init__(self, app: ASGIApp, admin_token: str, login: Login | None = None) -> None:
        self.app = app
        self.admin_token = admin_token
        self.login = login

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and is_api(scope["path"]):
            headers = {
                name.decode("latin-1").lower(): value.decode("latin-1")
                for name, value in scope["headers"]
            }
            identity = identity_of(headers, self.admin_token, self.login)
            if identity is None:
                response = JSONResponse(
                    {"detail": UNAUTHORIZED if self.login is None else SIGN_IN},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
                await response(scope, receive, send)
                return
            scope.setdefault("state", {})["identity"] = identity
        await self.app(scope, receive, send)


def identity(request: Request) -> Identity:
    """The request's `Identity` (`RequireToken`); `LOCAL` when no credential is asked."""
    found = getattr(request.state, "identity", None)
    return found if isinstance(found, Identity) else LOCAL


def who(person: Identity, access: Access | None = None) -> dict[str, Any]:
    """`GET /api/me`'s answer: `{"user", "workspace", "org_admin"}`; without `access`, only
    `person.org_admin` makes an admin."""
    admin = access.is_org_admin(person) if access is not None else person.org_admin
    return {"user": person.user, "workspace": person.workspace, "org_admin": admin}


def where_of(person: Identity) -> Where | None:
    """Where a web run of `person` is (settings detail 5): org < their workspace < their own
    layer; None (the org layer) for the admin token and local mode."""
    if person.user is None:
        return None
    return Where(workspace=person.workspace, user=person.personal_scope())


# --- The settings page's API (settings ticket 160, contract 6 of ticket 157) ---------------------

# Who a change is recorded as when no one person asks (`Identity.user` None): the admin token,
# or local mode, where no one signs in (settings detail 12).
ADMIN_WRITER = "admin:token"
LOCAL_WRITER = "local:web"
# A key's kind on the page (spec S1, S7).
ACCESS, BEHAVIOR, DEPLOYMENT = "access", "behavior", "deployment"
# What `Overlay` puts in place of a key it takes away.
REMOVED = object()


class SettingWrite(BaseModel):
    """`PUT /api/settings`: one key of one scope; `value` None takes the scope's override away,
    so the layer below holds again."""

    model_config = ConfigDict(extra="forbid")

    key: str
    value: Any = None


class UseFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keys: list[str]


class Overlay(Store):
    """`store` as `resolve` reads it (`overrides` only) with some overrides changed and some
    taken away, never written: what a write would make, checked before it is made."""

    def __init__(self, store: Store, changes: Mapping[tuple[str, str], Any]) -> None:
        super().__init__(store.path, readonly=True, environ=store.environ)
        self.base = store
        self.changes = dict(changes)

    def overrides(self, scope: str) -> dict[str, Any]:
        found = {
            key: value
            for key, value in self.base.overrides(scope).items()
            if (scope, str(key)) not in self.changes
        }
        for (at, key), value in self.changes.items():
            if at == scope and value is not REMOVED:
                found[Key(parts_of(key))] = value
        return found

    def with_changes(self, changes: Mapping[tuple[str, str], Any]) -> "Overlay":
        return Overlay(self.base, self.changes | dict(changes))


def tolerant(
    config: EffectiveConfig, store: Overlay, where: Where
) -> tuple[Settings, list[dict[str, str]]]:
    """`resolve` at `where`, and what the store holds there that the policy refuses: each such
    key's overrides along the chain are left out (and listed, `{"key", "detail"}`) so the page
    still shows the rest and the key can be fixed there (decisions.md "主会话定" 13). A
    SettingsError naming no stored key goes up."""
    errors: list[dict[str, str]] = []
    while True:
        try:
            return resolve(config, store, where), errors
        except SettingsError as exc:
            if exc.key is None:
                raise
            hidden = {(scope, str(exc.key)): REMOVED for _, scope in where.chain()}
            if all(store.changes.get(at) is REMOVED for at in hidden):
                raise
            errors.append({"key": exc.key, "detail": str(exc)})
            store = store.with_changes(hidden)


def settings_leaves() -> list[Key]:
    """Every settings key the schema names outside a named table (`[mcp.servers.*]`'s are
    listed as the config holds them), so a key no layer sets is on the page too."""
    found: list[Key] = []

    def walk(node: Node, prefix: tuple[str, ...]) -> None:
        if isinstance(node, Leaf):
            if is_settings_key(Key(prefix)):
                found.append(Key(prefix))
        elif isinstance(node, Table):
            for name, child in node.keys.items():
                walk(child, (*prefix, name))

    walk(SCHEMA, ())
    return found


def key_text(key: str) -> str:
    """A key as the settings API gives it: its parts joined by dots, a part TOML would not take
    bare quoted as TOML writes it (`mcp.servers."gh.mirror".allowedTools`), so a name holding a
    dot keeps its parts; a key of bare parts is its dotted string."""
    return ".".join(toml_key(part) for part in parts_of(key))


def key_of(text: str) -> Key:
    """The key the settings API is given, its parts back; 422 when `text` is not a key in the
    form `key_text` gives (a TOML dotted key, each part quoted only where TOML needs it)."""
    try:
        # TOML reads the key as written into nested tables, one per part, down to the 0.
        node: Any = tomllib.loads(f"{text} = 0")
    except tomllib.TOMLDecodeError:
        node = None
    parts: list[str] = []
    while isinstance(node, dict) and len(node) == 1:
        part, node = next(iter(node.items()))
        parts.append(part)
    if node != 0 or not parts or key_text(Key(parts)) != text:
        raise HTTPException(422, f"{text}: not a key")
    return Key(parts)


def kind_of(key: str) -> str:
    if not is_settings_key(key):
        return DEPLOYMENT
    return BEHAVIOR if is_behaviour_key(key) else ACCESS


def may_read(person: Identity, access: Access, scope: str) -> bool:
    """Who reads a layer (its keys and history): the organisation admins every layer; anyone
    signed in the org's; a workspace's and its channels' those signed in from it (S5); a
    person's own layer that person."""
    if access.is_org_admin(person):
        return True
    where = parse_scope(scope)
    if where.kind == ORG:
        return True
    if where.kind == "user":
        return person.personal_scope() == scope
    return where.workspace_scope() == person.workspace


def chain_of(person: Identity, scope: str) -> Where:
    """The chain a layer's values are shown in: its own, the layers above it. A person's own
    layer is over the workspace they signed in from (settings detail 5)."""
    where = parse_scope(scope)
    if where.kind == "workspace":
        return Where(workspace=scope)
    if where.kind == "channel":
        return Where(channel=scope)
    if where.kind == "user":
        own = person.personal_scope() == scope
        return Where(workspace=person.workspace if own else None, user=scope)
    return Where()


def shown(key: str, value: Any) -> Any:
    """A value as the page shows it: as written (a `${VAR}` reference unexpanded); a secret's
    never."""
    return None if is_secret(key) else value


def written(config: EffectiveConfig, effective: EffectiveConfig, key: str) -> Any:
    """A key's value as the page shows it, `effective`'s as written: where it is the files' git
    value, which `config` (the server's, its git values pulled, ticket 154) holds the pull's path
    of, the git value (`config.git`), so a save of what is shown puts no pull's path in the store
    (the rule of `config.with_pulls`)."""
    value = effective.raw.get(key)
    if key in config.git and value == config.raw.get(key):
        return config.git[key]
    return value


def leaf_type(config: EffectiveConfig, key: str) -> dict[str, Any]:
    """What the page's editor needs of a key: its type and choices (a role's are the
    deployment's models)."""
    leaf = node_at(key)
    if leaf is None:
        return {"type": None, "choices": []}
    choices = list(leaf.choices)
    if parts_of(key)[0] == "roles":
        choices = config.names("models")
    return {"type": leaf.kind, "choices": choices}


def add_settings(
    app: FastAPI,
    config: EffectiveConfig,
    store: Store | None,
    access: Access,
    data_sources: Sequence[DataSource],
    writer: str,
) -> None:
    """The settings page's routes (contract 6 of ticket 157, the module docstring of
    tests/acceptance/test_settings_api.py): a layer's keys, a write, the history, "use the
    file's value". The store is 158's, the permission check 159's (`Access.can_edit`); every
    write goes through `Store.set`/`Store.use_file`. A scope id that names no scope is 422; a
    layer the person may not read (`may_read`) 403; no store (`create_app` given none) 404."""

    def scope_of(scope: str, person: Identity) -> Store:
        if store is None:
            raise HTTPException(404, "this server keeps no settings store")
        try:
            parse_scope(scope)
        except SettingsError as exc:
            raise HTTPException(422, str(exc)) from None
        if not may_read(person, access, scope):
            raise HTTPException(403, f"you may not see the settings of {scope}")
        return store

    def by(person: Identity) -> str:
        return person.user if person.user is not None else writer

    async def layer(scope: str, person: Identity, base: Store) -> dict[str, Any]:
        try:
            settings, errors = await to_thread.run_sync(
                tolerant, config, Overlay(base, {}), chain_of(person, scope)
            )
        except SettingsError as exc:
            raise HTTPException(400, f"the settings of {scope}: {exc}") from None
        effective = settings.config
        # What this layer itself stores, even where the policy now refuses it (`tolerant` left
        # it out of the values): it can be taken away here.
        stored = {str(key) for key in await to_thread.run_sync(base.overrides, scope)}
        keys = in_section_order(
            dict.fromkeys(
                [
                    *settings_leaves(),
                    *(Key(parts_of(k)) for k in effective.raw),
                    *(Key(parts_of(k)) for k in stored),
                ]
            )
        )
        rows: list[dict[str, Any]] = []
        for key in keys:
            if parts_of(key)[0] == "sources" or is_secret(key):
                continue
            kind = kind_of(key)
            locked = config.source(key) == POLICY
            may = kind != DEPLOYMENT and await access.can_edit(person, scope, key)
            rows.append(
                {
                    "key": key_text(key),
                    "value": written(config, effective, key),
                    "source": settings.source(key),
                    "locked": locked,
                    "editable": may and not locked,
                    # The layer stores a value of its own the person may take away (`value`
                    # null), the layer above then holding; a locked key's too.
                    "resettable": may and str(key) in stored,
                    "kind": kind,
                    **leaf_type(config, key),
                }
            )
        opened = effective.value("chat.sources")
        sources = [
            {
                "name": source.name,
                "kind": "duckdb" if source.duckdb is not None else "postgres",
                # Only a dbt run writes, and only to a schema of its own (ADR-0010).
                "read_only": source.dbt_project is None,
                "open": opened is None or source.name in opened,
            }
            for source in data_sources
        ]
        # The files and the org layer: only the org layer's page offers to take the file's. A
        # mismatch names its key by the dotted string; the layer's own key has its parts.
        parted = {str(key): key for key in keys}
        mismatches = [
            {
                "key": key_text(parted.get(m.key, m.key)),
                "file": shown(m.key, m.file),
                "db": shown(m.key, m.db),
            }
            for m in settings.mismatches
            if scope == ORG
        ]
        return {
            "scope": scope,
            "keys": rows,
            "sources": sources,
            "mismatches": mismatches,
            "errors": [
                {**error, "key": key_text(parted.get(error["key"], error["key"]))}
                for error in errors
            ],
        }

    async def check(person: Identity, scope: str, base: Store, changes: dict[str, Any]) -> None:
        """422 naming the key when a change would put a value outside `[policy]` (or of the
        wrong type) in the scope's chain; a key stored wrong before stays the page's to fix."""
        overlay: dict[tuple[str, str], Any] = {}
        for key, value in changes.items():
            if value is None:
                overlay[(scope, key)] = REMOVED
                continue
            try:
                overlay[(scope, key)] = checked_value(
                    key, value, base.environ, f"settings store {scope}"
                )
            except SettingsError as exc:
                raise HTTPException(422, str(exc)) from None
        try:
            _, errors = await to_thread.run_sync(
                tolerant, config, Overlay(base, overlay), chain_of(person, scope)
            )
        except SettingsError as exc:
            raise HTTPException(422, str(exc)) from None
        refused = [error for error in errors if error["key"] in changes]
        if refused:
            raise HTTPException(422, refused[0]["detail"])

    @app.get("/api/settings")
    async def read_settings(scope: str, request: Request) -> dict[str, Any]:
        person = identity(request)
        return await layer(scope, person, scope_of(scope, person))

    @app.put("/api/settings")
    async def write_setting(scope: str, body: SettingWrite, request: Request) -> dict[str, Any]:
        """200 and the layer as it is now; 403 when the person may not change the key there (a
        deployment key no one); 422 for a value outside `[policy]`, naming the key."""
        person = identity(request)
        base = scope_of(scope, person)
        key = key_of(body.key)
        if not await access.can_edit(person, scope, key):
            raise HTTPException(403, f"you may not change {body.key} in {scope}")
        await check(person, scope, base, {key: body.value})
        try:
            await to_thread.run_sync(partial(base.set, scope, key, body.value, by=by(person)))
        except SettingsError as exc:
            raise HTTPException(422, str(exc)) from None
        return await layer(scope, person, base)

    @app.get("/api/settings/history")
    async def settings_history(scope: str, request: Request) -> list[dict[str, Any]]:
        """The layer's changes, oldest first; a secret's as changed only (no value)."""
        base = scope_of(scope, identity(request))
        changes = await to_thread.run_sync(base.history, scope)
        return [
            {
                "user": change.user,
                "at": change.at.isoformat(),
                "scope": change.scope,
                "key": change.key,
                "before": change.before,
                "after": change.after,
                "secret": change.secret,
            }
            for change in changes
        ]

    @app.post("/api/settings/use-file")
    async def use_file(scope: str, body: UseFile, request: Request) -> dict[str, Any]:
        """The files' values of `keys` into the scope (spec S7), organisation admins only."""
        person = identity(request)
        base = scope_of(scope, person)
        if not access.is_org_admin(person):
            raise HTTPException(403, "only an organisation admin takes the files' values")
        keys = [key_of(text) for text in body.keys]
        for key in keys:
            # As a write of each key would be: no one's personal layer but their own.
            if not await access.can_edit(person, scope, key):
                raise HTTPException(403, f"you may not change {key_text(key)} in {scope}")
        await check(person, scope, base, {key: file_value(config, key) for key in keys})
        try:
            await to_thread.run_sync(partial(base.use_file, scope, keys, config, by=by(person)))
        except SettingsError as exc:
            raise HTTPException(422, str(exc)) from None
        return await layer(scope, person, base)


# --- Memory's routes (ticket 179; contract 11 of ticket 174, .scratch/memory decisions.md M9,
# M11-M14, M21, M22, M29, C7) ---------------------------------------------------------------------

# Who a memory change is recorded as when no one person asks (the admin token, local mode): the
# name the runs record as their sender there too (M14, shown as "本地 / 令牌").
MEMORY_LOCAL = "local"
# How much of a cited query's result the evidence view shows.
EXCERPT_CHARS = 2000
# What an ordinary person gets of an active memory (M22): its text, not who made it.
SHOWN = ("id", "source", "kind", "text")
# What an unsaved candidate shows of what its `remember` call gave.
UNSAVED_FIELDS = ("source", "kind", "text", "evidence_refs", "replaces")


class MemoryEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


def row_of(row: memory.Proposal | memory.Memory) -> dict[str, Any]:
    return dataclasses.asdict(row)


def evidence_of(events: Sequence[Mapping[str, Any]], refs: Sequence[str]) -> list[dict[str, Any]]:
    """What each of a proposal's `refs` is in its run's `events`: a message (its text and
    sender), or a `query_N` (its SQL, data source and the start of its result, C9: approvers
    check a fact there); `{"ref", "kind": None}` for one the events do not hold."""
    messages: dict[str, dict[str, Any]] = {}
    sql: dict[str, Mapping[str, Any]] = {}
    queries: dict[str, dict[str, Any]] = {}
    for event in events:
        kind = event.get("type")
        if kind == "task" and isinstance(event.get("message_id"), str):
            messages[event["message_id"]] = {
                "text": event.get("task"),
                "sender": event.get("sender"),
            }
        elif kind == "steer_delivered" and isinstance(event.get("id"), str):
            messages[event["id"]] = {"text": event.get("text"), "sender": event.get("sender")}
        elif kind == "sql" and isinstance(event.get("tool_use_id"), str):
            sql[event["tool_use_id"]] = event
        elif (
            kind == "tool_end"
            and event.get("tool") == memory.QUERY_TOOL
            and not event.get("is_error")
        ):
            text = memory.text_of(event.get("content"))
            # As the store reads it (`memory.run_facts`): only the result's last line names its id.
            for result_id in memory.RESULT_ID.findall(text.rstrip().rsplit("\n", 1)[-1]):
                call = sql.get(str(event.get("tool_use_id")), {})
                queries[result_id] = {
                    "sql": call.get("sql"),
                    "source": call.get("database"),
                    "result": text[:EXCERPT_CHARS],
                }
    shown: list[dict[str, Any]] = []
    for ref in refs:
        if ref in messages:
            shown.append({"ref": ref, "kind": "message", **messages[ref]})
        elif ref in queries:
            shown.append({"ref": ref, "kind": "query", **queries[ref]})
        else:
            shown.append({"ref": ref, "kind": None})
    return shown


def events_of(runs: RunsDir, run_id: str) -> list[dict[str, Any]]:
    """The run's events; none when it has no event file, or one that does not parse (what is
    shown of it is then what the store holds)."""
    try:
        chunk = runs.read(run_id) if runs.run_dir(run_id) is not None else None
    except ValueError:
        log.warning("run %s: its event file does not parse", run_id)
        return []
    return chunk.events if chunk is not None else []


def run_status(
    run_id: str, stored: Sequence[memory.Proposal], events: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """A run's candidates (M9): each `memory_proposal` of its events, in order, as its stored
    proposal (the same `remember` call), else `unsaved` (no `id`); then any stored proposal its
    events do not name."""
    by_call = {row.tool_use_id: row for row in stored if row.tool_use_id is not None}
    shown: list[dict[str, Any]] = []
    named: set[int] = set()
    for event in events:
        call = event.get("tool_use_id")
        if event.get("type") != "memory_proposal" or not isinstance(call, str):
            continue
        row = by_call.get(call)
        if row is not None:
            if row.id not in named:
                named.add(row.id)
                shown.append(row_of(row))
            continue
        candidate = memory.mapping_of(event.get("candidate"))
        shown.append(
            {
                "id": None,
                "run_id": run_id,
                "tool_use_id": call,
                **{name: candidate.get(name) for name in UNSAVED_FIELDS},
                "status": "unsaved",
                "reason": None,
            }
        )
    shown += [row_of(row) for row in stored if row.id not in named]
    return shown


def add_memory(
    app: FastAPI,
    store: Store | None,
    access: Access,
    launcher: Launcher,
    runs: RunsDir,
    check_run: Callable[[Request, str], Awaitable[None]],
) -> None:
    """Memory's routes (contract 11), its store 176's (`data_agent.settings.memory`):

    - `GET /api/memory`: the active memories of the sources the person's `chat.sources` opens
      (C7, as `/api/options` lists them; settings the policy refuses open none), each its id,
      source, kind and text (M22); an org admin's every source's, whole rows.
    - `GET /api/memory/proposals` (the pending ones, with `previously` and the audit's
      `started_by` and `senders`), `GET /api/memory/proposals/{id}/evidence`, `POST
      /api/memory/proposals/{id}/approve` and `/decline`, `PUT /api/memory/{id}` `{"text"}`,
      `DELETE /api/memory/{id}`: org admins only (`Access.is_org_admin`; the admin token and local
      mode are one), 403 to anyone else before any id is looked up (M22). A `MemoryConflict`
      is 409 with its reason, an id of nothing 404, a text no memory may hold 422. Done by the
      admin token or in local mode, a change is recorded as `local` (M14).
    - `GET /api/runs/{run_id}/memory`: the run's proposals, each with its status (M9), to
      whoever may see the run (`check_run`), not filtered (M22, M29): each candidate of its
      events (`memory_proposal`) in the run's order, as stored (`pending`, `duplicate`,
      `rejected` with its reason, or decided since), else `unsaved` (a failed run's, voided,
      M9; or one not ingested yet).

    No store (`create_app` given none): 404, but a run's proposals are none."""

    def store_of() -> Store:
        if store is None:
            raise HTTPException(404, "this server keeps no settings store")
        return store

    def admin(request: Request) -> tuple[Store, str]:
        """The store and who acts; 403 for anyone but an org admin."""
        person = identity(request)
        if not access.is_org_admin(person):
            raise HTTPException(403, "only an organisation admin reviews and changes Memory")
        return store_of(), person.user if person.user is not None else MEMORY_LOCAL

    async def store_call[T](call: Callable[[], T]) -> T:
        """`call` run off the event loop, the store's refusals as HTTP errors."""
        try:
            return await to_thread.run_sync(call)
        except memory.MemoryNotFound as exc:
            raise HTTPException(404, str(exc)) from None
        except memory.MemoryConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    def deployed() -> list[str]:
        """The deployment's sources as they are now (a git refresh replaces them whole, M19)."""
        return list(launcher.sources)

    @app.get("/api/memory")
    async def active_memories(request: Request) -> dict[str, Any]:
        person = identity(request)
        base = store_of()
        rows = await to_thread.run_sync(memory.memories, base)
        if not access.is_org_admin(person):
            try:
                settings = await to_thread.run_sync(launcher.settings, where_of(person))
            except Refused:
                rows = []
            else:
                opened = set(launcher.open_sources(settings))
                rows = [row for row in rows if row.source in opened]
        if access.is_org_admin(person):
            return {"memories": [row_of(row) for row in rows]}
        # Their text only (M22), not who approved or edited them.
        return {"memories": [{name: getattr(row, name) for name in SHOWN} for row in rows]}

    @app.get("/api/memory/proposals")
    async def pending_proposals(request: Request) -> dict[str, Any]:
        base, _ = admin(request)
        rows = await to_thread.run_sync(memory.proposals, base)
        return {"proposals": [row_of(row) for row in rows if row.status == "pending"]}

    @app.get("/api/memory/proposals/{proposal_id}/evidence")
    async def proposal_evidence(proposal_id: str, request: Request) -> dict[str, Any]:
        base, _ = admin(request)

        def look() -> dict[str, Any]:
            with base.reading() as con:
                proposal = memory.get_proposal(con, proposal_id)
            return {
                "proposal": row_of(proposal),
                "evidence": evidence_of(events_of(runs, proposal.run_id), proposal.evidence_refs),
            }

        return await store_call(look)

    @app.post("/api/memory/proposals/{proposal_id}/approve")
    async def approve_proposal(proposal_id: str, request: Request) -> dict[str, Any]:
        base, by = admin(request)
        sources = deployed()
        made = await store_call(partial(memory.approve, base, proposal_id, by=by, sources=sources))
        return row_of(made)

    @app.post("/api/memory/proposals/{proposal_id}/decline")
    async def decline_proposal(proposal_id: str, request: Request) -> dict[str, Any]:
        base, by = admin(request)
        return row_of(await store_call(partial(memory.decline, base, proposal_id, by=by)))

    @app.put("/api/memory/{memory_id}")
    async def edit_memory(memory_id: str, body: MemoryEdit, request: Request) -> dict[str, Any]:
        base, by = admin(request)
        sources = deployed()
        made = await store_call(
            partial(memory.edit, base, memory_id, body.text, by=by, sources=sources)
        )
        return row_of(made)

    @app.delete("/api/memory/{memory_id}", status_code=204)
    async def delete_memory(memory_id: str, request: Request) -> Response:
        base, by = admin(request)
        await store_call(partial(memory.delete, base, memory_id, by=by))
        return Response(status_code=204)

    @app.get("/api/runs/{run_id}/memory")
    async def run_proposals(run_id: str, request: Request) -> dict[str, Any]:
        if runs.run_dir(run_id) is None:
            raise HTTPException(404, f"no run {run_id}")
        await check_run(request, run_id)
        rows = [] if store is None else await to_thread.run_sync(memory.proposals, store)
        events = await to_thread.run_sync(events_of, runs, run_id)
        return {
            "proposals": run_status(run_id, [row for row in rows if row.run_id == run_id], events)
        }


def create_app(
    runs_dir: Path,
    data_sources: Sequence[DataSource],
    start_run: StartRun,
    ui_dir: Path = UI_DIR,
    config: EffectiveConfig | None = None,
    network: bool | None = None,
    store: Store | None = None,
    admin_token: str | None = None,
    login: Login | None = None,
    access: Access | None = None,
    git: GitSources | None = None,
    refresh_seconds: float | None = None,
) -> FastAPI:
    """The app serving the runs under `runs_dir` (one subdirectory per run, named by run id, holding
    its event file), starting new runs through `start_run`, and serving the built web UI from
    `ui_dir`. ValueError when a dbt run could not copy a source's project into its own working
    directory (`check_layout`). `config` is the server's effective config (data_agent.config;
    None: the code defaults, no file read): every run, of the run form or a conversation, gets a
    file of it in its directory as `--config` (`Launcher.config_args`), so its `[mcp]` servers
    too (ticket 116), its `${VAR}` references as written. With `network` off (`data-agent web
    --no-network`, ticket 140) no run has the network, and a request asking for it is refused
    (409); on, a run has it unless its request turns it off. None: the config's
    `[sandbox].network`, on when it says nothing (ADR-0010); ValueError when it is on against
    the config's `policy.network = false`. `store`: the settings store (data_agent.settings,
    ticket 158), whose layers over `config` each run gets as they are when it starts (None: the
    config alone). With `admin_token` (`data-agent web` in cloud mode or off the loopback
    address, cloud-deploy ticket 153), every `/api` request must carry it as a bearer
    (`RequireToken`); an empty one lets no request in. None: no credential is asked, and every
    request is the organisation admin (`LOCAL`). With `login` too (cloud mode, settings ticket
    159), people sign in (`add_login`) and a session cookie stands for the bearer; a run from the
    web gets the settings of the person who asks (`where_of`). `access`: the permission check
    `GET /api/me` and the settings page (ticket 160) ask (None: no Slack client, `[server]
    .org_admins` only). `GET /healthz` answers `{"ready": true}` either way. With `git` (the
    puller of `config`'s git values, already pulled, ticket 154) and `refresh_seconds`
    (`[server].refresh`), the app pulls them again at that interval while it serves
    (`refresh_git`); a run gets the store's layers over the config of the latest pull."""
    config = default_config() if config is None else config
    if network is None:
        network = config.value("sandbox.network") is not False
    elif network and config.value("policy.network") is False:
        raise ValueError("policy.network: the config's policy turns the network off")
    runs = RunsDir(runs_dir)
    launcher = Launcher(runs, data_sources, start_run, config, network, store)
    conversations = Conversations(runs, launcher, data_sources)
    # What `data-agent web --im` attaches (data_agent.im.service.start): started once the app
    # serves, stopped before the launcher stops the run that is left.
    services: list[Service] = []

    async def refresh_loop(every: float) -> None:
        assert git is not None
        while True:
            await anyio.sleep(every)
            # Abandoned on shutdown: a pull may take up to its timeout, the server need not.
            try:
                await to_thread.run_sync(
                    refresh_git, git, launcher, conversations, abandon_on_cancel=True
                )
            except Exception:
                # The server goes on serving its previous pulls.
                log.exception("pulling the git values again failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        for service in services:
            await service.start()
        async with anyio.create_task_group() as tasks:
            if git is not None and refresh_seconds is not None:
                tasks.start_soon(refresh_loop, refresh_seconds)
            yield
            tasks.cancel_scope.cancel()
        for service in reversed(services):
            await service.stop()
        # The server leaves no run it started behind.
        await to_thread.run_sync(launcher.shutdown)

    app = FastAPI(title="data-agent", lifespan=lifespan)
    access = Access(config, {}) if access is None else access
    if admin_token is not None:
        app.add_middleware(RequireToken, admin_token=admin_token, login=login)
        if login is not None:
            add_login(app, login, admin_token)
    app.state.runs = runs
    app.state.conversations = conversations
    app.state.services = services
    app.state.access = access
    viewing = Viewing(store, access)

    async def shown(request: Request, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The conversation rows with only the turns the person may see (`Viewing`); a row left
        with none is left out, but a web conversation of no turn yet its owner sees."""
        person = identity(request)
        if access.is_org_admin(person):
            return rows
        seen = await viewing.visible(
            person, [turn["run_id"] for row in rows for turn in row["turns"]]
        )
        empty = [row["id"] for row in rows if not row["turns"] and not row["single_run"]]
        made = await to_thread.run_sync(viewing.conversation_entries, empty)
        kept: list[dict[str, Any]] = []
        for row in rows:
            turns = [turn for turn in row["turns"] if turn["run_id"] in seen]
            if turns:
                kept.append({**row, "turns": turns})
            elif row["id"] in made and await viewing.allows(person, made[row["id"]]):
                kept.append(row)
        return kept

    async def check_run(request: Request, run_id: str) -> None:
        """403 unless the person may see the run."""
        if not await viewing.visible(identity(request), [run_id]):
            raise HTTPException(403, NOT_SHOWN)

    async def check_conversation(request: Request, conversation: str, *, sending: bool) -> None:
        """403 on a conversation the person may not see; `sending` (a message), also on a chat
        platform's (S8: the web only shows it). With people signing in (`login`) and a store, a
        conversation that was not made on the web is a chat platform's too, whether its turns are
        in the index or not yet (its thread's first message was refused, a turn the adapter has
        not recorded yet, one from before the index); without sign-in (local mode) a web
        conversation from before the index takes messages as it did. An id that is no
        conversation is left to the route (404, 400)."""
        row = await to_thread.run_sync(conversations.row, conversation)
        if row is None:
            return
        if sending:
            turns = [turn["run_id"] for turn in row["turns"]]
            entries = await to_thread.run_sync(viewing.entries, turns)
            if any(is_chat_platform(entry) for entry in entries.values()):
                raise HTTPException(403, READ_ONLY)
            elsewhere = login is not None and store is not None and not row["single_run"]
            if elsewhere and not await to_thread.run_sync(viewing.made_on_web, conversation):
                raise HTTPException(403, READ_ONLY)
        if not await shown(request, [row]):
            raise HTTPException(403, NOT_SHOWN)

    summary = config_summary(config, network)

    @app.get("/api/me")
    def me(request: Request) -> dict[str, Any]:
        """Who the request is: `{"user", "workspace", "org_admin"}`."""
        return who(identity(request), access)

    @app.get("/api/options")
    async def options(request: Request) -> dict[str, Any]:
        """What the run form offers: the data sources the person's settings open (`where_of`,
        `chat.sources`), by name only, never their connections; the summary of the server's
        config every run gets (`config_summary`), which the form shows in place of a config to
        pick (ticket 144); and `network_default`, the network a run of the person gets when it
        does not ask (`Launcher.network_for`), which the form's box starts from (settings
        ticket 160). Settings the policy refuses (the run itself is refused, 400) give the
        server's: every source, its switch."""
        where = where_of(identity(request))
        try:
            settings = await to_thread.run_sync(launcher.settings, where)
        except Refused:
            names = [source.name for source in data_sources]
            network_default = launcher.network
        else:
            names = launcher.open_sources(settings)
            network_default = launcher.network_for(None, settings)
        return {
            "data_sources": names,
            "task_types": list(TASK_TYPES),
            "config": summary,
            "network_default": network_default,
        }

    @app.get("/api/runs")
    async def list_runs(request: Request) -> list[dict[str, Any]]:
        """Every run the person may see (`Viewing`), newest first."""
        rows = await to_thread.run_sync(runs.summaries)
        seen = await viewing.visible(identity(request), [row["id"] for row in rows])
        return [row for row in rows if row["id"] in seen]

    @app.get("/api/runs/{run_id}/events", response_model=None)
    async def read_events(
        run_id: str,
        request: Request,
        after: int = -1,
        last_event_id: Annotated[int | None, Header()] = None,
    ) -> Response:
        """The run's events after the cursor: as JSON, or as an SSE stream when the client asks
        for `text/event-stream` (the cursor is then its `Last-Event-ID`, when it sends one). 403
        for a run the person may not see, checked once before a stream opens."""
        if runs.run_dir(run_id) is None:
            raise HTTPException(404, f"no run {run_id}")
        await check_run(request, run_id)
        if "text/event-stream" in request.headers.get("accept", ""):
            cursor = after if last_event_id is None else last_event_id
            return StreamingResponse(
                stream(runs, run_id, cursor, request), media_type="text/event-stream"
            )
        chunk = await to_thread.run_sync(runs.read, run_id)
        events = chunk.events if chunk is not None else []
        return JSONResponse({"events": [event for event in events if event["seq"] > after]})

    @app.post("/api/runs", status_code=201)
    async def submit(body: Submit, request: Request) -> dict[str, str]:
        """Starts a run, with the settings of the person who asks (`where_of`); the data source
        is named, never given as a connection."""
        person = identity(request)
        start = partial(launcher.submit, network=body.network, where=where_of(person), owner=person)
        try:
            run_id = await to_thread.run_sync(
                start,
                body.task,
                body.task_type,
                body.data_source,
            )
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        return {"id": run_id}

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel(run_id: str, request: Request) -> dict[str, Any]:
        """Stops the run; answers with its row as it ended. 403 for a run the person may not
        see (a chat platform's run too may be stopped here by whoever sees it, as in its
        thread)."""
        if runs.run_dir(run_id) is not None:
            await check_run(request, run_id)
        try:
            return await to_thread.run_sync(launcher.cancel, run_id)
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    @app.get("/api/conversations")
    async def list_conversations(request: Request) -> list[dict[str, Any]]:
        """Every conversation, and every run in none as a conversation of one turn, with only
        what the person may see (`shown`)."""
        return await shown(request, await to_thread.run_sync(conversations.rows))

    @app.get("/api/conversations/{conversation}")
    async def conversation_row(conversation: str, request: Request) -> dict[str, Any]:
        """The conversation's row with the turns the person may see; 403 when that is none."""
        row = await to_thread.run_sync(conversations.row, conversation)
        if row is None:
            raise HTTPException(404, f"no conversation {conversation}")
        kept = await shown(request, [row])
        if not kept:
            raise HTTPException(403, NOT_SHOWN)
        return kept[0]

    @app.post("/api/conversations", status_code=201)
    async def new_conversation(_: NewConversation, request: Request) -> dict[str, str]:
        """Takes no task type and no data source: a turn gets every configured source. The
        conversation is the person's who makes it."""
        made = partial(conversations.create, identity(request))
        return {"id": await to_thread.run_sync(made)}

    @app.post("/api/conversations/{conversation}/messages")
    async def send(conversation: str, body: Message, request: Request) -> JSONResponse:
        """A new turn (201) when none is running, else a steer into the running one (202). A new
        turn has the settings of the person who sends it (`where_of`). 403 on a chat platform's
        conversation (S8: reply in its thread) and on one the person may not see."""
        await check_conversation(request, conversation, sending=True)
        person = identity(request)
        send_turn = partial(conversations.send, owner=person)
        try:
            sent = await to_thread.run_sync(
                send_turn, conversation, body.text, body.network, where_of(person)
            )
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        return JSONResponse(sent, status_code=201 if sent["kind"] == "turn" else 202)

    @app.post("/api/conversations/{conversation}/cancel")
    async def cancel_turn(conversation: str, request: Request) -> dict[str, Any]:
        """Stops the running turn; answers with the conversation's row, only the turns the
        person may see (`shown`). 403 on a conversation the person may not see."""
        await check_conversation(request, conversation, sending=False)
        try:
            row = await to_thread.run_sync(conversations.cancel, conversation)
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        kept = await shown(request, [row])
        return kept[0] if kept else {**row, "turns": []}

    add_settings(
        app,
        config,
        store,
        access,
        data_sources,
        LOCAL_WRITER if admin_token is None else ADMIN_WRITER,
    )
    add_memory(app, store, access, launcher, runs, check_run)

    @app.get(METHODS_PATH, include_in_schema=False)
    def sign_in_methods() -> dict[str, bool]:
        """How the sign-in page offers to sign in, without a credential: `slack`, Sign in with
        Slack; `token`, the admin token's form (`POST /auth/token`). Neither: no one signs in
        (local mode), or only a bearer header gets in (an address off the loopback one)."""
        return {
            "slack": login is not None and login.slack is not None,
            "token": login is not None,
        }

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        """For a load balancer or `docker compose`: no credential, only whether it serves.
        Before `serve_ui`, whose catch-all route would take it."""
        return {"ready": True}

    serve_ui(app, ui_dir)
    return app


def add_login(app: FastAPI, login: Login, admin_token: str) -> None:
    """The sign-in routes (settings ticket 159; data_agent.settings.login), registered before
    `serve_ui`, whose catch-all route would take them:

    - `POST /auth/token` `{"token": ...}`: the admin token gives an organisation admin's session
      (200); anything else 401. The body is read here, never echoed back.
    - `POST /auth/logout`: the session cookie cleared.
    - With Sign in with Slack (`login.slack`): `GET /auth/slack/login` redirects to Slack with
      a fresh one-time `state`; `GET /auth/slack/callback` checks the state (400), has Slack
      complete the sign-in, refuses a workspace the config does not list (403) and otherwise
      sets the session and redirects to `/`. Only a sign-in that succeeds sets a cookie."""
    states = States()

    def signed_in(person: Identity, response: Response) -> Response:
        response.set_cookie(
            COOKIE,
            sign(person, login.session_key, admin_token),
            max_age=MAX_AGE,
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    @app.post(TOKEN_PATH, include_in_schema=False)
    async def token_login(request: Request) -> Response:
        try:
            body = await request.json()
        except ValueError:
            body = None
        given = body.get("token") if isinstance(body, dict) else None
        if not isinstance(given, str) or not same_token(given, admin_token):
            return JSONResponse({"detail": "wrong token"}, status_code=401)
        return signed_in(ADMIN, JSONResponse(who(ADMIN)))

    @app.post(LOGOUT_PATH, include_in_schema=False)
    def logout() -> Response:
        response = JSONResponse({"signed_out": True})
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return response

    slack = login.slack
    if slack is None:
        return

    @app.get(LOGIN_PATH, include_in_schema=False)
    def slack_login() -> Response:
        state = states.issue()
        response = RedirectResponse(slack.authorize_url(state), status_code=302)
        # Binds the state to this browser (login CSRF); left to expire, as the state is used
        # once on the server, so the callback sets nothing but the session.
        response.set_cookie(
            STATE_COOKIE,
            state,
            max_age=STATE_SECONDS,
            path=CALLBACK_PATH,
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    @app.get(CALLBACK_PATH, include_in_schema=False)
    async def slack_callback(request: Request, code: str = "", state: str = "") -> Response:
        started = request.cookies.get(STATE_COOKIE, "")
        # This browser's own state first: another's callback URL does not use the state up.
        same_browser = bool(state) and hmac.compare_digest(started.encode(), state.encode())
        if not same_browser or not states.take(state):
            raise HTTPException(400, "this sign-in was not started here, or took too long")
        if not code:
            raise HTTPException(400, "Slack sent no code")
        try:
            user, team = await slack_identity(slack, code)
        except SignInFailed as exc:
            log.warning("Sign in with Slack failed: %s", exc)
            raise HTTPException(400, "Slack did not complete the sign-in") from None
        if team not in slack.teams:
            log.info("Sign in with Slack refused: workspace %s is not this server's", team)
            raise HTTPException(403, "this Slack workspace is not one this server serves")
        person = slack_person(user, team)
        return signed_in(person, RedirectResponse("/", status_code=303))


def serve_ui(app: FastAPI, ui_dir: Path) -> None:
    """The UI's bundle under `/assets/`, and its page at every other address outside `/api/`: the
    app routes in the browser, so a reload of `/runs/<id>` gets the page too. Registered after the
    API, so it never shadows an API route."""
    root = ui_dir.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        if path.startswith("assets/"):
            file = (root / path).resolve()
            if file.is_relative_to(root) and file.is_file():
                # Vite names each bundle file by its content hash.
                return FileResponse(file, headers={"Cache-Control": "max-age=31536000, immutable"})
            raise HTTPException(404, "Not Found")
        index = root / "index.html"
        if not index.is_file():
            return PlainTextResponse(NOT_BUILT, status_code=503)
        # Revalidated each time, so a new install's page names its new bundle.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


async def stream(runs: RunsDir, run_id: str, cursor: int, request: Request) -> AsyncIterator[str]:
    """SSE after SignalPilot's run stream (docs/research/2026-11-01-upstream-web-ui.md "后端"):
    the backlog after the cursor, then each new event as the run appends it, one frame per event
    with its `seq` as the frame id; the stream closes once the `result` event is sent, or once a run
    this server saw exit without one has nothing more to send. While nothing arrives it sends a
    comment line now and then, so proxies and browsers keep the connection."""
    offset = 0
    idle = 0.0
    while not await request.is_disconnected():
        # Checked before the read: the record says a run ended only after its process exited.
        ended = await to_thread.run_sync(runs.ended, run_id)
        chunk = await to_thread.run_sync(runs.read, run_id, offset)
        if chunk is None or not chunk.events:
            if ended:
                return
            await anyio.sleep(POLL_SECONDS)
            idle += POLL_SECONDS
            if idle >= KEEPALIVE_SECONDS:
                idle = 0.0
                yield ": keepalive\n\n"
            continue
        offset, idle = chunk.offset, 0.0
        for event in chunk.events:
            if event["seq"] > cursor:
                yield f"id: {event['seq']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
        if any(event["type"] == "result" for event in chunk.events):
            return
