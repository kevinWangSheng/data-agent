"""The settings store: one sqlite file (`[server].db_path`, spec S9; ticket 158).

Each scope keeps its own overrides of the settings keys (`config.is_settings_key`, S7), typed as
`config.toml`'s keys (ticket 143's schema). A scope is named by its id (contract 3 of ticket
157): `org`; `workspace:<platform>:<id>`; `channel:<platform>:<workspace id>:<chat id>`;
`user:<platform>:<user id>`.

- The file's `PRAGMA user_version` is its schema version; `open_store` makes a missing file and
  upgrades an older one through `MIGRATIONS`, in order, each in one transaction. Backing it up is
  copying the file (no write-ahead log beside it).
- A file `open_store` makes is seeded once: its org layer takes the settings keys the config's
  files set (no deployment key, no code default). It is never seeded again, so a file edited
  later leaves the store as it is (`resolve.Settings.mismatches` lists where they disagree, and
  `Store.use_file` takes the files' values).
- Every write is one change record (`Change`): who (a platform user id, contract 2), when, the
  scope, the key, before and after. A secret key (ticket 143's rule, `config.is_secret_key` or a
  credential header) is recorded as changed only, with neither value.
- Every operation opens its own connection and closes it, so the store is used from any thread
  (the web server's) and any process; a write takes the file's write lock first (`BEGIN
  IMMEDIATE`), so concurrent writers wait for each other and none is lost.

Who may write which scope is not checked here (ticket 159): a write names the writer.
"""

import contextlib
import json
import os
import sqlite3
from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.request import pathname2url

from data_agent.config import (
    CREDENTIAL_KEYS,
    ConfigFileError,
    EffectiveConfig,
    Key,
    Origin,
    check_secret,
    file_value,
    holds_git_value,
    is_secret_key,
    is_settings_key,
    key_name,
    leaf_value,
    node_at,
    parts_of,
)

SCHEMA_VERSION = 5
ORG = "org"
# The writer of the org layer's seed: the config files, not a person.
SEED_USER = "config:files"
# How long a write waits for another's lock before it gives up (sqlite's busy timeout).
LOCK_TIMEOUT_SECONDS = 30.0
# Ids per statement of `Store.run_entries` and `Store.thread_entries`, below sqlite's parameter
# limit (999 before 3.32).
RUN_IDS_PER_QUERY = 500

# Version n's statements, run in order to bring a file from n - 1 to n.
MIGRATIONS: dict[int, tuple[str, ...]] = {
    1: (
        "CREATE TABLE organizations (id TEXT PRIMARY KEY, created_at TEXT NOT NULL)",
        "CREATE TABLE workspaces (id TEXT PRIMARY KEY, platform TEXT NOT NULL, "
        "created_at TEXT NOT NULL)",
        # One scope's override of one key. `workspace`: the workspace scope the scope is in (a
        # channel's, a workspace's own), so every override carries it (spec S5).
        "CREATE TABLE overrides (scope TEXT NOT NULL, key TEXT NOT NULL, parts TEXT NOT NULL, "
        "value TEXT NOT NULL, workspace TEXT, updated_at TEXT NOT NULL, "
        "PRIMARY KEY (scope, key))",
        "CREATE TABLE changes (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, "
        "user TEXT NOT NULL, scope TEXT NOT NULL, key TEXT NOT NULL, before TEXT, after TEXT, "
        "secret INTEGER NOT NULL)",
    ),
    2: (
        # The session index (ticket 161 writes it): a thread, the scope it is in (a channel's or
        # a person's), who started it, and what was pinned when it started (S4).
        "CREATE TABLE sessions (thread TEXT PRIMARY KEY, workspace TEXT, scope TEXT, "
        "owner TEXT, pinned TEXT, created_at TEXT NOT NULL)",
        "CREATE TABLE session_runs (run_id TEXT PRIMARY KEY, thread TEXT NOT NULL "
        "REFERENCES sessions (thread), added_at TEXT NOT NULL)",
        "CREATE INDEX changes_by_scope ON changes (scope, id)",
    ),
    3: (
        # A thread's overrides from its messages (S4: they hold for the thread until changed;
        # ticket 161), as a JSON object of dotted keys.
        "ALTER TABLE sessions ADD COLUMN overrides TEXT",
    ),
    4: (
        # A thread's runs found without reading the whole table (`Store.session`; ticket 162).
        "CREATE INDEX session_runs_by_thread ON session_runs (thread)",
    ),
    5: (
        # Memory (ticket 176, `settings.memory`): the memories in effect and those that were,
        # per data source (M21). `status`: `active`, `replaced` (by `replaces` of a later one,
        # an approval or an admin's edit, M12), `deleted`. `norm`: `memory.normalized(text)`.
        # `proposal_id`: the proposal it was approved from, None for an edit. `ended_by` /
        # `ended_at`: who replaced or deleted it, and when (M14).
        "CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, "
        "kind TEXT NOT NULL, text TEXT NOT NULL, norm TEXT NOT NULL, status TEXT NOT NULL, "
        "replaces INTEGER REFERENCES memories (id), "
        "proposal_id INTEGER REFERENCES memory_proposals (id), "
        "created_by TEXT NOT NULL, created_at TEXT NOT NULL, ended_by TEXT, ended_at TEXT)",
        "CREATE INDEX memories_by_source ON memories (source, status)",
        # A run's candidates as checked when the run ended (M8). `status`: `pending`,
        # `duplicate`, `rejected` (with `reason`), then `approved` or `declined` (by
        # `decided_by`, at `decided_at`). `started_by` and `senders` (a JSON list): who started
        # the run and who sent the cited messages (M14). `previously`: `declined` or `deleted`
        # when the same text was before (M13).
        "CREATE TABLE memory_proposals (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "run_id TEXT NOT NULL, tool_use_id TEXT, source TEXT, kind TEXT, text TEXT, norm TEXT, "
        "evidence_refs TEXT NOT NULL, queries TEXT NOT NULL, replaces INTEGER, "
        "status TEXT NOT NULL, reason TEXT, previously TEXT, started_by TEXT NOT NULL, "
        "senders TEXT NOT NULL, created_at TEXT NOT NULL, decided_by TEXT, decided_at TEXT, "
        "UNIQUE (run_id, tool_use_id))",
        "CREATE INDEX memory_proposals_by_text ON memory_proposals (source, kind, norm)",
    ),
}
assert sorted(MIGRATIONS) == list(range(1, SCHEMA_VERSION + 1))


