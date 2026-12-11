"""Helpers shared by the Memory acceptance tests (.scratch/memory/spec.md "Testing Decisions"
验收测试接缝, ticket 174): test_memory_*.py. Decisions: docs/adr/0013-memory.md, decisions.md
M1-M30 and the main session's C1-C10.

Copied, not imported: what these tests use of tests/acceptance/settings_support.py (itself a copy
of product_config_support.py, im_support.py and seam_support.py) is copied in here (ticket 174
Authority), so a later edit there cannot move these tests. No recorded snapshot is compared
here (C1: ticket 175 and the main session re-record them).

Reaching what does not exist yet (ticket 174 Context "接缝", as ticket 157 did): no stub is added
to `src/`. The memory module (`data_agent.settings.memory`), its functions, new arguments and
new fields are taken through `module_of`, `attr_of`, `field_of`, `has_parameter` and
`patch_attr`, which `assert` first. A test marked `xfail(strict=True, raises=AssertionError)`
then fails today on an assertion, never on an `ImportError`, `AttributeError` or `TypeError`. A
config file holding `[memory]` is loaded through `load_config`, which turns today's refusal of
the key into an assertion that names it. A command line taking a flag that does not exist yet is
checked with `assert_flag` first, so an exit 2 for an unknown flag is never read as a refusal.
The stand-ins never assert: one used wrongly raises `RuntimeError`. A wait on the behaviour
under test (`wait_until(..., behaviour=True)`) times out with an `AssertionError`.

Placeholders: every token, key and secret here is built from parts, so no scanner takes it for a
real one; hosts are `.example` names. No test here calls a model, the network or Slack.

Contracts proposed by ticket 174 (spec "174 提议、人审的契约" 1-11)
-----------------------------------------------------------------

1. The store module is `data_agent.settings.memory`; every function takes the settings store
   (`data_agent.settings.store.Store`, `open_store`) first:
   - `normalized(text) -> str` (contract 9);
   - `ingest(store, run_id, events, *, sources, started_by) -> list[Proposal]`: a finished
     run's `memory_proposal` events (`events`: the run's event file as parsed dicts, in
     order), checked against that same run's events and the run's open `sources`, each stored
     as one proposal with status `pending` (已保存待批), `duplicate` (重复) or `rejected` with a
     `reason` (拒收). Quota (3 per run) and duplicates (`source` + `kind` + `normalized(text)`,
     against pending proposals and active memories) are decided in one write transaction, in
     the run's order; a candidate is checked, then for a duplicate, then against the quota, so
     only `pending` ones count towards the 3 (a duplicate or a rejected one takes no place).
     The candidate checks: `source` one of `sources`; `kind` one of `KINDS`; `text` at most
     200 characters, no newline or control character; every `evidence_refs` entry a message id
     of this run (a `task` event's `message_id` or a `steer_delivered` event's `id`) or a
     `query_N` of one of this run's successful `query_database` results (its `tool_end` not
     `is_error`, its text holding `[result id: query_N`), whose data source (that call's `sql`
     event's `database`, and the candidate's `queries` entry) is `source`; a fact kind
     (`table`, `pitfall`) cites at least one such query. `started_by` is who started the run
     (M14: a user id, or `local`).
   - `approve(store, proposal_id, *, by, sources) -> Memory`: one write transaction; raises
     `MemoryConflict` (and changes nothing) when the proposal is no longer `pending`, its
     `replaces` is not an active memory of the same source, its source is no longer one of the
     deployment's `sources` (an orphan, M19), or the source's section would pass the capacity
     (M17: 6 KB of UTF-8 or 40 lines, as rendered). The old memory of a `replaces` becomes
     `replaced`.
   - `decline(store, proposal_id, *, by) -> Proposal` (拒绝; status `declined`), raising
     `MemoryConflict` when the proposal is not `pending`.
   - `edit(store, memory_id, text, *, by, sources) -> Memory` (M12): a new active memory by `by`
     replacing the old one, which becomes `replaced` and keeps its text; `MemoryConflict` when
     the old one is not active or the capacity would pass.
   - `delete(store, memory_id, *, by) -> None`: the memory becomes `deleted`.
   - `proposals(store) -> list[Proposal]`, `memories(store) -> list[Memory]` (active only).
   - `render(store, sources) -> Snapshot`: the MEMORY.md text of the active memories of
     `sources` (in that order, contract 10), one section per source that has any, starting with
     the line `## <source>`, one line `- [<kind> #<id>] <text>` per memory; when the whole passes
     24 KB or 190 lines, the trailing sections are dropped whole. `Snapshot.text`,
     `Snapshot.dropped` (the dropped sources' names, in order).
   - Rows: `Proposal` has `id`, `run_id`, `source`, `kind`, `text`, `evidence_refs`, `replaces`,
     `status`, `reason`, `previously` (`declined` or `deleted` when the same source + kind +
     normalized text was declined or deleted before, M13; else None), `started_by`, `senders`
     (the senders of the cited messages, M14). `Memory` has `id`, `source`, `kind`, `text`,
     `status` (`active`, `replaced`, `deleted`), `replaces`, `created_by`, `created_at`.
     Either attributes or mapping keys (`field_of`).
2. Tables `memory_proposals` and `memories`, added by migration 5 (`SCHEMA_VERSION = 5`).
3. `[memory]` `enabled = true|false` in a config file: a deployment key (not in
   `SETTINGS_KEYS`), default false.
4. The switch, from the server to the run:
   - `data-agent run --memory-dir DIR`: Memory on for this run; DIR holds the `MEMORY.md` the
     server wrote for it (M15), inside the run's directory and outside its workspace, its name
     the server's own (no source name in it, M19). `--memory-dropped NAME` (repeatable) names
     the sources the server dropped (M17). `--memory-off REASON`: Memory off, for that reason
     (contract 5). Neither: off, `no_snapshot`. `--memory-dir` with `--sandbox local` is refused
     (exit 2, naming `--memory-dir`; C8).
   - `data-agent web` with `memory.enabled` exits 2 (C8, C5) with `[sandbox].backend = "local"`
     (stderr naming `sandbox.backend`), with `[server].db_path` inside a source's docs, a
     `[skills].dirs` or a `[plugins].dirs` directory (naming `server.db_path`), and with the runs
     directory there (naming `runs_dir` or `--runs-dir`).
   - The web server, for a conversation turn with `memory.enabled` (and the Slack bot's turns):
     `--memory-dir`; with `memory.enabled` false `--memory-off disabled`; when rendering failed
     `--memory-off snapshot_failed`; when the run-start location check fails (C10)
     `--memory-off unsafe_location`; on Telegram and Discord (C6) `--memory-off platform`. A run
     of the run form gets no `--memory-dir`.
   - `build_options(..., memory_dir: Path | None = None)`. On: the options' `env` sets
     `CLAUDE_CODE_DISABLE_AUTO_MEMORY` to nothing (or leaves it out), `settings` holds
     `autoMemoryDirectory` = `memory_dir` (absolute), `env` has `DATA_AGENT_MEMORY=1` (the data
     server's tool switch, read as `CHAT_ENV` is), the system prompt has the section (the
     tests know it by its naming the tool, `mcp__data__remember`; nothing else in the prompt
     names it). Off (every caller that gives none, the evaluations' included):
     `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` (C2), no `autoMemoryDirectory`, `DATA_AGENT_MEMORY` set
     empty, no section.
   - The run alone writes its events; the server only reads them (M7).
5. The `version` event (`data-agent run`'s and DAB's) has
   `memory: {"enabled": bool, "reason": str | None, "dropped": [str, ...]}`; `reason` is None
   when on, else one of `REASONS`.
6. `memory_proposal`: `{"type": "memory_proposal", "tool_use_id": <the remember call's id>,
   "candidate": <the tool result's `candidate` object>}`, written by the run right after the
   `tool_end` of a successful `mcp__data__remember` call; none for a failed one.
7. `remember` returns JSON `{"candidate": {...}, "message": RECEIVED}`; `RECEIVED` is below.
   The candidate: `source`, `kind`, `text`, `evidence_refs`, `replaces`, and `queries` (each
   cited `query_N` to its data source). A wrong argument is a tool error (`isError`).
8. Message ids: a UUID string the server makes for every message, first and steered.
   `data-agent run --message-id ID --sender SENDER` for the first; a steer's stdin line and its
   entry in the conversation index are `{"id", "text", "sender"}`; the index's turn has
   `message_id` and `sender`; the run's `task` event has `message_id` and `sender`, its
   `steer_delivered` events `sender`. The sender is the signed-in person's user id
   (`slack:U0ALICE01`), the Slack person (`slack:<user id>`, given to
   `ScopedConversations.send(..., sender=...)`), or `local` (local mode, the admin token).
   With Memory on the model reads each message after a line `[message id: <id>]`. Query
   evidence is `query_N` (C4), resolved to its data source inside the MCP server (C9): only
   `query_database` results count; a `query_N` of no such result is a tool error.
9. `normalized`: Unicode NFKC, case folded, every run of whitespace one space, stripped, and a
   trailing `.` or `。` taken off.
10. The fixed source order: `[sources.*]` as the config lists them (`Launcher.open_sources`).
11. Web routes (cloud: a signed-in person; the org admins are `Access.is_org_admin`'s):
    - `GET /api/memory` -> `{"memories": [{"id", "source", "kind", "text", ...}]}`: the active
      memories of the sources the person's `chat.sources` opens (C7), anyone signed in;
    - `GET /api/memory/proposals` -> `{"proposals": [...]}` (with `previously`, `status`,
      `reason`), `GET /api/memory/proposals/{id}/evidence`, `POST
      /api/memory/proposals/{id}/approve`, `POST /api/memory/proposals/{id}/decline`, `PUT
      /api/memory/{id}` `{"text"}`, `DELETE /api/memory/{id}`: org admins only, 403 to anyone
      else; a `MemoryConflict` is 409;
    - `GET /api/runs/{run_id}/memory` -> `{"proposals": [...]}` of that run, checked as the
      run's events are (`check_run`).
"""

