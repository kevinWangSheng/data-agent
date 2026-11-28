"""The Harbor adapter (evals.harbor_agent): what Harbor sees from one `data-agent run`.

The adapter's real shell command runs locally, in place of the task container, against a stub
`data-agent` that writes a scripted event file and exits with a scripted code. A real run through
Harbor is in the ticket's Comments (spec: the adapter is proved by a real run).
"""

import asyncio
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
import yaml
from harbor.agents.installed.base import (
    AgentAuthenticationError,
    ApiRateLimitError,
    NonZeroAgentExitCodeError,
)
from harbor.environments.base import ExecResult
from harbor.models.agent.context import AgentContext
from harbor.models.job.config import JobConfig, RetryConfig
from harbor.models.trajectories import Trajectory

REPO_ROOT = Path(__file__).resolve().parents[1]
# evals/ is a directory of the repo, not an installed package.
sys.path.insert(0, str(REPO_ROOT))

from data_agent import run_config  # noqa: E402
from evals import harbor_agent  # noqa: E402
from evals.harbor_agent import DataAgent  # noqa: E402

JOB_CONFIG = REPO_ROOT / "evals" / "configs" / "data-eng-bench-duckdb.data-agent.yaml"

STUB = """\
import json, os, pathlib, sys
args = sys.argv[1:]
pathlib.Path(os.environ["STUB_ARGS"]).write_text(json.dumps(args))
events = pathlib.Path(args[args.index("--events-dir") + 1])
events.mkdir(parents=True, exist_ok=True)
(events / "run-1.jsonl").write_text(os.environ["STUB_EVENTS"])
print("the answer")
print("error: " + os.environ.get("STUB_STDERR", ""), file=sys.stderr)
sys.exit(int(os.environ["STUB_EXIT"]))
"""


def result_event(**overrides: Any) -> dict[str, Any]:
    return {
        "seq": 3,
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "num_turns": 4,
        "terminal_reason": "completed",
        "api_error_status": None,
        "api_error": None,
        "uncached_input_tokens": 1_000,
        "cached_input_tokens": 9_000,
        "output_tokens": 500,
        "cost_usd": 0.0123,
        "sdk_cost_usd": 0.5,
        "cost_basis": "price_table",
        "errors": [],
    } | overrides


VERSION_EVENT = {
    "seq": 0,
    "type": "version",
    "git_commit": "abc123",
    "skill_version": "def456",
    "config": "full",
    "model": "deepseek-flash",
}


def jsonl(*events: dict[str, Any]) -> str:
    return "".join(json.dumps(event) + "\n" for event in events)


