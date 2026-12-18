"""Ticket 185: a LiveSQLBench task's network reaches only the model API's host, its database and
its trial-write service. The generated task.toml sets `[environment] network_mode = "no-network"`
and its compose drops `main`'s NET_RAW and gives Harbor's egress sidecar the services' names;
`evals ablate --benchmark livesqlbench` passes the model API's hostname to Harbor
(`--allow-agent-host`), or refuses to run without one. No Docker, no model: the files are parsed
and the Harbor command is built (Harbor faked as in tests/test_eval_ablate.py)."""

import json
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import yaml
from test_eval_ablate import FakeHarbor, lsb_tasks
from test_livesqlbench import query_records

from data_agent.run_config import PROFILES_DIR
from evals import ablate, livesqlbench
from evals.__main__ import main as evals_main

BASE_URL_ENV = "DATA_AGENT_BASE_URL"
LSB = "livesqlbench"


def allowed_hosts(call: list[str]) -> list[str]:
    return [call[i + 1] for i, a in enumerate(call) if a == "--allow-agent-host"]


def profile_host() -> str:
    """The hostname of the LSB base config's main model, read from the file itself."""
    data = tomllib.loads((PROFILES_DIR / f"{LSB}.toml").read_text())
    host = urlsplit(data["models"][data["roles"]["main"]]["base_url"]).hostname
    assert host
    return host


# --- the generated task ----------------------------------------------------------------------


def test_the_task_toml_environment_has_no_network():
    for gold in (False, True):
        data = tomllib.loads(livesqlbench.task_toml(query_records()[0], gold))
        # [environment], not [agent] alone: setup must be offline too (spec 实测 5).
        assert data["environment"]["network_mode"] == "no-network"
        assert "network_mode" not in data.get("agent", {})
        assert "network_mode" not in data.get("verifier", {})


def test_the_compose_drops_net_raw_and_names_the_services_on_the_sidecar():
    services: dict[str, Any] = yaml.safe_load(livesqlbench.compose("alien"))["services"]
    assert services["main"]["cap_drop"] == ["NET_RAW"]
    sidecar = services[livesqlbench.EGRESS_SIDECAR]
    assert sidecar == {
        "networks": {"default": {"aliases": [livesqlbench.DB_SERVICE, livesqlbench.TRIAL_SERVICE]}}
    }
    assert sidecar["networks"]["default"]["aliases"] == ["postgresql", "trial-write"]
    # Unchanged: the other services keep their own names and settings.
    assert set(services) == {
        "main",
        livesqlbench.DB_SERVICE,
        livesqlbench.TRIAL_SERVICE,
        livesqlbench.EGRESS_SIDECAR,
    }
    assert "cap_drop" not in services[livesqlbench.DB_SERVICE]


def test_the_sidecar_service_name_is_harbors():
    from harbor.environments.docker.docker import DockerEnvironment

    assert livesqlbench.EGRESS_SIDECAR == DockerEnvironment._EGRESS_CONTROL_SERVICE_NAME  # pyright: ignore[reportPrivateUsage]


# --- ablate: the model host ------------------------------------------------------------------


def test_the_host_comes_from_data_agent_base_url_first():
    environ = {BASE_URL_ENV: "https://models.example.test:8443/v1"}
    assert ablate.model_host(LSB, None, environ) == "models.example.test"
    assert ablate.model_host(LSB, "deepseek/deepseek-v4-pro", environ) == "models.example.test"


def test_without_the_variable_the_host_is_the_base_configs_main_model():
    assert ablate.model_host(LSB, None, {}) == profile_host()
    assert ablate.model_host(LSB, "deepseek/deepseek-flash", {}) == profile_host()


def test_the_host_follows_the_model_harbor_is_given(tmp_path: Path):
    (tmp_path / f"{LSB}.toml").write_text(
        '[models.a]\nbase_url = "https://a.example.test/x"\n'
        '[models.b]\nbase_url = "https://b.example.test/y"\n'
        '[roles]\nmain = "a"\n'
    )
    assert ablate.model_host(LSB, "provider/b", {}, profiles=tmp_path) == "b.example.test"
    assert ablate.model_host(LSB, "b", {}, profiles=tmp_path) == "b.example.test"


@pytest.mark.parametrize(
    "profile",
    [
        '[models.a]\ninput_price = 1.0\n[roles]\nmain = "a"\n',
        '[models.a]\nbase_url = "not-a-url"\n[roles]\nmain = "a"\n',
    ],
)
def test_without_any_host_model_host_stops_with_exit_2(tmp_path: Path, profile: str):
    (tmp_path / f"{LSB}.toml").write_text(profile)
    with pytest.raises(ablate.Stop) as stopped:
        # The model named: else the job config's, which the product's defaults give an endpoint.
        ablate.model_host(LSB, "provider/a", {}, profiles=tmp_path)
    assert stopped.value.code == 2
    assert BASE_URL_ENV in str(stopped.value)