import asyncio
import importlib
import inspect
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time
from collections.abc import (
    AsyncIterable,
    AsyncIterator,
    Callable,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from types import ModuleType, SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    CLIConnectionError,
    ResultMessage,
    SystemMessage,
    TextBlock,
    UserMessage,
)

from data_agent import cli

# --- Paths ---------------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
SHOP_SQL = FIXTURES / "shop.sql"
DBT_SHOP = FIXTURES / "dbt_shop"
FAKE_DAB = FIXTURES / "fake_dab"
MEMORY_FIXTURES = FIXTURES / "memory"
FAKE_MEMORY_RUN = MEMORY_FIXTURES / "fake_memory_run.py"


def build_shop_duckdb(path: Path) -> Path:
    import duckdb  # pyright: ignore[reportMissingImports]

    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    try:
        con.execute(SHOP_SQL.read_text())
    finally:
        con.close()
    return path


def make_dbt_workspace(root: Path) -> tuple[Path, Path]:
    """A copy of the mini dbt project plus its private DuckDB file under root."""
    root.mkdir(parents=True, exist_ok=True)
    db = build_shop_duckdb(root / "shop.duckdb")
    project = root / "dbt_shop"
    shutil.copytree(DBT_SHOP, project)
    (project / "profiles.yml").write_text(
        "shop:\n"
        "  target: dev\n"
        "  outputs:\n"
        "    dev:\n"
        "      type: duckdb\n"
        f"      path: {db}\n"
        "      schema: main\n"
        "      threads: 1\n"
    )
    return project, db


# --- Placeholders and people ---------------------------------------------------------------

API_KEY = "unused-test-key-" + "Mm4r"
PG_PASSWORD = "hunter2-" + "w8Qe"
PG_URL = f"postgresql://agent:{PG_PASSWORD}@localhost:5432/shop"
ADMIN_TOKEN_ENV = "DATA_AGENT_ADMIN_TOKEN"
SESSION_KEY_ENV = "DATA_AGENT_SESSION_KEY"
SESSION_KEY = "session-key-" + "Xc5n" + "-placeholder"
OIDC_CLIENT_ID_ENV = "DATA_AGENT_SLACK_OIDC_CLIENT_ID"
OIDC_CLIENT_SECRET_ENV = "DATA_AGENT_SLACK_OIDC_CLIENT_SECRET"
OIDC_CLIENT_ID = "4321." + "8765"
OIDC_CLIENT_SECRET = "oidc-secret-" + "Hk2p"
SLACK_BOT_TOKEN_ENV = "DATA_AGENT_SLACK_BOT_TOKEN"
SLACK_APP_TOKEN_ENV = "DATA_AGENT_SLACK_APP_TOKEN"
SLACK_BOT_TOKEN = "bot-" + "Ru7c" + "-placeholder"
SLACK_APP_TOKEN = "app-" + "Ny4d" + "-placeholder"
SLACK_ACCESS_TOKEN = "user-access-" + "Qw6v" + "-placeholder"
PUBLIC_URL = "https://data-agent.example"
AMBIENT_ENV = (
    "DATA_AGENT_BASE_URL",
    "DATA_AGENT_MODEL",
    "DATA_AGENT_CONFIG",
    "DATA_AGENT_MODE",
    "CLAUDE_CODE_EFFORT_LEVEL",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY",
    "DATA_AGENT_MEMORY",
    "DATA_AGENT_CHAT",
    "DATA_AGENT_LANGFUSE_PUBLIC_KEY",
    "DATA_AGENT_LANGFUSE_SECRET_KEY",
    "DATA_AGENT_LANGFUSE_BASE_URL",
    ADMIN_TOKEN_ENV,
    SESSION_KEY_ENV,
    OIDC_CLIENT_ID_ENV,
    OIDC_CLIENT_SECRET_ENV,
)

TEAM = "T0ACME001"
ROOT = "U0ROOT001"  # in `[server].org_admins`
ALICE = "U0ALICE01"  # an ordinary person, a member of SALES
BOB = "U0BOB0002"
SALES = "C0SALES01"
TELEGRAM_BOT = "7001"
TELEGRAM_GROUP = "-100777"
TELEGRAM_USER = "42424242"
DISCORD_GUILD = "G0GUILD01"
DISCORD_CHANNEL = "D0CHAN001"
DISCORD_USER = "990001"


def platform_user(person: str, platform: str = "slack") -> str:
    return f"{platform}:{person}"


def channel(chat: str = SALES, team: str = TEAM, platform: str = "slack") -> str:
    return f"channel:{platform}:{team}:{chat}"


# --- What Memory is named by (contracts 3-8) -------------------------------------------------

MEMORY_MODULE = "data_agent.settings.memory"
AUTO_MEMORY_OFF = "CLAUDE_CODE_DISABLE_AUTO_MEMORY"
MEMORY_ENV = "DATA_AGENT_MEMORY"
AUTO_MEMORY_DIRECTORY = "autoMemoryDirectory"
REMEMBER = "remember"
REMEMBER_TOOL = "mcp__data__remember"
QUERY_TOOL = "mcp__data__query_database"
MEMORY_FILE = "MEMORY.md"
MEMORY_DIR_FLAG = "--memory-dir"
MEMORY_OFF_FLAG = "--memory-off"
MEMORY_DROPPED_FLAG = "--memory-dropped"
MESSAGE_ID_FLAG = "--message-id"
SENDER_FLAG = "--sender"
LOCAL_SENDER = "local"
KINDS = ("definition", "preference", "table", "pitfall")
REASONS = ("no_snapshot", "disabled", "snapshot_failed", "unsafe_location", "platform")
RECEIVED = (
    "Candidate received; the server checks and saves it after the run ends successfully. "
    "It is not saved and not in effect now."
)
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MEMORY_CONFIG = "[memory]\nenabled = true\n\n"
MEMORY_OFF_CONFIG = "[memory]\nenabled = false\n\n"


def message_id_line(message_id: str) -> str:
    return f"[message id: {message_id}]"


# --- Reaching what does not exist yet ------------------------------------------------------


