"""Ticket 170: the trial-write tool's LiveSQLBench side. Context 6's privilege count in the
`livesqlbench-parity stats` probe: the gold again as the tables' owner role, on stand-in
connections (no database, server or model).
"""

import io
import json
import sys
import types
from typing import Any

import pytest

from evals.livesqlbench_parity import (
    OWNER_PASSES,
    TaskStats,
    gold_uses,
    stats_lines,
    stats_probe,
    stats_summary,
)

SECRET = "SOLSQL-" + "never-printed"


class Refused(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(f"{SECRET} {sqlstate}")
        self.sqlstate = sqlstate


class Rows:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows

    def fetchone(self) -> tuple[Any, ...]:
        return self.rows[0]


class Server:
    """A stand-in PostgreSQL behind `psycopg.connect`: each `CREATE DATABASE` makes a fresh copy;
    a session's role follows PostgreSQL (a `SET ROLE` inside a transaction is undone by its
    ROLLBACK, one outside persists); `CREATE TABLE` as `root` is refused (42501) unless the
    copy granted it CREATE on a schema; `refuse_set_role` refuses `SET ROLE` itself."""

    def __init__(self, refuse_set_role: bool = False) -> None:
        self.refuse_set_role = refuse_set_role
        self.admin: list[str] = []
        self.copies: list[list[tuple[str, str]]] = []  # (role at the time, statement)
        self.granted = False

    def connect(self, dbname: str, **_: Any) -> "Session":
        return Session(self, dbname)


class Session:
    def __init__(self, server: Server, dbname: str) -> None:
        self.server = server
        self.dbname = dbname
        self.role = "lsb_writer"
        self.saved: str | None = None  # the role at BEGIN, restored by ROLLBACK
        self.in_transaction = False
        self.aborted = False

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *_: Any) -> None:
        pass

    def execute(self, statement: Any) -> Any:
        sql = str(statement)
        server = self.server
        if self.dbname == "postgres":
            server.admin.append(sql)
            if sql.startswith("CREATE DATABASE"):
                server.copies.append([])
                server.granted = False
            return None
        server.copies[-1].append((self.role, sql))
        upper = sql.upper()
        if upper.startswith("SELECT TABLEOWNER"):
            return Rows([("root", 3), ("lsb_writer", 1)])
        if upper.startswith("SELECT NSPNAME"):
            return Rows([("public",)])
        if upper.startswith("SELECT CURRENT_USER"):
            return Rows([(self.role,)])
        if upper.startswith("GRANT USAGE, CREATE ON SCHEMA"):
            server.granted = True
            return None
        word = upper.split()[0]
        if upper.startswith("SET ROLE"):
            if server.refuse_set_role:
                raise Refused("42704")
            if self.in_transaction and self.saved is None:
                self.saved = self.role
            self.role = sql.split()[-1].strip('"')
        elif upper.startswith("RESET ROLE"):
            if self.in_transaction and self.saved is None:
                self.saved = self.role
            self.role = "lsb_writer"
        elif word == "BEGIN":
            self.in_transaction, self.saved = True, None
        elif upper.startswith("ROLLBACK TO"):
            self.aborted = False
        elif word == "ROLLBACK":
            if self.saved is not None:
                self.role = self.saved
            self.in_transaction = self.aborted = False
            self.saved = None
        elif word == "COMMIT":
            self.in_transaction = self.aborted = False
            self.saved = None
        elif word == "SAVEPOINT" and not self.in_transaction:
            raise Refused("25P01")
        elif self.aborted:
            raise Refused("25P02")
        elif upper.startswith("VACUUM"):
            self.aborted = self.in_transaction
            raise Refused("25001")
        elif upper.startswith("CREATE TABLE") and self.role == "root" and not server.granted:
            self.aborted = self.in_transaction
            raise Refused("42501")
        return None


