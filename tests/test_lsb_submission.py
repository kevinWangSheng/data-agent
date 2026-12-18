"""`python -m evals lsb-submission` (ticket 172) on fake Harbor jobs: two LiveSQLBench tasks x 3
trials, one trial without pred.json, one task with an extra infrastructure-error trial."""

import argparse
import gzip
import json
from pathlib import Path
from typing import Any

import pytest

from evals.__main__ import build_parser, main

QUERY_TASK = "lsb-alpha_1"
MGMT_TASK = "lsb-beta_M_2"
HOME = "/home/alice-dev"
FAKE_KEY = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"
# DeepSeek, Saturday 18:00 UTC: off peak, so billed is half the listed cost (evals.spend).
OFF_PEAK = "2026-11-28T18:00:00+00:00"


@pytest.fixture(autouse=True)
def machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """A fixed home and user for scrub, and none of the credentials of the real environment."""
    monkeypatch.setenv("HOME", HOME)
    for var in ("USER", "LOGNAME"):
        monkeypatch.setenv(var, "alice-dev")
    for var in ("DATA_AGENT_API_KEY", "DATA_AGENT_BASE_URL", "LSB_PG_WRITE_PASSWORD"):
        monkeypatch.delenv(var, raising=False)


def events(costs: list[float]) -> str:
    lines = [{"type": "version", "model": "deepseek-chat", "ts": OFF_PEAK}]
    lines += [{"type": "result", "cost_usd": c, "cost_basis": "price_table"} for c in costs]
    return "".join(json.dumps(e) + "\n" for e in lines)


def trial(
    job: Path,
    task: str,
    name: str,
    started: str,
    *,
    reward: float | None = 1.0,
    exception: str | None = None,
    pred: list[str] | None = None,
    trajectory: Any = None,
    category: str | None = None,
    diagnostics: dict[str, Any] | None = None,
    event_costs: tuple[list[float], ...] = ([0.02],),
    total_cost: float | None = None,
) -> Path:
    """A trial directory. Its trajectory's `final_metrics.total_cost_usd` is `total_cost`, by
    default the listed cost of all its event files; a given trajectory with a `final_metrics` key
    keeps its own."""
    d = job / name
    (d / "agent" / "events").mkdir(parents=True)
    result: dict[str, Any] = {
        "task_name": task,
        "trial_name": name,
        "started_at": started,
        "verifier_result": None if reward is None else {"rewards": {"reward": reward}},
        "exception_info": {"exception_type": exception} if exception else None,
        "agent_result": {"cost_usd": 0.5},
    }
    (d / "result.json").write_text(json.dumps(result))
    if pred is not None:
        (d / "agent" / "pred.json").write_text(
            json.dumps({"instance_id": task, "predicted_sql": pred})
        )
    traj = trajectory if trajectory is not None else {"schema_version": "ATIF-v1.4", "steps": []}
    if isinstance(traj, dict) and "final_metrics" not in traj:
        listed = sum(c for costs in event_costs for c in costs)
        total = listed if total_cost is None else total_cost
        traj = {**traj, "final_metrics": {"total_cost_usd": total}}
    (d / "agent" / "trajectory.json").write_text(json.dumps(traj))
    for i, costs in enumerate(event_costs):
        (d / "agent" / "events" / f"run-2026112{i}T000000Z-x.jsonl").write_text(events(costs))
    diag = dict(diagnostics or {})
    if category:
        diag["category"] = category
    if diag:
        (d / "verifier").mkdir()
        (d / "verifier" / "diagnostics.json").write_text(json.dumps(diag))
    return d


def sql(task: str, n: int) -> str:
    return f"SELECT {n} AS n_{task.replace('-', '_')} FROM t"


Overrides = dict[tuple[str, int], dict[str, Any]]