class SettingsError(ValueError):
    """A setting refused: a key that is no settings key, a value of the wrong type or outside
    `[policy]`, a scope id that names no scope. `key` is the dotted key it is about (None for a
    scope id); the message never holds a secret's value."""

    def __init__(self, message: str, key: str | None = None) -> None:
        super().__init__(message)
        self.key = key


class StoreError(Exception):
    """A store file that cannot be used: newer than this code knows, or not a store."""


@dataclass(frozen=True)
class Change:
    user: str
    at: datetime
    scope: str
    key: str
    before: Any
    after: Any
    secret: bool


@dataclass(frozen=True)
class Session:
    """A thread of the session index (ticket 161)."""

    thread: str
    workspace: str | None
    scope: str | None
    owner: str | None
    # `resolve.Pinned.to_json()`'s, None when nothing was pinned.
    pinned: Any
    created_at: datetime
    runs: tuple[str, ...]
    # The thread's overrides from its messages (S4), by dotted key; empty when none.
    overrides: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RunEntry:
    """A run of the session index (contract 9 of ticket 157): its thread
    (`<platform>:<chat id>:<thread id>`, empty after the last colon without threads), the channel
    scope it ran in (None in a direct chat or on the web) and the person's user scope that owns
    it (None in a channel)."""

    thread: str
    channel: str | None
    owner: str | None


# --- Scope ids ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Scope:
    kind: str
    platform: str | None = None
    # A workspace's id; a channel's workspace.
    workspace: str | None = None
    # A channel's chat id; a person's user id.
    name: str | None = None

    def workspace_scope(self) -> str | None:
        """The id of the workspace scope this one is in: a workspace's own, a channel's; None for
        the organisation and a person (who may be in several)."""
        if self.kind in ("workspace", "channel"):
            return f"workspace:{self.platform}:{self.workspace}"
        return None


def parse_scope(scope: str) -> Scope:
    """The scope `scope` names; SettingsError when it names none."""
    parts = scope.split(":") if isinstance(scope, str) else []
    shapes = {"org": 1, "workspace": 3, "channel": 4, "user": 3}
    if not parts or shapes.get(parts[0]) != len(parts) or not all(parts):
        raise SettingsError(
            f"scope {scope!r}: a scope is org, workspace:<platform>:<id>, "
            "channel:<platform>:<workspace id>:<chat id> or user:<platform>:<user id>"
        )
    kind = parts[0]
    if kind == "org":
        return Scope("org")
    if kind == "workspace":
        return Scope(kind, parts[1], workspace=parts[2])
    if kind == "channel":
        return Scope(kind, parts[1], workspace=parts[2], name=parts[3])
    return Scope(kind, parts[1], name=parts[2])


