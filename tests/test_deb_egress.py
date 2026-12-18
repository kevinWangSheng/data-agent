"""Ticket 186: a data-eng-bench trial's network reaches only the model API's host. The upstream
tasks stay as they are; a run-level compose overlay (`evals/configs/
data-eng-bench-egress.compose.yaml`) puts `main` in the network namespace of an egress sidecar
that lets out only `DA_MODEL_HOST`, and drops `main`'s NET_RAW. `evals ablate` passes the overlay
to Harbor (`--extra-docker-compose`) and sets `DA_MODEL_HOST` (the hostname of
`DATA_AGENT_BASE_URL`, else of the profile's base_url) for every Harbor process, a resume
included, or refuses to run without one. No Docker, no model: the overlay is parsed and Harbor is
faked as in tests/test_eval_ablate.py; `evals board`'s side is tests/test_deb_egress_board.py."""

import argparse
import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

# The ablate tests' autouse stand-ins (commit, balance, machine, wheels), applied here too.
from test_eval_ablate import (  # noqa: F401
    MANIFEST,
    FakeHarbor,
    StopWhen,
    account,
    benchmark,
    commit,
    machine,
    prefetched,
)

from data_agent.config import BASE_URL_ENV
from evals import ablate
from evals.__main__ import main as evals_main

DEB = "data-eng-bench"
OVERLAY = ablate.DEB_EGRESS_OVERLAY


def overlays(call: list[str]) -> list[str]:
    return [call[i + 1] for i, a in enumerate(call) if a == "--extra-docker-compose"]


