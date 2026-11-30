"""Ticket 170: the trial_write tool, on stand-in connections (no database, model or server).

The executor's two copies, src/data_agent/gateway.py's (the direct backend) and the LiveSQLBench
service's (evals/livesqlbench_images/trial_write_service.py), run one table of cases and must
agree; the service also answers over HTTP to `ServiceTrialWriter`. Then the tool in the MCP
server, its switch in `[sources.<name>]`, and the run's checks: the direct backend's write URL
stays out of argv, the sandbox's commands and the event file, and is refused with
`--sandbox local`.
"""

import importlib
import importlib.util
import json
import sys
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import duckdb
import psycopg
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from run_configs import load_config

from data_agent import gateway
from data_agent.config import EffectiveConfig, load_effective_config
from data_agent.gateway import (
    DuckDBGateway,
    PostgresTrialWriter,
    QueryResult,
    ServiceTrialWriter,
    TrialFailed,
    TrialRefused,
    TrialResult,
)
from data_agent.mcp_server import build_multi_server, build_server
from data_agent.sandbox import reaches_local_commands
from data_agent.web.launcher import Launcher
from data_agent.web.runs import RunsDir
from data_agent.web.sources import DataSource

sys.path.insert(0, str(Path(__file__).parent / "acceptance"))
support: Any = importlib.import_module("product_config_support")

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVICE_FILE = REPO_ROOT / "evals" / "livesqlbench_images" / "trial_write_service.py"
SECRET = "trial-" + "Wq71" + "-standin"
WRITE_URL = f"postgresql://writer:{SECRET}@db.example:5432/shop"
WRITE_ENV = "SHOP_WRITE_URL"


def load(path: Path) -> EffectiveConfig:
    return load_effective_config([path], {}, {})


