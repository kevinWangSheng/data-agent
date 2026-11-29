"""The deployment files (ticket 155): the Compose example, its config file, the product image's
Dockerfile and `.dockerignore`, read as files. Building and starting them is the integration
test's (tests/test_deploy_image.py); this one needs no Docker.

The path scheme is the research note's (docs/research/2026-11-27-sandbox-in-container-spike.md,
problem 2): one host directory bound at the same path inside data-agent's container, so a
sandbox's bind source (the run's workspace under `runs_dir`, a source's docs) names a path the
host's daemon has.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from data_agent.config import is_cloud, load_effective_config
from data_agent.run_config import REPO_ROOT
from data_agent.sandbox import SANDBOX_IMAGE

DEPLOY = REPO_ROOT / "deploy"
COMPOSE = DEPLOY / "docker-compose.yml"
CONFIG_EXAMPLE = DEPLOY / "config.example.toml"
DOCKERFILE = REPO_ROOT / "Dockerfile"
DOCKERIGNORE = REPO_ROOT / ".dockerignore"

# Compose's own `${VAR:-default}` / `${VAR}` interpolation, defaults only (an unset variable).
INTERPOLATION = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?-([^}]*))?\}")


def interpolated(value: Any) -> Any:
    """`value` as Compose reads it with no variable set: each reference becomes its default."""
    if isinstance(value, str):
        return INTERPOLATION.sub(lambda m: m.group(2) or "", value)
    if isinstance(value, list):
        return [interpolated(item) for item in value]
    if isinstance(value, dict):
        return {key: interpolated(item) for key, item in value.items()}
    return value


@pytest.fixture(scope="module")
def raw_compose() -> dict[str, Any]:
    return yaml.safe_load(COMPOSE.read_text())


@pytest.fixture(scope="module")
def compose(raw_compose: dict[str, Any]) -> dict[str, Any]:
    return interpolated(raw_compose)


@pytest.fixture(scope="module")
def service(compose: dict[str, Any]) -> dict[str, Any]:
    return compose["services"]["data-agent"]


def bind_pairs(service: dict[str, Any]) -> list[tuple[str, str]]:
    """The service's `source:target[:mode]` volumes as (source, target)."""
    pairs = []
    for volume in service["volumes"]:
        source, target, *_ = volume.split(":")
        pairs.append((source, target))
    return pairs


def same_path_binds(service: dict[str, Any]) -> list[str]:
    """The directories bound at the same path, the Docker socket aside."""
    return [
        source
        for source, target in bind_pairs(service)
        if source == target and source != "/var/run/docker.sock"
    ]


def test_the_service_mounts_the_docker_socket(service: dict[str, Any]) -> None:
    assert ("/var/run/docker.sock", "/var/run/docker.sock") in bind_pairs(service)
    # The socket's group, so data-agent reaches it without being root (research note, note 2).
    assert service["group_add"]


def test_the_socket_mount_says_it_is_the_hosts_docker() -> None:
    text = COMPOSE.read_text()
    line = text.splitlines().index(
        next(line for line in text.splitlines() if "/var/run/docker.sock:" in line)
    )
    nearby = "\n".join(text.splitlines()[max(0, line - 8) : line + 1]).lower()
    assert "root" in nearby and "host" in nearby


def test_the_data_directory_is_bound_at_the_same_path(service: dict[str, Any]) -> None:
    """Named volumes do not work (the note, problem 2): the daemon resolves a bind source on the
    host, so the run's workspace must be at the same path on both sides."""
    assert len(same_path_binds(service)) == 1
    assert not any(":" in v and not v.startswith("/") for v in service["volumes"])


def test_the_config_file_and_runs_dir_are_in_that_directory(service: dict[str, Any]) -> None:
    (data_dir,) = same_path_binds(service)
    config_path = Path(service["environment"]["DATA_AGENT_CONFIG"])
    assert config_path.is_relative_to(data_dir)
    # The example's paths name the Compose default, so the two agree unchanged.
    text = CONFIG_EXAMPLE.read_text()
    runs_dir = re.search(r'^runs_dir = "([^"]+)"', text, re.M)
    assert runs_dir is not None
    assert Path(runs_dir.group(1)).is_relative_to(data_dir)
    # Not the mount's root: a source's dbt_project or docs goes beside it, never inside.
    assert Path(runs_dir.group(1)) != Path(data_dir)