class LocalEnvironment:
    """Runs commands with bash on this machine, as the task container would."""

    default_user = None

    def __init__(self, env: dict[str, str]) -> None:
        self.env = env
        self.commands: list[str] = []
        self.uploads: dict[str, Path] = {}

    async def exec(
        self,
        command: str,
        user: str | int | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout_sec: int | None = None,
    ) -> ExecResult:
        self.commands.append(command)
        proc = subprocess.run(
            ["bash", "-c", command],
            env=os.environ | self.env | (env or {}),
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return ExecResult(stdout=proc.stdout, stderr=proc.stderr, return_code=proc.returncode)

    async def upload_file(self, source_path: Path | str, target_path: str) -> None:
        self.uploads[target_path] = Path(source_path)

    async def upload_dir(self, source_dir: Path | str, target_dir: str) -> None:
        self.uploads[target_dir] = Path(source_dir)


# The adapter class installed under a test directory, and that directory.
type Local = tuple[type[DataAgent], Path]


@pytest.fixture
def local(tmp_path: Path) -> Local:
    """A DataAgent installed under tmp_path, with a stub in place of the real `data-agent`."""
    agent_dir = tmp_path / "installed-agent"
    bin_dir = agent_dir / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    stub = bin_dir / "data-agent"
    stub.write_text(f"#!{sys.executable}\n{STUB}")
    stub.chmod(0o755)
    cls = type("LocalDataAgent", (DataAgent,), {"AGENT_DIR": PurePosixPath(agent_dir)})
    return cls, tmp_path


def make_agent(
    cls: type[DataAgent],
    tmp_path: Path,
    model: str | None = "deepseek/deepseek-flash",
    **kwargs: Any,
) -> DataAgent:
    logs = tmp_path / "logs" / "agent"
    logs.mkdir(parents=True, exist_ok=True)
    return cls(
        logs_dir=logs,
        model_name=model,
        environment_logs_dir=PurePosixPath(logs),
        extra_env={"DATA_AGENT_API_KEY": "sk-test", "DATA_AGENT_BASE_URL": "https://llm.example"},
        **kwargs,
    )


def container_env(tmp_path: Path, exit_code: int, events: str, **extra: str) -> dict[str, str]:
    return {
        "DB_TYPE": "duckdb",
        "DUCKDB_PATH": "/app/database/retail.duckdb",
        "DBT_PROJECT_DIR_DUCKDB": "/app/dbt_models_duckdb",
        "STUB_ARGS": str(tmp_path / "args.json"),
        "STUB_EVENTS": events,
        "STUB_EXIT": str(exit_code),
        **extra,
    }


def run(agent: DataAgent, env: LocalEnvironment, instruction: str = "fix the model") -> None:
    asyncio.run(agent.run(instruction, env, AgentContext()))  # type: ignore[arg-type]


def stub_args(tmp_path: Path) -> list[str]:
    return json.loads((tmp_path / "args.json").read_text())


def test_runs_the_dbt_task_on_the_images_project_and_database(local: Local) -> None:
    cls, tmp_path = local
    agent = make_agent(cls, tmp_path, run_config="no-skill")
    env = LocalEnvironment(container_env(tmp_path, 0, jsonl(VERSION_EVENT, result_event())))
    run(agent, env, instruction="Fix `rpt_x`; don't touch $HOME")
    args = stub_args(tmp_path)

    def value(flag: str) -> str:
        return args[args.index(flag) + 1]

    assert value("--type") == "dbt"
    assert value("--workspace") == "/app"
    assert value("--duckdb") == "/app/database/retail.duckdb"
    # The base config, then the layer file, as the container has them (ticket 146).
    configs = [args[i + 1] for i, arg in enumerate(args) if arg == "--config"]
    assert configs == [
        f"{agent.AGENT_DIR}/profiles/data-eng-bench.toml",
        f"{agent.AGENT_DIR}/profiles/layers/no-skill.toml",
    ]
    assert "--no-dictionary-cache" in args
    assert value("--task") == "Fix `rpt_x`; don't touch $HOME"
    assert Path(value("--events-dir")).is_relative_to(agent.logs_dir)
    assert "the answer" in (agent.logs_dir / "data-agent.txt").read_text()


@pytest.mark.parametrize("benchmark", ["data-eng-bench", "livesqlbench"])
@pytest.mark.parametrize("layer", run_config.LAYER_NAMES)
def test_each_trial_passes_its_benchmarks_config_then_the_layer_file(
    tmp_path: Path, benchmark: str, layer: str
) -> None:
    """Ticket 146: both commands give `data-agent run` the benchmark's base config and the
    ablation's layer file at the container's link to the wheel's evaluation configs, each the
    checkout's file under evals/profiles/, and turn the value dictionary's cache off."""
    agent = make_agent(DataAgent, tmp_path, run_config=layer, benchmark=benchmark)
    words = shlex.split(agent._run_command("t"))  # pyright: ignore[reportPrivateUsage]
    configs = [words[i + 1] for i, word in enumerate(words) if word == "--config"]
    link = f"{DataAgent.AGENT_DIR}/profiles"
    assert configs == [f"{link}/{benchmark}.toml", f"{link}/layers/{layer}.toml"]
    in_checkout = [run_config.PROFILES_DIR / c.removeprefix(f"{link}/") for c in configs]
    assert in_checkout == list(run_config.profile_files(benchmark, layer))
    assert "--no-dictionary-cache" in words


def test_model_settings_reach_the_agent_and_the_model_comes_from_harbor(local: Local) -> None:
    cls, tmp_path = local
    agent = make_agent(cls, tmp_path, model="deepseek/deepseek-v4-pro")
    env = LocalEnvironment(container_env(tmp_path, 0, jsonl(result_event())))
    seen: dict[str, str] = {}
    original = env.exec

    async def spy(command: str, **kwargs: Any) -> ExecResult:
        seen.update(kwargs.get("env") or {})
        return await original(command, **kwargs)

    env.exec = spy  # type: ignore[method-assign]
    run(agent, env)
    assert seen["DATA_AGENT_API_KEY"] == "sk-test"
    assert seen["DATA_AGENT_BASE_URL"] == "https://llm.example"
    assert seen["DATA_AGENT_MODEL"] == "deepseek-v4-pro"


def test_dbt_defaults_to_the_target_the_image_parsed_with(local: Local) -> None:
    """data-eng-bench builds its image with `dbt ... --target dev` (base-image/Dockerfile:64) and
    the target is part of dbt's partial-parse key, so a bare `dbt run` re-parsed the whole project
    on each trial's first call (43-83 s). DBT_TARGET is dbt's own variable for `--target`."""
    cls, tmp_path = local
    env = LocalEnvironment(container_env(tmp_path, 0, jsonl(result_event())))
    run_envs: list[dict[str, str]] = []
    original = env.exec

    async def spy(command: str, **kwargs: Any) -> ExecResult:
        if "data-agent' run " in command or "data-agent run " in command:
            run_envs.append(kwargs.get("env") or {})
        return await original(command, **kwargs)

    env.exec = spy  # type: ignore[method-assign]
    run(make_agent(cls, tmp_path), env)
    assert [e.get("DBT_TARGET") for e in run_envs] == ["dev"]


def test_an_unfinished_agent_is_left_to_the_verifier(local: Local) -> None:
    """Exit 1 (turn or budget cap): an agent failure, scored by the verifier, never retried."""
    cls, tmp_path = local
    events = jsonl(result_event(subtype="error_max_turns", is_error=True))
    run(make_agent(cls, tmp_path), LocalEnvironment(container_env(tmp_path, 1, events)))


@pytest.mark.parametrize(
    ("status", "error"),
    [(429, ApiRateLimitError), (401, AgentAuthenticationError)],
)
def test_a_failed_model_call_raises_harbors_error_for_its_status(
    local: Local, status: int, error: type[Exception]
) -> None:
    cls, tmp_path = local
    events = jsonl(result_event(is_error=True, api_error_status=status))
    env = LocalEnvironment(container_env(tmp_path, 2, events, STUB_STDERR="API Error"))
    with pytest.raises(error):
        run(make_agent(cls, tmp_path), env)


@pytest.mark.parametrize(
    "message",
    [
        "API Error: Connection dropped (ECONNRESET)",
        "API Error: Connection closed before the response finished",
        "API Error: Unable to connect to API (ECONNREFUSED)",
        "API Error: Connection error.",
    ],
)
def test_a_model_call_that_lost_its_connection_is_retried(local: Local, message: str) -> None:
    """No HTTP status, and the CLI's message says the connection dropped."""
    cls, tmp_path = local
    final = result_event(is_error=True, terminal_reason="api_error", api_error=message)
    env = LocalEnvironment(container_env(tmp_path, 2, jsonl(final), STUB_STDERR="Connection"))
    with pytest.raises(NonZeroAgentExitCodeError) as raised:
        run(make_agent(cls, tmp_path), env)
    assert type(raised.value).__name__ in harbor_agent.TRANSIENT_ERRORS


@pytest.mark.parametrize(
    "message",
    [
        "API Error: Request timed out. Check your internet connection and proxy settings",
        "API Error: Request timed out.",
        "API Error: No response from API (waited 5m)",
        "API Error: Unable to connect to API: SSL certificate has expired",
        None,
    ],
)
def test_a_model_call_that_timed_out_or_failed_otherwise_is_not_retried(
    local: Local, message: str | None
) -> None:
    """Plan §7: timeouts are not retried, and neither is a failure the message does not show to
    be a dropped connection (or an event file from before the message was recorded)."""
    cls, tmp_path = local
    final = result_event(is_error=True, terminal_reason="api_error", api_error=message)
    env = LocalEnvironment(container_env(tmp_path, 2, jsonl(final), STUB_STDERR="API Error"))
    with pytest.raises(NonZeroAgentExitCodeError) as raised:
        run(make_agent(cls, tmp_path), env)
    assert type(raised.value).__name__ not in harbor_agent.TRANSIENT_ERRORS


def test_a_cut_short_event_line_does_not_hide_the_status(local: Local) -> None:
    """A run killed mid-write leaves half a line after the result event."""
    cls, tmp_path = local
    events = jsonl(result_event(is_error=True, api_error_status=429)) + '{"seq": 9, "ty'
    env = LocalEnvironment(container_env(tmp_path, 2, events))
    with pytest.raises(ApiRateLimitError):
        run(make_agent(cls, tmp_path), env)


def test_a_run_that_broke_without_a_status_keeps_harbors_own_classification(local: Local) -> None:
    cls, tmp_path = local
    env = LocalEnvironment(container_env(tmp_path, 2, "", STUB_STDERR="DATA_AGENT_API_KEY"))
    with pytest.raises(NonZeroAgentExitCodeError) as raised:
        run(make_agent(cls, tmp_path), env)
    assert type(raised.value).__name__ not in harbor_agent.TRANSIENT_ERRORS


def test_only_the_duckdb_variant_is_supported(local: Local) -> None:
    cls, tmp_path = local
    env = LocalEnvironment(container_env(tmp_path, 0, jsonl(result_event()), DB_TYPE="snowflake"))
    with pytest.raises(NonZeroAgentExitCodeError, match="DB_TYPE"):
        run(make_agent(cls, tmp_path), env)
    assert not (tmp_path / "args.json").exists()


def test_an_unknown_run_config_is_refused_before_any_trial() -> None:
    with pytest.raises(ValueError, match="run_config"):
        DataAgent.preflight({"run_config": "nope"})
    DataAgent.preflight({"run_config": "baseline"})


@pytest.mark.parametrize(
    ("kwargs", "expected"), [({}, 4000.0), ({"agent_timeout_sec": "1500"}, 1500.0)]
)
def test_the_agent_timeout_reaches_the_cli(
    local: Local, kwargs: dict[str, Any], expected: float
) -> None:
    """Ticket 54: Harbor's own timeout does not reach `run()`, so the trial's time limit is a
    plain kwarg (Harbor's Cline agent does the same), 4000 s by default (data-eng-bench's
    `task.toml`); `--ak` passes it as a string."""
    cls, tmp_path = local
    env = LocalEnvironment(container_env(tmp_path, 0, jsonl(result_event())))
    run(make_agent(cls, tmp_path, **kwargs), env)
    args = stub_args(tmp_path)
    assert float(args[args.index("--agent-timeout-sec") + 1]) == expected


def test_a_trial_runs_without_the_network(local: Local) -> None:
    """Ticket 98: an evaluation never passes `--network`, so the agent has no web tools."""
    cls, tmp_path = local
    env = LocalEnvironment(container_env(tmp_path, 0, jsonl(result_event())))
    run(make_agent(cls, tmp_path), env)
    assert "--network" not in stub_args(tmp_path)


def test_a_trial_runs_its_commands_in_the_task_container(local: Local) -> None:
    """Ticket 100: the task container is the sandbox (`--sandbox local`), and dbt writes the
    task's own database: `--dbt-target task`, given since ticket 140 made `scratch` the CLI's
    default."""
    cls, tmp_path = local
    env = LocalEnvironment(container_env(tmp_path, 0, jsonl(result_event())))
    run(make_agent(cls, tmp_path), env)
    args = stub_args(tmp_path)
    assert args[args.index("--sandbox") + 1] == "local"
    assert args[args.index("--dbt-target") + 1] == "task"


@pytest.mark.parametrize("value", [0, -5])
def test_a_non_positive_agent_timeout_is_refused_before_any_trial(value: float) -> None:
    with pytest.raises(ValueError, match="agent_timeout_sec"):
        DataAgent.preflight({"agent_timeout_sec": value})


def test_tokens_and_cost_are_filled_back_into_harbors_result(tmp_path: Path) -> None:
    logs = tmp_path / "agent"
    (logs / "events").mkdir(parents=True)
    (logs / "events" / "run-1.jsonl").write_text(jsonl(VERSION_EVENT, result_event()))
    agent = DataAgent(logs_dir=logs, model_name="deepseek/deepseek-flash")
    context = AgentContext()
    agent.populate_context_post_run(context)
    # Harbor counts cached tokens inside n_input_tokens (AgentContext).
    assert (context.n_input_tokens, context.n_cache_tokens) == (10_000, 9_000)
    assert context.n_output_tokens == 500
    assert context.cost_usd == pytest.approx(0.0123)
    assert context.model_usage is not None
    assert context.model_usage["deepseek-flash"].cost_usd == pytest.approx(0.0123)
    assert context.metadata is not None
    assert context.metadata["git_commit"] == "abc123"
    assert context.metadata["config"] == "full"
    assert context.metadata["cost_basis"] == "price_table"


def test_a_run_without_a_result_leaves_the_context_empty(tmp_path: Path) -> None:
    logs = tmp_path / "agent"
    (logs / "events").mkdir(parents=True)
    (logs / "events" / "run-1.jsonl").write_text(jsonl(VERSION_EVENT))
    agent = DataAgent(logs_dir=logs, model_name="deepseek/deepseek-flash")
    context = AgentContext()
    agent.populate_context_post_run(context)
    assert context.is_empty()


def test_a_trial_leaves_an_atif_trajectory_where_harbor_uploads_it(local: Local) -> None:
    cls, tmp_path = local
    agent = make_agent(cls, tmp_path)
    tool_start = {
        "seq": 1,
        "type": "tool_start",
        "tool": "Bash",
        "tool_use_id": "c1",
        "input": {"command": "dbt run"},
    }
    tool_end = {"seq": 2, "type": "tool_end", "tool_use_id": "c1", "content": "OK"}
    events = jsonl(VERSION_EVENT, tool_start, tool_end, result_event())
    run(agent, LocalEnvironment(container_env(tmp_path, 0, events)), instruction="fix rpt_x")
    agent.populate_context_post_run(AgentContext())
    # Harbor's uploader reads <trial>/agent/trajectory.json, the agent's logs_dir
    # (harbor/upload/uploader.py:680).
    trajectory = Trajectory.model_validate_json((agent.logs_dir / "trajectory.json").read_text())
    assert trajectory.steps[0].message == "fix rpt_x"
    assert trajectory.steps[1].tool_calls is not None
    assert trajectory.steps[1].tool_calls[0].arguments == {"command": "dbt run"}
    assert trajectory.final_metrics is not None
    assert trajectory.final_metrics.total_cost_usd == pytest.approx(0.0123)


def test_a_trial_without_an_event_file_has_no_trajectory_and_no_error(tmp_path: Path) -> None:
    logs = tmp_path / "agent"
    logs.mkdir()
    agent = DataAgent(logs_dir=logs, model_name="deepseek/deepseek-flash")
    context = AgentContext()
    agent.populate_context_post_run(context)
    assert not (logs / "trajectory.json").exists()
    assert context.is_empty()


@pytest.mark.parametrize(
    "data", [b"", b"not json\n", b'{"type": "text"', b"\xff\xfe\x00 not utf-8\n"]
)
def test_a_broken_event_file_leaves_no_trajectory_and_no_error(tmp_path: Path, data: bytes) -> None:
    logs = tmp_path / "agent"
    (logs / "events").mkdir(parents=True)
    (logs / "events" / "run-1.jsonl").write_bytes(data)
    agent = DataAgent(logs_dir=logs, model_name="deepseek/deepseek-flash")
    agent.populate_context_post_run(AgentContext())
    assert not (logs / "trajectory.json").exists()


def test_events_that_harbors_model_rejects_leave_no_trajectory(tmp_path: Path) -> None:
    logs = tmp_path / "agent"
    (logs / "events").mkdir(parents=True)
    bad_time = {"seq": 1, "ts": "yesterday", "type": "text", "text": "hi"}
    (logs / "events" / "run-1.jsonl").write_text(jsonl(VERSION_EVENT, bad_time, result_event()))
    agent = DataAgent(logs_dir=logs, model_name="deepseek/deepseek-flash")
    context = AgentContext()
    agent.populate_context_post_run(context)
    assert not (logs / "trajectory.json").exists()
    # Tokens and cost are still filled back.
    assert context.cost_usd == pytest.approx(0.0123)


@pytest.mark.parametrize(
    "corrupt",
    [
        {"output_tokens": "many", "cost_usd": [1]},
        # json.loads reads Infinity, which int() cannot convert.
        {"output_tokens": float("inf")},
        # float() accepts these, but they are no cost and json.dumps writes them as non-JSON.
        {"cost_usd": float("inf")},
        {"cost_usd": float("-inf")},
        {"cost_usd": float("nan")},
        {"cost_usd": -0.01},
    ],
)
def test_a_corrupt_result_event_leaves_no_trajectory_and_no_error(
    tmp_path: Path, corrupt: dict[str, Any]
) -> None:
    logs = tmp_path / "agent"
    (logs / "events").mkdir(parents=True)
    (logs / "events" / "run-1.jsonl").write_text(jsonl(VERSION_EVENT, result_event(**corrupt)))
    agent = DataAgent(logs_dir=logs, model_name="deepseek/deepseek-flash")
    context = AgentContext()
    agent.populate_context_post_run(context)
    assert not (logs / "trajectory.json").exists()
    assert context.is_empty()


def test_a_trajectory_that_cannot_be_written_is_no_error(tmp_path: Path) -> None:
    logs = tmp_path / "agent"
    (logs / "events").mkdir(parents=True)
    (logs / "events" / "run-1.jsonl").write_text(jsonl(VERSION_EVENT, result_event()))
    (logs / "trajectory.json").mkdir()
    agent = DataAgent(logs_dir=logs, model_name="deepseek/deepseek-flash")
    context = AgentContext()
    agent.populate_context_post_run(context)
    assert context.cost_usd == pytest.approx(0.0123)


def test_job_config_retries_only_transient_model_errors() -> None:
    """plan §7: retry rate limits, 5xx and disconnects; Harbor's default exclusions stay."""
    config = JobConfig.model_validate(yaml.safe_load(JOB_CONFIG.read_text()))
    assert config.retry.max_retries >= 1
    assert config.retry.include_exceptions == set(harbor_agent.TRANSIENT_ERRORS)
    assert config.retry.exclude_exceptions == RetryConfig().exclude_exceptions
    excluded = RetryConfig().exclude_exceptions or set()
    assert not set(harbor_agent.TRANSIENT_ERRORS) & excluded
    (agent,) = config.agents
    assert agent.import_path == "evals.harbor_agent:DataAgent"
    assert config.environment.env == {"DB_TYPE": "duckdb"}


@pytest.mark.parametrize(
    "name", ["data-eng-bench-duckdb.data-agent.yaml", "livesqlbench.data-agent.yaml"]
)
def test_job_configs_hold_no_agent_behaviour(name: str) -> None:
    """Ticket 146 (spec Q4): what the agent does is evals/profiles/'s; a job config keeps
    Harbor's fields, the benchmark whose tasks it runs and the trial's time limit."""
    data = yaml.safe_load((REPO_ROOT / "evals" / "configs" / name).read_text())
    for agent in data["agents"]:
        assert set(agent.get("kwargs") or {}) <= {"benchmark", "agent_timeout_sec"}, agent


def test_job_config_sets_no_override_the_leaderboard_rejects() -> None:
    """data-eng-bench leaderboard/src/leaderboard/ci/static_analysis.py fails a submission whose
    job config sets any of these."""
    config = JobConfig.model_validate(yaml.safe_load(JOB_CONFIG.read_text()))
    (agent,) = config.agents
    for key in ("override_timeout_sec", "override_setup_timeout_sec", "max_timeout_sec"):
        assert getattr(agent, key) is None, key
    for key in ("override_timeout_sec", "max_timeout_sec"):
        assert getattr(config.verifier, key) is None, key
    for key in ("override_cpus", "override_gpus", "override_memory_mb", "override_storage_mb"):
        assert getattr(config.environment, key) is None, key


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504, 529])
def test_rate_limits_and_server_errors_map_to_retried_errors(status: int) -> None:
    error = harbor_agent.status_error(status)
    assert error is not None and error.__name__ in harbor_agent.TRANSIENT_ERRORS


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 413])
def test_client_errors_are_never_retried(status: int) -> None:
    error = harbor_agent.status_error(status)
    assert error is None or error.__name__ not in harbor_agent.TRANSIENT_ERRORS


