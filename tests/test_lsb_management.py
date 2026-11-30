"""Ticket 168: LiveSQLBench's management tasks (generation, scoring, parity, reporting by category,
the statistics step) and the Lite/Full data variants.

No database, model, download or server: the scoring runs on a stand-in session, the statistics on
a stand-in executor. Fixture data is tests/fixtures/livesqlbench/ (invented records, ticket 127).
"""

import ast
import json
import tomllib
from pathlib import Path
from typing import Any

import pytest
from harbor.models.task.task import Task

from evals import livesqlbench, livesqlbench_parity, livesqlbench_verifier, report

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "livesqlbench"
PUBLIC = FIXTURE / "public.jsonl"
DB_ASSETS = FIXTURE / "db_assets"
PASSWORD = "unitTestWrite" + "Credential0168"
BOTH = ("Query", "Management")


def records() -> list[dict[str, Any]]:
    return livesqlbench.read_jsonl(PUBLIC)


def management_ids() -> list[str]:
    return [r["instance_id"] for r in records() if r["category"] == "Management"]


def answers(tmp_path: Path) -> Path:
    path = tmp_path / "hidden" / "answers.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        {
            "instance_id": r["instance_id"],
            "sol_sql": [f"UPDATE t SET v = 'SOLSQL-{r['instance_id']}-q7'"],
            "test_cases": [f"def test_case(): 'TESTCASE-{r['instance_id']}-q7'"],
            "external_knowledge": [f"EXTKNOW-{r['instance_id']}-q7"],
        }
        for r in records()
    ]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return path


def generate(tmp_path: Path, name: str = "tasks", **kwargs: Any) -> list[Path]:
    return livesqlbench.generate_tasks(
        PUBLIC, answers(tmp_path), DB_ASSETS, tmp_path / name, write_password=PASSWORD, **kwargs
    )


def files(task_dir: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(task_dir)): p.read_bytes() for p in task_dir.rglob("*") if p.is_file()
    }


# --- generation ---


def test_the_default_generates_the_query_tasks_byte_for_byte_as_before(tmp_path: Path) -> None:
    default = generate(tmp_path, "default")
    explicit = generate(tmp_path, "explicit", categories=("Query",))
    assert [t.name for t in default] == [t.name for t in explicit]
    assert all(files(a) == files(b) for a, b in zip(default, explicit, strict=True))
    assert not any(t.name == f"lsb-{iid}" for t in default for iid in management_ids())


def test_with_management_on_each_management_record_gets_a_task_harbor_reads(
    tmp_path: Path,
) -> None:
    default = {t.name: t for t in generate(tmp_path, "default")}
    both = {t.name: t for t in generate(tmp_path, "both", categories=BOTH)}
    assert set(both) == set(default) | {f"lsb-{iid}" for iid in management_ids()}
    for name, task_dir in default.items():
        assert files(both[name]) == files(task_dir)  # the query tasks are unchanged
    for iid in management_ids():
        task_dir = both[f"lsb-{iid}"]
        task = Task(task_dir)
        assert task.config.metadata.get("task_type") == "management"
        config = tomllib.loads((task_dir / "task.toml").read_text())
        query_config = tomllib.loads((next(iter(default.values())) / "task.toml").read_text())
        assert set(config["metadata"]) == set(query_config["metadata"])  # no new key
        payload = json.loads((task_dir / "tests" / "task_payload.json").read_text())
        assert payload["category"] == "Management" and payload["test_cases"]


def test_a_management_instruction_asks_for_statements_in_pred_json_and_holds_no_answer(
    tmp_path: Path,
) -> None:
    both = {t.name: t for t in generate(tmp_path, categories=BOTH)}
    for record in records():
        if record["category"] != "Management":
            continue
        task_dir = both[f"lsb-{record['instance_id']}"]
        text = (task_dir / "instruction.md").read_text()
        assert record["query"] in text and record["selected_database"] in text
        assert "/app/pred.json" in text and '"predicted_sql"' in text
        assert "in order" in text
        assert "answer the question" not in text  # not the query tasks' format
        for word in ("SOLSQL", "TESTCASE", "EXTKNOW", "sol_sql", "test_cases"):
            assert word not in text
        visible = b"".join(
            p.read_bytes() for p in (task_dir / "environment").rglob("*") if p.is_file()
        )
        assert b"SOLSQL" not in visible and b"TESTCASE" not in visible
        # Nothing asks the agent to run the change on the database (it has read-only tools).
        assert "execute them" not in text.lower() and "try" not in text.lower()


# --- scoring a management task ---

PRINTED = "PRINTED-" + "w4"
ASSERTED = "ASSERTED-" + "w4"


class Session:
    """A stand-in session: records what runs, fails any statement holding `FAIL`, and gives the
    test cases one helper."""

    def __init__(self) -> None:
        self.db_name = "orchard_ledger_process_1"
        self.conn = object()
        self.opened = False
        self.ran: list[list[str]] = []

    def open(self) -> None:
        self.opened = True

    def execute(self, sqls: Any) -> Any:
        self.ran.append(list(sqls))
        if any("FAIL" in s for s in sqls):
            return livesqlbench_verifier.Ran(
                rows=None, error="ActiveSqlTransaction", sqlstate="25001"
            )
        return livesqlbench_verifier.Ran(rows=[(7,)])

    def helpers(self) -> dict[str, Any]:
        return {"seven": lambda: 7}