def test_the_service_runs_in_cloud_mode(service: dict[str, Any]) -> None:
    assert service["environment"]["DATA_AGENT_MODE"] == "cloud"


def test_the_service_has_a_fixed_hostname(service: dict[str, Any]) -> None:
    """Orphaned sandboxes are cleaned up by instance, the hostname (ticket 163)."""
    assert service["hostname"]


def test_the_port_is_published_on_the_hosts_loopback_only(service: dict[str, Any]) -> None:
    """Outside access goes through a reverse proxy (docs/deploy.md)."""
    assert service["ports"] == ["127.0.0.1:8765:8765"]


def test_the_healthcheck_asks_healthz(service: dict[str, Any]) -> None:
    test = " ".join(service["healthcheck"]["test"])
    assert "/healthz" in test


def test_the_sandbox_image_is_built_with_the_name_the_sandbox_starts(
    compose: dict[str, Any], service: dict[str, Any]
) -> None:
    """`DockerSandbox` starts `data-agent-sandbox` with `--pull never` (decisions.md Q8)."""
    sandbox = compose["services"]["sandbox-image"]
    assert sandbox["image"] == SANDBOX_IMAGE
    assert sandbox["build"]["context"] == "../sandbox-image"
    # Built, then done: data-agent starts only once it has been.
    condition = service["depends_on"]["sandbox-image"]["condition"]
    assert condition == "service_completed_successfully"
    assert sandbox["restart"] == "no"
    assert service["build"]["context"] == ".."


def test_no_secret_is_written_in_the_compose_file(raw_compose: dict[str, Any]) -> None:
    """Secrets come from the env file; the environment block holds no token, key or password."""
    environment = raw_compose["services"]["data-agent"]["environment"]
    for name in environment:
        assert not re.search(r"TOKEN|KEY|SECRET|PASSWORD|URL", name), name
    env_files = raw_compose["services"]["data-agent"]["env_file"]
    assert all(entry["required"] is False for entry in env_files)


def test_the_env_file_is_outside_the_repo(service: dict[str, Any]) -> None:
    """Outside the build context and the checkout: neither the image nor a commit takes it in."""
    for entry in service["env_file"]:
        path = Path(entry["path"])
        assert path.is_absolute() and not path.is_relative_to(REPO_ROOT), path


def test_the_example_config_loads_in_cloud_mode(tmp_path: Path) -> None:
    """Every key is one this version knows, and a path is never a `${VAR}` reference."""
    environ = {"HOME": str(tmp_path), "DATA_AGENT_MODE": "cloud"}
    config = load_effective_config([CONFIG_EXAMPLE], environ, {})
    assert is_cloud(config)
    assert config.value("server.host") == "0.0.0.0"
    # Cloud's locks (ticket 153): no network, dbt writes to the run's own schema.
    assert config.value("sandbox.network") is False
    assert config.value("policy.dbt_target") == "scratch"


def test_the_example_config_holds_no_secret_or_real_host() -> None:
    text = CONFIG_EXAMPLE.read_text()
    for value in re.findall(r'"([^"]*)"', text):
        host = re.match(r"[a-z]+://([^/:]+)", value)
        assert host is None or host.group(1).endswith(".example"), value
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text.replace("0.0.0.0", ""))


def test_the_image_runs_as_a_user_other_than_root() -> None:
    """A root data-agent gives a root sandbox, which can change its copy of the Skills
    (decisions.md "主会话定" 14)."""
    users = re.findall(r"^USER\s+(\S+)", DOCKERFILE.read_text(), re.M)
    assert users
    assert users[-1].split(":")[0] not in ("root", "0")


def ignored_patterns() -> set[str]:
    lines = DOCKERIGNORE.read_text().splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def test_the_build_context_keeps_secrets_and_run_output_out() -> None:
    ignored = ignored_patterns()
    for pattern in (".env", ".env.*", "**/.env", "**/*.env", "runs", ".venv", ".claude"):
        assert pattern in ignored, pattern


def test_the_build_context_keeps_what_the_wheel_force_includes() -> None:
    """pyproject.toml's force-include and the build hook fail without these."""
    ignored = ignored_patterns()
    for kept in ("skills", "skills-frozen", "evals", "web", "hatch_build.py", "src"):
        assert kept not in ignored and f"{kept}/" not in ignored, kept
