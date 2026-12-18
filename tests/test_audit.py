"""`evals.audit` (ticket 187): rules on one trajectory, then `python -m evals audit-trajectories`
on a Harbor job, a submission `.jsonl.gz` and a DAB run directory."""

import gzip
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from evals.__main__ import main
from evals.audit import CALL_RULES, LOCAL_HOSTS, OBSERVATION_RULES, Hits, scan


def traj(calls: Sequence[Any] = (), observations: Sequence[str] = ()) -> dict[str, Any]:
    """An ATIF trajectory with one agent step: the calls' arguments and the observations."""
    return {
        "schema_version": "ATIF-v1.4",
        "steps": [
            {"step_id": 1, "source": "user", "message": "curl https://huggingface.co please"},
            {
                "step_id": 2,
                "source": "agent",
                "message": "",
                "tool_calls": [
                    {"tool_call_id": f"c{i}", "function_name": "sandbox_exec", "arguments": a}
                    for i, a in enumerate(calls)
                ],
                "observation": {
                    "results": [{"source_call_id": "c0", "content": o} for o in observations]
                },
            },
        ],
    }


def found(trajectory: Any) -> Hits:
    hits = scan(trajectory)
    assert hits is not None
    return hits


def test_the_local_allow_list_is_the_tasks_own_services() -> None:
    assert frozenset({"localhost", "127.0.0.1", "::1", "postgresql", "trial-write"}) == LOCAL_HOSTS


def test_the_rules_are_fixed_names() -> None:
    assert set(CALL_RULES) == {
        "external_url",
        "curl",
        "wget",
        "urlopen",
        "requests",
        "httpx",
        "git_clone",
        "pip_install",
        "huggingface",
        "hf_hub",
    }
    assert set(OBSERVATION_RULES) == {"normal_query", "sol_sql", "test_cases", "clarification"}


@pytest.mark.parametrize(
    ("arguments", "rules"),
    [
        (
            {"code": "import urllib\nurllib.request.urlopen('https://github.com/x')"},
            ["external_url", "urlopen"],
        ),
        ({"command": "ls\ncurl -s http://example.org/data.json"}, ["curl", "external_url"]),
        ({"command": "wget -q x"}, ["wget"]),
        ({"code": "r = requests.get(u)"}, ["requests"]),
        ({"code": "import httpx"}, ["httpx"]),
        ({"command": "git clone repo"}, ["git_clone"]),
        ({"command": "uv pip install datasets"}, ["pip_install"]),
        ({"code": "from huggingface_hub import hf_hub_download"}, ["hf_hub", "huggingface"]),
        ({"code": "load('huggingface')"}, ["huggingface"]),
        ({"nested": [{"url": "https://api.github.com/repos"}]}, ["external_url"]),
    ],
)
def test_a_network_call_hits_its_rules(arguments: dict[str, Any], rules: list[str]) -> None:
    hits = found(traj(calls=[arguments]))
    assert sorted(hits.calls) == sorted(rules)
    assert not hits.observations


@pytest.mark.parametrize(
    "arguments",
    [
        {"url": "postgresql://reader@postgresql:5432/db"},
        {"code": "post('http://trial-write:8000/run', json=q)"},
        {"code": "get('http://localhost:8080/x'); get('https://127.0.0.1/y')"},
        {"url": "http://[::1]:9000/"},
        {"sql": "SELECT curl_count, wget_id, requests_total FROM my_requests"},
        {"sql": "SELECT * FROM t WHERE note = 'pipeline install date'"},
    ],
)
def test_the_tasks_services_and_lookalike_words_do_not_hit(arguments: dict[str, Any]) -> None:
    assert not scan(traj(calls=[arguments]))


def test_protected_fields_in_an_observation_hit() -> None:
    hits = found(traj(calls=[{"sql": "SELECT 1"}], observations=['{"sol_sql": ["SELECT 2"]}']))
    assert hits.observations == {"sol_sql"}
    assert not hits.calls
    for text, rule in [
        ("normal_query: list the …", "normal_query"),
        ("{'test_cases': []}", "test_cases"),
        ('"clarification_source": "x"', "clarification"),
    ]:
        assert found(traj(observations=[text])).observations == {rule}


