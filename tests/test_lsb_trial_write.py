"""Ticket 170: the trial-write tool's LiveSQLBench side, with no database, server or model.

Context 6's privilege count in the `livesqlbench-parity stats` probe: the gold again as the
tables' owner role, on stand-in connections. Then plan B (the ticket's Comments: "改 B"): the
generated task's trial-write service, the only place that names the trial role's password (by
its host variable, which compose resolves into that service alone); the leaderboard layer that
points the tool at it; the images that create the role and run the service; the server checks;
and `da-remote benchmarks`, which writes the password once.
"""

import importlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tomllib
import types
from pathlib import Path
from typing import Any

import pytest
import test_da_remote
import yaml
from harbor.models.task.task import Task
from test_da_remote import Env, calls
from test_livesqlbench import PASSWORD, FakeDocker, ProbeDocker
from test_livesqlbench import empty_answers as no_answers
from test_livesqlbench import generate as generate_fixture

from data_agent.run_config import PROFILES_DIR, REPO_ROOT
from evals import livesqlbench, livesqlbench_server
from evals.livesqlbench_parity import (
    OWNER_PASSES,
    TaskStats,
    gold_uses,
    stats_lines,
    stats_probe,
    stats_summary,
)

SECRET = "SOLSQL-" + "never-printed"

sys.path.insert(0, str(Path(__file__).parent / "acceptance"))
lsb_support: Any = importlib.import_module("livesqlbench_support")
# `da-remote`'s test server (tests/test_da_remote.py), for `benchmarks`.
env = test_da_remote.env
bench = test_da_remote.bench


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


# --- plan B: the trial-write service ------------------------------------------------------------


TRIAL_PASSWORD = "lsb-trial-" + "Hk52" + "-standin"
LAYER = PROFILES_DIR / "layers" / "lsb" / "trial-write.toml"
IMAGES = livesqlbench.IMAGES_DIR


def services(task_dir: Path) -> dict[str, Any]:
    compose = yaml.safe_load((task_dir / "environment" / "docker-compose.yaml").read_text())
    return compose["services"]