def load_service() -> ModuleType:
    spec = importlib.util.spec_from_file_location("trial_write_service", SERVICE_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


service = load_service()


# --- the stand-in connection ---------------------------------------------------------------------


@dataclass
class Column:
    name: str


@dataclass
class Cursor:
    statusmessage: str
    rows: list[tuple[Any, ...]]
    columns: list[str]

    @property
    def description(self) -> list[Column] | None:
        return [Column(c) for c in self.columns] if self.columns else None

    def fetchmany(self, size: int) -> list[tuple[Any, ...]]:
        return self.rows[:size]


@dataclass
class Info:
    transaction_status: Any = psycopg.pq.TransactionStatus.INTRANS


@dataclass
class FakeConnection:
    """Answers each statement from `answers` (by its SQL): a Cursor, or an exception to raise.
    An unknown statement is a command with no rows. `ends` names statements after which the
    transaction is no longer open (a commit the refusal missed)."""

    answers: dict[str, Cursor | Exception] = field(default_factory=dict[str, Cursor | Exception])
    ends: set[str] = field(default_factory=set[str])
    executed: list[tuple[str, bool]] = field(default_factory=list[tuple[str, bool]])
    rollbacks: int = 0
    cancels: int = 0
    closed: bool = False
    info: Info = field(default_factory=Info)

    def execute(self, sql: str, prepare: bool = False) -> Cursor:
        self.executed.append((sql, prepare))
        # psycopg opens a transaction before the first statement after a rollback.
        self.info.transaction_status = psycopg.pq.TransactionStatus.INTRANS
        if sql in self.ends:
            self.info.transaction_status = psycopg.pq.TransactionStatus.IDLE
        answer = self.answers.get(sql, Cursor("DONE", [], []))
        if isinstance(answer, Exception):
            raise answer
        return answer

    def cancel_safe(self) -> None:
        self.cancels += 1

    def rollback(self) -> None:
        self.rollbacks += 1
        self.info.transaction_status = psycopg.pq.TransactionStatus.IDLE

    def close(self) -> None:
        self.closed = True


def error(sqlstate: str, message: str) -> psycopg.Error:
    return psycopg.errors.lookup(sqlstate)(message)


def outcome(run: Any, con: FakeConnection, statements: Sequence[str], checks: Sequence[str]) -> Any:
    """What a copy's run_trial gives, the same shape for both: ("ok", statuses, checks as
    (columns, rows)) or (exception class name, message)."""
    try:
        got = run(con, statements, checks, 2, 5.0)
    except Exception as exc:
        return (type(exc).__name__, str(exc))
    if isinstance(got, TrialResult):
        return ("ok", got.statements, [(c.columns, [list(r) for r in c.rows]) for c in got.checks])
    return ("ok", got["statements"], [(c["columns"], c["rows"]) for c in got["checks"]])


REFUSED = [
    ["COMMIT"],
    ["UPDATE t SET x = 1; COMMIT"],
    ["UPDATE t SET x = 1", "commit"],
    ["BEGIN"],
    ["begin work"],
    ["START TRANSACTION"],
    ["abort"],
    ["END"],
    ["/* comment */ ROLLBACK"],
    ["SAVEPOINT a"],
    ["RELEASE SAVEPOINT a"],
    ["ROLLBACK TO SAVEPOINT a"],
    ["PREPARE TRANSACTION 'x'"],
    ["COMMIT PREPARED 'x'"],
    ["SET TRANSACTION READ ONLY"],
    ["SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE"],
    ["DO $$ BEGIN NULL; END $$; COMMIT"],
    ["CALL p(';'); END"],
]


@pytest.mark.parametrize("statements", REFUSED)
def test_transaction_control_is_refused_before_anything_runs(statements: list[str]) -> None:
    for run in (gateway.run_trial, service.run_trial):
        con = FakeConnection()
        kind, message = outcome(run, con, statements, [])
        assert kind == "TrialRefused", message
        assert "transaction control" in message and "Nothing was run" in message
        assert con.executed == []


def test_a_check_that_controls_the_transaction_is_refused_too() -> None:
    con = FakeConnection()
    assert outcome(gateway.run_trial, con, ["UPDATE t SET x = 1"], ["COMMIT"])[0] == "TrialRefused"
    assert con.executed == []


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 'COMMIT'",
        "UPDATE t SET note = 'a; commit'",
        "DO $$ BEGIN COMMIT; END $$",
        "CREATE FUNCTION f() RETURNS int AS $f$ SELECT 1; $f$ LANGUAGE sql",
        "SET search_path TO s",
        "PREPARE q AS SELECT 1",
    ],
)
def test_text_that_only_mentions_a_commit_runs_as_one_statement(statement: str) -> None:
    for run in (gateway.run_trial, service.run_trial):
        con = FakeConnection()
        assert outcome(run, con, [statement], [])[0] == "ok"
        assert con.executed == [(statement, True)]


def test_one_item_of_several_statements_runs_them_one_by_one_over_the_extended_protocol() -> None:
    con = FakeConnection(answers={"UPDATE b SET y = 2": error("42P01", "no table b")})
    kind, message = outcome(gateway.run_trial, con, ["UPDATE a SET x = 1; UPDATE b SET y = 2"], [])
    assert con.executed == [("UPDATE a SET x = 1", True), ("UPDATE b SET y = 2", True)]
    assert kind == "TrialFailed" and message.startswith("statement 1, part 2 failed: no table b")