@pytest.fixture
def fake_uv(monkeypatch: pytest.MonkeyPatch) -> bytes:
    """uv's release archive, served without the network, with its checksum pinned."""
    archive = b"uv for aarch64"
    urls: list[str] = []

    def download(url: str, dest: Path) -> None:
        urls.append(url)
        dest.write_bytes(archive)

    monkeypatch.setattr(harbor_agent, "download", download)
    monkeypatch.setattr(harbor_agent, "_uv_archives", {})
    name, _ = harbor_agent.UV_ARCHIVES["aarch64"]
    digest = hashlib.sha256(archive).hexdigest()
    monkeypatch.setitem(harbor_agent.UV_ARCHIVES, "aarch64", (name, digest))
    return archive


def test_uv_archive_is_the_pinned_release_for_the_container_architecture(fake_uv: bytes) -> None:
    path = harbor_agent.uv_archive("aarch64")
    assert path.read_bytes() == fake_uv
    assert harbor_agent.uv_archive("aarch64") == path  # fetched once per process


def test_uv_archive_rejects_a_checksum_mismatch(
    fake_uv: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(harbor_agent.UV_ARCHIVES, "aarch64", ("uv-x", "0" * 64))
    with pytest.raises(RuntimeError, match="sha256"):
        harbor_agent.uv_archive("aarch64")


def test_uv_archive_rejects_an_unknown_architecture(fake_uv: bytes) -> None:
    with pytest.raises(RuntimeError, match="riscv64"):
        harbor_agent.uv_archive("riscv64")


# What evals.wheels.PROBE prints in data-eng-bench's image (python:3.12-slim) on a Mac.
PROBE_OUTPUT = json.dumps(
    {
        "markers": {
            "implementation_name": "cpython",
            "implementation_version": "3.12.13",
            "os_name": "posix",
            "platform_machine": "aarch64",
            "platform_python_implementation": "CPython",
            "platform_release": "6.8.0",
            "platform_system": "Linux",
            "platform_version": "#1 SMP",
            "python_full_version": "3.12.13",
            "python_version": "3.12",
            "sys_platform": "linux",
        },
        "libc": ["glibc", "2.36"],
    }
)


@pytest.fixture
def fake_wheelhouse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[Any]]:
    """evals.wheels.wheelhouse without the network: one wheel. Returns it and its calls."""
    house = tmp_path / "wheelhouse"
    house.mkdir()
    (house / "anyio-4.9.0-py3-none-any.whl").write_bytes(b"anyio")
    calls: list[Any] = []

    def wheelhouse(*args: Any) -> Path:
        calls.append(args)
        return house

    monkeypatch.setattr(harbor_agent, "wheelhouse", wheelhouse)
    return house, calls