def run_probe(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    server: Server,
    sol_sql: list[str],
) -> dict[str, Any]:
    """The shipped probe's whole text executed as `python3 -` runs it in the container."""

    class Composed(str):
        def format(self, *args: Any, **kwargs: Any) -> "Composed":
            return Composed(str.format(self, *(str(a) for a in args)))

    sql = types.ModuleType("psycopg.sql")
    sql.SQL = Composed  # pyright: ignore[reportAttributeAccessIssue]
    sql.Identifier = lambda name: f'"{name}"'  # pyright: ignore[reportAttributeAccessIssue]
    sql.Literal = lambda value: f"'{value}'"  # pyright: ignore[reportAttributeAccessIssue]
    psycopg = types.ModuleType("psycopg")
    psycopg.sql = sql  # pyright: ignore[reportAttributeAccessIssue]
    psycopg.Error = Refused  # pyright: ignore[reportAttributeAccessIssue]
    psycopg.connect = server.connect  # pyright: ignore[reportAttributeAccessIssue]
    monkeypatch.setitem(sys.modules, "psycopg", psycopg)
    monkeypatch.setitem(sys.modules, "psycopg.sql", sql)
    for name in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD"):
        monkeypatch.setenv(name, "x")
    payload = {
        "selected_database": "orchard_ledger",
        "preprocess_sql": ["SET x = 1"],
        "sol_sql": sol_sql,
    }
    namespace: dict[str, Any] = {"open": lambda *_, **__: io.StringIO(json.dumps(payload))}
    exec(stats_probe(), namespace)
    line = capsys.readouterr().out.strip()
    assert line.startswith("LSB-STATS ") and SECRET not in line
    return json.loads(line.removeprefix("LSB-STATS "))


GOLD = ["UPDATE t SET v = 1", "CREATE TABLE audit (id int)", "VACUUM t"]


def test_the_probe_runs_the_gold_as_root_on_a_fresh_copy_each_pass(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = Server()
    found = run_probe(monkeypatch, capsys, server, GOLD)
    # The superuser pass is as before; as root, CREATE TABLE is refused until schema CREATE.
    assert found["statements"] == [["UPDATE", None], ["CREATE TABLE", None], ["VACUUM", "25001"]]
    assert found["owner_passes"] == {
        "owner": {
            "statements": [["UPDATE", None], ["CREATE TABLE", "42501"], ["VACUUM", "25001"]],
            "role_kept": True,
        },
        "owner_schema_create": {
            "statements": [["UPDATE", None], ["CREATE TABLE", None], ["VACUUM", "25001"]],
            "role_kept": True,
        },
    }
    assert found["table_owners"] == {"root": 3, "lsb_writer": 1}
    # Three copies from the template, one per pass, each dropped before the next is made.
    creates = [a for a in server.admin if a.startswith("CREATE DATABASE")]
    assert creates == [
        'CREATE DATABASE "orchard_ledger_stats" WITH TEMPLATE "orchard_ledger_template"'
    ] * (1 + len(OWNER_PASSES))
    assert server.admin[-1] == 'DROP DATABASE IF EXISTS "orchard_ledger_stats"'
    for copy in server.copies[1:]:
        sent = [s for _, s in copy]
        # The preprocess as the superuser, then the role for the session before the transaction.
        assert copy[0] == ("lsb_writer", "SET x = 1")
        assert sent.index('SET ROLE "root"') < sent.index("BEGIN")
        assert all(role == "root" for role, s in copy if s in GOLD)
    assert not any(s.startswith("SET ROLE") for _, s in server.copies[0])
    assert any(s.startswith("GRANT USAGE, CREATE") for _, s in server.copies[2])
    assert not any(s.startswith("GRANT") for _, s in server.copies[1])


def test_a_rollback_in_the_gold_does_not_return_the_pass_to_the_superuser(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = Server()
    found = run_probe(
        monkeypatch, capsys, server, ["ROLLBACK", "CREATE TABLE audit (id int)", "RESET ROLE"]
    )
    owner = found["owner_passes"]["owner"]
    assert owner["statements"][1] == ["CREATE TABLE", "42501"]
    assert owner["role_kept"] is False  # the gold's RESET ROLE left the role: reported


@pytest.mark.parametrize("leave", ["RESET ROLE", 'SET ROLE "lsb_writer"'])
def test_a_role_change_the_final_rollback_undoes_is_still_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], leave: str
) -> None:
    # Inside the transaction, so the probe's own ROLLBACK puts the session back on root; the
    # CREATE TABLE after it ran as the superuser, which the pass must not pass off as root's.
    server = Server()
    found = run_probe(monkeypatch, capsys, server, [leave, "CREATE TABLE audit (id int)"])
    owner = found["owner_passes"]["owner"]
    assert owner["statements"][1] == ["CREATE TABLE", None]
    assert owner["role_kept"] is False


