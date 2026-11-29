"""The Compose example on real Docker (ticket 155): it builds the product image and
data-agent-sandbox, starts data-agent in cloud mode as a user other than root, reports healthy
on `/healthz`, serves the page, asks for the admin token on `/api`, and starts a sandbox through
the mounted socket on a workspace under its runs_dir (the research note's same-path bind,
docs/research/2026-11-27-sandbox-in-container-spike.md). No model call.

Everything this starts is named `da-155-smoke-<hex>` (the Compose project, its image, its
hostname and its directory) and removed at the end; data-agent-sandbox is the product's own image
and stays. The directory is where the image's user (uid 10001) can reach it: under the system's
temporary directory on Linux (not $HOME, which may be root's 0700 /root), and under ~/.cache on a
Mac, because colima mounts only $HOME into its VM.
"""

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from data_agent.run_config import REPO_ROOT

pytestmark = pytest.mark.integration

COMPOSE = REPO_ROOT / "deploy" / "docker-compose.yml"
TESTS_ROOT = (
    Path.home() / ".cache" / "data-agent-tests"
    if sys.platform == "darwin"
    else Path(tempfile.gettempdir()) / "data-agent-tests"
)
BUILD_TIMEOUT_S = 3600
HEALTHY_TIMEOUT_S = 180

# Run in data-agent's container: a sandbox on a workspace under runs_dir, a file each way.
SANDBOX_PROBE = """
import sys
from pathlib import Path
from data_agent.run_config import skills_path
from data_agent.sandbox import DockerSandbox, remove_run_containers

workspace, run_id = Path(sys.argv[1]), sys.argv[2]
workspace.mkdir(parents=True)
(workspace / "from-agent.txt").write_text("from-agent")
sandbox = DockerSandbox(workspace, skills_path("skills"), run_id)
try:
    done = sandbox.execute(
        "cat from-agent.txt; echo; id -u; ls /skills | head -1; echo from-sandbox > back.txt", 120
    )
    print(done.exit_code)
    print(done.stdout, done.stderr)
    print((workspace / "back.txt").read_text().strip())
finally:
    remove_run_containers(run_id)
"""


@dataclass
class Deployment:
    project: str
    directory: Path
    port: int
    token: str
    env: dict[str, str]

    def compose(self, *args: str, timeout: float = 300) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["docker", "compose", "-p", self.project, "-f", str(COMPOSE), *args],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def exec(self, *argv: str) -> subprocess.CompletedProcess[str]:
        return self.compose("exec", "-T", "data-agent", *argv)

    def get(self, path: str, token: str | None = None) -> tuple[int, str]:
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token is not None:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def as_root(image: str, mount: str, *argv: str) -> subprocess.CompletedProcess[str]:
    """`argv` in a throwaway container of `image`, as root, with `mount` (`source:target`)."""
    return subprocess.run(
        ["docker", "run", "--rm", "--user", "0", "-v", mount, image, *argv],
        capture_output=True,
        text=True,
        timeout=120,
    )


def socket_gid(image: str) -> str:
    """The group of the daemon's socket, as the daemon's host has it (colima: its VM's)."""
    done = as_root(image, "/var/run/docker.sock:/s", "stat", "-c", "%g", "/s")
    done.check_returncode()
    return done.stdout.strip()


def health(deployment: Deployment) -> str:
    done = deployment.compose("ps", "--format", "json", "data-agent")
    for line in done.stdout.splitlines():
        if line.strip():
            return json.loads(line).get("Health", "")
    return ""