def test_install_puts_the_locked_agent_in_its_own_virtualenv(
    tmp_path: Path, fake_uv: bytes, fake_wheelhouse: tuple[Path, list[Any]]
) -> None:
    recorded = LocalEnvironment({})

    async def no_exec(command: str, **_: Any) -> ExecResult:
        recorded.commands.append(command)
        stdout = PROBE_OUTPUT if command.startswith("python3 -c ") else ""
        return ExecResult(stdout=stdout, stderr="", return_code=0)

    recorded.exec = no_exec  # type: ignore[method-assign]
    agent = DataAgent(logs_dir=tmp_path, model_name="deepseek/deepseek-flash")
    seen: dict[str, str] = {}

    async def upload(source_path: Path | str, target_path: str) -> None:
        seen[target_path] = Path(source_path).read_text(errors="replace")

    recorded.upload_file = upload  # type: ignore[method-assign]
    asyncio.run(agent.install(recorded))  # type: ignore[arg-type]
    wheel = next(path for path in seen if path.endswith(".whl"))
    requirements = seen[next(path for path in seen if path.endswith("requirements.txt"))]
    assert "claude-agent-sdk==0.2.187" in requirements
    assert "--hash=sha256:" in requirements
    assert "dbt-core" not in requirements  # the image's dbt, not ours (plan §5)
    script = "\n".join(recorded.commands)
    assert f"{DataAgent.AGENT_DIR}/venv" in script
    assert wheel in script
    # uv is the pinned release archive, uploaded; nothing goes through pip (AGENTS.md).
    uv = next(path for path in seen if path.endswith(".tar.gz"))
    assert seen[uv] == fake_uv.decode()
    assert uv in script
    assert "-m pip" not in script and "pip install uv" not in script
    # The dependencies: the probed platform's wheels, uploaded beside the agent.
    house, ((_, lock, platform),) = fake_wheelhouse
    assert lock == REPO_ROOT / "uv.lock"
    assert (platform.machine, platform.python, platform.glibc) == ("aarch64", (3, 12), (2, 36))
    assert recorded.uploads == {f"{DataAgent.AGENT_DIR}/wheels": house}


