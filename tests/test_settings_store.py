"""The settings store (ticket 158, data_agent.settings.store): migrations, seeding once, the
change history of a secret, concurrent writers, the session index. What
tests/acceptance/test_settings_seed.py and test_settings_resolve.py pin is not repeated."""

import sqlite3
import threading
from pathlib import Path

import pytest

from data_agent.config import EffectiveConfig, load_effective_config
from data_agent.settings import store as store_module
from data_agent.settings.resolve import Pinned, Where, resolve
from data_agent.settings.store import (
    MIGRATIONS,
    ORG,
    SCHEMA_VERSION,
    SEED_USER,
    RunEntry,
    SettingsError,
    StoreError,
    open_store,
    parse_scope,
    read_store,
)

BY = "slack:U0ROOT001"
CHANNEL = "channel:slack:T1:C1"
WORKSPACE = "workspace:slack:T1"
TABLES_V1 = {"organizations", "workspaces", "overrides", "changes"}
TABLES_V2 = TABLES_V1 | {"sessions", "session_runs"}
TABLES_V5 = TABLES_V2 | {"memories", "memory_proposals"}


def config_of(tmp_path: Path, text: str = "") -> EffectiveConfig:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return load_effective_config([path], {}, {})


def tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as con:
        rows = con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row[0] for row in rows} - {"sqlite_sequence"}


def user_version(path: Path) -> int:
    with sqlite3.connect(path) as con:
        return int(con.execute("PRAGMA user_version").fetchone()[0])


# --- Migrations -----------------------------------------------------------------------------------