def cases() -> dict[str, tuple[FakeConnection, list[str], list[str]]]:
    """Each case afresh: its stand-in connection records what ran on it."""
    return {
        "ok": (
            FakeConnection(
                answers={
                    "UPDATE t SET x = 2": Cursor("UPDATE 3", [], []),
                    "SELECT x, y FROM t": Cursor(
                        "SELECT 3", [(2, None), (2, "b"), (2, "c")], ["x", "y"]
                    ),
                }
            ),
            ["UPDATE t SET x = 2"],
            ["SELECT x, y FROM t"],
        ),
        "second fails": (
            FakeConnection(answers={"bad": error("42601", 'syntax error at or near "bad"')}),
            ["INSERT INTO t VALUES (1)", "bad"],
            [],
        ),
        "not in a transaction": (
            FakeConnection(
                answers={"VACUUM t": error("25001", "VACUUM cannot run inside a transaction block")}
            ),
            ["VACUUM t"],
            [],
        ),
        "timeout": (
            FakeConnection(
                answers={
                    "SELECT pg_sleep(9)": psycopg.errors.QueryCanceled("canceling statement due to")
                }
            ),
            ["UPDATE t SET x = 1"],
            ["SELECT pg_sleep(9)"],
        ),
        "a commit missed": (FakeConnection(ends={"NOTIFY x"}), ["NOTIFY x"], []),
        "empty": (FakeConnection(), ["  ; -- nothing"], []),
        "checks only": (FakeConnection(), [], ["SELECT 1"]),
    }


@pytest.mark.parametrize("case", sorted(cases()))
def test_both_copies_of_the_executor_agree(case: str) -> None:
    con, statements, checks = cases()[case]
    ours = outcome(gateway.run_trial, con, statements, checks)
    rolled_back = con.rollbacks
    theirs_con, _, _ = cases()[case]
    theirs = outcome(service.run_trial, theirs_con, statements, checks)
    assert ours == theirs
    assert rolled_back == theirs_con.rollbacks == (1 if theirs_con.executed else 0)


def test_the_executors_answers() -> None:
    results = {name: outcome(gateway.run_trial, *case) for name, case in cases().items()}
    # Each value as text; a check returns at most row_limit (2) rows.
    assert results["ok"] == ("ok", ["UPDATE 3"], [(["x", "y"], [["2", None], ["2", "b"]])])
    assert results["second fails"] == (
        "TrialFailed",
        'statement 2 failed: syntax error at or near "bad". The transaction was rolled back: '
        "nothing was kept.",
    )
    kind, message = results["not in a transaction"]
    assert kind == "TrialFailed"
    assert message.startswith("statement 1 cannot run inside a transaction block")
    assert "cannot be previewed" in message
    assert results["timeout"] == (
        "TrialFailed",
        "check 1 timed out after 5s. The transaction was rolled back: nothing was kept.",
    )
    kind, message = results["a commit missed"]
    assert kind == "TrialFailed" and "statement 1 ended the transaction (DONE)" in message
    assert results["empty"] == ("TrialRefused", "statement 1 is empty")
    assert results["checks only"] == ("TrialRefused", "no statements to run")


def body(function: Any) -> str:
    """A function's code without its docstring, as the AST prints it."""
    import ast
    import inspect
    import textwrap

    [node] = ast.parse(textwrap.dedent(inspect.getsource(function))).body
    assert isinstance(node, ast.FunctionDef)
    first = node.body[0]
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
        node.body = node.body[1:]
    return ast.dump(node)


def test_the_service_copy_is_the_gateways_word_for_word() -> None:
    names = ("split_sql", "transaction_control", "trial_plan", "watched_execute", "failure_text")
    for name in (*names, "reason"):
        assert body(getattr(gateway, name)) == body(getattr(service, name)), name
    assert gateway.TRANSACTION_WORDS == service.TRANSACTION_WORDS
    assert gateway.CANCEL_SLACK_SECONDS == service.CANCEL_SLACK_SECONDS
    assert gateway.MAX_ROWS == service.MAX_ROWS


class Stuck(FakeConnection):
    """A statement that lifted the server's timeout: it runs until the client cancels it."""

    def execute(self, sql: str, prepare: bool = False) -> Cursor:
        self.executed.append((sql, prepare))
        for _ in range(500):
            if self.cancels:
                raise psycopg.errors.QueryCanceled("canceling statement due to user request")
            threading.Event().wait(0.01)
        raise AssertionError("not cancelled")