class ContainerEnvironment(LocalEnvironment):
    """A LocalEnvironment whose uploads land on disk and whose python3 probes as
    data-eng-bench's image does."""

    async def exec(self, command: str, **kwargs: Any) -> ExecResult:  # type: ignore[override]
        if command.startswith("python3 -c "):
            self.commands.append(command)
            return ExecResult(stdout=PROBE_OUTPUT, stderr="", return_code=0)
        return await super().exec(command, **kwargs)

    async def upload_file(self, source_path: Path | str, target_path: str) -> None:
        await super().upload_file(source_path, target_path)
        Path(target_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_path, target_path)

    async def upload_dir(self, source_dir: Path | str, target_dir: str) -> None:
        await super().upload_dir(source_dir, target_dir)
        shutil.copytree(source_dir, target_dir, dirs_exist_ok=True)


# A stand-in for uv: logs its arguments and, installing the agent, leaves a `data-agent`.
FAKE_UV = """\
#!/bin/sh
echo "$@" >> "$UV_ARGS"
echo "uv: $*" >&2
case "$*" in
  *--no-deps*)
    bin="$(dirname "$0")/venv/bin"
    printf '#!/bin/sh\\nexit 0\\n' > "$bin/data-agent"
    chmod +x "$bin/data-agent";;
esac
exit "${UV_EXIT:-0}"
"""