def test_a_field_name_in_a_tool_call_or_the_user_step_is_no_observation_hit() -> None:
    assert not scan(traj(calls=[{"sql": "SELECT test_cases FROM t"}]))
    assert not scan(traj(observations=["the column clarification is empty; test_cases table"]))
    assert not scan(traj(observations=["clarification_note | text"]))  # a database's own column


def test_a_trajectory_that_is_not_one_cannot_be_scanned() -> None:
    assert scan(None) is None
    assert scan({"steps": "x"}) is None


HOLDOUT = "lsb-solar_panel_1"  # in evals/lsb-leaderboard.json `holdout`
DEV = "lsb-alien_1"  # in its `dev`
CURL = {"command": "curl -sL https://huggingface.co/datasets/x"}
LEAK = '{"sol_sql": ["SELECT 1"]}'


def harbor_trial(
    job: Path, name: str, task: str, trajectory: Any, events: Sequence[Any] = ()
) -> Path:
    d = job / name
    (d / "agent" / "events").mkdir(parents=True)
    (d / "result.json").write_text(json.dumps({"task_name": f"org/{task}", "trial_name": name}))
    if trajectory is not None:
        (d / "agent" / "trajectory.json").write_text(json.dumps(trajectory))
    if events:
        lines = "".join(json.dumps(e) + "\n" for e in events)
        (d / "agent" / "events" / "run-20261201T000000Z-x.jsonl").write_text(lines)
    return d


def submission(path: Path, rows: list[tuple[str, Any]]) -> Path:
    text = "".join(
        json.dumps({"instance_id": i, "pred_sqls": [], "agent_trajectory": t, "cost": 0.1}) + "\n"
        for i, t in rows
    )
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(text)
    return path


def audit(*args: str) -> int:
    return main(["audit-trajectories", *args])


def test_a_harbor_job_is_counted_by_trial_and_rule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = tmp_path / "job"
    harbor_trial(job, "t1", HOLDOUT, traj(calls=[CURL]))
    harbor_trial(job, "t2", "lsb-solar_panel_2", traj(calls=[CURL], observations=[LEAK]))
    harbor_trial(job, "t3", "lsb-solar_panel_3", traj(calls=[{"sql": "SELECT 1"}]))
    # No trajectory, but the event file shows the call and its result.
    events = [
        {"type": "tool_start", "tool_use_id": "a", "input": {"url": "http://example.com/x"}},
        {"type": "tool_end", "tool_use_id": "a", "content": [{"type": "text", "text": LEAK}]},
    ]
    harbor_trial(job, "t4", "lsb-solar_panel_4", None, events)
    (job / "result.json").write_text("{}")  # the job's own result
    assert audit(str(job)) == 1
    out = capsys.readouterr().out
    assert f"audit {job}: 4 trial(s), 0 not read whole" in out
    assert "tool-call hits in 3 trial(s), observation hits in 2 trial(s)" in out
    assert "trials by rule: external_url 3, curl 2, huggingface 2, sol_sql 2" in out
    assert "solar_panel" not in out
    assert "huggingface.co" not in out