def test_a_pass_that_cannot_take_the_role_is_not_measured_and_the_rest_still_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = Server(refuse_set_role=True)
    found = run_probe(monkeypatch, capsys, server, GOLD)
    # The reason is the SQLSTATE only, never the driver's message.
    assert found["owner_passes"] == {key: {"failed": "42704"} for key in OWNER_PASSES}
    assert found["statements"][2] == ["VACUUM", "25001"]
    summary = stats_summary(
        [
            TaskStats(
                statements=found["statements"], test_cases=[], owner_passes=found["owner_passes"]
            )
        ]
    )
    owner = summary["owner"]["passes"]["owner"]
    assert owner["measured"] == 0 and owner["not_measured"] == 1
    assert owner["not_measured_why"] == {"42704": 1}
    assert owner["statements"]["42501"] == 0  # unmeasured, and said so above


def owner_pass(*states: tuple[str, str | None], kept: bool = True) -> dict[str, Any]:
    return {"statements": [list(s) for s in states], "role_kept": kept}


def test_the_owner_counts_by_outcome_task_and_kind_and_print_counts_only() -> None:
    tasks = [
        TaskStats(
            statements=[["CREATE TABLE", None], ["VACUUM", "25001"]],
            test_cases=[],
            owner_passes={
                "owner": owner_pass(("CREATE TABLE", "42501"), ("VACUUM", "25001")),
                "owner_schema_create": owner_pass(("CREATE TABLE", None), ("VACUUM", "25001")),
            },
            table_owners={"root": 4},
            uses=["current_user"],
        ),
        TaskStats(
            statements=[["ALTER SYSTEM", None], ["UPDATE", None], ["CREATE TABLE", None]],
            test_cases=[],
            owner_passes={
                "owner": owner_pass(
                    ("ALTER SYSTEM", "42501"), ("UPDATE", "42P01"), ("CREATE TABLE", "42501")
                ),
                "owner_schema_create": owner_pass(
                    ("ALTER SYSTEM", "42501"), ("UPDATE", None), ("CREATE TABLE", None), kept=False
                ),
            },
            table_owners={"root": 2, "postgres": 1},
            uses=["CALL", "transaction control"],
        ),
        TaskStats(statements=[["UPDATE", None]], test_cases=[], uses=["transaction control"]),
        TaskStats(statements=None, test_cases=[], uses=["SET ROLE"]),  # the probe failed
        # Outside the ticket's four names: counted beside the gate count, not in it.
        TaskStats(
            statements=[["SELECT", None]],
            test_cases=[],
            owner_passes={key: {"failed": "OperationalError"} for key in OWNER_PASSES},
            uses=["RESET ROLE", "current_role"],
        ),
    ]
    owner = stats_summary(tasks)["owner"]
    as_is = owner["passes"]["owner"]
    assert as_is["measured"] == 2 and as_is["not_measured"] == 2 and as_is["role_lost"] == 0
    assert as_is["not_measured_why"] == {"OperationalError": 1, "missing": 1}
    assert as_is["statements"] == {"ok": 0, "42501": 3, "25001": 1, "other": 1}
    assert as_is["tasks_with"] == {"ok": 0, "42501": 2, "25001": 1, "other": 1}
    assert as_is["denied_by_kind"] == {
        "ALTER SYSTEM": {"statements": 1, "tasks": 1},
        "CREATE TABLE": {"statements": 2, "tasks": 2},
    }
    granted = owner["passes"]["owner_schema_create"]
    assert granted["tasks_with"]["42501"] == 1 and granted["role_lost"] == 1
    assert owner["table_owners"] == {
        "postgres": {"tables": 1, "tasks": 1},
        "root": {"tables": 6, "tasks": 2},
    }
    assert owner["tasks_without_table_owners"] == 3
    assert owner["gold_uses"] == {
        "CALL": 1,
        "RESET ROLE": 1,
        "SET ROLE": 1,
        "current_role": 1,
        "current_user": 1,
        "transaction control": 2,
    }
    # The ticket's line: current_user/session_user/SET ROLE/CALL; transaction control is not.
    assert owner["gate_uses_tasks"] == 3
    assert owner["identity_or_call_tasks"] == 4
    text = "\n".join(stats_lines(stats_summary(tasks)))
    assert "owner: 2 task(s) measured, 2 not {'OperationalError': 1, 'missing': 1}" in text
    assert "42501 CREATE TABLE: 2 statement(s) in 2 task(s)" in text
    assert "tasks using current_user/session_user/SET ROLE/CALL: 3;" in text
    assert "SET SESSION AUTHORIZATION too: 4" in text
    assert SECRET not in text