def install_locally(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **env: str
) -> tuple[DataAgent, ContainerEnvironment, Path]:
    """Runs install()'s real script with bash, the agent directory under tmp_path."""
    root = tmp_path / "uv-src" / "uv-aarch64-unknown-linux-musl"
    root.mkdir(parents=True)
    (root / "uv").write_text(FAKE_UV)
    (root / "uv").chmod(0o755)
    archive = tmp_path / "uv-aarch64-unknown-linux-musl.tar.gz"
    subprocess.run(["tar", "-czf", str(archive), "-C", str(root.parent), root.name], check=True)
    monkeypatch.setattr(harbor_agent, "uv_archive", lambda arch: archive)
    agent_dir = tmp_path / "installed-agent"
    cls = type("LocalDataAgent", (DataAgent,), {"AGENT_DIR": PurePosixPath(agent_dir)})
    agent = make_agent(cls, tmp_path)
    uv_args = tmp_path / "uv-args.txt"
    environment = ContainerEnvironment({"UV_ARGS": str(uv_args), **env})
    asyncio.run(agent.install(environment))  # type: ignore[arg-type]
    return agent, environment, uv_args


def test_install_is_offline_and_logs_each_step_with_its_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_wheelhouse: tuple[Path, list[Any]]
) -> None:
    agent, environment, uv_args = install_locally(tmp_path, monkeypatch)
    house = f"{agent.AGENT_DIR}/wheels"
    assert environment.uploads[house] == fake_wheelhouse[0]
    calls = [call.split() for call in uv_args.read_text().splitlines()]
    assert len(calls) == 2  # the dependencies, then the agent's own wheel
    for args in calls:
        assert args[:2] == ["pip", "install"]
        assert {"--offline", "--no-index"} <= set(args)
        assert args[args.index("--find-links") + 1] == house
        assert not any(arg.startswith(("--index-url", "--extra-index-url")) for arg in args)
    assert "--require-hashes" in calls[0]
    log = (agent.logs_dir / "setup" / "install.log").read_text()
    assert log.startswith("host: wheels for CPython 3.12, glibc 2.36, aarch64 ready in ")
    assert "uv: pip install" in log  # the install's own output
    steps = re.findall(r"^\$ (\S+)", log, re.MULTILINE)
    assert [Path(step).name for step in steps] == [
        "tar",
        "python3",
        "uv",
        "uv",
        "data-agent",
        "ln",
    ]
    assert len(re.findall(r"^  \d+\.\d+ s$", log, re.MULTILINE)) == len(steps)
    assert re.search(r"^installed in \d+ s$", log, re.MULTILINE)
    # The run command's `--config` paths (ticket 146): a link to the wheel's configs in the
    # venv's site-packages, the checkout's layout under the package (test_packaging.py).
    link = Path(str(agent.profiles))
    assert link.is_symlink()
    target = Path(os.readlink(link))
    assert target.parts[-3:] == ("data_agent", "evals", "profiles")
    assert target.parent.parent.parent.is_relative_to(agent_venv := Path(str(agent.venv)))
    assert target.parent.parent.parent.name == "site-packages", agent_venv