def module_of(name: str) -> ModuleType:
    """The module `name`, asserted to exist. Only a missing `name` (or a missing package of it)
    becomes the assertion; any other import error is raised as it is."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        parts = name.split(".")
        missing = {".".join(parts[:n]) for n in range(1, len(parts) + 1)}
        if exc.name in missing:
            raise AssertionError(f"no module {name} yet") from exc
        raise


def attr_of(obj: Any, name: str) -> Any:
    assert hasattr(obj, name), f"{getattr(obj, '__name__', type(obj).__name__)} has no {name!r}"
    return getattr(obj, name)


def memory_attr(name: str) -> Any:
    """`data_agent.settings.memory.<name>`, asserted to be there (contract 1)."""
    return attr_of(module_of(MEMORY_MODULE), name)


def key_of(mapping: Any, key: str) -> Any:
    assert isinstance(mapping, Mapping), f"not a mapping: {mapping!r}"
    assert key in mapping, f"no {key!r} in {sorted(map(str, mapping))}"
    return mapping[key]


def field_of(row: Any, name: str) -> Any:
    """A row's field, whether the row is a mapping or an object (contract 1)."""
    if isinstance(row, Mapping):
        return key_of(row, name)
    return attr_of(row, name)


def has_parameter(function: Any, name: str) -> None:
    parameters = inspect.signature(function).parameters
    assert name in parameters, f"{function.__qualname__} takes no {name!r}"


def patch_attr(monkeypatch: pytest.MonkeyPatch, obj: Any, name: str, value: Any) -> None:
    attr_of(obj, name)
    monkeypatch.setattr(obj, name, value)


def raised(call: Callable[[], Any]) -> BaseException | None:
    """What `call` raised, None when it returned."""
    try:
        call()
    except Exception as exc:
        return exc
    return None


def conflict(exc: BaseException | None, what: str) -> None:
    """`exc` is the store's `MemoryConflict` (contract 1)."""
    error = memory_attr("MemoryConflict")
    assert exc is not None, f"nothing refused {what}"
    assert isinstance(exc, error), f"{what}: {type(exc).__name__}: {exc}"


@dataclass
class CliRun:
    code: int | str | None
    stdout: str
    stderr: str


def run_cli(capsys: pytest.CaptureFixture[str], argv: Sequence[str]) -> CliRun:
    capsys.readouterr()
    try:
        cli.main(list(argv))
    except SystemExit as exc:
        code = exc.code
    else:
        code = 0
    out = capsys.readouterr()
    return CliRun(code, out.out, out.err)


def help_of(capsys: pytest.CaptureFixture[str], command: str) -> str:
    return run_cli(capsys, [command, "--help"]).stdout


def assert_flag(capsys: pytest.CaptureFixture[str], command: str, flag: str) -> None:
    """`data-agent <command>` takes `flag`: checked before a test reads an exit 2 as a refusal."""
    assert flag in help_of(capsys, command), f"data-agent {command} has no {flag} yet"


# --- Config files --------------------------------------------------------------------------


def toml_path(path: Path) -> str:
    return json.dumps(str(path))