def namespace(**extra: Any) -> Any:
    import argparse

    values: dict[str, Any] = {
        "benchmark": LSB,
        "tasks_dir": Path("tasks"),
        "agent_kwarg": [],
        "trace": False,
        "model": None,
    }
    return argparse.Namespace(**(values | extra))


def test_the_lsb_harbor_run_allows_the_host_from_the_variable(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(BASE_URL_ENV, "https://models.example.test/anthropic")
    call = ablate.harbor_run_args(namespace(), Path("jobs"), "full", ["lsb-a"], 1)
    assert allowed_hosts(call) == ["models.example.test"]


def test_the_lsb_harbor_run_falls_back_to_the_profile(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(BASE_URL_ENV, raising=False)
    call = ablate.harbor_run_args(namespace(), Path("jobs"), "full", ["lsb-a"], 1)
    assert allowed_hosts(call) == [profile_host()]


def test_a_data_eng_bench_harbor_run_is_unchanged(monkeypatch: pytest.MonkeyPatch):
    """data-eng-bench's isolation is ticket 186's; here it gets no host."""
    monkeypatch.setenv(BASE_URL_ENV, "https://models.example.test/anthropic")
    call = ablate.harbor_run_args(
        namespace(benchmark="data-eng-bench"), Path("jobs"), "full", ["dbt-a"], 1
    )
    assert allowed_hosts(call) == []


# --- ablate end to end (Harbor faked) --------------------------------------------------------

LSB_DEV = ["lsb-alpha_1"]


@pytest.fixture
def lsb_manifest(tmp_path: Path) -> Path:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"seed": 1, "dev": LSB_DEV, "holdout": ["lsb-beta_1"]}))
    return path


@pytest.fixture
def stand_ins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """tests/test_eval_ablate.py's autouse stand-ins: commit, balance, machine, wheels."""
    from evals import balance, readiness

    monkeypatch.setattr(ablate, "git_commit", lambda: "c0ffee")
    monkeypatch.setattr(ablate, "benchmark_commit", lambda _dir: "be4c4")
    monkeypatch.setenv("DATA_AGENT_MACHINE", "mac-colima")
    reply = {"is_available": True, "balance_infos": [{"currency": "USD", "total_balance": "500"}]}
    monkeypatch.setattr(balance, "fetch", lambda: reply)
    monkeypatch.setattr(ablate, "prefetch_wheels", lambda *_: None)
    monkeypatch.setattr(
        readiness,
        "check_environment",
        lambda *_: ({"free_disk_bytes": None, "docker_root": str(tmp_path)}, []),
    )


def ablate_lsb(lsb_manifest: Path, tmp_path: Path, *extra: str) -> list[str]:
    tasks = lsb_tasks(tmp_path / "tasks", False, LSB_DEV)
    return [
        *("ablate", "--benchmark", LSB, "--tasks-dir", str(tasks)),
        *("--manifest", str(lsb_manifest), "--out", str(tmp_path / "out"), "--budget", "10"),
        *("--split", "dev", "--config", "full", "--trials", "1", *extra),
    ]


@pytest.mark.usefixtures("stand_ins")
def test_ablate_passes_the_host_to_the_smoke_and_the_job(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, lsb_manifest: Path
):
    monkeypatch.setenv(BASE_URL_ENV, "https://models.example.test/anthropic")
    harbor = FakeHarbor()
    monkeypatch.setattr(ablate, "run_harbor", harbor)
    assert evals_main(ablate_lsb(lsb_manifest, tmp_path)) == 0
    assert harbor.calls and harbor.smoke
    for call in [*harbor.calls, *harbor.smoke]:
        assert allowed_hosts(call) == ["models.example.test"]


@pytest.mark.usefixtures("stand_ins")
def test_ablate_without_a_host_exits_2_before_anything_runs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    lsb_manifest: Path,
    capsys: pytest.CaptureFixture[str],
):
    """No DATA_AGENT_BASE_URL and a model the base config has no endpoint for: no host."""
    monkeypatch.delenv(BASE_URL_ENV, raising=False)
    harbor = FakeHarbor()
    monkeypatch.setattr(ablate, "run_harbor", harbor)
    argv = ablate_lsb(lsb_manifest, tmp_path, "--model", "provider/no-such-model")
    assert evals_main(argv) == 2
    assert BASE_URL_ENV in capsys.readouterr().err
    assert not harbor.calls and not harbor.smoke
    assert not (tmp_path / "out").exists()


# --- harbor job resume ---------------------------------------------------------------------


def test_a_job_config_keeps_the_allowed_host_for_resume():
    """`harbor job resume` takes no --allow-agent-host: it reloads the job's config.json
    (harbor/cli/jobs.py `resume`: `JobConfig.model_validate_json`), where `harbor run` put the
    host on each agent (`extra_allowed_hosts`, jobs.py:1547)."""
    from harbor.models.job.config import JobConfig
    from harbor.models.trial.config import AgentConfig

    config = JobConfig(agents=[AgentConfig(extra_allowed_hosts=["models.example.test"])])
    again = JobConfig.model_validate_json(config.model_dump_json())
    assert again.agents[0].extra_allowed_hosts == ["models.example.test"]