# --- Values -------------------------------------------------------------------------------------


def entry_of(thread: str, scope: str | None, owner: str | None) -> RunEntry:
    """A run's entry from its thread's row: the scope is the channel when it is a channel's."""
    in_channel = scope is not None and parse_scope(scope).kind == "channel"
    return RunEntry(thread, scope if in_channel else None, owner)


def is_secret(key: str) -> bool:
    """Ticket 143's rule: a secret's name, or a header carrying a credential."""
    return is_secret_key(key) or key_name(key) in CREDENTIAL_KEYS


def checked_value(key: str, value: Any, environ: Mapping[str, str], label: str) -> Any:
    """`value` as the schema types `key` (a number as a float, paths absolute); SettingsError
    naming the key when it is no settings key or the value does not fit."""
    check_settings_key(key)
    leaf = node_at(key)
    assert leaf is not None
    origin = Origin(label)
    try:
        check_secret(key, value, origin)
        return leaf_value(leaf, key, value, origin, environ)
    except ConfigFileError as exc:
        raise SettingsError(str(exc), key) from None


def check_settings_key(key: str) -> None:
    """SettingsError naming `key` when it is no settings key (S7)."""
    if not is_settings_key(key):
        reason = "no such key" if node_at(key) is None else "a deployment key, set in the files"
        raise SettingsError(f"{key}: {reason}; only settings keys are stored", key)


def check_no_git(key: str, value: Any) -> None:
    """SettingsError naming `key` when `value` holds a git value (decisions.md "主会话定" 15):
    the server pulls only the deployment's config files' git values (ticket 154), so a store
    layer of any scope sets none. The files' own, which the org layer is seeded with and
    `use_file` takes back, are not set through here."""
    if holds_git_value(key, value):
        raise SettingsError(
            f"{key}: a git source is set only in the deployment's config files, which the "
            "server pulls; the settings store takes a local path",
            key,
        )


def dotted(key: str) -> Key:
    return key if isinstance(key, Key) else Key(parts_of(key))


def now() -> datetime:
    return datetime.now(UTC)


# --- The store ----------------------------------------------------------------------------------