def write_file(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def load_config(paths: Sequence[Path], environ: Mapping[str, str] | None = None) -> Any:
    """The effective config of `paths`. A key today's schema does not know is the feature not
    built yet: the assertion names it."""
    from data_agent.config import ConfigFileError, load_effective_config

    env = dict(os.environ if environ is None else environ)
    try:
        return load_effective_config(list(paths), env, {})
    except ConfigFileError as exc:
        raise AssertionError(f"the config loader refuses the file: {exc}") from exc


def sources_text(root: Path, names: Sequence[str] = ("shop",)) -> str:
    """`[sources.<name>]` tables, each a fresh shop DuckDB, in the order given."""
    parts = []
    for name in names:
        db = build_shop_duckdb(root / "sources" / f"{name}.duckdb")
        parts.append(f'[sources.{name}]\nkind = "duckdb"\npath = {toml_path(db)}\n')
    return "\n".join(parts) + "\n"


def product_config(root: Path, extra: str = "", names: Sequence[str] = ("shop",)) -> Path:
    """A config file with the sources `names`, then `extra`."""
    return write_file(root / "config" / "config.toml", sources_text(root, names) + extra)


# --- The settings store --------------------------------------------------------------------


def open_store(path: Path, config: Any) -> Any:
    from data_agent.settings.store import open_store as opened

    path.parent.mkdir(parents=True, exist_ok=True)
    return opened(path, config)


def empty_config(root: Path) -> Any:
    return load_config([write_file(root / "empty.toml", "")], {})


def sqlite_tables(path: Path) -> list[str]:
    if not path.is_file():
        raise RuntimeError(f"no store file {path}")
    with sqlite3.connect(path) as con:
        return [row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]


def sqlite_version(path: Path) -> int:
    with sqlite3.connect(path) as con:
        return int(con.execute("PRAGMA user_version").fetchone()[0])


def table_dump(path: Path, tables: Sequence[str]) -> dict[str, list[tuple[Any, ...]]]:
    """Every row of `tables`, read directly: what "the store is unchanged" compares."""
    with sqlite3.connect(path) as con:
        return {
            table: sorted(con.execute(f"SELECT * FROM {table}").fetchall(), key=repr)
            for table in tables
        }


# --- A run's events, as the store reads them (contracts 1, 6, 8) -------------------------------

T0 = datetime(2026, 12, 8, 9, 0, 0, tzinfo=UTC)


def at(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).isoformat()


@dataclass
class RunEvents:
    """A run's events, built in order (`seq` from 0)."""

    run_id: str
    events: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    queries: int = 0
    calls: int = 0

    def add(self, type_: str, **fields_: Any) -> dict[str, Any]:
        event = {"seq": len(self.events), "type": type_, "ts": at(len(self.events)), **fields_}
        self.events.append(event)
        return event

    def start(self, message_id: str, sender: str = LOCAL_SENDER, text: str = "q") -> None:
        self.add("version", config="full", model="deepseek-flash", memory={"enabled": True})
        self.add("task", task=text, task_type="query", message_id=message_id, sender=sender)

    def steer(self, message_id: str, text: str, sender: str = LOCAL_SENDER) -> None:
        self.add("steer_delivered", id=message_id, text=text, sender=sender)

    def call_id(self) -> str:
        self.calls += 1
        return f"toolu_{self.run_id[-6:]}_{self.calls:02d}"

    def query(self, source: str, ok: bool = True, sql: str = "SELECT count(*) FROM orders") -> str:
        """A `query_database` call on `source`; returns its `query_N` when it succeeds (a failed
        one gets no id, as the server numbers successful results only)."""
        call = self.call_id()
        self.add(
            "tool_start",
            tool=QUERY_TOOL,
            tool_use_id=call,
            parent=None,
            input={"sql": sql, "database": source},
        )
        self.add("sql", tool_use_id=call, sql=sql, database=source)
        if not ok:
            self.add(
                "tool_end",
                tool=QUERY_TOOL,
                tool_use_id=call,
                parent=None,
                is_error=True,
                content="Error executing tool query_database: Catalog Error: no table orders",
            )
            return ""
        self.queries += 1
        query_id = f"query_{self.queries}"
        text = (
            f"count\n-----\n12\n(1 rows)\n[result id: {query_id}; list it in sandbox_exec's "
            f"data_files to read all 1 rows as data/{query_id}.csv]"
        )
        self.add(
            "tool_end",
            tool=QUERY_TOOL,
            tool_use_id=call,
            parent=None,
            is_error=False,
            content=[{"type": "text", "text": text}],
        )
        return query_id

    def propose(self, candidate: Mapping[str, Any]) -> None:
        """A successful `remember` call and its `memory_proposal` (contracts 6, 7)."""
        call = self.call_id()
        self.add("tool_start", tool=REMEMBER_TOOL, tool_use_id=call, parent=None, input={})
        result = {"candidate": dict(candidate), "message": RECEIVED}
        self.add(
            "tool_end",
            tool=REMEMBER_TOOL,
            tool_use_id=call,
            parent=None,
            is_error=False,
            content=[{"type": "text", "text": json.dumps(result)}],
        )
        self.add("memory_proposal", tool_use_id=call, candidate=dict(candidate))

    def finish(self, subtype: str = "success", answer: bool = True) -> list[dict[str, Any]]:
        if answer:
            self.add("answer", text="There are 12 orders.")
        error = subtype != "success"
        self.add(
            "result",
            subtype=subtype,
            is_error=error,
            num_turns=3,
            terminal_reason="completed" if not error else "error",
            api_error_status=None,
            api_error=None,
            cost_usd=0.01,
            errors=[],
            session_id=f"sess-{self.run_id[-6:]}",
            ended_ts=at(len(self.events)),
        )
        return self.events


def candidate(
    source: str,
    text: str,
    refs: Sequence[str],
    kind: str = "definition",
    replaces: Any = None,
    queries: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """A candidate as `remember` returns it (contract 7)."""
    return {
        "source": source,
        "kind": kind,
        "text": text,
        "evidence_refs": list(refs),
        "replaces": replaces,
        "queries": dict(queries or {}),
    }


def message_uuid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


RUN_COUNTER = iter(range(1, 1_000_000))


def new_run_id() -> str:
    return f"20261208T0900{next(RUN_COUNTER):06d}Z-mem"


def user_run(
    source: str, texts: Sequence[str], kind: str = "definition", sender: str = LOCAL_SENDER
) -> RunEvents:
    """A successful run whose user stated each of `texts` (one message each), each proposed
    citing that message."""
    run = RunEvents(new_run_id())
    first = message_uuid(next(RUN_COUNTER))
    run.start(first, sender)
    ids = [first]
    for text in texts[1:]:
        ids.append(message_uuid(next(RUN_COUNTER)))
        run.steer(ids[-1], text, sender)
    for message_id, text in zip(ids, texts, strict=True):
        run.propose(candidate(source, text, [message_id], kind))
    run.finish()
    return run


def ingest(store: Any, run: RunEvents, sources: Sequence[str]) -> list[Any]:
    return list(
        memory_attr("ingest")(
            store, run.run_id, run.events, sources=list(sources), started_by=LOCAL_SENDER
        )
    )


def statuses(rows: Iterable[Any]) -> list[str]:
    return [field_of(row, "status") for row in rows]


def seed_memories(
    store: Any, source: str, texts: Sequence[str], sources: Sequence[str], kind: str = "definition"
) -> list[Any]:
    """Active memories of `source`, through ingest and approve (3 per run, the quota)."""
    approve = memory_attr("approve")
    made: list[Any] = []
    for start in range(0, len(texts), 3):
        rows = ingest(store, user_run(source, texts[start : start + 3], kind), sources)
        for row in rows:
            status = field_of(row, "status")
            if status != "pending":
                raise RuntimeError(f"seeding {source}: {status} {field_of(row, 'reason')}")
            made.append(approve(store, field_of(row, "id"), by=LOCAL_SENDER, sources=sources))
    return made


# --- Sessions stopped at the SDK's client ----------------------------------------------------


@dataclass
class Session:
    options: ClaudeAgentOptions
    prompt: str
    probed: Any = None


@dataclass
class Capture:
    sessions: list[Session] = field(default_factory=list[Session])
    probe: Callable[[ClaudeAgentOptions], Any] | None = None

    def only(self) -> Session:
        assert len(self.sessions) == 1, f"expected one session, got {len(self.sessions)}"
        return self.sessions[0]


async def prompt_text(prompt: str | AsyncIterable[dict[str, Any]]) -> str:
    if isinstance(prompt, str):
        return prompt
    texts: list[str] = []
    async for message in prompt:
        content = message.get("message", {}).get("content")
        texts.append(content if isinstance(content, str) else json.dumps(content))
    return "\n".join(texts)


def system_text(options: ClaudeAgentOptions) -> str:
    """The system prompt's text, read from its file when it is given as one."""
    prompt = options.system_prompt
    if isinstance(prompt, str):
        return prompt
    if isinstance(prompt, Mapping) and prompt.get("type") == "file":
        path = Path(str(prompt.get("path")))
        if not path.is_file():
            raise RuntimeError(f"the system prompt file {path} is gone")
        return path.read_text(encoding="utf-8")
    return json.dumps(prompt)


def stop_sessions(monkeypatch: pytest.MonkeyPatch, home: Path | None = None) -> Capture:
    """Stops every session at `ClaudeSDKClient` and records it; the system prompt is read while
    its file exists (`probed` holds its text unless a `probe` is set). Sets the model key, clears
    AMBIENT_ENV, points HOME at `home`."""
    capture = Capture()

    async def connect(self: ClaudeSDKClient, prompt: Any = None) -> None:
        await asyncio.sleep(0)

    async def query(self: ClaudeSDKClient, prompt: Any, session_id: str = "default") -> None:
        try:
            probed: Any = (
                capture.probe(self.options) if capture.probe else system_text(self.options)
            )
        except Exception as exc:
            probed = exc
        capture.sessions.append(Session(self.options, await prompt_text(prompt), probed))
        raise CLIConnectionError("stopped by the memory acceptance tests")

    monkeypatch.setattr(ClaudeSDKClient, "connect", connect)
    monkeypatch.setattr(ClaudeSDKClient, "query", query)
    monkeypatch.setenv("DATA_AGENT_API_KEY", API_KEY)
    for name in AMBIENT_ENV:
        monkeypatch.delenv(name, raising=False)
    if home is not None:
        home.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("HOME", str(home))
    return capture


def no_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    from data_agent import sandbox

    def run_docker(args: Sequence[str], timeout: float = 0, **_: Any) -> sandbox.Execution:
        return sandbox.Execution(0, "", "", False)

    monkeypatch.setattr(sandbox, "run_docker", run_docker)


def flag_values(args: Sequence[str], name: str) -> list[str]:
    args = list(args)
    return [args[i + 1] for i, arg in enumerate(args[:-1]) if arg == name]


def flag_value(args: Sequence[str], name: str) -> str:
    assert name in args, f"{name} not in the arguments: {list(args)}"
    index = list(args).index(name)
    assert index + 1 < len(args), f"{name} has no value"
    return args[index + 1]


# --- What a session is given about Memory (contract 4) ---------------------------------------


@dataclass(frozen=True)
class MemoryState:
    """The four things one switch decides, read off a session's options."""

    off_variable: str | None  # CLAUDE_CODE_DISABLE_AUTO_MEMORY in the options' env
    directory: str | None  # `autoMemoryDirectory` in the options' settings
    tool_switch: str | None  # DATA_AGENT_MEMORY in the options' env
    section: bool  # the system prompt names mcp__data__remember


def settings_of(options: ClaudeAgentOptions) -> dict[str, Any]:
    raw = options.settings
    if raw is None:
        return {}
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("{"):
            parsed = json.loads(text)
        else:
            parsed = json.loads(Path(text).read_text(encoding="utf-8"))
        assert isinstance(parsed, dict), parsed
        return parsed  # pyright: ignore[reportUnknownVariableType]
    raise RuntimeError(f"settings of an unknown shape: {raw!r}")


def memory_state(options: ClaudeAgentOptions, prompt: str | None = None) -> MemoryState:
    env = dict(options.env)
    directory = settings_of(options).get(AUTO_MEMORY_DIRECTORY)
    text = system_text(options) if prompt is None else prompt
    return MemoryState(
        env.get(AUTO_MEMORY_OFF),
        None if directory is None else str(directory),
        env.get(MEMORY_ENV),
        REMEMBER_TOOL in text,
    )


def session_state(session: Session) -> MemoryState:
    prompt = session.probed if isinstance(session.probed, str) else None
    return memory_state(session.options, prompt)


def assert_memory_off(state: MemoryState) -> None:
    """Off (contract 4, C2): the CLI's variable `1`, the tool switch set empty, no directory, no
    section. Negative checks first, so they are run whatever the feature's state."""
    assert state.directory is None, f"autoMemoryDirectory {state.directory}"
    assert not state.section, "the system prompt has the Memory section"
    assert state.tool_switch in (None, ""), f"{MEMORY_ENV}={state.tool_switch!r}"
    assert state.off_variable == "1", f"{AUTO_MEMORY_OFF}={state.off_variable!r}, not 1"
    assert state.tool_switch == "", f"{MEMORY_ENV} is not set empty: {state.tool_switch!r}"


def assert_memory_on(state: MemoryState, directory: Path, section: bool = False) -> None:
    """On (contract 4): the CLI's variable not `1`, `autoMemoryDirectory` the directory, the tool
    switch `1` (ticket 175's switch); with `section`, the prompt's section too (its text is
    ticket 178's)."""
    assert state.off_variable in (None, ""), f"{AUTO_MEMORY_OFF}={state.off_variable!r}"
    assert state.directory is not None, "no autoMemoryDirectory"
    assert Path(state.directory).resolve() == directory.resolve(), state.directory
    assert state.tool_switch == "1", f"{MEMORY_ENV}={state.tool_switch!r}"
    if section:
        assert state.section, "the system prompt has no Memory section"


def build_query_options(tmp_path: Path, **memory: Any) -> Any:
    """`build_options` for a query on the shop DuckDB, as a run of the product's config builds
    it; `memory` is the new keyword (contract 4), checked to be a parameter first."""
    from data_agent import agent
    from data_agent.agent import ModelSettings, Task
    from data_agent.config import load_effective_config
    from data_agent.run_config import LAYERS_DIR
    from data_agent.run_config import load_config as run_config

    db = build_shop_duckdb(tmp_path / "data" / "shop.duckdb")
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    task = Task(text="How many orders?", type="query", workspace=workspace, duckdb=db)
    config = run_config(load_effective_config([LAYERS_DIR / "full.toml"], {}, {}))
    settings = ModelSettings.from_env({"DATA_AGENT_API_KEY": "unused-" + "Zk3"})
    for name in memory:
        has_parameter(agent.build_options, name)
    return agent.build_options(task, config, settings, [], lambda *_, **__: None, **memory)


def memory_of_version(version: Mapping[str, Any]) -> dict[str, Any]:
    """The `version` event's `memory` (contract 5)."""
    memory = key_of(version, "memory")
    assert isinstance(memory, dict), memory
    assert isinstance(memory.get("enabled"), bool), memory
    return memory  # pyright: ignore[reportUnknownVariableType]


def assert_version_off(version: Mapping[str, Any], reason: str) -> None:
    memory = memory_of_version(version)
    assert memory["enabled"] is False, memory
    assert memory.get("reason") == reason, memory


# --- Events files ----------------------------------------------------------------------------


def read_events(events_dir: Path) -> list[dict[str, Any]]:
    files = sorted(events_dir.glob("*.jsonl"))
    if len(files) != 1:
        raise RuntimeError(f"expected one event file in {events_dir}, found {files}")
    return [json.loads(line) for line in files[0].read_text().splitlines() if line.strip()]


def version_of(events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not events or events[0].get("type") != "version":
        raise RuntimeError(f"the first event is no version event: {events[:1]}")
    return dict(events[0])


# --- `data-agent run` in-process ---------------------------------------------------------------


@dataclass
class Replay:
    run: CliRun
    sessions: list[Session]
    events_dir: Path

    def session(self) -> Session:
        assert len(self.sessions) == 1, (
            f"expected one session, got {len(self.sessions)} (exit {self.run.code!r}): "
            f"{self.run.stderr[-2000:]}"
        )
        return self.sessions[0]

    def version(self) -> dict[str, Any]:
        return version_of(read_events(self.events_dir))


def query_run_args(root: Path, sandbox: str = "docker", *extra: str) -> list[str]:
    """`data-agent run` on a query of the shop DuckDB, its workspace and events under `root`."""
    db = build_shop_duckdb(root / "data" / "shop.duckdb")
    workspace = root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    config = write_file(root / "config" / "run.toml", "")
    return [
        *("--task", "How many orders are there?", "--type", "query"),
        *("--workspace", str(workspace), "--duckdb", str(db)),
        *("--config", str(config), "--events-dir", str(root / "events")),
        *("--sandbox", sandbox),
        *extra,
    ]


def run_in_process(
    root: Path,
    args: Sequence[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> Replay:
    """`data-agent run <args>` with Docker stubbed and the session stopped at the SDK's client."""
    capture = stop_sessions(monkeypatch, root / "home")
    no_docker(monkeypatch)
    run = run_cli(capsys, ["run", *args])
    events_dir = Path(flag_value(args, "--events-dir"))
    return Replay(run, capture.sessions, events_dir)


def replay_run(
    root: Path,
    args: Sequence[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> Replay:
    """A web or IM run started with its own arguments, only `--events-dir` moved under `root`."""
    args = list(args)
    flag_value(args, "--events-dir")
    args[args.index("--events-dir") + 1] = str(root / "events")
    return run_in_process(root, args, capsys, monkeypatch)


STEER_WAIT = 10


class SteeredSession:
    """A CLI session for a steered turn, as tests/test_steer_stdin.py's `FakeClient` plays one:
    it keeps every prompt it is sent (with its uuid), waits until `steers` steering messages
    have been queried, echoes each as the CLI does when the model takes it in, then answers."""

    steers = 1
    last: "SteeredSession | None" = None

    def __init__(self, options: ClaudeAgentOptions) -> None:
        self.options = options
        self.prompts: list[str] = []
        self.uuids: list[str | None] = []
        SteeredSession.last = self

    async def connect(self, prompt: Any = None) -> None:
        await asyncio.sleep(0)

    async def query(self, prompt: Any, session_id: str = "default") -> None:
        if isinstance(prompt, str):
            self.prompts.append(prompt)
            self.uuids.append(None)
            return
        async for message in prompt:
            content = message.get("message", {}).get("content")
            self.prompts.append(content if isinstance(content, str) else json.dumps(content))
            self.uuids.append(message.get("uuid"))

    async def receive_messages(self) -> AsyncIterator[Any]:
        yield SystemMessage(
            subtype="init",
            data={"model": "m", "tools": [], "mcp_servers": [], "session_id": "sess-1"},
        )
        deadline = time.monotonic() + STEER_WAIT
        while len(self.prompts) < 1 + self.steers and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        for prompt, uuid_ in zip(self.prompts[1:], self.uuids[1:], strict=True):
            yield UserMessage(content=prompt, uuid=uuid_)
        yield AssistantMessage(content=[TextBlock(text="There are 3 orders.")], model="m")
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="sess-1",
            usage={"input_tokens": 3, "output_tokens": 7},
            total_cost_usd=0.01,
            result="There are 3 orders.",
        )

    async def receive_response(self) -> AsyncIterator[Any]:
        async for message in self.receive_messages():
            yield message
            if isinstance(message, ResultMessage):
                return

    async def disconnect(self) -> None:
        await asyncio.sleep(0)


def steered_replay(
    root: Path,
    args: Sequence[str],
    steer_lines: Sequence[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Replay, SteeredSession]:
    """A web turn's `data-agent run` replayed in-process with `steer_lines` on its stdin (then
    closed), on a `SteeredSession`: the real steering path (`SteeredTurn.steer` and `absorb`)."""
    from data_agent import agent

    args = list(args)
    flag_value(args, "--events-dir")
    args[args.index("--events-dir") + 1] = str(root / "events")
    read, write = os.pipe()
    os.write(write, "".join(f"{line}\n" for line in steer_lines).encode())
    os.close(write)
    SteeredSession.last = None
    monkeypatch.setattr(SteeredSession, "steers", len(steer_lines))
    monkeypatch.setattr(agent, "ClaudeSDKClient", SteeredSession)
    monkeypatch.setattr(cli, "STDIN_FD", read)
    monkeypatch.setenv("DATA_AGENT_API_KEY", API_KEY)
    for name in AMBIENT_ENV:
        monkeypatch.delenv(name, raising=False)
    (root / "home").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(root / "home"))
    no_docker(monkeypatch)
    try:
        run = run_cli(capsys, ["run", *args])
    finally:
        with suppress(OSError):
            os.close(read)
    session = SteeredSession.last
    assert session is not None, f"no session started (exit {run.code!r}): {run.stderr[-2000:]}"
    return Replay(run, [], root / "events"), session


# --- The web app with a recording `start_run` --------------------------------------------------

WEB_TIMEOUT = 60


@dataclass
class Started:
    args: list[str]
    cwd: Path
    process: "subprocess.Popen[bytes]"


class Recorder:
    """A `start_run` that records each run's arguments and starts the fake memory run
    (tests/fixtures/memory/fake_memory_run.py) with them: it writes the event file of `script`
    (`script_for(args)`, a name in tests/fixtures/memory/), then exits. `gates`: where a run
    waits for its go-ahead when its script asks for one."""

    def __init__(self, gates: Path, script: str = "plain") -> None:
        self.gates = gates
        self.script = script
        self.started: list[Started] = []
        gates.mkdir(parents=True, exist_ok=True)

    def __call__(self, args: Sequence[str], cwd: Path) -> "subprocess.Popen[bytes]":
        process = subprocess.Popen(
            [
                sys.executable,
                str(FAKE_MEMORY_RUN),
                *("--script", str(MEMORY_FIXTURES / f"{self.script}.jsonl")),
                *("--gate-dir", str(self.gates)),
                *args,
            ],
            cwd=cwd,
            stdin=subprocess.PIPE,
        )
        self.started.append(Started(list(args), cwd, process))
        return process

    def only_args(self) -> list[str]:
        assert len(self.started) == 1, f"expected one run, got {len(self.started)}"
        return self.started[0].args

    def release(self) -> None:
        for run in self.started:
            self.gates.joinpath(Path(flag_value(run.args, "--events-dir")).name).touch()

    def wait(self) -> None:
        for run in self.started:
            run.process.wait(timeout=WEB_TIMEOUT)

    def stop(self) -> None:
        """Only the fake runs this test started, by their own process handles."""
        for run in self.started:
            if run.process.poll() is None:
                run.process.terminate()
            run.process.wait(timeout=WEB_TIMEOUT)


@dataclass
class App:
    client: Any
    app: Any
    runs_dir: Path
    recorder: Recorder
    config: Any
    store: Any

    @property
    def conversations(self) -> Any:
        return self.app.state.conversations

    def turn(self, text: str = "How many orders are there?") -> tuple[str, str]:
        """A new conversation and its first turn; (conversation id, run id)."""
        made = self.client.post("/api/conversations", json={})
        assert made.status_code == 201, made.text
        conversation = made.json()["id"]
        sent = self.client.post(f"/api/conversations/{conversation}/messages", json={"text": text})
        assert sent.status_code == 201, f"{sent.status_code} {sent.text}"
        return conversation, sent.json()["run_id"]

    def submit(self, text: str = "How many orders are there?") -> str:
        body = {"task": text, "task_type": "query", "data_source": "shop"}
        sent = self.client.post("/api/runs", json=body)
        assert sent.status_code == 201, f"{sent.status_code} {sent.text}"
        return sent.json()["id"]

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def wait_done(self, timeout: float = WEB_TIMEOUT) -> None:
        """Until the launcher has finished the last run it started (`Launcher.finish`)."""
        launcher = self.conversations.launcher
        wait_until(
            lambda: launcher.current is not None and launcher.current.done,
            timeout,
            "the run to be finished",
        )


def wait_until(
    check: Callable[[], bool], timeout: float, what: str, *, behaviour: bool = False
) -> None:
    """`behaviour`: `check` waits on the product behaviour under test (such as a proposal being
    stored), so a timeout is that behaviour failing and raises `AssertionError`; otherwise it waits
    on the test's own setup, and a timeout raises `RuntimeError`."""
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            message = f"timed out waiting for {what}"
            raise AssertionError(message) if behaviour else RuntimeError(message)
        time.sleep(0.05)


@contextmanager
def web_app(
    root: Path,
    config_path: Path,
    script: str = "plain",
    store_path: Path | None = None,
    **kwargs: Any,
) -> Iterator[App]:
    """`create_app` on `config_path`'s sources (local mode: every request is the org admin),
    the store at `store_path` (default `<runs>/settings.sqlite`), a recording `start_run`."""
    from fastapi.testclient import TestClient

    from data_agent.web.app import create_app
    from data_agent.web.sources import config_sources

    config = load_config([config_path])
    runs_dir = root / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    opened = open_store(store_path or runs_dir / "settings.sqlite", config)
    recorder = Recorder(root / "gates", script)
    app = create_app(
        runs_dir,
        config_sources(config),
        recorder,
        config=config,
        network=False,
        store=opened,
        **kwargs,
    )
    try:
        with TestClient(app) as client:
            yield App(client, app, runs_dir, recorder, config, opened)
    finally:
        recorder.stop()


def memory_dir_of(args: Sequence[str]) -> Path:
    return Path(flag_value(args, MEMORY_DIR_FLAG))


def snapshot_of(args: Sequence[str]) -> str:
    """The MEMORY.md a run is handed (contract 4)."""
    directory = memory_dir_of(args)
    path = directory / MEMORY_FILE
    assert path.is_file(), f"no {MEMORY_FILE} in {directory}"
    return path.read_text(encoding="utf-8")


def inside(path: Path, directory: Path) -> bool:
    return path.resolve().is_relative_to(directory.resolve())


def files_under(directory: Path) -> list[Path]:
    return sorted(p for p in directory.rglob("*") if p.is_file()) if directory.exists() else []


# --- The stand-in Slack (Web API and OpenID provider) -----------------------------------------


class SlackResponse(dict[str, Any]):
    status_code = 200

    @property
    def data(self) -> dict[str, Any]:
        return dict(self)

    def validate(self) -> "SlackResponse":
        return self


class FakeSlack:
    """One Slack workspace: ROOT, ALICE, BOB; Sign in with Slack's OpenID provider."""

    def __init__(self) -> None:
        self.people = {ROOT: TEAM, ALICE: TEAM, BOB: TEAM}
        self.members: dict[str, list[str]] = {SALES: [ALICE, BOB]}
        self.logins: dict[str, tuple[str, str]] = {}

    async def users_info(self, *, user: str, **_: Any) -> SlackResponse:
        team = self.people.get(user)
        if team is None:
            return SlackResponse(ok=False, error="user_not_found")
        info = {"id": user, "team_id": team, "is_admin": False, "is_owner": False}
        return SlackResponse(ok=True, user={**info, "is_primary_owner": False, "deleted": False})

    async def conversations_members(self, *, channel: str, **_: Any) -> SlackResponse:
        if channel not in self.members:
            return SlackResponse(ok=False, error="channel_not_found")
        return SlackResponse(
            ok=True, members=list(self.members[channel]), response_metadata={"next_cursor": ""}
        )

    async def chat_postEphemeral(self, **_: Any) -> SlackResponse:
        return SlackResponse(ok=True, message_ts="1.000001")

    async def chat_postMessage(self, **kwargs: Any) -> SlackResponse:
        return SlackResponse(ok=True, ts="1.000002", channel=kwargs.get("channel"))

    def will_sign_in(self, person: str, team: str = TEAM) -> str:
        code = f"code-{person}-{team}-{len(self.logins)}"
        self.logins[code] = (person, team)
        return code

    async def openid_connect_token(self, **kwargs: Any) -> SlackResponse:
        code = kwargs.get("code")
        if code not in self.logins:
            return SlackResponse(ok=False, error="invalid_code")
        return SlackResponse(
            ok=True,
            access_token=f"{SLACK_ACCESS_TOKEN}:{code}",
            token_type="Bearer",
            id_token="not-a-jwt",
        )

    async def openid_connect_userInfo(self, **kwargs: Any) -> SlackResponse:
        token = str(kwargs.get("token") or "")
        code = token.split(":", 1)[1] if ":" in token else ""
        if code not in self.logins:
            return SlackResponse(ok=False, error="invalid_auth")
        person, team = self.logins[code]
        return SlackResponse(
            {
                "ok": True,
                "sub": person,
                "https://slack.com/user_id": person,
                "https://slack.com/team_id": team,
                "email": f"{person.lower()}@acme.example",
                "email_verified": True,
                "name": person,
                "https://slack.com/team_name": "Acme",
                "https://slack.com/team_domain": "acme",
            }
        )


SLACK_METHODS = (
    "users_info",
    "conversations_members",
    "chat_postEphemeral",
    "chat_postMessage",
    "openid_connect_token",
    "openid_connect_userInfo",
)


def patch_async_web_client(monkeypatch: pytest.MonkeyPatch, slack: FakeSlack) -> None:
    from slack_sdk import WebClient
    from slack_sdk.web.async_client import AsyncWebClient

    for method in SLACK_METHODS:
        fake = getattr(slack, method)

        def with_token(client: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
            token = getattr(client, "token", None)
            return {**kwargs, "token": token} if token and not kwargs.get("token") else kwargs

        async def async_call(self: Any, *args: Any, _fake: Any = fake, **kwargs: Any) -> Any:
            return await _fake(**with_token(self, kwargs))

        def sync_call(self: Any, *args: Any, _fake: Any = fake, **kwargs: Any) -> Any:
            return asyncio.run(_fake(**with_token(self, kwargs)))

        monkeypatch.setattr(AsyncWebClient, method, async_call)
        monkeypatch.setattr(WebClient, method, sync_call)


def cloud_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SESSION_KEY_ENV, SESSION_KEY)
    monkeypatch.setenv(OIDC_CLIENT_ID_ENV, OIDC_CLIENT_ID)
    monkeypatch.setenv(OIDC_CLIENT_SECRET_ENV, OIDC_CLIENT_SECRET)
    monkeypatch.setenv(SLACK_BOT_TOKEN_ENV, SLACK_BOT_TOKEN)
    monkeypatch.setenv(SLACK_APP_TOKEN_ENV, SLACK_APP_TOKEN)


def cloud_config_text(extra: str = "") -> str:
    """A cloud deployment with one Slack workspace (Sign in with Slack) and ROOT the org admin."""
    return (
        '[server]\nmode = "cloud"\n'
        f'public_url = "{PUBLIC_URL}"\n'
        f'org_admins = ["{platform_user(ROOT)}"]\n\n'
        f'[im.slack]\nteam_id = "{TEAM}"\n'
        f'bot_token_env = "{SLACK_BOT_TOKEN_ENV}"\n'
        f'app_token_env = "{SLACK_APP_TOKEN_ENV}"\n'
        f'allowed_users = ["{ALICE}", "{BOB}", "{ROOT}"]\n\n' + extra
    )


COOKIE = "data_agent_session"
LOGIN = "/auth/slack/login"
CALLBACK = "/auth/slack/callback"
REDIRECTS = (302, 303, 307)


def https_client(app: Any) -> Any:
    from fastapi.testclient import TestClient

    return TestClient(app, base_url="https://testserver")


def signed_in(client: Any, slack: FakeSlack, person: str) -> None:
    """Sign in with Slack through the app's own routes."""
    response = client.get(LOGIN, follow_redirects=False)
    if response.status_code not in REDIRECTS:
        raise RuntimeError(f"{LOGIN}: {response.status_code} {response.text}")
    query = parse_qs(urlparse(response.headers["location"]).query)
    state = query["state"][0]
    code = slack.will_sign_in(person)
    done = client.get(CALLBACK, params={"code": code, "state": state}, follow_redirects=False)
    if done.status_code not in (200, *REDIRECTS) or not client.cookies.get(COOKIE):
        raise RuntimeError(f"sign-in of {person}: {done.status_code} {done.text}")


# --- `data-agent web` in-process -----------------------------------------------------------------


@dataclass
class Served:
    code: int | str | None
    stderr: str
    app: Any
    uvicorn: dict[str, Any] | None
    recorder: Recorder


@contextmanager
def served(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: Sequence[str],
    script: str = "plain",
) -> Iterator[Served]:
    """`data-agent web --runs-dir <root>/runs <argv>`: the real `create_app` with a recording
    `start_run`; `uvicorn.run` records its call; the IM service starts no platform."""
    import uvicorn

    from data_agent.im import service
    from data_agent.web import app as web_module

    runs = root / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    real = web_module.create_app
    signature = inspect.signature(real)
    recorder = Recorder(root / "gates", script)
    built: dict[str, Any] = {}

    def create_app(*args: Any, **kwargs: Any) -> Any:
        bound = signature.bind(*args, **kwargs)
        bound.arguments["start_run"] = recorder
        built["app"] = real(*bound.args, **bound.kwargs)
        return built["app"]

    def run(app: Any, **kwargs: Any) -> None:
        built["uvicorn"] = kwargs

    def start(app: Any, configs: Any) -> None:
        pass

    capsys.readouterr()
    with monkeypatch.context() as patch:
        patch.setattr(web_module, "create_app", create_app)
        patch.setattr(uvicorn, "run", run)
        patch.setattr(service, "start", start)
        try:
            cli.main(["web", "--runs-dir", str(runs), *argv])
        except SystemExit as exc:
            code = exc.code
        else:
            code = None
    err = capsys.readouterr().err
    try:
        yield Served(code, err, built.get("app"), built.get("uvicorn"), recorder)
    finally:
        recorder.stop()


# --- IM (the platform in memory) -----------------------------------------------------------------


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@dataclass
class Shown:
    id: str
    chat_id: str
    thread_id: str | None
    text: str
    buttons: tuple[Any, ...]
    private_to: str | None = None


class FakePlatform:
    """A chat platform in memory (settings_support.py's): what the bot sends is recorded."""

    def __init__(self, name: str = "slack") -> None:
        from data_agent.im.platform import Capabilities, Limits

        self.name = name
        self.workspace_id = {"slack": TEAM, "telegram": TELEGRAM_BOT, "discord": DISCORD_GUILD}[
            name
        ]
        self.capabilities = Capabilities(edit=True, buttons=True, typing=False)
        self.limits = Limits(max_chars=3000, edit_interval=1.5)
        self.shown: list[Shown] = []
        self.on_message: Any = None
        self.on_press: Any = None

    async def start(self, on_message: Any, on_press: Any) -> None:
        self.on_message = on_message
        self.on_press = on_press

    async def stop(self) -> None:
        self.on_message = None
        self.on_press = None

    async def send(self, chat_id: str, thread_id: str | None, message: Any) -> str:
        shown = Shown(f"m{len(self.shown) + 1}", chat_id, thread_id, message.text, message.buttons)
        self.shown.append(shown)
        return shown.id

    async def send_private(
        self, chat_id: str, thread_id: str | None, user_id: str, message: Any
    ) -> str:
        shown = Shown(
            f"p{len(self.shown) + 1}", chat_id, thread_id, message.text, message.buttons, user_id
        )
        self.shown.append(shown)
        return shown.id

    async def edit(self, chat_id: str, message_id: str, message: Any) -> None:
        shown = next((s for s in self.shown if s.id == message_id), None)
        if shown is None or shown.chat_id != chat_id:
            raise RuntimeError(f"edit of a message the bot never sent: {chat_id} {message_id}")
        shown.text = message.text
        shown.buttons = message.buttons

    async def typing(self, chat_id: str, thread_id: str | None) -> None:
        pass

    async def deliver(self, message: Any) -> None:
        if self.on_message is None:
            raise RuntimeError("the adapter has not started the platform")
        await self.on_message(message)


def incoming(
    text: str,
    *,
    person: str = ALICE,
    chat: str = SALES,
    thread: str | None = "T1",
    platform: str = "slack",
    workspace_id: str = TEAM,
) -> Any:
    from data_agent.im.platform import Incoming

    return Incoming(
        platform=platform,
        chat_id=chat,
        thread_id=thread,
        user_id=person,
        direct=False,
        mentioned=True,
        text=text,
        workspace_id=workspace_id,
    )


async def start_bot(
    runs_path: Path, platform: FakePlatform, conversations: Any, allowed: Iterable[str], **kw: Any
) -> Any:
    """The IM adapter on the fake platform, started, with the real conversations given."""
    from data_agent.im.adapter import Adapter
    from data_agent.web.runs import RunsDir

    adapter = Adapter(platform, conversations, RunsDir(runs_path), allowed, FakeClock(), **kw)
    await adapter.start()
    return adapter


# --- The evaluation entries (product_config_support.py's drivers) ------------------------------

DBT_TASK = "Add a dbt model named customer_ltv with one row per customer."
LSB_TASK = "List the three customers with the most orders."
LSB_URL_ENV = "LSB_DATABASE_URL"
JAFFLE_CASE = "b1_monthly_revenue"
PG_URL_ENV = "DA_TEST_JAFFLE_URL"
# One case per entry: the layer each evaluation runs (product_config_support.py SNAPSHOT_CASES).
ENTRY_CASES = (
    ("data-eng-bench", "full"),
    ("livesqlbench", "full"),
    ("dab", "no-context"),
    ("jaffle", "full"),
)


@dataclass
class EntryRun:
    session: Session
    version: dict[str, Any]


def harbor_command_args(command: str) -> list[str]:
    words = shlex.split(command)
    starts = [i for i, word in enumerate(words) if word.endswith("/bin/data-agent")]
    if not starts:
        raise RuntimeError(f"no data-agent command in {command!r}")
    start = starts[0] + 1
    end = words.index("2>&1", start)
    return words[start + 1 : end]


def profile_path(value: str) -> str:
    if Path(value).exists() or "/" not in value:
        return value
    parts = PurePosixPath(value).parts
    if "profiles" not in parts:
        raise RuntimeError(f"a --config path outside profiles/: {value}")
    at_index = len(parts) - 1 - parts[::-1].index("profiles")
    return str(REPO_ROOT / "evals" / Path(*parts[at_index:]))


def substitute(args: list[str], values: Mapping[str, str]) -> list[str]:
    out = list(args)
    for i, arg in enumerate(out[:-1]):
        if arg in values:
            out[i + 1] = values[arg]
        elif arg == "--config":
            out[i + 1] = profile_path(out[i + 1])
    return out


def harbor_agent(root: Path, layer: str, benchmark: str) -> Any:
    from evals.harbor_agent import DataAgent

    logs = root / "logs" / "agent"
    logs.mkdir(parents=True)
    kwargs: dict[str, Any] = {"run_config": layer}
    if benchmark == "livesqlbench":
        kwargs["benchmark"] = "livesqlbench"
    return DataAgent(
        logs_dir=logs,
        model_name="deepseek/deepseek-flash",
        environment_logs_dir=PurePosixPath(logs),
        extra_env={"DATA_AGENT_API_KEY": API_KEY},
        **kwargs,
    )


def run_entry_cli(capsys: pytest.CaptureFixture[str], args: list[str], capture: Capture) -> None:
    run = run_cli(capsys, ["run", *args])
    if not capture.sessions:
        raise RuntimeError(f"no session (exit {run.code!r}): {run.stderr[-3000:]}")


def dictionary_from_duckdb(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    from data_agent import agent, context_tools
    from data_agent.gateway import DuckDBGateway

    shop = build_shop_duckdb(root / "dictionary-shop.duckdb")
    real = context_tools.build_interruptible

    def build(_: Any) -> Any:
        return real(context_tools.DictionaryBuild(DuckDBGateway(shop)))

    monkeypatch.setattr(context_tools, "build_interruptible", build)
    monkeypatch.setattr(agent, "build_interruptible", build, raising=False)


def harbor_entry(
    root: Path, layer: str, capsys: pytest.CaptureFixture[str], capture: Capture
) -> EntryRun:
    agent = harbor_agent(root, layer, "data-eng-bench")
    args = harbor_command_args(agent._run_command(DBT_TASK))  # pyright: ignore[reportPrivateUsage]
    project, db = make_dbt_workspace(root / "trial")
    events_dir = root / "events"
    args = substitute(
        args, {"--workspace": str(project), "--duckdb": str(db), "--events-dir": str(events_dir)}
    )
    run_entry_cli(capsys, args, capture)
    return EntryRun(capture.only(), version_of(read_events(events_dir)))


def livesqlbench_entry(
    root: Path,
    layer: str,
    capsys: pytest.CaptureFixture[str],
    capture: Capture,
    monkeypatch: pytest.MonkeyPatch,
) -> EntryRun:
    dictionary_from_duckdb(monkeypatch, root)
    monkeypatch.setenv(LSB_URL_ENV, PG_URL)
    agent = harbor_agent(root, layer, "livesqlbench")
    args = harbor_command_args(agent._run_command(LSB_TASK))  # pyright: ignore[reportPrivateUsage]
    workspace_dir = root / "app"
    workspace_dir.mkdir()
    events_dir = root / "events"
    args = substitute(args, {"--workspace": str(workspace_dir), "--events-dir": str(events_dir)})
    run_entry_cli(capsys, args, capture)
    return EntryRun(capture.only(), version_of(read_events(events_dir)))


def make_dab(root: Path) -> Path:
    shutil.copytree(FAKE_DAB, root)
    dataset = root / "query_toyset"
    (dataset / "query_dataset").mkdir(parents=True)
    with sqlite3.connect(dataset / "query_dataset" / "prices.db") as conn:
        conn.execute("CREATE TABLE prices (ticker TEXT, close REAL)")
        conn.executemany("INSERT INTO prices VALUES (?, ?)", [("T001", 1.0), ("T002", 2.0)])
    (dataset / "dump").mkdir()
    (dataset / "dump" / "articles.bson").write_bytes(b"x" * 10)
    clients = {
        "prices_db": {"db_type": "sqlite", "db_path": "query_dataset/prices.db"},
        "articles_db": {"db_type": "mongo", "db_name": "articles", "dump_folder": "dump"},
    }
    (dataset / "db_config.yaml").write_text(json.dumps({"db_clients": clients}))
    (dataset / "db_description.txt").write_text("prices_db holds daily closes.\n")
    query = dataset / "query1"
    query.mkdir()
    (query / "query.json").write_text(json.dumps("Which ticker closed highest?"))
    (query / "ground_truth.csv").write_text("T002")
    (query / "validate.py").write_text("GT = 'T002'\n")
    return root


def dab_entry(
    root: Path,
    layer: str,
    capsys: pytest.CaptureFixture[str],
    capture: Capture,
    monkeypatch: pytest.MonkeyPatch,
) -> EntryRun:
    from evals import __main__ as evals_main

    no_docker(monkeypatch)
    dab_root = make_dab(root / "dab")
    out = root / "out"
    argv = ["dab", "--dab-root", str(dab_root), "--dataset", "toyset", "--query", "1"]
    argv += ["--runs", "1", "--config", layer, "--out", str(out), "--no-hints"]
    capsys.readouterr()
    code = evals_main.main(argv)
    if not capture.sessions:
        raise RuntimeError(f"no session (exit {code!r}): {capsys.readouterr().err[-3000:]}")
    [events_file] = sorted(out.rglob("events.jsonl"))
    events = [json.loads(line) for line in events_file.read_text().splitlines() if line.strip()]
    return EntryRun(capture.only(), version_of(events))


class JaffleStopped(Exception):
    """Raised in place of the jaffle case's `data-agent run` process, once its command is read."""


@contextmanager
def environment(monkeypatch: pytest.MonkeyPatch, env: Mapping[str, str]) -> Iterator[None]:
    with monkeypatch.context() as scoped:
        for name in list(os.environ):
            if name not in env:
                scoped.delenv(name)
        for name, value in env.items():
            scoped.setenv(name, value)
        yield


def jaffle_entry(
    root: Path,
    layer: str,
    capsys: pytest.CaptureFixture[str],
    capture: Capture,
    monkeypatch: pytest.MonkeyPatch,
) -> EntryRun:
    from evals import __main__ as evals_main
    from evals import jaffle

    no_docker(monkeypatch)
    dictionary_from_duckdb(monkeypatch, root)
    monkeypatch.setenv(PG_URL_ENV, PG_URL)
    project = root / "jaffle_project"
    shutil.copytree(DBT_SHOP, project)
    monkeypatch.setattr(jaffle, "clone_project", lambda cases, dest: project)
    monkeypatch.setattr(jaffle, "reset_schemas", lambda url: None)
    monkeypatch.setattr(jaffle, "dbt", lambda workspace, env, *args: None)
    started: list[tuple[list[str], dict[str, str]]] = []

    def run(command: Sequence[str], env: Mapping[str, str] | None = None, **_: Any) -> Any:
        started.append(([str(word) for word in command], dict(env or os.environ)))
        raise JaffleStopped

    monkeypatch.setattr(
        jaffle,
        "subprocess",
        SimpleNamespace(
            run=run,
            TimeoutExpired=subprocess.TimeoutExpired,
            CalledProcessError=subprocess.CalledProcessError,
        ),
    )
    out = root / "out"
    argv = ["jaffle", "--postgres-env", PG_URL_ENV, "--out", str(out), "--config", layer]
    argv += ["--case", JAFFLE_CASE]
    with suppress(JaffleStopped):
        evals_main.main(argv)
    if len(started) != 1:
        raise RuntimeError(f"expected one data-agent process, got {len(started)}")
    command, env = started[0]
    args = substitute(command[2:], {})
    with environment(monkeypatch, env):
        run_entry_cli(capsys, args, capture)
    events_dir = Path(flag_value(args, "--events-dir"))
    return EntryRun(capture.only(), version_of(read_events(events_dir)))


def drive_entry(
    entry: str,
    layer: str,
    root: Path,
    capsys: pytest.CaptureFixture[str],
    capture: Capture,
    monkeypatch: pytest.MonkeyPatch,
) -> EntryRun:
    """Runs one evaluation entry to its stopped session, from `root/cwd`."""
    cwd = root / "cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(cwd)
    if entry == "data-eng-bench":
        return harbor_entry(root, layer, capsys, capture)
    if entry == "livesqlbench":
        return livesqlbench_entry(root, layer, capsys, capture, monkeypatch)
    if entry == "dab":
        return dab_entry(root, layer, capsys, capture, monkeypatch)
    if entry != "jaffle":
        raise RuntimeError(f"no entry {entry}")
    return jaffle_entry(root, layer, capsys, capture, monkeypatch)