def test_the_trial_password_and_its_variable_reach_only_the_trial_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance "生成任务的接缝测试" (plan B): neither the trial password nor its host variable
    is in what the agent sees (`agent_visible`, its container's variables included) but for the
    compose file, where only the trial-write service names the variable."""
    monkeypatch.setenv(livesqlbench.TRIAL_PASSWORD_ENV, TRIAL_PASSWORD)
    generated = lsb_support.generate(tmp_path)
    assert generated.tasks
    reference = f"${{{livesqlbench.TRIAL_PASSWORD_ENV}"
    for task_dir in generated.tasks:
        for path in lsb_support.files_under(task_dir):
            assert TRIAL_PASSWORD not in lsb_support.read(path), path
        seen = lsb_support.agent_visible(task_dir)
        compose_key = "environment/docker-compose.yaml"
        others = {where: text for where, text in seen.items() if where != compose_key}
        needles = [TRIAL_PASSWORD, livesqlbench.TRIAL_PASSWORD_ENV]
        assert lsb_support.leaks(others, needles) == []
        assert livesqlbench.TRIAL_PASSWORD_ENV not in json.dumps(
            lsb_support.agent_container_env(task_dir)
        )
        found = services(task_dir)
        naming = sorted(name for name, svc in found.items() if reference in json.dumps(svc))
        assert naming == [livesqlbench.TRIAL_SERVICE]
        assert seen[compose_key].count(livesqlbench.TRIAL_PASSWORD_ENV) == 1
        # Nor the writer's credential or variable, as before.
        assert lsb_support.leaks(seen, [lsb_support.WRITE_PASSWORD, "LSB_PG_WRITE_PASSWORD"]) == []


def test_the_trial_service_runs_the_main_images_script_as_the_trial_role(tmp_path: Path) -> None:
    task = {t.name: t for t in generate_fixture(tmp_path, no_answers(tmp_path))}["lsb-tide_q1"]
    found = services(task)
    trial = found[livesqlbench.TRIAL_SERVICE]
    assert trial["image"] == livesqlbench.main_image() and trial["pull_policy"] == "never"
    assert trial["command"] == ["python3", livesqlbench.TRIAL_SCRIPT]
    environment = trial["environment"]
    assert environment["PGUSER"] == livesqlbench.TRIAL_ROLE != livesqlbench.WRITER_ROLE
    assert environment["PGHOST"] == livesqlbench.DB_SERVICE
    assert environment["PGDATABASE"] == "tide_gauges"
    assert environment["PGPASSWORD"].startswith(f"${{{livesqlbench.TRIAL_PASSWORD_ENV}:?")
    assert trial["depends_on"] == {livesqlbench.DB_SERVICE: {"condition": "service_healthy"}}
    assert "/health" in " ".join(trial["healthcheck"]["test"])
    main = found["main"]
    assert main["depends_on"][livesqlbench.TRIAL_SERVICE] == {"condition": "service_healthy"}
    assert "environment" not in main
    # The main container gets no address variable either: the layer names the service.
    assert set(Task(task).config.environment.env) == {livesqlbench.DATABASE_URL_ENV}


def test_the_leaderboard_layer_points_the_tool_at_the_service() -> None:
    layer = tomllib.loads(LAYER.read_text())
    assert layer == {"sources": {"database": {"trial_write_url": livesqlbench.TRIAL_URL}}}
    port = service_port()
    assert port == livesqlbench.TRIAL_PORT
    assert livesqlbench.TRIAL_URL.endswith(f"//{livesqlbench.TRIAL_SERVICE}:{port}")


def test_a_leaderboard_trial_with_the_layer_serves_trial_write_through_the_service(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The layer as a leaderboard trial stacks it (`_query_command`: `--postgres-env`,
    `--data-source-name database`, `--sandbox local`): the run starts (no direct backend, so a
    local sandbox is fine), and the MCP server it starts, run on that run's own arguments, gets
    the service's client for the one database, so the tool is on."""
    from test_ablate_layers import SOURCES_LAYER, stopped_lsb_run

    from data_agent import cli
    from data_agent.gateway import ServiceTrialWriter

    product_support: Any = importlib.import_module("product_config_support")
    served: list[Any] = []

    class Stub:
        def run(self, transport: str) -> None:
            pass

    def build_server(*args: Any, **kwargs: Any) -> Stub:
        served.append(kwargs.get("trial_writer"))
        return Stub()

    def serve(options: Any) -> None:
        args = product_support.server_args(options)
        with monkeypatch.context() as patch:
            patch.setattr(cli, "build_server", build_server)
            cli.main(args[args.index("mcp-server") :])

    stop = product_support.stop_sessions

    def stop_and_serve(*args: Any, **kwargs: Any) -> Any:
        capture = stop(*args, **kwargs)
        capture.probe = serve
        return capture

    monkeypatch.setattr(product_support, "stop_sessions", stop_and_serve)
    docs = tmp_path / "lsb_docs"
    docs.mkdir()
    layers = [SOURCES_LAYER, f"layers/lsb/{LAYER.name}"]
    run, capture, _ = stopped_lsb_run(tmp_path, capsys, monkeypatch, layers, docs)
    session = product_support.assert_session(run, capture)
    assert session.probed is None, session.probed
    assert len(served) == 1 and isinstance(served[0], ServiceTrialWriter)
    assert served[0].url == livesqlbench.TRIAL_URL


def service_port() -> int:
    spec = importlib.util.spec_from_file_location(
        "trial_write_service", IMAGES / "trial_write_service.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PORT


def test_the_main_image_holds_the_service_and_pins_sqlglot_as_uv_lock_does() -> None:
    dockerfile = (IMAGES / "Dockerfile.main").read_text()
    assert f"COPY trial_write_service.py {livesqlbench.TRIAL_SCRIPT}" in dockerfile
    lock = (REPO_ROOT / "uv.lock").read_text()
    [version] = [
        line.split('"')[1]
        for line in lock.split('name = "sqlglot"\n', 1)[1].splitlines()[:1]
        if line.startswith("version")
    ]
    assert f'"sqlglot=={version}"' in dockerfile
    # A top-level file of the image directory, so a change to it changes the image tag.
    assert (IMAGES / "trial_write_service.py").is_file()


def test_the_database_image_makes_the_trial_role_from_its_own_build_secret() -> None:
    bootstrap = (IMAGES / "bootstrap-db-image.sh").read_text()
    assert "TRIAL_SECRET_FILE=/run/secrets/lsb_trial_password" in bootstrap
    [create] = [line for line in bootstrap.splitlines() if "CREATE ROLE lsb_trial" in line]
    assert "NOSUPERUSER" in create and "IN ROLE root" in create and ":'trial_password'" in create
    assert "INHERIT" in create.replace("NOINHERIT", "")
    dockerfile = (IMAGES / "Dockerfile.db").read_text()
    assert "--mount=type=secret,id=lsb_trial_password,required=true" in dockerfile
    # The role reaches the agent's clone only: the entrypoint opens it after cloning, and the
    # template the verifier's process database is made from is never opened to it.
    entrypoint = (IMAGES / "db-entrypoint.sh").read_text()
    grants = entrypoint.index("TO lsb_trial;")
    assert entrypoint.index('clone_template_to_agent_database "${selected_database}"') < grants
    assert 'ON DATABASE "${selected_database}" TO lsb_trial' in entrypoint
    assert "GRANT USAGE, CREATE ON SCHEMA %I TO lsb_trial" in entrypoint
    assert "lsb_trial" not in bootstrap.split("create_template_database", 1)[1]


def test_the_database_images_take_the_trial_password_as_a_second_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(livesqlbench.WRITE_PASSWORD_ENV, PASSWORD)
    monkeypatch.setenv(livesqlbench.TRIAL_PASSWORD_ENV, TRIAL_PASSWORD)
    monkeypatch.setattr(livesqlbench_server, "EXPECTED_TABLES", 1)
    monkeypatch.setattr(livesqlbench_server, "EXPECTED_COLUMNS", 2)
    docker = FakeDocker({"dumps/alpha_template/t.sql": ""})
    livesqlbench_server.images(docker, tmp_path, ["alpha"])
    [db_build, _] = [c for c in docker.calls if c[:2] == ["docker", "build"]]
    secrets = [db_build[i + 1] for i, arg in enumerate(db_build) if arg == "--secret"]
    assert secrets == [
        "id=lsb_write_password,env=LSB_PG_WRITE_PASSWORD",
        f"id=lsb_trial_password,env={livesqlbench.TRIAL_PASSWORD_ENV}",
    ]
    assert not any(TRIAL_PASSWORD in " ".join(c) for c in docker.calls)


def test_prepare_needs_the_trial_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(livesqlbench.WRITE_PASSWORD_ENV, PASSWORD)
    monkeypatch.delenv(livesqlbench.TRIAL_PASSWORD_ENV, raising=False)
    with pytest.raises(SystemExit, match="LSB_PG_TRIAL_PASSWORD is not set"):
        livesqlbench_server.prepare(tmp_path, tmp_path / "answers.jsonl", FakeDocker({}))


class TrialProbeDocker(ProbeDocker):
    """ProbeDocker that also keeps the trial-write container's command and environment."""

    def __init__(self, env: str, probe_stderr: str) -> None:
        super().__init__(env)
        self.probe_stderr = probe_stderr
        self.trial_env: dict[str, str] = {}

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["docker", "run", "-d"] and "PGPASSWORD" in cmd:
            self.trial_env = kwargs.get("env") or {}
        done = super().__call__(cmd, **kwargs)
        if cmd[:3] == ["docker", "run", "-i"] and "--rm" not in cmd:
            done.stderr = self.probe_stderr
        return done


def test_readonly_runs_the_trial_service_and_looks_for_both_passwords_in_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(livesqlbench.WRITE_PASSWORD_ENV, PASSWORD)
    monkeypatch.setenv(livesqlbench.TRIAL_PASSWORD_ENV, TRIAL_PASSWORD)
    task = {t.name: t for t in generate_fixture(tmp_path, no_answers(tmp_path))}["lsb-tide_q1"]
    docker = TrialProbeDocker("[]", "PATH=/usr/bin")
    assert livesqlbench_server.readonly(task, docker) == 0
    [trial] = [c for c in docker.calls if c[:3] == ["docker", "run", "-d"] and "PGPASSWORD" in c]
    assert trial[trial.index("--network-alias") + 1] == livesqlbench.TRIAL_SERVICE
    assert f"PGUSER={livesqlbench.TRIAL_ROLE}" in trial and trial[-1] == livesqlbench.TRIAL_SCRIPT
    assert docker.trial_env["PGPASSWORD"] == TRIAL_PASSWORD
    assert not any(TRIAL_PASSWORD in " ".join(c) for c in docker.calls)
    [made] = [c for c in docker.calls if c[:2] == ["docker", "exec"] and "psql" in c]
    assert made[-1] == livesqlbench_server.PROBE_TABLE_SQL and "tide_gauges" in made
    probe = next(c for c in docker.calls if c[:3] == ["docker", "run", "-i"] and "--rm" not in c)
    assert f"LSB_TRIAL_URL={livesqlbench.TRIAL_URL}" in probe
    for needed in ("lsb_trial", "trial-write service: the UPDATE is gone afterwards", "/proc"):
        assert needed in livesqlbench_server.PROBE
    assert "PASS no write or trial password in main's processes" in capsys.readouterr().out

    for leaked in (TRIAL_PASSWORD, PASSWORD, ""):
        docker = TrialProbeDocker("[]", leaked)
        assert livesqlbench_server.readonly(task, docker) == 1
        printed = capsys.readouterr().out
        assert "FAIL no write or trial password in main's processes" in printed
        assert TRIAL_PASSWORD not in printed and PASSWORD not in printed
    docker = TrialProbeDocker(json.dumps([f"X={TRIAL_PASSWORD}"]), "PATH=/usr/bin")
    assert livesqlbench_server.readonly(task, docker) == 1


def test_the_probe_reads_main_and_previews_through_the_service() -> None:
    probe = livesqlbench_server.PROBE
    compile(probe, "<probe>", "exec")
    assert 'os.environ["LSB_TRIAL_URL"]' in probe
    assert "UPDATE lsb_trial_probe SET x = 4; COMMIT" in probe
    for ddl in ("CREATE TABLE public.", "CREATE FUNCTION public.", "ALTER TABLE lsb_trial_probe"):
        assert ddl in probe


# --- da-remote benchmarks writes the trial password once ----------------------------------------

LSB_ENV = Path(".config") / "data-agent" / "livesqlbench.env"


def env_values(bench: Env) -> dict[str, str]:
    lines = (bench.server / LSB_ENV).read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


def test_benchmarks_writes_the_trial_password_once_and_keeps_it(bench: Env) -> None:
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    values = env_values(bench)
    trial = values[livesqlbench.TRIAL_PASSWORD_ENV]
    assert len(trial) == 32 and trial.isalnum() and trial != values["LSB_PG_WRITE_PASSWORD"]
    assert trial not in proc.stdout + proc.stderr
    assert not any(trial in c for c in calls(bench, "uv") + calls(bench, "docker"))
    assert (bench.server / LSB_ENV).stat().st_mode & 0o777 == 0o600
    assert "LiveSQLBench trial-write credential: written to" in proc.stdout

    before = (bench.server / LSB_ENV).read_text()
    proc = bench.run("benchmarks")
    assert (bench.server / LSB_ENV).read_text() == before
    assert "LiveSQLBench trial-write credential: kept in" in proc.stdout


def test_benchmarks_adds_the_trial_password_to_an_older_file(bench: Env) -> None:
    path = bench.server / LSB_ENV
    path.parent.mkdir(parents=True, exist_ok=True)
    old = "# Written by da-remote benchmarks.\nLSB_PG_WRITE_PASSWORD=" + "a" * 32
    path.write_text(old + "\n")
    os.chmod(path, 0o600)
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    values = env_values(bench)
    assert values["LSB_PG_WRITE_PASSWORD"] == "a" * 32
    assert len(values[livesqlbench.TRIAL_PASSWORD_ENV]) == 32
    assert path.read_text().startswith(old + "\n")
    assert path.stat().st_mode & 0o777 == 0o600