def test_a_new_file_is_made_at_the_current_version_with_every_table(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    store = open_store(db, config_of(tmp_path))
    assert store.version() == SCHEMA_VERSION == user_version(db)
    assert tables(db) == TABLES_V5
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT id FROM organizations").fetchall() == [(ORG,)]


def test_an_empty_sqlite_file_is_made_a_store(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    sqlite3.connect(db).close()
    assert db.is_file() and user_version(db) == 0
    open_store(db, config_of(tmp_path, '[limits]\neffort = "high"\n'))
    assert tables(db) == TABLES_V5
    assert read_store(db).get(ORG, "limits.effort") == "high"


def test_each_migration_step_upgrades_an_older_file_and_keeps_its_rows(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    config = config_of(tmp_path)
    old = open_store(db, config, version=1)
    assert tables(db) == TABLES_V1 and user_version(db) == 1
    old.set(CHANNEL, "limits.effort", "high", by=BY)
    upgraded = open_store(db, config)
    assert tables(db) == TABLES_V5 and user_version(db) == SCHEMA_VERSION
    assert upgraded.get(CHANNEL, "limits.effort") == "high"
    assert [c.after for c in upgraded.history(CHANNEL)] == ["high"]
    # A later open changes nothing.
    open_store(db, config)
    assert upgraded.overrides(CHANNEL) == {"limits.effort": "high"}


def test_a_failed_migration_leaves_the_file_at_its_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "settings.sqlite"
    config = config_of(tmp_path)
    open_store(db, config, version=1)
    broken = {**MIGRATIONS, 2: (*MIGRATIONS[2], "CREATE TABLE sessions (x TEXT)")}
    monkeypatch.setattr(store_module, "MIGRATIONS", broken)
    with pytest.raises(StoreError):
        open_store(db, config)
    assert user_version(db) == 1 and tables(db) == TABLES_V1


def test_a_file_newer_than_the_code_is_refused(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    open_store(db, config_of(tmp_path))
    with sqlite3.connect(db) as con:
        con.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(StoreError, match="newer"):
        open_store(db, config_of(tmp_path))
    with pytest.raises(StoreError):
        read_store(db)


def test_a_file_that_is_no_sqlite_is_refused(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    db.write_text("not a database " * 100)
    with pytest.raises(StoreError, match="not a settings store"):
        open_store(db, config_of(tmp_path))


def test_reading_a_store_never_makes_upgrades_or_writes_it(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    with pytest.raises(StoreError):
        read_store(db)
    assert not db.exists()
    open_store(db, config_of(tmp_path), version=1)
    reader = read_store(db)
    assert reader.version() == 1
    with pytest.raises(StoreError, match="read-only"):
        reader.set(ORG, "limits.effort", "high", by=BY)
    assert user_version(db) == 1


# --- Seeding --------------------------------------------------------------------------------------


def test_the_org_layer_is_seeded_once_with_the_files_settings_keys_only(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    first = config_of(
        tmp_path,
        '[limits]\neffort = "high"\n\n[server]\nport = 9000\n\n[policy]\nnetwork = false\n\n'
        '[skills]\ndisabled = ["data-agent:dbt-write"]\n',
    )
    store = open_store(db, first)
    # The files' settings keys, no code default, no deployment key, no locked key.
    assert store.overrides(ORG) == {
        "limits.effort": "high",
        "skills.disabled": ["data-agent:dbt-write"],
    }
    assert {c.user for c in store.history(ORG)} == {SEED_USER}

    again = open_store(db, config_of(tmp_path, '[limits]\neffort = "low"\nmax_turns.query = 3\n'))
    assert again.overrides(ORG) == store.overrides(ORG)
    assert len(again.history(ORG)) == 2


# --- Writes ---------------------------------------------------------------------------------------


def test_a_value_is_typed_as_the_schema_types_it(tmp_path: Path) -> None:
    store = open_store(tmp_path / "s.sqlite", config_of(tmp_path))
    store.set(ORG, "limits.max_budget_usd", 2, by=BY)
    assert store.get(ORG, "limits.max_budget_usd") == 2.0
    assert isinstance(store.get(ORG, "limits.max_budget_usd"), float)
    for key, value in [
        ("limits.max_turns.query", "many"),
        ("limits.max_turns.query", 0),
        ("sandbox.network", "yes"),
        ("skills.dirs", ["relative/dir"]),
        ("roles.main", 3),
    ]:
        with pytest.raises(SettingsError) as refused:
            store.set(ORG, key, value, by=BY)
        assert refused.value.key == key
    assert store.overrides(ORG) == {"limits.max_budget_usd": 2.0}


def test_a_plaintext_secret_is_refused_and_a_reference_needs_its_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = open_store(tmp_path / "s.sqlite", config_of(tmp_path))
    key = "mcp.servers.gh.env.DATA_AGENT_MCP_GH_TOKEN"
    with pytest.raises(SettingsError, match="plaintext secret"):
        store.set(ORG, key, "ghp-written-out", by=BY)
    monkeypatch.delenv("DATA_AGENT_MCP_GH_TOKEN", raising=False)
    with pytest.raises(SettingsError, match="not set"):
        store.set(ORG, key, "${DATA_AGENT_MCP_GH_TOKEN}", by=BY)
    monkeypatch.setenv("DATA_AGENT_MCP_GH_TOKEN", "x")
    store.set(ORG, key, "${DATA_AGENT_MCP_GH_TOKEN}", by=BY)
    assert store.get(ORG, key) == "${DATA_AGENT_MCP_GH_TOKEN}"


def test_a_secret_is_recorded_only_as_changed_in_every_column(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATA_AGENT_MCP_ACME_KEY", "x")
    db = tmp_path / "s.sqlite"
    store = open_store(db, config_of(tmp_path))
    key = "mcp.servers.acme.headers.X-Api-Key"
    store.set(ORG, key, "${DATA_AGENT_MCP_ACME_KEY}", by=BY)
    store.unset(ORG, key, by=BY)
    changes = store.history(ORG)
    assert [(c.secret, c.before, c.after) for c in changes] == [(True, None, None)] * 2
    with sqlite3.connect(db) as con:
        rows = con.execute("SELECT before, after FROM changes").fetchall()
    assert rows == [(None, None), (None, None)]


def test_unsetting_takes_the_override_away_and_is_recorded(tmp_path: Path) -> None:
    store = open_store(tmp_path / "s.sqlite", config_of(tmp_path))
    store.set(CHANNEL, "limits.effort", "high", by=BY)
    store.unset(CHANNEL, "limits.effort", by=BY)
    # Unsetting what is not set records nothing.
    store.unset(CHANNEL, "limits.effort", by=BY)
    assert store.get(CHANNEL, "limits.effort") is None
    assert [(c.before, c.after) for c in store.history(CHANNEL)] == [(None, "high"), ("high", None)]


def test_every_override_carries_its_workspace(tmp_path: Path) -> None:
    db = tmp_path / "s.sqlite"
    store = open_store(db, config_of(tmp_path))
    store.set(CHANNEL, "limits.effort", "high", by=BY)
    store.set("user:slack:U1", "limits.effort", "low", by=BY)
    with sqlite3.connect(db) as con:
        rows = dict(con.execute("SELECT scope, workspace FROM overrides").fetchall())
        workspaces = con.execute("SELECT id, platform FROM workspaces").fetchall()
    assert rows == {CHANNEL: WORKSPACE, "user:slack:U1": None}
    assert workspaces == [(WORKSPACE, "slack")]


@pytest.mark.parametrize(
    "scope", ["", "team", "workspace:slack", "channel:slack:T1", "user::U1", "org:x"]
)
def test_a_scope_id_that_names_no_scope_is_refused(tmp_path: Path, scope: str) -> None:
    store = open_store(tmp_path / "s.sqlite", config_of(tmp_path))
    with pytest.raises(SettingsError, match="a scope is"):
        store.set(scope, "limits.effort", "high", by=BY)
    with pytest.raises(SettingsError):
        parse_scope(scope)


def test_concurrent_writers_lose_no_write(tmp_path: Path) -> None:
    """Writers on their own connections, as the web server's threads are: every write and every
    change record is there, and each key's last value is a value written."""
    db = tmp_path / "s.sqlite"
    config = config_of(tmp_path)
    open_store(db, config)
    writers, writes = 8, 25
    errors: list[BaseException] = []
    start = threading.Barrier(writers)

    def write(n: int) -> None:
        store = open_store(db, config)
        start.wait()
        try:
            for i in range(writes):
                store.set(f"channel:slack:T1:C{n}", "limits.max_turns.query", i + 1, by=BY)
                store.set(ORG, "limits.max_turns.dbt", n * 100 + i + 1, by=BY)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(writers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    store = read_store(db)
    for n in range(writers):
        assert store.get(f"channel:slack:T1:C{n}", "limits.max_turns.query") == writes
        assert len(store.history(f"channel:slack:T1:C{n}")) == writes
    org = store.history(ORG)
    assert len(org) == writers * writes
    # Each change's `before` is the value the change before it wrote: no write was lost between.
    assert [c.before for c in org[1:]] == [c.after for c in org[:-1]]


# --- The session index ----------------------------------------------------------------------------


def test_a_session_keeps_its_scope_runs_and_pinned_settings(tmp_path: Path) -> None:
    config = config_of(tmp_path)
    store = open_store(tmp_path / "s.sqlite", config)
    store.set(CHANNEL, "instructions.text", "OLD", by=BY)
    pinned = resolve(config, store, Where(channel=CHANNEL)).pin()
    store.record_session(
        "slack:C1:1.0", scope=CHANNEL, workspace=WORKSPACE, owner=BY, pinned=pinned.to_json()
    )
    store.add_session_run("slack:C1:1.0", "run-1")
    store.add_session_run("slack:C1:1.0", "run-2")
    # Recorded again (a later turn): it keeps what it started with.
    store.record_session("slack:C1:1.0", scope="user:slack:U2", pinned=None)
    session = store.session("slack:C1:1.0")
    assert session is not None
    assert (session.scope, session.workspace, session.owner) == (CHANNEL, WORKSPACE, BY)
    assert session.runs == ("run-1", "run-2")
    assert store.session_of_run("run-2") == session
    assert store.session_of_run("run-3") is None

    store.set(CHANNEL, "instructions.text", "NEW", by=BY)
    kept = Pinned.from_json(session.pinned)
    again = resolve(config, store, Where(channel=CHANNEL), pinned=kept)
    assert again.value("instructions.text") == "OLD"
    with pytest.raises(StoreError):
        store.add_session_run("slack:C9:9.0", "run-9")


# --- The session index and the change records, as ticket 161 writes and reads them ----------------

USER = "user:slack:U2"


def test_version_3_adds_a_thread_s_overrides_and_keeps_its_sessions(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    config = config_of(tmp_path)
    old = open_store(db, config, version=2)
    old.record_session("slack:C1:1.0", scope=CHANNEL, workspace=WORKSPACE)
    old.add_session_run("slack:C1:1.0", "run-1")
    upgraded = open_store(db, config)
    assert user_version(db) == SCHEMA_VERSION >= 3
    session = upgraded.session("slack:C1:1.0")
    assert session is not None
    assert (session.runs, dict(session.overrides)) == (("run-1",), {})


def test_saving_a_thread_replaces_its_pin_and_overrides_and_keeps_its_runs(tmp_path: Path) -> None:
    store = open_store(tmp_path / "s.sqlite", config_of(tmp_path))
    thread = "slack:C1:1.0"
    store.save_thread(
        thread, scope=CHANNEL, workspace=WORKSPACE, overrides={"limits.effort": "high"}
    )
    store.record_run("run-1", thread=thread, channel=CHANNEL, owner=None, workspace=WORKSPACE)
    store.save_thread(
        thread,
        scope=CHANNEL,
        workspace=WORKSPACE,
        pinned=[[["instructions", "text"], "OLD", "channel"]],
        overrides={"chat.mcp": ["acme"]},
    )
    session = store.session(thread)
    assert session is not None
    assert dict(session.overrides) == {"chat.mcp": ["acme"]}
    assert session.pinned == [[["instructions", "text"], "OLD", "channel"]]
    assert session.runs == ("run-1",)
    # `/new`: nothing pinned, no overrides.
    store.save_thread(thread, scope=CHANNEL, workspace=WORKSPACE)
    again = store.session(thread)
    assert again is not None and again.pinned is None and dict(again.overrides) == {}
    with pytest.raises(SettingsError):
        store.save_thread(thread, scope="channel:slack:T1")


def test_a_run_s_entry_names_its_channel_or_its_owner(tmp_path: Path) -> None:
    store = open_store(tmp_path / "s.sqlite", config_of(tmp_path))
    store.record_run("run-1", thread="slack:C1:1.0", channel=CHANNEL, owner=None)
    store.record_run("run-2", thread="slack:C1:1.0", channel=CHANNEL, owner=None)
    store.record_run("run-3", thread="slack:D1:", channel=None, owner=USER, workspace=WORKSPACE)
    first, second, direct = (store.run_entry(f"run-{n}") for n in (1, 2, 3))
    assert first is not None and second is not None and direct is not None
    assert (first.thread, first.channel, first.owner) == ("slack:C1:1.0", CHANNEL, None)
    assert second == first
    assert (direct.thread, direct.channel, direct.owner) == ("slack:D1:", None, USER)
    assert store.run_entry("run-9") is None
    session = store.session("slack:D1:")
    assert session is not None and session.scope == USER and session.workspace == WORKSPACE


def test_the_changes_after_one_are_read_in_order_by_scope_prefix(tmp_path: Path) -> None:
    store = open_store(tmp_path / "s.sqlite", config_of(tmp_path, '[limits]\neffort = "low"\n'))
    # The seed's change is there already.
    start = store.last_change()
    assert start == 1
    store.set(CHANNEL, "instructions.text", "A", by=BY)
    store.set(WORKSPACE, "limits.effort", "high", by=BY)
    store.set("channel:slack:T2:C2", "limits.effort", "high", by=BY)
    store.set(CHANNEL, "instructions.text", None, by=BY)
    every = store.changes_after(start)
    assert [change.scope for _, change in every] == [
        CHANNEL,
        WORKSPACE,
        "channel:slack:T2:C2",
        CHANNEL,
    ]
    mine = store.changes_after(start, "channel:slack:T1:")
    assert [(change.before, change.after) for _, change in mine] == [(None, "A"), ("A", None)]
    assert store.changes_after(mine[-1][0], "channel:slack:T1:") == []
    assert store.last_change() == every[-1][0]


def indexes(path: Path, table: str) -> dict[str, list[str]]:
    with sqlite3.connect(path) as con:
        names = [row[1] for row in con.execute(f"PRAGMA index_list({table})")]
        return {
            name: [row[2] for row in con.execute(f"PRAGMA index_info({name})")] for name in names
        }


def test_version_4_indexes_a_thread_s_runs_and_keeps_them(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    config = config_of(tmp_path)
    old = open_store(db, config, version=3)
    old.record_run("run-1", thread="slack:C1:1.0", channel=CHANNEL, owner=None)
    assert ["thread"] not in indexes(db, "session_runs").values()
    upgraded = open_store(db, config)
    assert user_version(db) == SCHEMA_VERSION >= 4
    assert ["thread"] in indexes(db, "session_runs").values()
    session = upgraded.session("slack:C1:1.0")
    assert session is not None and session.runs == ("run-1",)
    assert upgraded.run_entries(["run-1"]) == {"run-1": upgraded.run_entry("run-1")}


def test_the_entries_of_many_runs_are_each_run_s_entry(tmp_path: Path) -> None:
    store = open_store(tmp_path / "s.sqlite", config_of(tmp_path))
    store.record_run("run-1", thread="slack:C1:1.0", channel=CHANNEL, owner=None)
    store.record_run("run-2", thread="slack:C1:1.0", channel=CHANNEL, owner=None)
    store.record_run("run-3", thread="slack:D1:", channel=None, owner=USER, workspace=WORKSPACE)
    store.record_run("run-4", thread="web:run-4:", channel=None, owner=None)
    # More ids than one statement takes parameters (sqlite's limit), unknown ones among them.
    ids = ["run-1", "run-2", "run-3", "run-4", "run-9"] + [f"old-{n}" for n in range(40_000)]
    entries = store.run_entries(ids)
    assert entries == {run_id: store.run_entry(run_id) for run_id in ids}
    assert entries["run-3"] is not None and entries["run-3"].owner == USER
    assert entries["run-9"] is None
    assert store.run_entries([]) == {}


def test_the_entries_of_many_runs_take_one_read_and_no_thread_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = open_store(tmp_path / "s.sqlite", config_of(tmp_path))
    for n in range(50):
        store.record_run(f"run-{n}", thread=f"slack:C1:{n}.0", channel=CHANNEL, owner=None)
    statements: list[str] = []
    connect = store.connect

    def traced() -> sqlite3.Connection:
        con = connect()
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(store, "connect", traced)
    store.run_entries([f"run-{n}" for n in range(50)])
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1, selects
    assert "ORDER BY rowid" not in selects[0]


def test_the_entries_of_many_threads_are_read_in_one_go_without_their_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = open_store(tmp_path / "s.sqlite", config_of(tmp_path))
    store.record_session("web:c1:", scope=USER, owner=USER)
    store.record_session("web:c2:", scope=None, owner=None)
    store.record_run("run-1", thread="slack:C1:1.0", channel=CHANNEL, owner=None)
    in_channel = store.run_entry("run-1")
    statements: list[str] = []
    connect = store.connect

    def traced() -> sqlite3.Connection:
        con = connect()
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(store, "connect", traced)
    threads = ["web:c1:", "web:c2:", "slack:C1:1.0", "web:none:"]
    entries = store.thread_entries(threads + [f"web:old-{n}:" for n in range(1_200)])
    assert entries["web:c1:"] == RunEntry("web:c1:", None, USER)
    assert entries["web:c2:"] == RunEntry("web:c2:", None, None)
    assert entries["slack:C1:1.0"] == in_channel
    assert entries["web:none:"] is None and entries["web:old-7:"] is None
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 3 and not any("session_runs" in s for s in selects), selects
    assert store.thread_entries([]) == {}