def make_job(tmp_path: Path, overrides: Overrides | None = None) -> Path:
    """Query task: three trials started out of name order (c, a, b); the second has no pred.json.
    Management task (no diagnostics: category by `_M_`): three trials and one infrastructure-error
    trial started between them."""
    overrides = overrides or {}
    job = tmp_path / "job"
    job.mkdir()
    starts = {"c": "2026-11-28T10:00:00Z", "a": "2026-11-28T11:00:00Z", "b": "2026-11-28T12:00:00Z"}
    for n, letter in enumerate(("c", "a", "b"), start=1):
        kwargs: dict[str, Any] = {
            "pred": None if letter == "a" else [sql(QUERY_TASK, n)],
            "reward": 1.0 if letter == "c" else 0.0,
            "category": "Query",
            "event_costs": ([0.02], [0.01, 0.03]),
        }
        kwargs.update(overrides.get((QUERY_TASK, n), {}))
        trial(job, QUERY_TASK, f"{QUERY_TASK}__{letter}", starts[letter], **kwargs)
    for n, start in enumerate(("10", "12", "13"), start=1):
        kwargs = {"pred": [sql(MGMT_TASK, n), "COMMIT"], "reward": 1.0}
        kwargs.update(overrides.get((MGMT_TASK, n), {}))
        trial(job, MGMT_TASK, f"{MGMT_TASK}__{n}", f"2026-11-28T{start}:00:00Z", **kwargs)
    trial(
        job,
        MGMT_TASK,
        f"{MGMT_TASK}__infra",
        "2026-11-28T11:00:00Z",
        reward=None,
        exception="ApiInternalServerError",
        pred=["SELECT 'infra'"],
    )
    return job


def export(job: Path, out: Path, *extra: str) -> int:
    return main(["lsb-submission", "--job", str(job), "--out", str(out), *extra])