class Store:
    """The store in `path` (made and upgraded by `open_store`, read by `read_store`)."""

    def __init__(
        self, path: Path, *, readonly: bool = False, environ: Mapping[str, str] | None = None
    ) -> None:
        self.path = Path(path)
        self.readonly = readonly
        self.environ: Mapping[str, str] = os.environ if environ is None else environ

    # --- Connections ---

    def connect(self) -> sqlite3.Connection:
        if self.readonly:
            uri = f"file:{pathname2url(str(self.path.resolve()))}?mode=ro"
            con = sqlite3.connect(uri, uri=True, timeout=LOCK_TIMEOUT_SECONDS)
        else:
            con = sqlite3.connect(self.path, timeout=LOCK_TIMEOUT_SECONDS)
        # Transactions are begun and ended here, not by the module.
        con.isolation_level = None
        return con

    @contextlib.contextmanager
    def reading(self) -> Generator[sqlite3.Connection]:
        with contextlib.closing(self.connect()) as con:
            yield con

    @contextlib.contextmanager
    def writing(self) -> Generator[sqlite3.Connection]:
        """One transaction holding the file's write lock from its start."""
        if self.readonly:
            raise StoreError(f"{self.path}: opened read-only")
        with contextlib.closing(self.connect()) as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")

    def version(self) -> int:
        with self.reading() as con:
            return file_version(con)

    # --- Overrides ---

    def set(self, scope: str, key: str, value: Any, *, by: str) -> None:
        """`scope`'s override of the settings key `key` (None: the override taken away), typed by
        the schema, recorded as a change by `by`."""
        where = parse_scope(scope)
        key = dotted(key)
        check_settings_key(key)
        if value is not None:
            check_no_git(key, value)
            value = checked_value(key, value, self.environ, f"settings store {scope}")
        with self.writing() as con:
            self.write(con, where, scope, key, value, by)

    def unset(self, scope: str, key: str, *, by: str) -> None:
        self.set(scope, key, None, by=by)

    def write(
        self,
        con: sqlite3.Connection,
        where: Scope,
        scope: str,
        key: Key,
        value: Any,
        by: str,
    ) -> None:
        row = con.execute("SELECT value FROM overrides WHERE scope = ? AND key = ?", (scope, key))
        found = row.fetchone()
        before = None if found is None else json.loads(found[0])
        if found is None and value is None:
            return
        at = now().isoformat()
        workspace = where.workspace_scope()
        if workspace is not None:
            con.execute(
                "INSERT OR IGNORE INTO workspaces (id, platform, created_at) VALUES (?, ?, ?)",
                (workspace, where.platform, at),
            )
        if value is None:
            con.execute("DELETE FROM overrides WHERE scope = ? AND key = ?", (scope, key))
        else:
            con.execute(
                "INSERT INTO overrides (scope, key, parts, value, workspace, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (scope, key) DO UPDATE SET "
                "value = excluded.value, updated_at = excluded.updated_at",
                (scope, key, json.dumps(list(key.parts)), json.dumps(value), workspace, at),
            )
        secret = is_secret(key)
        con.execute(
            "INSERT INTO changes (at, user, scope, key, before, after, secret) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                at,
                by,
                scope,
                key,
                None if secret or before is None else json.dumps(before),
                None if secret or value is None else json.dumps(value),
                int(secret),
            ),
        )

    def get(self, scope: str, key: str) -> Any:
        """`scope`'s override of `key`; None when it sets none."""
        parse_scope(scope)
        with self.reading() as con:
            row = con.execute(
                "SELECT value FROM overrides WHERE scope = ? AND key = ?", (scope, dotted(key))
            ).fetchone()
        return None if row is None else json.loads(row[0])

    def overrides(self, scope: str) -> dict[str, Any]:
        """Every override of `scope`, by dotted key (each a `config.Key`), in the order first
        set."""
        parse_scope(scope)
        with self.reading() as con:
            rows = con.execute(
                "SELECT parts, value FROM overrides WHERE scope = ? ORDER BY rowid", (scope,)
            ).fetchall()
        return {Key(json.loads(parts)): json.loads(value) for parts, value in rows}

    def history(self, scope: str) -> list[Change]:
        """`scope`'s changes, oldest first."""
        parse_scope(scope)
        with self.reading() as con:
            rows = con.execute(
                "SELECT user, at, scope, key, before, after, secret FROM changes "
                "WHERE scope = ? ORDER BY id",
                (scope,),
            ).fetchall()
        return [
            Change(
                user=user,
                at=datetime.fromisoformat(at),
                scope=row_scope,
                key=key,
                before=None if before is None else json.loads(before),
                after=None if after is None else json.loads(after),
                secret=bool(secret),
            )
            for user, at, row_scope, key, before, after, secret in rows
        ]

    def use_file(
        self, scope: str, keys: Sequence[str], config: EffectiveConfig, *, by: str
    ) -> None:
        """Each of `keys` in `scope` set to the value the config's files give it, or its override
        taken away where no file sets it (the code default then holds); one change each (the
        "use the file's value" of spec S7, whose button is ticket 160's)."""
        where = parse_scope(scope)
        values: list[tuple[Key, Any]] = []
        for key in keys:
            key = dotted(key)
            check_settings_key(key)
            raw = file_value(config, key)
            if raw is not None:
                raw = checked_value(key, raw, self.environ, f"settings store {scope}")
            values.append((key, raw))
        with self.writing() as con:
            for key, raw in values:
                self.write(con, where, scope, key, raw, by)

    # --- The session index (written by ticket 161) ---

    def record_session(
        self,
        thread: str,
        *,
        scope: str | None,
        workspace: str | None = None,
        owner: str | None = None,
        pinned: Any = None,
    ) -> None:
        """The thread `thread` (a platform's thread key), in `scope` (a channel or a person),
        started by `owner`, with what was pinned when it started (`resolve.Pinned.to_json()`).
        A thread already there keeps what it was started with."""
        for named in (scope, workspace):
            if named is not None:
                parse_scope(named)
        with self.writing() as con:
            con.execute(
                "INSERT OR IGNORE INTO sessions (thread, workspace, scope, owner, pinned, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    thread,
                    workspace,
                    scope,
                    owner,
                    None if pinned is None else json.dumps(pinned),
                    now().isoformat(),
                ),
            )

    def add_session_run(self, thread: str, run_id: str) -> None:
        """A run of the thread `thread`, which `record_session` recorded first."""
        with self.writing() as con:
            if con.execute("SELECT 1 FROM sessions WHERE thread = ?", (thread,)).fetchone() is None:
                raise StoreError(f"no session {thread!r} to add run {run_id} to")
            con.execute(
                "INSERT OR IGNORE INTO session_runs (run_id, thread, added_at) VALUES (?, ?, ?)",
                (run_id, thread, now().isoformat()),
            )

    def session(self, thread: str) -> Session | None:
        with self.reading() as con:
            row = con.execute(
                "SELECT thread, workspace, scope, owner, pinned, created_at, overrides "
                "FROM sessions WHERE thread = ?",
                (thread,),
            ).fetchone()
            if row is None:
                return None
            runs = con.execute(
                "SELECT run_id FROM session_runs WHERE thread = ? ORDER BY rowid", (thread,)
            ).fetchall()
        name, workspace, scope, owner, pinned, created_at, overrides = row
        return Session(
            name,
            workspace,
            scope,
            owner,
            None if pinned is None else json.loads(pinned),
            datetime.fromisoformat(created_at),
            tuple(run for (run,) in runs),
            {} if overrides is None else json.loads(overrides),
        )

    def session_of_run(self, run_id: str) -> Session | None:
        with self.reading() as con:
            row = con.execute(
                "SELECT thread FROM session_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return None if row is None else self.session(row[0])

    def save_thread(
        self,
        thread: str,
        *,
        scope: str | None,
        workspace: str | None = None,
        owner: str | None = None,
        pinned: Any = None,
        overrides: Mapping[str, Any] | None = None,
    ) -> None:
        """The thread's state as it is now (ticket 161): what was pinned when its conversation
        started and its overrides, both replaced (`/new` starts the thread over, None pinned);
        recorded as `record_session` would when the thread is not there yet. Its runs and when it
        was made are kept."""
        for named in (scope, workspace):
            if named is not None:
                parse_scope(named)
        with self.writing() as con:
            con.execute(
                "INSERT INTO sessions (thread, workspace, scope, owner, pinned, created_at, "
                "overrides) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (thread) DO UPDATE SET "
                "workspace = excluded.workspace, scope = excluded.scope, owner = excluded.owner, "
                "pinned = excluded.pinned, overrides = excluded.overrides",
                (
                    thread,
                    workspace,
                    scope,
                    owner,
                    None if pinned is None else json.dumps(pinned),
                    now().isoformat(),
                    json.dumps(dict(overrides or {})),
                ),
            )

    def record_run(
        self,
        run_id: str,
        *,
        thread: str,
        channel: str | None,
        owner: str | None,
        workspace: str | None = None,
    ) -> None:
        """A run of `thread` (contract 9): in the channel scope `channel`, or owned by the user
        scope `owner` (a direct chat, a web run). The thread is recorded first when it is not
        there yet (`record_session`); a thread already there is kept as it is."""
        self.record_session(thread, scope=channel or owner, workspace=workspace, owner=owner)
        self.add_session_run(thread, run_id)

    def run_entry(self, run_id: str) -> RunEntry | None:
        """The session index's entry of `run_id`; None for a run it does not know."""
        session = self.session_of_run(run_id)
        if session is None:
            return None
        return entry_of(session.thread, session.scope, session.owner)

    def run_entries(self, run_ids: Sequence[str]) -> dict[str, RunEntry | None]:
        """Each run's entry (`run_entry`), read in one go: a join of each run with its thread,
        `RUN_IDS_PER_QUERY` ids a statement, no thread's other runs read (ticket 162's lists)."""
        ids = list(dict.fromkeys(run_ids))
        entries: dict[str, RunEntry | None] = dict.fromkeys(ids)
        with self.reading() as con:
            for start in range(0, len(ids), RUN_IDS_PER_QUERY):
                chunk = ids[start : start + RUN_IDS_PER_QUERY]
                rows = con.execute(
                    "SELECT r.run_id, s.thread, s.scope, s.owner FROM session_runs AS r "
                    "JOIN sessions AS s ON s.thread = r.thread "
                    f"WHERE r.run_id IN ({', '.join('?' * len(chunk))})",
                    chunk,
                ).fetchall()
                for run_id, thread, scope, owner in rows:
                    entries[run_id] = entry_of(thread, scope, owner)
        return entries

    def thread_entries(self, threads: Sequence[str]) -> dict[str, RunEntry | None]:
        """Each thread's entry as its runs would have it (`run_entries`), read in one go from the
        threads alone, none of their runs read; None for a thread the index does not have."""
        names = list(dict.fromkeys(threads))
        entries: dict[str, RunEntry | None] = dict.fromkeys(names)
        with self.reading() as con:
            for start in range(0, len(names), RUN_IDS_PER_QUERY):
                chunk = names[start : start + RUN_IDS_PER_QUERY]
                rows = con.execute(
                    "SELECT thread, scope, owner FROM sessions "
                    f"WHERE thread IN ({', '.join('?' * len(chunk))})",
                    chunk,
                ).fetchall()
                for thread, scope, owner in rows:
                    entries[thread] = entry_of(thread, scope, owner)
        return entries

    # --- The change records, in order (ticket 161 announces a channel's) ---

    def last_change(self) -> int:
        """The id of the latest change record; 0 when there is none."""
        with self.reading() as con:
            row = con.execute("SELECT MAX(id) FROM changes").fetchone()
        return int(row[0] or 0)

    def changes_after(self, change_id: int, prefix: str = "") -> list[tuple[int, Change]]:
        """The change records after `change_id`, oldest first, with their ids; only those of a
        scope starting with `prefix` (`channel:slack:`)."""
        with self.reading() as con:
            rows = con.execute(
                "SELECT id, user, at, scope, key, before, after, secret FROM changes "
                "WHERE id > ? AND substr(scope, 1, ?) = ? ORDER BY id",
                (change_id, len(prefix), prefix),
            ).fetchall()
        return [
            (
                number,
                Change(
                    user=user,
                    at=datetime.fromisoformat(at),
                    scope=scope,
                    key=key,
                    before=None if before is None else json.loads(before),
                    after=None if after is None else json.loads(after),
                    secret=bool(secret),
                ),
            )
            for number, user, at, scope, key, before, after, secret in rows
        ]


# --- Opening ------------------------------------------------------------------------------------


def file_version(con: sqlite3.Connection) -> int:
    return int(con.execute("PRAGMA user_version").fetchone()[0])


def open_store(
    path: Path,
    config: EffectiveConfig,
    *,
    version: int | None = None,
    environ: Mapping[str, str] | None = None,
) -> Store:
    """The store in the sqlite file `path`: a file that does not exist (or holds no store yet)
    is made and its org layer seeded from `config`'s files; an older one is upgraded, its data
    kept. `version`: make or upgrade it only that far (for checking a migration). StoreError
    when the file is of a newer version than this code knows."""
    target = SCHEMA_VERSION if version is None else version
    if not 1 <= target <= SCHEMA_VERSION:
        raise ValueError(f"version {target}: from 1 to {SCHEMA_VERSION}")
    store = Store(path, environ=environ)
    try:
        with store.writing() as con:
            current = file_version(con)
            if current > SCHEMA_VERSION:
                raise StoreError(
                    f"{path}: settings store version {current}, newer than this data-agent "
                    f"knows ({SCHEMA_VERSION}); upgrade data-agent"
                )
            for step in range(current + 1, target + 1):
                for statement in MIGRATIONS[step]:
                    con.execute(statement)
                # PRAGMA takes no parameter; `step` is an int from MIGRATIONS.
                con.execute(f"PRAGMA user_version = {int(step)}")
            if current == 0:
                at = now().isoformat()
                con.execute("INSERT INTO organizations (id, created_at) VALUES (?, ?)", (ORG, at))
                seed(store, con, config)
    except sqlite3.DatabaseError as exc:
        raise StoreError(f"{path}: not a settings store: {exc}") from exc
    return store


def seed(store: Store, con: sqlite3.Connection, config: EffectiveConfig) -> None:
    """The org layer from the settings keys `config`'s files set, as written (`${VAR}` kept)."""
    where = parse_scope(ORG)
    for key in config.raw:
        raw = file_value(config, key)
        if not is_settings_key(key) or raw is None:
            continue
        value = checked_value(dotted(key), raw, store.environ, "the config files")
        store.write(con, where, ORG, dotted(key), value, SEED_USER)


def read_store(path: Path, environ: Mapping[str, str] | None = None) -> Store:
    """The store in `path` to read only: never made, seeded or upgraded (`data-agent run`,
    `config show`). StoreError when it is no store or one of a newer version."""
    store = Store(path, readonly=True, environ=environ)
    try:
        version = store.version()
    except sqlite3.DatabaseError as exc:
        raise StoreError(f"{path}: not a settings store: {exc}") from exc
    if not 1 <= version <= SCHEMA_VERSION:
        raise StoreError(
            f"{path}: settings store version {version}; this data-agent reads 1 to {SCHEMA_VERSION}"
        )
    return store