@pytest.fixture(scope="module")
def deployment() -> Iterator[Deployment]:
    project = f"da-155-smoke-{secrets.token_hex(3)}"
    directory = TESTS_ROOT / project
    (directory / "runs").mkdir(parents=True)
    # The image's user (10001), not the test's on a Linux host, passes through TESTS_ROOT (a
    # shared temporary directory, so not writable by others) and writes in this run's directory.
    if TESTS_ROOT.stat().st_uid == os.getuid():
        TESTS_ROOT.chmod(0o755)
    directory.chmod(0o777)
    (directory / "runs").chmod(0o777)
    (directory / "config.toml").write_text(
        f'[server]\nhost = "0.0.0.0"\nport = 8765\nruns_dir = "{directory / "runs"}"\n'
    )
    token = secrets.token_hex(16)
    env_file = directory / "data-agent.env"
    env_file.write_text(f"DATA_AGENT_ADMIN_TOKEN={token}\n")
    env_file.chmod(0o600)  # read by Compose, the test's user; not by the container
    port = free_port()
    env = {
        **os.environ,
        "DATA_AGENT_DIR": str(directory),
        "DATA_AGENT_HOSTNAME": project,
        "DATA_AGENT_PORT": str(port),
        "DATA_AGENT_IMAGE": project,
        "DATA_AGENT_ENV_FILE": str(env_file),
    }
    deployment = Deployment(project, directory, port, token, env)
    try:
        built = deployment.compose("build", timeout=BUILD_TIMEOUT_S)
        assert built.returncode == 0, built.stdout + built.stderr
        env["DOCKER_GID"] = socket_gid(project)
        up = deployment.compose("up", "-d")
        assert up.returncode == 0, up.stdout + up.stderr
        deadline = time.monotonic() + HEALTHY_TIMEOUT_S
        while health(deployment) != "healthy" and time.monotonic() < deadline:
            time.sleep(2)
        yield deployment
    finally:
        logs = deployment.compose("logs", "--no-color", "data-agent")
        print(logs.stdout[-4000:], logs.stderr[-2000:])
        deployment.compose("down", "--remove-orphans")
        # Files data-agent's user made; on a Linux host the test's user cannot remove them.
        as_root(project, f"{directory}:/d", "sh", "-c", "rm -rf /d/* /d/.[!.]*")
        subprocess.run(["docker", "rmi", project], capture_output=True, timeout=120)
        shutil.rmtree(directory, ignore_errors=True)


def test_compose_builds_both_images(deployment: Deployment) -> None:
    for image in (deployment.project, "data-agent-sandbox"):
        done = subprocess.run(
            ["docker", "image", "inspect", image], capture_output=True, timeout=60
        )
        assert done.returncode == 0, image


def test_the_container_is_healthy(deployment: Deployment) -> None:
    assert health(deployment) == "healthy"


def test_healthz_answers_without_a_token(deployment: Deployment) -> None:
    assert deployment.get("/healthz") == (200, '{"ready":true}')


def test_the_page_is_served(deployment: Deployment) -> None:
    status, body = deployment.get("/")
    assert status == 200
    assert "<html" in body.lower()


def test_api_needs_the_admin_token(deployment: Deployment) -> None:
    assert deployment.get("/api/runs")[0] == 401
    assert deployment.get("/api/runs", "wrong")[0] == 401
    assert deployment.get("/api/runs", deployment.token)[0] == 200


def test_the_cli_runs_in_the_container(deployment: Deployment) -> None:
    done = deployment.exec("data-agent", "--help")
    assert done.returncode == 0, done.stderr
    assert "web" in done.stdout


def test_the_container_is_not_root(deployment: Deployment) -> None:
    done = deployment.exec("id", "-u")
    assert done.stdout.strip() not in ("", "0")


def test_the_image_has_dbt_docker_and_the_im_libraries(deployment: Deployment) -> None:
    assert deployment.exec("dbt", "--version").returncode == 0
    # The socket answers data-agent's user: its group is the one group_add gives.
    server = deployment.exec("docker", "version", "--format", "{{.Server.Version}}")
    assert server.returncode == 0 and server.stdout.strip(), server.stderr
    imports = deployment.exec("python", "-c", "import slack_bolt, slack_sdk, aiogram, discord")
    assert imports.returncode == 0, imports.stderr


def test_the_sandbox_image_service_does_not_stay_running(deployment: Deployment) -> None:
    done = deployment.compose("ps", "--status", "running", "--services")
    assert done.stdout.split() == ["data-agent"]


def test_a_sandbox_starts_on_a_workspace_under_runs_dir(deployment: Deployment) -> None:
    run_id = f"{deployment.project}-sandbox"
    workspace = deployment.directory / "runs" / run_id / "workspace"
    done = deployment.exec("python", "-c", SANDBOX_PROBE, str(workspace), run_id)
    assert done.returncode == 0, done.stdout + done.stderr
    lines = done.stdout.splitlines()
    assert lines[0] == "0", done.stdout
    assert "from-agent" in done.stdout
    # The sandbox runs as data-agent's user, not root.
    assert "\n10001\n" in done.stdout
    assert lines[-1] == "from-sandbox"
