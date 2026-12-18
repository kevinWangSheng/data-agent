"""Ticket 186, `evals board`: the leaderboard run's `harbor run -d` carries the data-eng-bench
egress overlay, and every Harbor process (smoke, batch, resume) gets `DA_MODEL_HOST`; without a
hostname board refuses to run. Harbor faked as in tests/test_eval_board.py."""

import os
from pathlib import Path
from typing import Any

import pytest
from test_eval_ablate import StopWhen

# The board tests' autouse stand-ins (commit, machine, balance, Docker, registry, manifest).
from test_eval_board import DEV, BoardHarbor, fakes  # noqa: F401

from data_agent.config import BASE_URL_ENV
from evals import ablate, board
from evals.__main__ import main as evals_main


def overlays(call: list[str]) -> list[str]:
    return [call[i + 1] for i, a in enumerate(call) if a == "--extra-docker-compose"]


class EnvBoardHarbor(BoardHarbor):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.envs: list[dict[str, str | None]] = []

    def __call__(self, args: list[str], log: Path, stop_when: StopWhen) -> tuple[int, str | None]:
        self.envs.append({k: os.environ.get(k) for k in ablate.DEB_EGRESS_ENV})
        return super().__call__(args, log, stop_when)


def board_argv(out: Path, *extra: str) -> list[str]:
    return ["board", "--config", "no-verifiers", "--out", str(out), "--budget", "100", *extra]


def test_board_harbor_run_carries_the_overlay(tmp_path: Path) -> None:
    from evals.__main__ import build_parser

    args = build_parser().parse_args(board_argv(tmp_path / "out"))
    call = board.harbor_run_args(args, tmp_path / "jobs", "all", [DEV], 3)
    assert "-d" in call
    assert overlays(call) == [str(ablate.DEB_EGRESS_OVERLAY)]


def test_board_gives_the_smoke_and_the_batch_the_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(BASE_URL_ENV, "https://models.example.test/anthropic")
    harbor = EnvBoardHarbor()
    monkeypatch.setattr(ablate, "run_harbor", harbor)
    assert evals_main(board_argv(tmp_path / "out", "--task", DEV)) == 0
    assert len(harbor.raw) == 2  # the smoke and the batch
    for call in harbor.raw:
        assert overlays(call) == [str(ablate.DEB_EGRESS_OVERLAY)]
    for env in harbor.envs:
        assert env["DA_MODEL_HOST"] == "models.example.test"
        assert env["DA_EGRESS_SIDECAR_CONTEXT"]


def test_board_gives_a_resume_the_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(BASE_URL_ENV, "https://models.example.test/anthropic")
    first: set[tuple[str, int]] = set()

    def outcome(config: str, task: str, attempt: int) -> tuple[float | None, str | None]:
        if attempt == 0 and (task, attempt) not in first:
            first.add((task, attempt))
            return None, "DockerDaemonError"
        return 1.0, None

    harbor = EnvBoardHarbor(outcome)
    monkeypatch.setattr(ablate, "run_harbor", harbor)
    out = tmp_path / "out"
    assert evals_main(board_argv(out, "--skip-smoke", "--task", DEV)) == 2
    for name in ablate.DEB_EGRESS_ENV:  # a new process: nothing left from the first
        monkeypatch.delenv(name)
    assert evals_main(board_argv(out, "--skip-smoke", "--task", DEV)) == 0
    assert harbor.raw[-1][:2] == ["job", "resume"]
    assert harbor.envs[-1]["DA_MODEL_HOST"] == "models.example.test"


def test_board_without_a_host_exits_2_before_anything_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(BASE_URL_ENV, raising=False)
    harbor = EnvBoardHarbor()
    monkeypatch.setattr(ablate, "run_harbor", harbor)
    out = tmp_path / "out"
    assert evals_main(board_argv(out, "--model", "provider/no-such-model")) == 2
    assert BASE_URL_ENV in capsys.readouterr().err
    assert not harbor.raw
    assert not out.exists()