@pytest.mark.parametrize("copy", [gateway, service], ids=["gateway", "service"])
def test_a_statement_past_the_timeout_is_cancelled_from_the_client(
    copy: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(copy, "CANCEL_SLACK_SECONDS", 0.0)
    con = Stuck()
    with pytest.raises(copy.TrialFailed) as caught:
        copy.run_trial(con, ["SELECT pg_sleep(60)"], [], 10, 0.05)
    assert str(caught.value) == (
        "statement 1 timed out after 0.05s. The transaction was rolled back: nothing was kept."
    )
    assert con.cancels == 1 and con.rollbacks == 1


def test_a_quick_statement_is_not_cancelled() -> None:
    con = FakeConnection()
    gateway.run_trial(con, ["UPDATE t SET x = 1"], [], 10, 0.05)
    threading.Event().wait(0.1 + gateway.CANCEL_SLACK_SECONDS)
    assert con.cancels == 0


# --- the backends ---------------------------------------------------------------------------------


def test_the_direct_backend_refuses_before_it_connects(monkeypatch: pytest.MonkeyPatch) -> None:
    def connect(url: str, timeout: float) -> Any:
        raise AssertionError("connected")

    monkeypatch.setattr(gateway, "connect_writer", connect)
    with pytest.raises(TrialRefused):
        PostgresTrialWriter(WRITE_URL, 5).trial(["COMMIT"], [], 10)


def test_the_direct_backend_runs_on_a_connection_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    con = FakeConnection(answers={"SELECT 1": Cursor("SELECT 1", [(1,)], ["one"])})
    opened: list[tuple[str, float]] = []

    def connect(url: str, timeout: float) -> FakeConnection:
        opened.append((url, timeout))
        return con

    monkeypatch.setattr(gateway, "connect_writer", connect)
    got = PostgresTrialWriter(WRITE_URL, 7).trial(["UPDATE t SET x = 1"], ["SELECT 1"], 10)
    assert got == TrialResult(["DONE"], [QueryResult(["one"], [("1",)])])
    assert opened == [(WRITE_URL, 7)] and con.closed and con.rollbacks == 1


@pytest.fixture
def running_service(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, list[FakeConnection]]]:
    """The service on a free local port, its connections stand-ins (recorded)."""
    made: list[FakeConnection] = []

    def connect(timeout: float) -> FakeConnection:
        con = FakeConnection(answers={"SELECT x FROM t": Cursor("SELECT 1", [(2,)], ["x"])})
        made.append(con)
        return con

    monkeypatch.setattr(service, "connect", connect)
    server = ThreadingHTTPServer(("127.0.0.1", 0), service.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/", made
    finally:
        server.shutdown()
        server.server_close()


def test_the_service_answers_the_client(running_service: tuple[str, list[FakeConnection]]) -> None:
    url, made = running_service
    writer = ServiceTrialWriter(url, 5)
    got = writer.trial(["UPDATE t SET x = 2"], ["SELECT x FROM t"], 10)
    assert got == TrialResult(["DONE"], [QueryResult(["x"], [("2",)])])
    assert made[0].rollbacks == 1 and made[0].closed

    with pytest.raises(TrialRefused, match="transaction control"):
        writer.trial(["UPDATE t SET x = 2; COMMIT"], [], 10)
    assert len(made) == 1  # refused before a connection


def test_the_service_refuses_what_it_cannot_read(
    running_service: tuple[str, list[FakeConnection]],
) -> None:
    import urllib.error
    import urllib.request

    url, _ = running_service
    for body in (b"not json", b'{"statements": "COMMIT"}', b'{"statements": [], "row_limit": 0}'):
        request = urllib.request.Request(url + "trial", data=body, method="POST")
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=5)
        assert caught.value.code == 400
    assert service.answer({"statements": ["SELECT 1"], "timeout_seconds": 1e9})[0] == 200


def test_the_client_refuses_before_it_sends_a_request() -> None:
    # Nothing listens on port 9: a request would be "did not answer".
    with pytest.raises(TrialRefused, match="transaction control"):
        ServiceTrialWriter("http://127.0.0.1:9", 1).trial(["UPDATE t SET x = 1; COMMIT"], [], 10)