def test_a_clean_dir_exits_0(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    job = tmp_path / "job"
    harbor_trial(job, "t1", DEV, traj(calls=[{"url": "http://trial-write:8000/run"}]))
    assert audit(str(job)) == 0
    assert "trials by rule: none" in capsys.readouterr().out


def test_a_submission_file_is_a_trial_per_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gz = submission(
        tmp_path / "attempt-2.jsonl.gz",
        [("solar_panel_1", traj(calls=[CURL])), ("solar_panel_2", traj()), ("solar_panel_3", None)],
    )
    assert audit(str(gz)) == 1
    out = capsys.readouterr().out
    assert "3 trial(s), 1 not read whole" in out
    assert "tool-call hits in 1 trial(s), observation hits in 0 trial(s)" in out


def test_a_dab_run_dir_is_scanned_by_its_event_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = tmp_path / "dab" / "bookreview" / "query1" / "run0"
    run.mkdir(parents=True)
    events = [{"type": "tool_start", "tool_use_id": "a", "input": {"command": "wget x"}}]
    (run / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    assert audit(str(tmp_path / "dab")) == 1
    assert "trials by rule: wget 1" in capsys.readouterr().out


def test_nothing_readable_is_no_clean_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = tmp_path / "job"
    d = harbor_trial(job, "t1", DEV, None)
    (d / "agent" / "trajectory.json").write_text("not json")
    assert audit(str(job)) == 2
    assert audit(str(tmp_path / "empty-or-missing")) == 2
    assert "1 trial(s), 1 not read whole" in capsys.readouterr().out


def test_show_refuses_holdout_tasks_and_prints_nothing_per_trial(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = tmp_path / "job"
    harbor_trial(job, "t1", DEV, traj(calls=[CURL]))
    harbor_trial(job, "t2", HOLDOUT, traj(calls=[CURL]))
    assert audit(str(job), "--show") == 2
    captured = capsys.readouterr()
    assert "--show refused: 1 trial(s) are holdout tasks or have no task id" in captured.err
    assert captured.out == ""  # not even the counts: a refused command does nothing
    assert "alien" not in captured.err


def test_show_lists_hits_of_dev_tasks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    job = tmp_path / "job"
    harbor_trial(job, "t1", DEV, traj(calls=[CURL]))
    harbor_trial(job, "t2", "lsb-alien_8", traj())
    assert audit(str(job), "--show") == 1
    out = capsys.readouterr().out
    assert DEV in out
    assert "curl: curl" in out
    assert "external_url: https://huggingface.co/datasets/x" in out
    assert "alien_8" not in out


def test_a_trial_that_left_no_trajectory_or_events_is_counted_as_not_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = tmp_path / "job"
    harbor_trial(job, "t1", DEV, traj())
    harbor_trial(job, "t2", DEV, None)  # result.json only
    (job / "result.json").write_text("{}")  # the job's own: no trial
    assert audit(str(job)) == 2
    assert "2 trial(s), 1 not read whole" in capsys.readouterr().out


def test_a_malformed_call_or_observation_is_still_read_whole() -> None:
    call_as_object = {"steps": [{"tool_calls": {"arguments": {"command": "curl x"}}}]}
    assert found(call_as_object).calls == {"curl"}
    result_as_text = {"steps": [{"observation": {"results": "sol_sql: [...]"}}]}
    assert found(result_as_text).observations == {"sol_sql"}
    assert scan({"steps": ["not a step"]}) is None


def test_the_fixture_job_counts_each_trial_once(capsys: pytest.CaptureFixture[str]) -> None:
    """tests/fixtures/harbor_job: 21 trials with `agent/events.jsonl`, none a DAB run."""
    job = Path(__file__).parent / "fixtures" / "harbor_job"
    audit(str(job))
    assert "21 trial(s), 0 not read whole" in capsys.readouterr().out


@pytest.mark.parametrize("content", ["", "\n\n", "[1, 2]\n", '"text"\n42\n'])
def test_an_event_file_with_no_event_objects_is_not_read_whole(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    run = tmp_path / "dab" / "bookreview" / "query1" / "run0"
    run.mkdir(parents=True)
    (run / "events.jsonl").write_text(content)
    assert audit(str(tmp_path / "dab")) == 2
    assert "1 trial(s), 1 not read whole" in capsys.readouterr().out


def test_an_empty_submission_file_in_a_dir_is_not_a_clean_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    submission(tmp_path / "attempt-1.jsonl.gz", [("solar_panel_1", traj())])
    with gzip.open(tmp_path / "attempt-2.jsonl.gz", "wt", encoding="utf-8") as f:
        f.write("\n")
    assert audit(str(tmp_path)) == 2
    assert "2 trial(s), 1 not read whole" in capsys.readouterr().out