def read(out: Path, attempt: int) -> list[dict[str, Any]]:
    with gzip.open(out / f"attempt-{attempt}.jsonl.gz", "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f.read().split("\n") if line.strip()]


def by_id(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["instance_id"]: r for r in rows}


def test_attempt_1_is_one_line_per_task_with_the_four_fields(tmp_path: Path) -> None:
    out = tmp_path / "submission"
    assert export(make_job(tmp_path), out, "--no-credential-check") == 0
    assert sorted(p.name for p in out.iterdir()) == [f"attempt-{i}.jsonl.gz" for i in (1, 2, 3)]
    rows = read(out, 1)
    assert len(rows) == 2
    assert all(set(r) == {"instance_id", "pred_sqls", "agent_trajectory", "cost"} for r in rows)
    first = by_id(rows)
    assert set(first) == {"alpha_1", "beta_M_2"}
    assert first["alpha_1"]["pred_sqls"] == [sql(QUERY_TASK, 1)]
    assert first["beta_M_2"]["pred_sqls"] == [sql(MGMT_TASK, 1), "COMMIT"]
    assert first["alpha_1"]["agent_trajectory"] == {
        "schema_version": "ATIF-v1.4",
        "steps": [],
        "final_metrics": {"total_cost_usd": 0.06},
    }


def test_attempt_i_is_each_tasks_i_th_valid_trial_by_started_at(tmp_path: Path) -> None:
    out = tmp_path / "submission"
    assert export(make_job(tmp_path), out, "--no-credential-check") == 0
    second, third = by_id(read(out, 2)), by_id(read(out, 3))
    # Query: by start c (1), a (2: no pred.json), b (3). Management: the infra trial is no trial.
    assert second["alpha_1"]["pred_sqls"] == []
    assert third["alpha_1"]["pred_sqls"] == [sql(QUERY_TASK, 3)]
    assert second["beta_M_2"]["pred_sqls"] == [sql(MGMT_TASK, 2), "COMMIT"]
    assert third["beta_M_2"]["pred_sqls"] == [sql(MGMT_TASK, 3), "COMMIT"]


def test_cost_is_the_listed_cost_summed_over_the_trials_event_files(tmp_path: Path) -> None:
    """Listed (the results' `cost_usd`), not billed: this off-peak run is billed half of it."""
    job = make_job(tmp_path)
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") == 0
    files = sorted((job / f"{QUERY_TASK}__c" / "agent" / "events").glob("*.jsonl"))
    assert len(files) == 2
    row = by_id(read(out, 1))["alpha_1"]
    assert row["cost"] == pytest.approx(0.06)  # 0.02 + 0.01 + 0.03
    assert row["cost"] == pytest.approx(row["agent_trajectory"]["final_metrics"]["total_cost_usd"])


def test_a_cost_unequal_to_the_trajectory_total_fails_with_counts_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # As the Harbor adapter writes it: the trajectory has the last event file's last result only.
    job = make_job(tmp_path, {(QUERY_TASK, 2): {"total_cost": 0.03}})
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") != 0
    assert not out.exists()
    assert list(tmp_path.iterdir()) == [job]
    captured = capsys.readouterr()
    assert "1 trial(s) have a cost unequal to their trajectory's total_cost_usd" in captured.err
    assert "alpha" not in captured.out + captured.err


def test_a_cost_within_a_millionth_of_the_trajectory_total_passes(tmp_path: Path) -> None:
    job = make_job(tmp_path, {(QUERY_TASK, 2): {"total_cost": 0.06 + 5e-7}})
    assert export(job, tmp_path / "submission", "--no-credential-check") == 0


def test_a_trajectory_without_a_total_cost_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    no_total = {"schema_version": "ATIF-v1.4", "steps": [], "final_metrics": None}
    job = make_job(tmp_path, {(MGMT_TASK, 3): {"trajectory": no_total}})
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") != 0
    assert not out.exists()
    assert "1 trial(s) have a cost unequal" in capsys.readouterr().err


def test_a_task_with_too_few_valid_trials_fails_with_counts_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = tmp_path / "job"
    job.mkdir()
    for n in (1, 2, 3):
        trial(job, QUERY_TASK, f"{QUERY_TASK}__{n}", f"2026-11-28T1{n}:00:00Z", pred=["SELECT 1"])
    for n in (1, 2):
        trial(job, MGMT_TASK, f"{MGMT_TASK}__{n}", f"2026-11-28T1{n}:00:00Z", pred=["SELECT 1"])
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") != 0
    assert not out.exists()
    captured = capsys.readouterr()
    assert "1 task(s) have fewer" in captured.err
    assert "beta" not in captured.out + captured.err


def test_the_command_has_no_option_to_pick_trials_per_task() -> None:
    commands = next(
        a
        for a in build_parser()._actions
        if isinstance(a, argparse._SubParsersAction)  # pyright: ignore[reportPrivateUsage]
    )
    sub = commands.choices["lsb-submission"]
    options = {o for a in sub._actions for o in a.option_strings}  # pyright: ignore[reportPrivateUsage]
    assert options == {
        "-h",
        "--help",
        "--job",
        "--out",
        "--no-credential-check",
        "--hostname",
        "--home",
        "--user",
    }


def test_the_trajectory_is_scrubbed_and_pred_sqls_kept(tmp_path: Path) -> None:
    leaky = {
        "steps": [
            {"message": f"key {FAKE_KEY} at 203.0.113.7, files in {HOME}/data-agent/runs/x"},
        ]
    }
    job = make_job(tmp_path, {(QUERY_TASK, 1): {"trajectory": leaky}})
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") == 0
    row = by_id(read(out, 1))["alpha_1"]
    text = json.dumps(row["agent_trajectory"])
    for secret in (FAKE_KEY, "203.0.113.7", HOME, "alice-dev"):
        assert secret not in text
    assert "[redacted-" in text
    assert row["pred_sqls"] == [sql(QUERY_TASK, 1)]


def test_a_trajectory_scrub_cannot_clean_fails_and_leaves_no_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    foreign = {"steps": [{"message": "log at /home/build-box-9/jobs/x"}]}
    job = make_job(tmp_path, {(MGMT_TASK, 2): {"trajectory": foreign}})
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") != 0
    assert not out.exists()
    assert list(tmp_path.iterdir()) == [job]  # no staging dir left either
    captured = capsys.readouterr()
    assert "scrub found 1 problem(s)" in captured.err
    assert "build-box-9" not in captured.out + captured.err


def test_scrub_changing_pred_sqls_fails_with_a_line_count_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    literal = "SELECT * FROM hosts WHERE ip = '198.51.100.23'"
    job = make_job(tmp_path, {(QUERY_TASK, 3): {"pred": [literal]}})
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") != 0
    assert not out.exists()
    assert list(tmp_path.iterdir()) == [job]
    captured = capsys.readouterr()
    assert "attempt-3.jsonl: scrub changed pred_sqls or instance_id in 1 line(s)" in captured.err
    assert "198.51.100.23" not in captured.out + captured.err


def test_categories_come_from_diagnostics_else_the_task_ids_m(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert export(make_job(tmp_path), tmp_path / "submission", "--no-credential-check") == 0
    out = capsys.readouterr().out
    # The management task has no diagnostics: 3 trials by `_M_`; the query task's say Query.
    assert "categories: 3 trial(s) by the task id's _M_" in out
    # Query rewards by start: 1, 0, 0; management: 1, 1, 1.
    assert "attempt 1: query 100.0% (1), management 100.0% (1), total 100.0% (2)" in out
    assert "attempt 2: query 0.0% (1), management 100.0% (1), total 50.0% (2)" in out
    assert "mean of attempts: query 33.3% sd 57.7 (min 0.0, max 100.0)" in out


def test_a_diagnostics_category_wins_over_the_task_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    over = {"category": "Query"}
    job = make_job(tmp_path, {(MGMT_TASK, n): over for n in (1, 2, 3)})
    assert export(job, tmp_path / "submission", "--no-credential-check") == 0
    out = capsys.readouterr().out
    assert "categories: 0 trial(s) by the task id's _M_" in out
    assert "attempt 1: query 100.0% (2), management n/a (0), total 100.0% (2)" in out


def test_without_gold_answers_the_export_succeeds_and_scores_say_not_scored(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = {"reward": 0.0, "diagnostics": {"gold_answer": "missing"}}
    overrides = {(task, n): missing for task in (QUERY_TASK, MGMT_TASK) for n in (1, 2, 3)}
    out = tmp_path / "submission"
    assert export(make_job(tmp_path, overrides), out, "--no-credential-check") == 0
    assert len(read(out, 1)) == 2
    printed = capsys.readouterr().out
    assert "scores: 未判分 6 of 6 trial(s)" in printed
    assert "attempt 1:" not in printed
    assert "mean of attempts" not in printed


def test_no_credential_and_no_opt_out_fails(tmp_path: Path) -> None:
    out = tmp_path / "submission"
    assert export(make_job(tmp_path), out) != 0
    assert not out.exists()


def test_the_opt_out_says_the_credential_check_was_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert export(make_job(tmp_path), tmp_path / "submission", "--no-credential-check") == 0
    assert "口令检查已跳过" in capsys.readouterr().out


def test_a_credential_in_the_export_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    password = "Plain-Writer-Pass-42"
    monkeypatch.setenv("LSB_PG_WRITE_PASSWORD", password)
    leaky = {"steps": [{"message": f"connected with {password}"}]}
    job = make_job(tmp_path, {(MGMT_TASK, 1): {"trajectory": leaky}})
    out = tmp_path / "submission"
    assert export(job, out) != 0
    assert not out.exists()
    captured = capsys.readouterr()
    assert "the write credential occurs 1 time(s)" in captured.err
    assert password not in captured.out + captured.err


def test_a_set_credential_absent_from_the_export_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LSB_PG_WRITE_PASSWORD", "Plain-Writer-Pass-42")
    assert export(make_job(tmp_path), tmp_path / "submission") == 0
    assert "口令检查已跳过" not in capsys.readouterr().out


def test_the_output_holds_counts_sizes_and_scores_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert export(make_job(tmp_path), tmp_path / "submission", "--no-credential-check") == 0
    captured = capsys.readouterr()
    printed = captured.out + captured.err
    for task in (QUERY_TASK, MGMT_TASK):
        assert task.removeprefix("lsb-") not in printed
        for n in (1, 2, 3):
            assert sql(task, n) not in printed
    assert "SELECT" not in printed
    assert "pred.json: missing 1, repaired 0, unparsable 0" in printed
    assert "attempt-1.jsonl.gz: 2 line(s), " in printed
    assert "1 infrastructure-error trial(s) left out" in printed


def test_an_existing_out_dir_is_refused(tmp_path: Path) -> None:
    out = tmp_path / "submission"
    out.mkdir()
    assert export(make_job(tmp_path), out, "--no-credential-check") != 0
    assert list(out.iterdir()) == []


def test_an_undecodable_event_file_fails_with_a_count_and_no_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = make_job(tmp_path)
    events_dir = job / f"{MGMT_TASK}__2" / "agent" / "events"
    (events_dir / "run-20261129T000000Z-y.jsonl").write_bytes(b"\xff\xfe not utf-8\n")
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") != 0
    assert not out.exists()
    assert list(tmp_path.iterdir()) == [job]
    captured = capsys.readouterr()
    assert "1 trial(s) have an unreadable event file" in captured.err
    assert "beta" not in captured.out + captured.err


def test_attempts_order_by_start_time_not_by_its_text(tmp_path: Path) -> None:
    """10:30+02:00 is 08:30 UTC, before 09:00Z, though it sorts after it as text."""
    job = tmp_path / "job"
    job.mkdir()
    starts = ["2026-11-28T09:00:00Z", "2026-11-28T10:30:00+02:00", "2026-11-28T11:00:00Z"]
    for n, start in enumerate(starts, start=1):
        trial(job, QUERY_TASK, f"{QUERY_TASK}__{n}", start, pred=[sql(QUERY_TASK, n)])
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") == 0
    assert read(out, 1)[0]["pred_sqls"] == [sql(QUERY_TASK, 2)]
    assert read(out, 2)[0]["pred_sqls"] == [sql(QUERY_TASK, 1)]


@pytest.mark.parametrize(
    ("call", "observation"),
    [
        ({"command": "curl -sL https://huggingface.co/datasets/birdsql/x"}, "ok"),
        ({"sql": "SELECT 1"}, '{"sol_sql": ["SELECT 2"]}'),
    ],
)
def test_a_trajectory_audit_hit_fails_with_counts_only_and_no_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], call: dict[str, Any], observation: str
) -> None:
    hit = {
        "schema_version": "ATIF-v1.4",
        "steps": [
            {
                "step_id": 1,
                "source": "agent",
                "message": "",
                "tool_calls": [{"tool_call_id": "c", "function_name": "x", "arguments": call}],
                "observation": {"results": [{"source_call_id": "c", "content": observation}]},
            }
        ],
    }
    job = make_job(tmp_path, {(MGMT_TASK, 2): {"trajectory": hit}})
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") != 0
    assert not out.exists()
    assert list(tmp_path.iterdir()) == [job]
    captured = capsys.readouterr()
    assert "trajectory audit: 1 of 6 trial(s) hit" in captured.err
    printed = captured.out + captured.err
    assert "beta" not in printed
    assert "huggingface.co" not in printed


def test_a_clean_export_says_the_audit_found_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    local = {"steps": [{"tool_calls": [{"arguments": {"url": "http://trial-write:8000/run"}}]}]}
    job = make_job(tmp_path, {(MGMT_TASK, 1): {"trajectory": local}})
    assert export(job, tmp_path / "submission", "--no-credential-check") == 0
    assert "trajectory audit: 0 of 6 trial(s) hit" in capsys.readouterr().out


def test_a_trajectory_the_audit_cannot_scan_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    damaged = {"steps": "damaged"}  # the fixture adds a matching total_cost_usd
    job = make_job(tmp_path, {(QUERY_TASK, 1): {"trajectory": damaged}})
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") != 0
    assert not out.exists()
    assert "trajectory audit: 1 trial(s) cannot be scanned" in capsys.readouterr().err


def test_a_nan_trajectory_total_fails(tmp_path: Path) -> None:
    job = make_job(tmp_path, {(QUERY_TASK, 1): {"total_cost": float("nan")}})
    out = tmp_path / "submission"
    assert export(job, out, "--no-credential-check") != 0
    assert not out.exists()