def test_an_unreachable_service_is_a_failure() -> None:
    with pytest.raises(TrialFailed, match="did not answer"):
        ServiceTrialWriter("http://127.0.0.1:9", 1).trial(["UPDATE t SET x = 1"], [], 10)


# --- the tool ------------------------------------------------------------------------------------


@dataclass
class StubWriter:
    answer: TrialResult | Exception = field(default_factory=lambda: TrialResult(["UPDATE 1"], []))
    calls: list[tuple[list[str], list[str], int]] = field(
        default_factory=list[tuple[list[str], list[str], int]]
    )

    def trial(
        self, statements: Sequence[str], checks: Sequence[str], row_limit: int
    ) -> TrialResult:
        self.calls.append((list(statements), list(checks), row_limit))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def shop(tmp_path: Path) -> DuckDBGateway:
    path = tmp_path / "shop.duckdb"
    duckdb.connect(str(path)).close()
    return DuckDBGateway(path)


def text_of(result: Any) -> str:
    assert isinstance(result, CallToolResult)
    return "\n".join(item.text for item in result.content if isinstance(item, TextContent))


async def test_without_a_writer_the_server_has_no_trial_write(tmp_path: Path) -> None:
    server = build_server(shop(tmp_path), load_config("full"))
    assert "trial_write" not in {tool.name for tool in await server.list_tools()}


async def test_with_a_writer_the_tool_is_served_and_not_read_only(tmp_path: Path) -> None:
    writer = StubWriter(
        TrialResult(["UPDATE 2"], [QueryResult(["n"], [("2",)]), QueryResult(["m"], [])])
    )
    server = build_server(shop(tmp_path), load_config("full"), trial_writer=writer)
    [tool] = [t for t in await server.list_tools() if t.name == "trial_write"]
    assert tool.annotations is not None and tool.annotations.read_only_hint is False
    assert "database" not in tool.input_schema["properties"]
    assert set(tool.input_schema["required"]) == {"statements"}
    assert "rolled back" in (tool.description or "")

    got = await server.call_tool(
        "trial_write", {"statements": ["UPDATE t SET x = 1"], "checks": ["SELECT n"]}
    )
    assert writer.calls == [(["UPDATE t SET x = 1"], ["SELECT n"], 1000)]
    assert text_of(got).splitlines() == [
        "Ran 1 statement(s) and 2 check(s) in one transaction, then rolled it back: nothing "
        "was kept.",
        "Statement 1: UPDATE 2",
        "Check 1:",
        "n",
        "-",
        "2",
        "(1 rows)",
        "Check 2:",
        "Query returned 0 rows",
    ]


async def test_a_refusal_and_a_failure_are_tool_errors(tmp_path: Path) -> None:
    for answer, words in (
        (TrialRefused("statement 1 is transaction control"), "Trial write refused: statement 1"),
        (TrialFailed("statement 2 failed: boom"), "Trial write failed: statement 2 failed: boom"),
    ):
        server = build_server(shop(tmp_path), load_config("full"), trial_writer=StubWriter(answer))
        with pytest.raises(ToolError, match=words):
            await server.call_tool("trial_write", {"statements": ["UPDATE t SET x = 1"]})


async def test_several_databases_take_the_database_argument(tmp_path: Path) -> None:
    writer = StubWriter()
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    gateways = {"shop": shop(tmp_path / "a"), "wh": shop(tmp_path / "b")}
    server = build_multi_server(gateways, load_config("full"), trial_writers={"shop": writer})
    [tool] = [t for t in await server.list_tools() if t.name == "trial_write"]
    assert "database" in tool.input_schema["required"]
    await server.call_tool("trial_write", {"database": "shop", "statements": ["DELETE FROM t"]})
    assert writer.calls == [(["DELETE FROM t"], [], 1000)]
    with pytest.raises(ToolError, match="off for this database; it is on for: shop"):
        await server.call_tool("trial_write", {"database": "wh", "statements": ["DELETE FROM t"]})