def management_payload(**hidden: Any) -> dict[str, Any]:
    record = next(r for r in records() if r["category"] == "Management")
    return record | {"preprocess_sql": ["SET search_path = public"]} | hidden


def score(tmp_path: Path, payload: dict[str, Any], predicted: list[str]) -> tuple[int, Session]:
    session = Session()
    reward = livesqlbench_verifier.evaluate_management(payload, predicted, session, tmp_path)
    assert (tmp_path / "reward.txt").read_text().strip() == str(reward)
    return reward, session


def diagnostics(out: Path) -> dict[str, Any]:
    return json.loads((out / "diagnostics.json").read_text())


PASSING = (
    "def test_case(pred_sqls, sol_sqls, db_name, conn):\n"
    f"    print('{PRINTED}')\n"
    "    assert pred_sqls == ['UPDATE t SET v = 1']\n"
    "    assert sol_sqls == ['UPDATE t SET v = 2']\n"
    "    assert db_name == 'orchard_ledger_process_1' and conn is not None\n"
    "    assert seven() == pred_query_result[0][0] == 7\n"
    "    return 1\n"
)
FAILING = f"def test_case(pred_sqls, sol_sqls, db_name, conn):\n    assert False, '{ASSERTED}'\n"
RAISING = (
    f"def test_case(pred_sqls, sol_sqls, db_name, conn):\n    raise ValueError('{ASSERTED}')\n"
)
# Upstream execs with separate global and local dicts: a test case's own top-level names (its
# `from datetime import date` too) land in the locals, which `test_case` cannot see
# (evaluation.py:84-101), so both of these fail upstream as well.
OWN_HELPER = (
    "def helper():\n    return 1\n"
    "def test_case(pred_sqls, sol_sqls, db_name, conn):\n    assert helper() == 1\n"
)
USES_DATE = "def test_case(pred_sqls, sol_sqls, db_name, conn):\n    assert date(2020, 1, 2)\n"


def test_all_test_cases_passing_scores_1_after_the_preprocess_and_the_prediction(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = management_payload(sol_sql=["UPDATE t SET v = 2"], test_cases=[PASSING, PASSING])
    reward, session = score(tmp_path, payload, ["UPDATE t SET v = 1"])
    assert reward == 1
    assert session.opened
    assert session.ran == [["SET search_path = public"], ["UPDATE t SET v = 1"]]
    assert diagnostics(tmp_path) == {
        "reward": 1,
        "gold_answer": "present",
        "test_cases": 2,
        "tests_passed": 2,
        "outcome": "passed",
    }
    assert PRINTED not in capsys.readouterr().out


def test_a_failing_prediction_scores_0_and_runs_no_test_case(tmp_path: Path) -> None:
    payload = management_payload(sol_sql=["UPDATE t SET v = 2"], test_cases=[FAILING])
    reward, session = score(tmp_path, payload, ["VACUUM FAIL"])
    assert reward == 0
    assert session.ran[-1] == ["VACUUM FAIL"]
    found = diagnostics(tmp_path)
    assert (found["outcome"], found["error"], found["sqlstate"]) == (
        "predicted_error",
        "ActiveSqlTransaction",
        "25001",
    )
    assert "failed_tests" not in found


@pytest.mark.parametrize(
    ("test_code", "outcome", "error"),
    [
        (FAILING, "test_failed", "AssertionError"),
        (RAISING, "test_error", "ValueError"),
        (OWN_HELPER, "test_error", "NameError"),
        (USES_DATE, "test_error", "NameError"),
    ],
)
def test_a_test_case_that_fails_scores_0_and_says_nothing_of_its_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], test_code: str, outcome: str, error: str
) -> None:
    payload = management_payload(sol_sql=["UPDATE t SET v = 2"], test_cases=[PASSING, test_code])
    reward, _ = score(tmp_path, payload, ["UPDATE t SET v = 1"])
    assert reward == 0
    found = diagnostics(tmp_path)
    assert found["outcome"] == outcome
    assert found["tests_passed"] == 1
    assert found["failed_tests"] == [{"test": 2, "error": error}]
    printed = capsys.readouterr()
    for text in ((tmp_path / "diagnostics.json").read_text(), printed.out, printed.err):
        assert ASSERTED not in text and PRINTED not in text


def test_without_test_cases_a_prediction_that_runs_scores_1_as_upstream(tmp_path: Path) -> None:
    payload = management_payload(sol_sql=["UPDATE t SET v = 2"], test_cases=[])
    reward, _ = score(tmp_path, payload, ["UPDATE t SET v = 1"])
    assert reward == 1
    found = diagnostics(tmp_path)
    assert (found["test_cases"], found["outcome"]) == (0, "executed")