def test_a_task_given_no_owner_pass_reads_as_unmeasured() -> None:
    summary = stats_summary([TaskStats(statements=[["UPDATE", None]], test_cases=[])])
    assert {p["not_measured"] for p in summary["owner"]["passes"].values()} == {1}


@pytest.mark.parametrize(
    ("sql", "uses"),
    [
        ("SELECT current_user", ["current_user"]),
        ("select SESSION_USER, current_role", ["current_role", "session_user"]),
        ("SET ROLE admin", ["SET ROLE"]),
        ("set local role admin", ["SET ROLE"]),
        ("RESET ROLE", ["RESET ROLE"]),
        ("SET SESSION AUTHORIZATION admin", ["SET SESSION AUTHORIZATION"]),
        ("CALL refresh_totals()", ["CALL"]),
        ("UPDATE t SET v = 1; call p()", ["CALL"]),
        ("DO $$ BEGIN CALL refresh_totals(); END $$", ["CALL"]),
        ('DO $$ BEGIN IF true THEN call app.p(1); ELSE CALL "Q"(); END IF; END $$', ["CALL"]),
        # A comment marker inside a literal or a quoted name does not hide what follows it.
        ("SELECT '--'; SELECT current_user", ["current_user"]),
        ("SELECT \"a--b\" FROM t WHERE session_user = 'x'", ["session_user"]),
        ("SELECT 'it''s /*'; SET ROLE admin", ["SET ROLE"]),
        ("SELECT user", ["current_user"]),
        ("SELECT E'it\\'s', '-- x'; CALL p()", ["CALL"]),
        # Not bare USER: a column `user_id`, a qualified `t.user`, a quoted "user", USER MAPPING.
        ('SELECT user_id, t.user, "user" FROM t', []),
        ("CREATE USER MAPPING FOR root SERVER s", []),
        # Dynamic SQL in a literal counts, so a name only quoted as text does too.
        ("DO $$ BEGIN EXECUTE 'SELECT current_user'; END $$", ["current_user"]),
        ("COMMIT", ["transaction control"]),
        ("start transaction", ["transaction control"]),
        ("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE", ["transaction control"]),
        ("PREPARE TRANSACTION 'x'", ["transaction control"]),
        (
            "CREATE PROCEDURE p() LANGUAGE plpgsql AS $$ BEGIN UPDATE t SET v = 1; COMMIT; END $$",
            ["transaction control"],
        ),
        # Not uses: a PL/pgSQL body's BEGIN/END, a temporary table's ON COMMIT, a column `recall`,
        # a word in a comment.
        ("CREATE FUNCTION f() RETURNS int LANGUAGE plpgsql AS $$ BEGIN RETURN 1; END $$", []),
        ("CREATE TEMP TABLE x (id int) ON COMMIT DROP", []),
        ("SELECT recall, callback FROM t", []),
        ("UPDATE t SET v = 1 -- then COMMIT as current_user", []),
    ],
)
def test_the_gold_uses_name_identity_procedures_and_transaction_control(
    sql: str, uses: list[str]
) -> None:
    assert gold_uses([sql]) == uses