# --- the switch and the run's checks --------------------------------------------------------------


def settings_of(tmp_path: Path, entry: str) -> EffectiveConfig:
    path = tmp_path / "config.toml"
    path.write_text(f'[sources.shop]\nkind = "postgres"\nenv = "SHOP_URL"\n{entry}')
    return load(path)


def test_the_switch_takes_one_backend_and_an_address_without_a_credential(tmp_path: Path) -> None:
    from data_agent.cli import trial_write_entry, trial_writer

    assert trial_write_entry(settings_of(tmp_path, ""), "shop") == (None, None)
    assert trial_writer(settings_of(tmp_path, ""), "shop", {}, 5) is None
    url = settings_of(tmp_path, 'trial_write_url = "http://trial-write:8080"\n')
    assert isinstance(trial_writer(url, "shop", {}, 5), ServiceTrialWriter)
    direct = settings_of(tmp_path, f'trial_write_env = "{WRITE_ENV}"\n')
    assert isinstance(trial_writer(direct, "shop", {WRITE_ENV: WRITE_URL}, 5), PostgresTrialWriter)
    with pytest.raises(ValueError, match=f"variable {WRITE_ENV} is not set"):
        trial_writer(direct, "shop", {}, 5)
    both = settings_of(
        tmp_path, f'trial_write_env = "{WRITE_ENV}"\ntrial_write_url = "http://h:1"\n'
    )
    with pytest.raises(ValueError, match="not both"):
        trial_write_entry(both, "shop")
    for bad, words in (
        (f"http://u:{SECRET}@h:1", "holds no user, password or query"),
        (f"http://h:1/?token={SECRET}", "holds no user, password or query"),
        ("ftp://h", r"not an http\(s\) address"),
        ("http://h:port", r"not an http\(s\) address"),
    ):
        with pytest.raises(ValueError, match=words) as caught:
            trial_write_entry(settings_of(tmp_path, f'trial_write_url = "{bad}"\n'), "shop")
        assert SECRET not in str(caught.value)


def test_a_connection_string_as_the_variable_is_refused_without_repeating_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from data_agent.cli import trial_write_entry

    pasted = settings_of(tmp_path, f'trial_write_env = "{WRITE_URL}"\n')
    with pytest.raises(ValueError, match="variable name, not a connection string") as caught:
        trial_write_entry(pasted, "shop")
    assert SECRET not in str(caught.value)
    capture = support.stop_sessions(monkeypatch, support.fake_home(tmp_path))
    monkeypatch.setenv("SHOP_URL", "postgresql://reader@db.example/shop")
    config = support.write_config(
        tmp_path,
        f'[sources.shop]\nkind = "postgres"\nenv = "SHOP_URL"\ntrial_write_env = "{WRITE_URL}"\n',
    )
    argv, _ = support.query_args(tmp_path, "--config", str(config), database=False)
    argv[argv.index("--sandbox") + 1] = "docker"
    run = support.run_cli(capsys, argv)
    support.assert_refused_before_session(run, capture, "not a connection string")
    assert SECRET not in run.stderr + run.stdout


ONE_DATABASE = ["--postgres-env", "SHOP_URL"]
TWO_DATABASES = [
    *("--source", "shop", "postgres", "SHOP_URL"),
    *("--source", "other", "postgres", "SHOP_URL"),
]