class EnvHarbor(FakeHarbor):
    """FakeHarbor that also records, per call, the egress variables of the environment the
    `harbor` process would inherit (`ablate.run_harbor` passes `os.environ` on)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.envs: list[dict[str, str | None]] = []

    def __call__(self, args: list[str], log: Path, stop_when: StopWhen) -> tuple[int, str | None]:
        self.envs.append({k: os.environ.get(k) for k in ablate.DEB_EGRESS_ENV})
        return super().__call__(args, log, stop_when)


# --- the overlay ---------------------------------------------------------------------------


def overlay_services() -> dict[str, Any]:
    return yaml.safe_load(OVERLAY.read_text())["services"]


def test_the_overlay_puts_main_behind_its_sidecar_without_net_raw() -> None:
    services = overlay_services()
    assert services["main"]["network_mode"] == f"service:{ablate.DEB_EGRESS_SIDECAR}"
    assert services["main"]["cap_drop"] == ["NET_RAW"]
    assert services["main"]["depends_on"] == {
        ablate.DEB_EGRESS_SIDECAR: {"condition": "service_healthy"}
    }
    assert set(services) == {"main", ablate.DEB_EGRESS_SIDECAR}


def test_the_sidecar_allows_only_the_model_host_and_requires_it() -> None:
    sidecar = overlay_services()[ablate.DEB_EGRESS_SIDECAR]
    env = sidecar["environment"]
    assert env["EGRESS_CONTROL_INITIAL_NETWORK_MODE"] == "allowlist"
    # `:?`: compose refuses to start without the variable, so no trial runs unisolated.
    assert env["EGRESS_CONTROL_INITIAL_ALLOWED_HOSTS"].startswith("${DA_MODEL_HOST:?")
    assert sidecar["build"]["context"].startswith("${DA_EGRESS_SIDECAR_CONTEXT:?")
    assert sorted(sidecar["cap_add"]) == ["NET_ADMIN", "NET_RAW"]


def test_the_sidecar_is_not_harbors_own_service() -> None:
    """Harbor adds its own sidecar under its own name when a task's network is restricted; ours
    must not collide with it."""
    from harbor.environments.docker.docker import DockerEnvironment

    own = DockerEnvironment._EGRESS_CONTROL_SERVICE_NAME  # pyright: ignore[reportPrivateUsage]
    assert own != ablate.DEB_EGRESS_SIDECAR


def test_the_overlay_sets_no_timeout_or_resource_override() -> None:
    """The leaderboard's static checks look at timeout multipliers and resource overrides
    (data-eng-bench leaderboard/src/leaderboard/ci/static_analysis.py); the overlay touches
    neither."""
    for service in overlay_services().values():
        assert "deploy" not in service
        assert not {"cpus", "mem_limit", "memswap_limit", "shm_size"} & set(service)


# --- the variables ------------------------------------------------------------------------


def test_the_env_names_the_model_host_and_harbors_sidecar_context() -> None:
    from harbor.environments.docker import EGRESS_CONTROL_SIDECAR_CONTEXT_PATH

    env = ablate.deb_egress_env(None, {BASE_URL_ENV: "https://models.example.test:8443/v1"})
    assert env == {
        "DA_MODEL_HOST": "models.example.test",
        "DA_EGRESS_SIDECAR_CONTEXT": str(EGRESS_CONTROL_SIDECAR_CONTEXT_PATH),
    }
    assert (EGRESS_CONTROL_SIDECAR_CONTEXT_PATH / "Dockerfile").is_file()


def test_without_a_host_the_env_stops_with_exit_2(tmp_path: Path) -> None:
    (tmp_path / f"{DEB}.toml").write_text('[models.a]\ninput_price = 1.0\n[roles]\nmain = "a"\n')
    with pytest.raises(ablate.Stop) as stopped:
        ablate.deb_egress_env("provider/a", {}, profiles=tmp_path)
    assert stopped.value.code == 2
    assert BASE_URL_ENV in str(stopped.value)


# --- ablate's harbor run -------------------------------------------------------------------


def namespace(**extra: Any) -> argparse.Namespace:
    values: dict[str, Any] = {
        "benchmark": DEB,
        "tasks_dir": Path("tasks"),
        "agent_kwarg": [],
        "trace": False,
        "model": None,
    }
    return argparse.Namespace(**(values | extra))


def test_a_data_eng_bench_harbor_run_carries_the_overlay() -> None:
    call = ablate.harbor_run_args(namespace(), Path("jobs"), "full", ["dbt-a"], 1)
    assert overlays(call) == [str(OVERLAY)]
    assert Path(overlays(call)[0]).is_absolute()


def test_a_livesqlbench_harbor_run_has_no_overlay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BASE_URL_ENV, "https://models.example.test/anthropic")
    call = ablate.harbor_run_args(
        namespace(benchmark="livesqlbench"), Path("jobs"), "full", ["lsb-a"], 1
    )
    assert overlays(call) == []


# --- ablate end to end (Harbor faked) -------------------------------------------------------


@pytest.fixture
def manifest(tmp_path: Path) -> Path:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(MANIFEST))
    return path


def ablate_deb(manifest: Path, out: Path, *extra: str) -> list[str]:
    return [
        *("ablate", "--tasks-dir", "tasks", "--manifest", str(manifest)),
        *("--out", str(out), "--budget", "100", "--config", "full", *extra),
    ]


def test_ablate_gives_the_smoke_and_the_job_the_overlay_and_the_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, manifest: Path
) -> None:
    monkeypatch.setenv(BASE_URL_ENV, "https://models.example.test/anthropic")
    harbor = EnvHarbor()
    monkeypatch.setattr(ablate, "run_harbor", harbor)
    assert evals_main(ablate_deb(manifest, tmp_path / "out")) == 0
    assert harbor.calls and harbor.smoke
    for call in [*harbor.calls, *harbor.smoke]:
        assert overlays(call) == [str(OVERLAY)]
    for env in harbor.envs:
        assert env["DA_MODEL_HOST"] == "models.example.test"
        assert env["DA_EGRESS_SIDECAR_CONTEXT"]


def test_ablate_gives_a_resume_the_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, manifest: Path
) -> None:
    """`harbor job resume` reloads the overlay from the job's config.json, but compose reads the
    host from the resuming process's environment."""
    monkeypatch.setenv(BASE_URL_ENV, "https://models.example.test/anthropic")
    broken = {"yes": True}

    def outcome(config: str, task: str, attempt: int) -> tuple[float | None, str | None]:
        if attempt == 0 and broken["yes"]:
            return None, "ApiInternalServerError"
        return 1.0, None

    harbor = EnvHarbor(outcome)
    monkeypatch.setattr(ablate, "run_harbor", harbor)
    out = tmp_path / "out"
    assert evals_main(ablate_deb(manifest, out, "--skip-smoke")) == 2
    broken["yes"] = False
    for name in ablate.DEB_EGRESS_ENV:  # a new process: nothing left from the first
        monkeypatch.delenv(name)
    assert evals_main(ablate_deb(manifest, out, "--skip-smoke")) == 0
    assert harbor.calls[-1][:2] == ["job", "resume"]
    assert harbor.envs[-1]["DA_MODEL_HOST"] == "models.example.test"


def test_ablate_without_a_host_exits_2_before_anything_runs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    manifest: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No DATA_AGENT_BASE_URL and a model the base config has no endpoint for: no host."""
    monkeypatch.delenv(BASE_URL_ENV, raising=False)
    harbor = EnvHarbor()
    monkeypatch.setattr(ablate, "run_harbor", harbor)
    argv = ablate_deb(manifest, tmp_path / "out", "--model", "provider/no-such-model")
    assert evals_main(argv) == 2
    assert BASE_URL_ENV in capsys.readouterr().err
    assert not harbor.calls and not harbor.smoke
    assert not (tmp_path / "out").exists()