def test_without_a_gold_answer_a_management_task_scores_0_and_runs_nothing(
    tmp_path: Path,
) -> None:
    payload = management_payload(sol_sql=[], test_cases=[PASSING])
    reward, session = score(tmp_path, payload, ["UPDATE t SET v = 1"])
    assert reward == 0
    assert not session.opened and session.ran == []
    assert diagnostics(tmp_path) == {
        "reward": 0,
        "gold_answer": "missing",
        "outcome": "no_gold_answer",
    }


def test_the_script_writes_the_category_into_the_diagnostics(tmp_path: Path) -> None:
    payload_path = tmp_path / "task_payload.json"
    out = tmp_path / "verifier"
    for record in records():
        payload_path.write_text(json.dumps(record | {"sol_sql": []}))
        assert livesqlbench_verifier.main(payload_path, tmp_path / "pred.json", out) == 0
        assert diagnostics(out)["category"] == record["category"]


def test_psycopg2_is_imported_on_the_management_path_only() -> None:
    """The host imports the verifier (evals.livesqlbench); psycopg2 is in the `main` image."""
    tree = ast.parse(livesqlbench.VERIFIER_SCRIPT.read_text())
    top = {
        alias.name.split(".")[0]
        for node in tree.body
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module.split(".")[0]
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert "psycopg2" not in top


@pytest.mark.parametrize(
    ("sqlstate", "error"),
    [("25001", "ActiveSqlTransaction"), ("57014", "QueryCanceled")],
)
def test_the_real_session_classes_a_failure_by_psycopg2s_class_and_sqlstate(
    monkeypatch: pytest.MonkeyPatch, sqlstate: str, error: str
) -> None:
    import psycopg2.errors

    ran: list[str] = []
    # The server sets `pgcode` on a raised error; a stand-in raised here sets it on its class.
    raised = type(error, (psycopg2.errors.lookup(sqlstate),), {"pgcode": sqlstate})

    def perform(query: str, _db_name: str, conn: Any = None) -> Any:
        ran.append(query)
        if query == "FAIL":
            raise raised(f"{ASSERTED} message")
        return [(1,)], conn

    monkeypatch.setattr(livesqlbench_verifier, "perform_query_on_postgresql_databases", perform)
    session = livesqlbench_verifier.PostgresManagement("orchard_ledger", {})
    assert session.db_name == "orchard_ledger_process_1"
    assert session.execute(["SELECT 1"]) == livesqlbench_verifier.Ran(rows=[(1,)])
    found = session.execute(["SELECT 1", "FAIL", "SELECT 2"])
    assert found == livesqlbench_verifier.Ran(rows=None, error=error, sqlstate=sqlstate)
    assert ran == ["SELECT 1", "SELECT 1", "FAIL"]  # nothing after the failure


# --- the oracle and parity on management tasks ---


@pytest.mark.parametrize(
    ("outcome", "category"),
    [
        ("predicted_error", "predicted_error"),
        ("test_failed", "test_failed"),
        ("test_error", "test_error"),
        ("passed", None),
    ],
)
def test_the_oracle_classes_a_management_gold_that_did_not_score_1(
    outcome: str, category: str | None
) -> None:
    from evals.livesqlbench_parity import Side, oracle_category

    reward = 1 if category is None else 0
    assert oracle_category(Side(reward, outcome=outcome, category="Management")) == category


def test_upstream_test_cases_are_matched_by_their_number() -> None:
    from evals.livesqlbench_parity import upstream_flags

    two = "[evaluator] Starting test case 1/2\n[evaluator] Test case 1 passed.\n"
    two += "[evaluator] Starting test case 2/2\n"
    failed = two + "[evaluator][error] Test case 2 failed due to assertion error: x\n"
    assert "test_passed" not in upstream_flags(failed)
    assert {"test_failed", "tests_passed_1_of_2"} <= set(upstream_flags(failed))
    both = two + "[evaluator] Test case 2 passed.\n"
    assert {"test_passed", "tests_passed_2_of_2"} <= set(upstream_flags(both))
    assert "test_failed" not in upstream_flags(both)


def gold_case(task: str, ours: Any, upstream: Any) -> Any:
    from evals import livesqlbench_parity as lp

    case = lp.Case(task, Path(task), "gold", b"{}")
    return lp.Scored(case, ours, upstream, lp.compare(ours, upstream))


def summary_of(gold: list[Any]) -> dict[str, Any]:
    from evals import livesqlbench_parity as lp

    dev = {s.case.task for s in gold}
    return {
        "oracle": lp.oracle_summary(gold, dev),
        "parity_gold": lp.parity_summary(gold, dev, trials=False),
        "parity_trials": lp.parity_summary([], dev, trials=True),
        "scratch_removed": True,
    }


def test_a_gold_both_sides_score_0_for_the_same_reason_passes_the_oracle() -> None:
    """Upstream `passed()`'s measure (ticket 168 Context 4): a gold statement that cannot run in
    a transaction (25001) scores 0 on both sides; that is agreement, not a failed oracle."""
    from evals.livesqlbench_parity import Side, passed

    vacuum_ours = Side(
        0, outcome="predicted_error", error="ActiveSqlTransaction", category="Management"
    )
    vacuum_upstream = Side(0.0, flags=["active_sql_transaction", "execution_error"])
    right = (Side(1, outcome="passed", category="Management"), Side(1.0, flags=["test_passed"]))
    summary = summary_of(
        [gold_case("lsb-a_M_1", *right), gold_case("lsb-a_M_2", vacuum_ours, vacuum_upstream)]
    )
    assert passed(summary)
    assert summary["oracle"]["right"] == 1
    wrong = summary["oracle"]["dev_wrong"]
    assert wrong == [
        {
            "task": "lsb-a_M_2",
            "category": "predicted_error",
            "error": "ActiveSqlTransaction",
            "upstream_flags": ["active_sql_transaction", "execution_error"],
            "same_reason": True,
        }
    ]


@pytest.mark.parametrize(
    ("ours", "upstream"),
    [
        # Both 0, but upstream ran the gold and failed its test case: not the same reason.
        (
            {"reward": 0, "outcome": "predicted_error", "error": "ActiveSqlTransaction"},
            {"reward": 0.0, "flags": ["test_failed"]},
        ),
        # Both 0 on an error, but only ours is the transaction's.
        (
            {"reward": 0, "outcome": "predicted_error", "error": "ActiveSqlTransaction"},
            {"reward": 0.0, "flags": ["execution_error"]},
        ),
        # Upstream's prediction ran (its test cases started); the error was inside a test case.
        (
            {"reward": 0, "outcome": "predicted_error", "error": "ActiveSqlTransaction"},
            {
                "reward": 0.0,
                "flags": ["active_sql_transaction", "execution_error", "tests_passed_0_of_1"],
            },
        ),
        # Our test case failed where upstream's statement failed.
        (
            {"reward": 0, "outcome": "test_failed"},
            {"reward": 0.0, "flags": ["execution_error"]},
        ),
        # Upstream 1: a disagreement.
        ({"reward": 0, "outcome": "test_failed"}, {"reward": 1.0, "flags": ["test_passed"]}),
    ],
)
def test_a_gold_scored_0_for_another_reason_or_only_on_our_side_fails_the_oracle(
    ours: dict[str, Any], upstream: dict[str, Any]
) -> None:
    from evals.livesqlbench_parity import Side, passed

    summary = summary_of(
        [gold_case("lsb-a_M_1", Side(category="Management", **ours), Side(**upstream))]
    )
    assert not passed(summary)


def test_a_setup_failure_on_both_sides_is_reported_apart_and_is_no_disagreement() -> None:
    """Upstream's evaluator turns an exception in its try (no database) into reward 1
    (evaluator.py:191-219); ours writes no reward (`SetupError`)."""
    from evals.livesqlbench_parity import Side, compare

    ours = Side(None, outcome="verifier_error", error="OperationalError", setup_error=True)
    upstream = Side(1.0, flags=["reward_written", "unexpected_exception"])
    assert compare(ours, upstream) == "infra_failed"
    summary = summary_of([gold_case("lsb-a_M_1", ours, upstream)])
    assert summary["parity_gold"]["by_status"] == {"infra_failed": 1}
    assert summary["parity_gold"]["infra_failed"] == 1


@pytest.mark.parametrize(
    ("ours", "upstream"),
    [
        # Our script's own failure (no setup error) is ours, whatever upstream did.
        (
            {"outcome": "verifier_error", "error": "KeyError"},
            ["reward_written", "unexpected_exception"],
        ),
        # A setup failure of ours beside another upstream failure is not the case exempted.
        ({"outcome": "verifier_error", "setup_error": True}, ["evaluator_crashed"]),
    ],
)
def test_only_our_setup_failure_beside_upstreams_swallowed_exception_is_infra_failed(
    ours: dict[str, Any], upstream: list[str]
) -> None:
    from evals.livesqlbench_parity import Side, compare, parity_summary, passed

    status = compare(Side(None, **ours), Side(1.0, flags=upstream))
    assert status == "ours_no_reward"
    case = gold_case("lsb-a_M_1", Side(None, **ours), Side(1.0, flags=upstream))
    summary = summary_of([]) | {"parity_trials": parity_summary([case], set(), trials=True)}
    assert not passed(summary)


def test_a_gold_0_of_an_unmapped_category_is_not_the_same_reason() -> None:
    from evals.livesqlbench_parity import Side, passed

    case = gold_case(
        "lsb-a_M_1", Side(0, category="Management"), Side(0.0, flags=["reward_written"])
    )
    assert not passed(summary_of([case]))


def test_the_script_marks_a_database_setup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import psycopg

    def refused(self: object) -> None:
        raise psycopg.OperationalError("refused")

    monkeypatch.setattr(livesqlbench_verifier.PostgresExecute, "_connect", refused)
    payload_path = tmp_path / "task_payload.json"
    payload_path.write_text(json.dumps(management_payload(sol_sql=["UPDATE t SET v = 2"])))
    (tmp_path / "pred.json").write_text(json.dumps({"predicted_sql": ["UPDATE t SET v = 1"]}))
    out = tmp_path / "verifier"
    assert livesqlbench_verifier.main(payload_path, tmp_path / "pred.json", out) == 1
    found = diagnostics(out)
    assert (found["outcome"], found["setup_error"]) == ("verifier_error", True)


# --- the statistics step (`livesqlbench-parity stats`) ---


class Refused(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(f"{ASSERTED} {sqlstate}")
        self.sqlstate = sqlstate


class Rows:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows

    def fetchone(self) -> tuple[Any, ...]:
        return self.rows[0]


class Database:
    """A stand-in connection in autocommit mode: tracks the transaction and its savepoint as
    PostgreSQL does, refuses what the test names, and records every statement it was sent."""

    def __init__(self, refuse: dict[str, str]) -> None:
        self.refuse = refuse
        self.sent: list[str] = []
        self.in_transaction = False
        self.aborted = False

    def __call__(self, sql: str) -> None:
        self.sent.append(sql)
        word = sql.split()[0].upper()
        if word == "BEGIN":
            self.in_transaction = True
        elif word in ("COMMIT", "ROLLBACK") and not sql.upper().startswith("ROLLBACK TO"):
            self.in_transaction = self.aborted = False
        elif sql.upper().startswith("ROLLBACK TO"):
            self.aborted = False
        elif word == "SAVEPOINT" and not self.in_transaction:
            raise Refused("25P01")
        elif self.aborted:
            raise Refused("25P02")
        elif sql in self.refuse:
            self.aborted = self.in_transaction
            raise Refused(self.refuse[sql])


def test_each_gold_statement_runs_under_a_savepoint_and_a_failure_does_not_stop_the_rest() -> None:
    from evals.livesqlbench_parity import transaction_counts

    gold = [
        "UPDATE t SET v = 1",
        "VACUUM t",
        "create unique index concurrently i on t (v)",
        "COMMIT",
        "INSERT INTO t VALUES (2)",
        "DROP TABLE missing",
    ]
    db = Database({"VACUUM t": "25001", gold[2]: "25001", "DROP TABLE missing": "42P01"})
    found = transaction_counts(gold, db)
    assert found == [
        ["UPDATE", None],
        ["VACUUM", "25001"],
        ["CREATE INDEX CONCURRENTLY", "25001"],
        ["COMMIT", None],
        ["INSERT", None],  # after the gold's COMMIT, a new transaction
        ["DROP TABLE", "42P01"],
    ]
    assert db.sent[:2] == ["SET statement_timeout = '60s'", "BEGIN"]
    assert db.sent[-1] == "ROLLBACK"
    assert "ROLLBACK TO SAVEPOINT lsb_stats" in db.sent


def test_the_statistics_count_by_statement_and_by_task_and_class_other_errors() -> None:
    from evals.livesqlbench_parity import TaskStats, stats_lines, stats_summary

    tasks = [
        TaskStats(
            statements=[["VACUUM", "25001"], ["UPDATE", None]],
            test_cases=[
                "def test_case(p, s, d, conn):\n    conn.cursor()\n    ex_base(p, s, d, conn)"
            ],
        ),
        TaskStats(
            statements=[["VACUUM", "25001"], ["VACUUM", "25001"], ["DROP TABLE", "42P01"]],
            test_cases=[
                "import psycopg2\ndef test_case(p, s, d, conn):\n"
                "    performance_compare_by_qep(p, s, d, conn)\n    conn.commit()"
            ],
        ),
        TaskStats(statements=[["ALTER SYSTEM", "25001"]], test_cases=[]),
        TaskStats(statements=None, test_cases=[]),  # the probe failed
    ]
    summary = stats_summary(tasks)
    assert summary["tasks"] == 4 and summary["probe_failed"] == 1
    assert summary["statements"] == 6
    assert summary["in_transaction_25001"] == {"statements": 4, "tasks": 3}
    assert summary["by_kind"]["VACUUM"] == {"statements": 3, "25001": 3, "tasks": 2}
    assert summary["by_kind"]["UPDATE"] == {"statements": 1, "25001": 0, "tasks": 1}
    assert summary["other_errors_by_class"] == {"42": {"statements": 1, "tasks": 1}}
    assert summary["test_cases"]["helpers"] == {
        "ex_base": 1,
        "performance_compare_by_qep": 1,
    }
    assert summary["test_cases"]["conn_methods"] == {"commit": 1, "cursor": 1}
    assert summary["test_cases"]["psycopg2_tasks"] == 1
    assert summary["test_cases"]["performance_compare_by_qep_tasks"] == 1
    assert summary["test_cases"]["without_test_cases"] == 2
    text = "\n".join(stats_lines(summary))
    assert "VACUUM" in text and "25001" in text
    assert ASSERTED not in text and "def test_case" not in text


def test_the_stats_step_probes_each_management_task_and_prints_counts_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import subprocess

    from evals import livesqlbench_parity as lp

    monkeypatch.setenv(livesqlbench.WRITE_PASSWORD_ENV, PASSWORD)
    root = tmp_path / "root"
    livesqlbench.generate_tasks(
        PUBLIC,
        answers(tmp_path),
        DB_ASSETS,
        root / "tasks",
        write_password=PASSWORD,
        categories=BOTH,
    )
    probes: list[list[str]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"] and cmd[-1] == "-":
            probes.append(cmd)
            compile(kwargs["input"], "stats-probe", "exec")  # the probe is valid Python
            assert PASSWORD not in " ".join(cmd) and kwargs["env"]["PGPASSWORD"] == PASSWORD
            line = json.dumps(
                {
                    "preprocess_errors": 0,
                    "statements": [["VACUUM", "25001"]],
                    "table_owners": None,
                    "owner_passes": {},
                }
            )
            return subprocess.CompletedProcess(cmd, 0, f"LSB-STATS {line}\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    # The answer file holds one more management answer than there are measured tasks.
    given = answers(tmp_path)
    ghost = {"instance_id": "ghost_M_1", "sol_sql": ["VACUUM"], "test_cases": []}
    given.write_text(given.read_text() + json.dumps(ghost) + "\n")
    summary = lp.stats(root, given, run)
    assert len(probes) == len(management_ids())
    assert summary["in_transaction_25001"] == {"statements": 1, "tasks": 1}
    assert summary["answers_without_task"] == 1
    printed = capsys.readouterr().out
    for iid in [r["instance_id"] for r in records()] + ["ghost_M_1"]:
        assert iid not in printed
    assert "SOLSQL" not in printed and "TESTCASE" not in printed
    assert "without a measured task: 1" in printed


def test_the_shipped_probe_runs_as_the_container_runs_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The probe's whole text (its functions as `inspect` copies them, and the driver), executed
    in a namespace of its own with a stand-in psycopg: what `python3 -` does in the container."""
    import io
    import sys
    import types

    from evals.livesqlbench_parity import stats_probe

    class Composed(str):
        def format(self, *args: Any, **kwargs: Any) -> "Composed":
            return Composed(str.format(self, *(str(a) for a in args)))

    sql = types.ModuleType("psycopg.sql")
    sql.SQL = Composed  # pyright: ignore[reportAttributeAccessIssue]
    sql.Identifier = lambda name: f'"{name}"'  # pyright: ignore[reportAttributeAccessIssue]
    sql.Literal = lambda value: f"'{value}'"  # pyright: ignore[reportAttributeAccessIssue]
    work = Database({"VACUUM t": "25001"})
    admin: list[str] = []

    class Connection:
        def __init__(self, dbname: str) -> None:
            self.dbname = dbname

        def __enter__(self) -> "Connection":
            return self

        def __exit__(self, *_: Any) -> None:
            pass

        def execute(self, statement: str) -> Any:
            if self.dbname == "postgres":
                admin.append(str(statement))
            elif str(statement).startswith("SELECT"):  # ticket 170's owner and role queries
                return Rows([("root", 2)] if "tableowner" in str(statement) else [("root",)])
            else:
                work(str(statement))

    psycopg = types.ModuleType("psycopg")
    psycopg.sql = sql  # pyright: ignore[reportAttributeAccessIssue]
    psycopg.Error = Refused  # pyright: ignore[reportAttributeAccessIssue]
    psycopg.connect = lambda dbname, **_: Connection(dbname)  # pyright: ignore[reportAttributeAccessIssue]
    monkeypatch.setitem(sys.modules, "psycopg", psycopg)
    monkeypatch.setitem(sys.modules, "psycopg.sql", sql)
    for name in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD"):
        monkeypatch.setenv(name, "x")
    payload = {
        "selected_database": "orchard_ledger",
        "preprocess_sql": ["SET x = 1"],
        "sol_sql": ["UPDATE t SET v = 1", "VACUUM t"],
    }
    namespace: dict[str, Any] = {"open": lambda *_, **__: io.StringIO(json.dumps(payload))}
    exec(stats_probe(), namespace)
    line = capsys.readouterr().out.strip()
    assert line.startswith("LSB-STATS ")
    owner_pass = {"statements": [["UPDATE", None], ["VACUUM", "25001"]], "role_kept": True}
    assert json.loads(line.removeprefix("LSB-STATS ")) == {
        "preprocess_errors": 0,
        "statements": [["UPDATE", None], ["VACUUM", "25001"]],
        "table_owners": {"root": 2},
        "owner_passes": {"owner": owner_pass, "owner_schema_create": owner_pass},
    }
    assert work.sent[0] == "SET x = 1" and work.sent[-1] == "ROLLBACK"
    # A copy of its own from the template, any backend on it ended before each drop.
    assert (
        admin[0].startswith("SELECT pg_terminate_backend") and "'orchard_ledger_stats'" in admin[0]
    )
    assert admin[1:3] == [
        'DROP DATABASE IF EXISTS "orchard_ledger_stats"',
        'CREATE DATABASE "orchard_ledger_stats" WITH TEMPLATE "orchard_ledger_template"',
    ]
    assert admin[-1] == 'DROP DATABASE IF EXISTS "orchard_ledger_stats"'


def test_statement_kinds_name_keywords_only() -> None:
    from evals.livesqlbench_parity import statement_kind

    assert statement_kind("TRUNCATE orders") == "TRUNCATE"  # never the table's name
    assert statement_kind("-- note\nALTER SYSTEM SET work_mem = '8MB'") == "ALTER SYSTEM"
    assert statement_kind("CREATE OR REPLACE MATERIALIZED VIEW v AS SELECT 1") == (
        "CREATE MATERIALIZED VIEW"
    )
    assert statement_kind("DROP INDEX CONCURRENTLY i") == "DROP INDEX CONCURRENTLY"
    assert statement_kind("  ") == "OTHER"


# --- the data variants ---


def test_lite_and_full_have_their_own_data_dump_and_counts() -> None:
    """Their ROOTs are da-remote's (LSB, LSB_FULL; tests/test_da_remote.py), and one ROOT holds
    one variant (`test_a_root_holds_one_variant`)."""
    from evals import livesqlbench_server as server

    lite, full = server.variant("lite"), server.variant("full")
    for field in ("dataset", "revision", "dump_file_id", "source"):
        assert getattr(lite, field) != getattr(full, field), field
    assert (lite.tables, lite.columns, lite.tasks) == (175, 2286, 270)
    assert (full.tables, full.columns, full.tasks) == (244, 2011, 600)
    assert full.source == "birdsql/livesqlbench-base-full-v1@" + full.revision
    assert lite.source == livesqlbench.SOURCE and lite.inline and not full.inline


def test_a_root_holds_one_variant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from evals import livesqlbench_server as server

    monkeypatch.setenv(livesqlbench.WRITE_PASSWORD_ENV, PASSWORD)
    server.check_variant(tmp_path, server.variant("lite"))  # a ROOT before ticket 168: Lite
    server.check_variant(tmp_path, server.variant("full"), write=True)
    with pytest.raises(SystemExit, match="holds the full data"):
        server.prepare(tmp_path, tmp_path / "answers.jsonl", v=server.variant("lite"))


def prepared(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    databases: dict[str, str],
    extra: dict[str, Any] | None = None,
) -> tuple[Path, list[Any]]:
    """`prepare` on the fixture data, with stand-ins for the download and the images."""
    from evals import livesqlbench_server as server

    monkeypatch.setenv(livesqlbench.WRITE_PASSWORD_ENV, PASSWORD)
    table = tmp_path / "databases.json"
    table.write_text(json.dumps(databases))
    monkeypatch.setattr(server, "DATABASES", table)
    fetched: list[Any] = []

    def fetch(data: Path, v: Any = None) -> int:
        fetched.append(v)
        (data / "orchard_ledger").mkdir(parents=True, exist_ok=True)
        public = PUBLIC.read_text() + (json.dumps(extra) + "\n" if extra else "")
        (data / livesqlbench.PUBLIC_FILE).write_text(public)
        for db in ("orchard_ledger", "tide_gauges"):
            for p in (DB_ASSETS / db).iterdir():
                (data / db).mkdir(exist_ok=True)
                (data / db / p.name).write_bytes(p.read_bytes())
        return 0

    built: list[Any] = []
    monkeypatch.setattr(server, "fetch", fetch)
    monkeypatch.setattr(server, "images", lambda run, root, dbs, v=None: built.append((dbs, v)))
    root = tmp_path / "root"
    server.prepare(root, tmp_path / "answers.jsonl", v=server.variant(name))
    return root, [fetched, built]


def test_prepare_full_takes_its_databases_from_its_data_and_writes_no_inline_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, (fetched, built) = prepared(tmp_path, monkeypatch, "full", {})
    assert fetched[0].name == "full"
    assert built == [(["orchard_ledger", "tide_gauges"], fetched[0])]
    tasks = sorted(p.name for p in (root / "tasks").iterdir())
    assert tasks == sorted(f"lsb-{r['instance_id']}" for r in records())
    assert not (root / "tasks-inline").exists()
    toml = tomllib.loads((root / "tasks" / tasks[0] / "task.toml").read_text())
    assert toml["metadata"]["source"] == fetched[0].source
    assert (root / "variant.txt").read_text() == "full\n"


def test_prepare_lite_stops_on_a_management_database_outside_the_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reef = records()[2] | {"instance_id": "reef_m1", "selected_database": "reef_survey"}
    with pytest.raises(SystemExit, match=r"databases \['reef_survey'\] are not in"):
        prepared(
            tmp_path,
            monkeypatch,
            "lite",
            {"lsb-orchard_q1": "orchard_ledger", "lsb-tide_q1": "tide_gauges"},
            extra=reef,
        )


def test_check_counts_lite_tasks_by_category_against_270(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import subprocess

    from evals import livesqlbench_server as server

    root, _ = prepared(
        tmp_path,
        monkeypatch,
        "lite",
        {"lsb-orchard_q1": "orchard_ledger", "lsb-tide_q1": "tide_gauges"},
    )
    capsys.readouterr()

    def run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, "", "")

    server.check(root, run)
    printed = capsys.readouterr().out
    assert f"FAIL  LiveSQLBench tasks: 3 in {root / 'tasks'}, 0 with a gold answer (" in printed
    assert "query 2 (0 with a gold answer), management 1 (0 with a gold answer)" in printed
    assert f"FAIL  LiveSQLBench inline tasks: 2 in {root / 'tasks-inline'}" in printed


# --- reports by category ---


def lsb_trial(job: Path, task: str, reward: float, category: str | None) -> None:
    trial = job / f"{task}__x"
    (trial / "verifier").mkdir(parents=True)
    result = {"task_name": task, "verifier_result": {"rewards": {"reward": reward}}}
    (trial / "result.json").write_text(json.dumps(result))
    if category is not None:
        found = {"reward": reward, "outcome": "x", "category": category}
        (trial / "verifier" / "diagnostics.json").write_text(json.dumps(found))


def lsb_report(tmp_path: Path, trials: list[tuple[str, float, str | None]]) -> dict[str, Any]:
    from evals import report
    from evals.harbor import load_trials

    job = tmp_path / "job"
    for task, reward, category in trials:
        lsb_trial(job, task, reward, category)
    manifest = {"dev": [], "holdout": [t for t, _, _ in trials]}
    return report.write_report(
        load_trials(job),
        manifest,
        "holdout",
        tmp_path / "out",
        trials_per_task=1,
        benchmark=livesqlbench.BENCHMARK,
    )


def test_a_report_on_both_categories_scores_query_management_and_the_total(
    tmp_path: Path,
) -> None:
    found = lsb_report(
        tmp_path,
        [
            ("lsb-orchard_1", 1.0, "Query"),
            ("lsb-orchard_2", 1.0, "Query"),
            ("lsb-orchard_M_1", 1.0, "Management"),
            ("lsb-orchard_M_2", 0.0, None),  # no diagnostics: `_M_` in its id says management
        ],
    )
    by = found["by_category"]
    assert (by["query"]["accuracy"], by["query"]["n_tasks"]) == (100.0, 2)
    assert (by["management"]["accuracy"], by["management"]["n_tasks"]) == (50.0, 2)
    assert by["total"]["accuracy"] == found["accuracy"] == 75.0
    assert by["category_from_task_id"] == 1


def test_a_report_on_one_category_is_as_before(tmp_path: Path) -> None:
    found = lsb_report(tmp_path, [("lsb-orchard_1", 1.0, "Query"), ("lsb-orchard_2", 0.0, None)])
    assert "by_category" not in found


def test_the_ablation_table_gets_the_three_rows_when_the_reports_have_them() -> None:
    from evals import ablate

    def row(config: str, by: dict[str, Any] | None) -> dict[str, Any]:
        found: dict[str, Any] = {
            "config": config,
            "accuracy": 75.0,
            "accuracy_stderr": 1.0,
            "n_trials": 4,
            "cost_usd": 0.0,
            "uncached_input_tokens": 0,
            "cached_input_tokens": 0,
            "output_tokens": 0,
        }
        return found | ({"by_category": by} if by else {})

    by = {
        "query": {"accuracy": 100.0, "accuracy_stderr": 0.0, "n_tasks": 2, "n_trials": 2},
        "management": {"accuracy": 50.0, "accuracy_stderr": 5.0, "n_tasks": 2, "n_trials": 2},
        "total": {"accuracy": 75.0, "accuracy_stderr": 1.0, "n_tasks": 4, "n_trials": 4},
        "category_from_task_id": 1,
    }
    table: dict[str, Any] = {
        "split": "holdout",
        "n_tasks": 4,
        "trials_per_task": 1,
        "reference": "full",
        "contributions": [],
    }
    plain = ablate.markdown(table | {"configs": [row("full", None)]})
    assert "management" not in plain.lower()
    text = ablate.markdown(table | {"configs": [row("full", by)]})
    assert "| full | query | 100.0 | 0.0 | 2 |" in text
    assert "| full | management | 50.0 | 5.0 | 2 |" in text
    assert "| full | total | 75.0 | 1.0 | 4 |" in text
    assert "1 trial(s)" in text
    assert set(plain.splitlines()) <= set(text.splitlines())  # the rest is as before


def test_the_main_image_pins_psycopg2_as_upstream_does() -> None:
    dockerfile = (livesqlbench.IMAGES_DIR / "Dockerfile.main").read_text()
    assert '"psycopg2-binary==2.9.9"' in dockerfile


def test_parity_takes_its_dev_set_from_the_leaderboard_manifest() -> None:
    leaderboard = json.loads(report.LEADERBOARD_MANIFEST.read_text())
    dev = livesqlbench_parity.dev_set()
    assert dev == set(leaderboard["dev"])
    assert "lsb-alien_M_1" in dev  # a Lite management task is dev, not holdout


def test_no_full_task_shares_its_first_32_characters_with_a_dev_task() -> None:
    # da-remote pull judges a dev trial without result.json by `task[:32]` (evals/livesqlbench.py
    # module docstring); two Full ids may share a prefix, a Full id and a dev id may not.
    leaderboard = json.loads(report.LEADERBOARD_MANIFEST.read_text())
    dev = {task[:32] for task in leaderboard["dev"]}
    assert not {task[:32] for task in leaderboard["holdout"]} & dev