@pytest.mark.parametrize("database", [ONE_DATABASE, TWO_DATABASES], ids=["one", "several"])
def test_a_server_started_on_its_own_refuses_the_direct_backend_with_a_local_sandbox(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    database: list[str],
) -> None:
    from data_agent import cli

    def built(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the server was built")

    monkeypatch.setattr(cli, "build_server", built)
    monkeypatch.setattr(cli, "build_multi_server", built)
    monkeypatch.setenv("SHOP_URL", "postgresql://reader@db.example/shop")
    monkeypatch.setenv(WRITE_ENV, WRITE_URL)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    argv = [
        *("mcp-server", "--config", str(direct_config(tmp_path)), *database),
        *("--sandbox", "local", "--workspace", str(workspace)),
    ]
    run = support.run_cli(capsys, argv)
    assert run.code == 2
    assert "trial_write_env" in run.stderr and "/proc" in run.stderr
    assert SECRET not in run.stderr + run.stdout


def direct_config(root: Path, backend: str = "") -> Path:
    sandbox = f'[sandbox]\nbackend = "{backend}"\n\n' if backend else ""
    return support.write_config(
        root,
        sandbox + '[sources.shop]\nkind = "postgres"\nenv = "SHOP_URL"\n'
        f'trial_write_env = "{WRITE_ENV}"\n',
    )


def test_the_direct_backend_is_refused_with_a_local_sandbox(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    capture = support.stop_sessions(monkeypatch, support.fake_home(tmp_path))
    monkeypatch.setenv("SHOP_URL", "postgresql://reader@db.example/shop")
    monkeypatch.setenv(WRITE_ENV, WRITE_URL)
    argv, _ = support.query_args(tmp_path, "--config", str(direct_config(tmp_path)), database=False)
    run = support.run_cli(capsys, argv)
    support.assert_refused_before_session(
        run, capture, "trial_write_env", "--sandbox local", "/proc"
    )
    assert SECRET not in run.stderr + run.stdout


def test_the_direct_backends_url_stays_in_the_servers_environment(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance "产品直连后端": not in argv (the CLI's, the MCP server's), not kept for a
    sandbox command, not in the event file; the SDK's environment, which the server inherits,
    holds it under its variable."""
    capture = support.stop_sessions(monkeypatch, support.fake_home(tmp_path))
    support.no_docker(monkeypatch)
    monkeypatch.setenv("SHOP_URL", "postgresql://reader@db.example/shop")
    monkeypatch.setenv(WRITE_ENV, WRITE_URL)
    argv, events_dir = support.query_args(
        tmp_path, "--config", str(direct_config(tmp_path)), database=False
    )
    argv[argv.index("--sandbox") + 1] = "docker"
    run = support.run_cli(capsys, argv)
    session = support.assert_session(run, capture)
    options = session.options
    assert options.env[WRITE_ENV] == WRITE_URL
    server = support.servers_of(options)[support.DATA_SERVER]
    assert SECRET not in json.dumps(server) + json.dumps(options.extra_args) + " ".join(argv)
    assert not reaches_local_commands(WRITE_ENV)
    assert SECRET not in support.events_text(events_dir)
    assert SECRET not in run.stdout + run.stderr


def test_a_web_run_carries_the_switch_and_its_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run form's config (`Launcher.config_args`) keeps `trial_write_env`, so a web run with
    a local sandbox is refused as `data-agent run` is."""
    capture = support.stop_sessions(monkeypatch, support.fake_home(tmp_path))
    monkeypatch.setenv("SHOP_URL", "postgresql://reader@db.example/shop")
    monkeypatch.setenv(WRITE_ENV, WRITE_URL)
    runs = tmp_path / "runs"
    runs.mkdir()

    def start_run(args: Sequence[str], cwd: Path) -> Any:
        raise AssertionError("not started")

    sources = [DataSource("shop", postgres_env="SHOP_URL")]
    given = load(direct_config(tmp_path / "server", "local"))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    flag, path = Launcher(RunsDir(runs), sources, start_run, given).config_args(run_dir, False)
    assert load(Path(path)).value("sources.shop.trial_write_env") == WRITE_ENV
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    argv = [
        *("run", "--task", "How many orders?", "--type", "query", flag, path),
        *("--workspace", str(workspace), "--events-dir", str(tmp_path / "events")),
    ]
    run = support.run_cli(capsys, argv)
    support.assert_refused_before_session(run, capture, "trial_write_env", "--sandbox local")
