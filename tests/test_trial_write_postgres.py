"""Ticket 170 against a real Postgres (`make test-integration`; DATA_AGENT_TEST_POSTGRES_URL, a
role that may create tables): the trial_write backends keep nothing. Each case runs on both the
direct backend (`PostgresTrialWriter`) and the LiveSQLBench service
(evals/livesqlbench_images/trial_write_service.py, served on a local port with the libpq
variables of the same URL) through its client (`ServiceTrialWriter`).
"""

import importlib.util
import threading
import uuid
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import ModuleType

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict
from test_postgres import postgres_url

from data_agent.gateway import (
    PostgresTrialWriter,
    ServiceTrialWriter,
    TrialFailed,
    TrialRefused,
    TrialWriter,
)

__all__ = ["postgres_url"]

SERVICE_FILE = (
    Path(__file__).resolve().parents[1] / "evals" / "livesqlbench_images" / "trial_write_service.py"
)
LIBPQ = {"host": "PGHOST", "port": "PGPORT", "user": "PGUSER", "password": "PGPASSWORD"}
TIMEOUT = 2.0


def load_service() -> ModuleType:
    spec = importlib.util.spec_from_file_location("trial_write_service", SERVICE_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(params=["direct", "service"])
def writer(
    request: pytest.FixtureRequest, postgres_url: str, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TrialWriter]:
    if request.param == "direct":
        yield PostgresTrialWriter(postgres_url, TIMEOUT)
        return
    parts = conninfo_to_dict(postgres_url)
    for key, variable in LIBPQ.items():
        if parts.get(key) is not None:
            monkeypatch.setenv(variable, str(parts[key]))
    monkeypatch.setenv("PGDATABASE", str(parts.get("dbname") or parts.get("user") or ""))
    server = ThreadingHTTPServer(("127.0.0.1", 0), load_service().Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield ServiceTrialWriter(f"http://127.0.0.1:{server.server_address[1]}", TIMEOUT)
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def table(postgres_url: str) -> Iterator[str]:
    """A table of the test's own, `(x int)` holding one row x = 1, dropped afterwards."""
    name = f"trial_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(postgres_url, autocommit=True) as con:
        con.execute(f"CREATE TABLE {name} (x int)")  # pyright: ignore[reportArgumentType, reportCallIssue]
        con.execute(f"INSERT INTO {name} VALUES (1)")  # pyright: ignore[reportArgumentType, reportCallIssue]
    yield name
    with psycopg.connect(postgres_url, autocommit=True) as con:
        con.execute(f"DROP TABLE IF EXISTS {name}")  # pyright: ignore[reportArgumentType, reportCallIssue]


def kept(url: str, sql: str) -> object:
    """`sql`'s one value, read on a connection of its own."""
    with psycopg.connect(url) as con:
        row = con.execute(sql).fetchone()  # pyright: ignore[reportArgumentType, reportCallIssue]
    assert row is not None
    return row[0]


def fresh() -> str:
    return f"trial_new_{uuid.uuid4().hex[:12]}"


@pytest.mark.integration
def test_a_previewed_change_is_seen_by_the_checks_and_gone_afterwards(
    writer: TrialWriter, postgres_url: str, table: str
) -> None:
    new = fresh()
    got = writer.trial(
        [
            f"CREATE TABLE {new} (id int, name text)",
            f"INSERT INTO {new} VALUES (1, 'a'), (2, NULL)",
            f"UPDATE {table} SET x = 5",
        ],
        [f"SELECT id, name FROM {new} ORDER BY id", f"SELECT x FROM {table}"],
        1000,
    )
    assert got.statements == ["CREATE TABLE", "INSERT 0 2", "UPDATE 1"]
    assert [(c.columns, c.rows) for c in got.checks] == [
        (["id", "name"], [("1", "a"), ("2", None)]),
        (["x"], [("5",)]),
    ]
    assert kept(postgres_url, f"SELECT to_regclass('{new}') IS NULL") is True
    assert kept(postgres_url, f"SELECT x FROM {table}") == 1


@pytest.mark.integration
@pytest.mark.parametrize(
    "statements",
    [
        ["UPDATE {t} SET x = 2", "COMMIT"],
        ["UPDATE {t} SET x = 3; COMMIT"],
        ["UPDATE {t} SET x = 4", "END"],
    ],
)
def test_transaction_control_is_refused_and_nothing_is_kept(
    writer: TrialWriter, postgres_url: str, table: str, statements: list[str]
) -> None:
    with pytest.raises(TrialRefused, match="transaction control"):
        writer.trial([s.format(t=table) for s in statements], [], 1000)
    assert kept(postgres_url, f"SELECT x FROM {table}") == 1


@pytest.mark.integration
@pytest.mark.parametrize("statement", ["VACUUM {t}", "CREATE INDEX CONCURRENTLY ON {t} (x)"])
def test_a_statement_that_needs_no_transaction_cannot_be_previewed(
    writer: TrialWriter, table: str, statement: str
) -> None:
    with pytest.raises(TrialFailed, match="cannot run inside a transaction block") as caught:
        writer.trial([f"UPDATE {table} SET x = 2", statement.format(t=table)], [], 1000)
    assert "statement 2" in str(caught.value) and "cannot be previewed" in str(caught.value)


@pytest.mark.integration
def test_the_second_statements_error_names_it_and_the_first_is_not_kept(
    writer: TrialWriter, postgres_url: str, table: str
) -> None:
    with pytest.raises(TrialFailed, match=r"^statement 2 failed: .*no_such_table"):
        writer.trial([f"UPDATE {table} SET x = 7", "UPDATE no_such_table SET y = 1"], [], 1000)
    assert kept(postgres_url, f"SELECT x FROM {table}") == 1


@pytest.mark.integration
def test_a_statement_past_the_timeout_fails_and_is_rolled_back(
    writer: TrialWriter, postgres_url: str, table: str
) -> None:
    with pytest.raises(TrialFailed, match=f"statement 2 timed out after {TIMEOUT:g}s"):
        writer.trial([f"UPDATE {table} SET x = 8", "SELECT pg_sleep(10)"], [], 1000)
    assert kept(postgres_url, f"SELECT x FROM {table}") == 1


@pytest.mark.integration
def test_a_statement_cannot_lift_the_timeout(
    writer: TrialWriter, postgres_url: str, table: str
) -> None:
    statements = [f"UPDATE {table} SET x = 7", "SET statement_timeout = 0", "SELECT pg_sleep(10)"]
    with pytest.raises(TrialFailed, match=f"statement 3 timed out after {TIMEOUT:g}s"):
        writer.trial(statements, [], 1000)
    assert kept(postgres_url, f"SELECT x FROM {table}") == 1


@pytest.mark.integration
def test_a_block_that_commits_fails_inside_the_transaction(
    writer: TrialWriter, postgres_url: str, table: str
) -> None:
    with pytest.raises(TrialFailed, match="invalid transaction termination"):
        writer.trial([f"UPDATE {table} SET x = 9", "DO $$ BEGIN COMMIT; END $$"], [], 1000)
    assert kept(postgres_url, f"SELECT x FROM {table}") == 1