def test_a_failed_install_fails_setup_and_leaves_its_output_in_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_wheelhouse: tuple[Path, list[Any]]
) -> None:
    with pytest.raises(NonZeroAgentExitCodeError):
        install_locally(tmp_path, monkeypatch, UV_EXIT="1")
    log = (tmp_path / "logs" / "agent" / "setup" / "install.log").read_text()
    assert "uv: pip install" in log
    assert "installed in" not in log


def test_the_agents_wheel_is_built_without_the_web_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An evaluation must not depend on the frontend build (hatch_build.py: DATA_AGENT_WHEEL_UI)."""
    calls: list[tuple[list[str], dict[str, str] | None]] = []

    def run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((args, kwargs.get("env")))
        if "build" in args:
            out = Path(args[args.index("--out-dir") + 1])
            (out / "data_agent-0.1.0-py3-none-any.whl").write_bytes(b"wheel")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(harbor_agent, "_built", None)
    monkeypatch.setattr(harbor_agent.subprocess, "run", run)
    monkeypatch.setattr(harbor_agent.tempfile, "mkdtemp", lambda prefix: str(tmp_path))
    wheel, _ = harbor_agent.build_artifacts()
    assert wheel.name == "data_agent-0.1.0-py3-none-any.whl"
    (env,) = [env for args, env in calls if "build" in args]
    assert env is not None
    assert env["DATA_AGENT_WHEEL_UI"] == "0"
    assert env["PATH"] == os.environ["PATH"]  # the rest of the environment is kept
