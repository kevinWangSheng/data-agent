"""The deployment mode (cloud-deploy ticket 153; spec Q7, decisions.md Q8, ADR-0012): the admin
token's check, the cloud locks in the config, the local mode as it was, and the runs a cloud
server starts going through a real `data-agent run` (the acceptance tests swap the run for a
fake, so only these see that the run takes what the server hands it)."""

import argparse
import hmac
import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from claude_agent_sdk import ClaudeAgentOptions, CLIConnectionError
from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport
from fastapi.testclient import TestClient

from data_agent import cli, sandbox
from data_agent.config import ConfigFileError, load_effective_config
from data_agent.web.app import authorized, create_app
from data_agent.web.sources import DataSource

FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "adm-" + "Pz5k" + "-made-up-token"
TOKEN_ENV = "DATA_AGENT_ADMIN_TOKEN"
MODE_ENV = "DATA_AGENT_MODE"
TIMEOUT = 30


def bearer(token: str = TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- The token's check ------------------------------------------------------------------------


def test_the_token_is_compared_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    compared: list[tuple[Any, Any]] = []
    real = hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        compared.append((a, b))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    assert authorized({"authorization": f"Bearer {TOKEN}"}, TOKEN)
    assert not authorized({"authorization": "Bearer adm-other"}, TOKEN)
    assert compared == [(TOKEN.encode(), TOKEN.encode()), (b"adm-other", TOKEN.encode())]


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        f"Basic {TOKEN}",
        TOKEN,
        f"Bearer {TOKEN}x",
        f"Bearer  {TOKEN}",
    ],
)
def test_anything_but_the_bearer_token_is_refused(header: str | None) -> None:
    headers = {} if header is None else {"authorization": header}
    assert not authorized(headers, TOKEN)


def test_the_scheme_is_case_insensitive() -> None:
    assert authorized({"authorization": f"bearer {TOKEN}"}, TOKEN)


@pytest.mark.parametrize("header", ["", "Bearer ", "Bearer x"])
def test_an_empty_admin_token_lets_no_one_in(header: str) -> None:
    assert not authorized({"authorization": header}, "")


# --- The app ----------------------------------------------------------------------------------


@dataclass
class App:
    client: TestClient
    calls: list[list[str]] = field(default_factory=list[list[str]])


@contextmanager
def app(tmp_path: Path, admin_token: str | None) -> Iterator[App]:
    shop = tmp_path / "shop.duckdb"
    shop.write_bytes(b"")
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    calls: list[list[str]] = []
    processes: list[subprocess.Popen[bytes]] = []

    def start_run(args: Sequence[str], cwd: Path) -> "subprocess.Popen[bytes]":
        calls.append(list(args))
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"], cwd=cwd, stdin=subprocess.PIPE
        )
        processes.append(process)
        return process

    created = create_app(
        runs_dir, [DataSource("shop", duckdb=shop)], start_run, admin_token=admin_token
    )
    try:
        with TestClient(created) as client:
            yield App(client, calls)
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=TIMEOUT)


FORM = {"task": "t", "task_type": "query", "data_source": "shop"}


@pytest.mark.parametrize("headers", [{}, bearer("adm-wrong"), {"Authorization": "Bearer "}])
def test_a_run_form_without_the_token_starts_no_run(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, headers: dict[str, str]
) -> None:
    caplog.set_level(logging.DEBUG)
    with app(tmp_path, TOKEN) as served:
        response = served.client.post("/api/runs", json=FORM, headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert served.calls == []
        assert served.client.post("/api/runs", json=FORM, headers=bearer()).status_code == 201
        assert len(served.calls) == 1
    assert TOKEN not in response.text
    assert TOKEN not in caplog.text
    assert TOKEN not in " ".join(served.calls[0])


def test_a_401_comes_before_the_body_is_read(tmp_path: Path) -> None:
    with app(tmp_path, TOKEN) as served:
        response = served.client.post(
            "/api/runs", content=b"not json", headers={"Content-Type": "application/json"}
        )
    assert response.status_code == 401


def test_a_header_beyond_ascii_is_a_401_not_an_error(tmp_path: Path) -> None:
    with app(tmp_path, TOKEN) as served:
        response = served.client.get(
            "/api/runs", headers={b"Authorization": "Bearer café".encode("latin-1")}
        )
    assert response.status_code == 401


def test_an_empty_admin_token_answers_every_api_request_401(tmp_path: Path) -> None:
    with app(tmp_path, "") as served:
        statuses = {
            served.client.get("/api/runs").status_code,
            served.client.get("/api/runs", headers={"Authorization": "Bearer "}).status_code,
            served.client.post("/api/runs", json=FORM).status_code,
        }
        healthz = served.client.get("/healthz")
    assert statuses == {401}
    assert healthz.status_code == 200 and healthz.json() == {"ready": True}


def test_the_page_and_healthz_need_no_credential(tmp_path: Path) -> None:
    with app(tmp_path, TOKEN) as served:
        # The UI is not built in a checkout: 503 with the build hint, not 401.
        assert served.client.get("/").status_code != 401
        assert served.client.get("/runs/x").status_code != 401
        assert served.client.get("/healthz").json() == {"ready": True}


def test_without_a_token_the_api_asks_no_credential(tmp_path: Path) -> None:
    with app(tmp_path, None) as served:
        assert served.client.get("/api/runs").status_code == 200


def test_a_local_form_asking_for_the_network_gets_it(tmp_path: Path) -> None:
    with app(tmp_path, None) as served:
        response = served.client.post("/api/runs", json={**FORM, "network": True})
        assert response.status_code == 201, response.text
        [args] = served.calls
    assert "--network" in args


# --- The config ---------------------------------------------------------------------------------


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


CLOUD = '[server]\nmode = "cloud"\n'


def test_local_mode_is_as_it_was(tmp_path: Path) -> None:
    path = write(tmp_path / "c.toml", "[limits]\nmax_budget_usd = 2\n")
    plain = load_effective_config([path], {}, {})
    named = load_effective_config([path], {MODE_ENV: "local"}, {})
    assert named.text == plain.text and named.sha256 == plain.sha256
    assert plain.value("sandbox.network") is None
    assert plain.value("policy.dbt_target") is None
    opened = load_effective_config(
        [path], {}, {"sandbox.network": True, "policy.dbt_target": "task"}
    )
    assert opened.value("sandbox.network") is True
    assert opened.value("policy.dbt_target") == "task"


def test_cloud_holds_the_network_off_and_dbt_at_scratch(tmp_path: Path) -> None:
    config = load_effective_config([write(tmp_path / "c.toml", CLOUD)], {}, {})
    assert config.value("sandbox.network") is False
    assert config.value("policy.dbt_target") == "scratch"
    assert config.source("sandbox.network") == "policy"


@pytest.mark.parametrize(
    ("key", "value", "named"),
    [("sandbox.network", True, "sandbox.network"), ("policy.dbt_target", "task", "dbt_target")],
)
def test_cloud_refuses_a_command_line_past_the_config(
    tmp_path: Path, key: str, value: Any, named: str
) -> None:
    path = write(tmp_path / "c.toml", CLOUD)
    with pytest.raises(ConfigFileError) as refused:
        load_effective_config([path], {}, {key: value})
    assert named in str(refused.value)
    assert 'server.mode = "cloud"' in str(refused.value)
    assert str(path) in str(refused.value)


def test_a_cloud_file_opens_the_network_and_unlocks_dbt(tmp_path: Path) -> None:
    text = CLOUD + '[sandbox]\nnetwork = true\n[policy]\ndbt_target = "task"\n'
    config = load_effective_config(
        [write(tmp_path / "c.toml", text)], {}, {"sandbox.network": True}
    )
    assert config.value("sandbox.network") is True
    assert config.value("policy.dbt_target") == "task"


def test_the_environment_gives_the_mode_when_no_file_does(tmp_path: Path) -> None:
    path = write(tmp_path / "c.toml", "# none\n")
    config = load_effective_config([path], {MODE_ENV: "cloud"}, {})
    assert config.value("server.mode") == "cloud"
    assert config.source("server.mode") == f"env:{MODE_ENV}"
    # Written into the text, so a file of it a run gets keeps the mode without the variable.
    assert 'mode = "cloud"' in config.text
    with pytest.raises(ConfigFileError) as refused:
        load_effective_config([path], {MODE_ENV: "cloud"}, {"sandbox.network": True})
    assert MODE_ENV in str(refused.value)


def test_a_file_mode_wins_over_the_environment(tmp_path: Path) -> None:
    path = write(tmp_path / "c.toml", '[server]\nmode = "local"\n')
    config = load_effective_config([path], {MODE_ENV: "cloud"}, {})
    assert config.value("server.mode") == "local"
    assert config.value("sandbox.network") is None


def test_an_unknown_mode_in_the_environment_is_refused_naming_it(tmp_path: Path) -> None:
    with pytest.raises(ConfigFileError) as refused:
        load_effective_config([], {MODE_ENV: "prod"}, {})
    assert MODE_ENV in str(refused.value) and "local, cloud" in str(refused.value)


def test_a_file_policy_wins_over_the_cloud_locks(tmp_path: Path) -> None:
    text = CLOUD + "[sandbox]\nnetwork = true\n[policy]\nnetwork = false\n"
    path = write(tmp_path / "c.toml", text)
    with pytest.raises(ConfigFileError) as refused:
        load_effective_config([path], {}, {"sandbox.network": True})
    assert "policy.network" in str(refused.value)


# --- The listening address --------------------------------------------------------------------


def test_the_host_refusal_names_the_variable_never_a_value(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        cli.web_host(argparse.ArgumentParser(), "0.0.0.0")
    err = capsys.readouterr().err
    assert TOKEN_ENV in err and "[server].host" in err


def test_with_the_token_any_host_is_served() -> None:
    assert cli.web_host(argparse.ArgumentParser(), "0.0.0.0", token=True) == "0.0.0.0"


def test_a_run_environment_holds_no_admin_token() -> None:
    env = cli.run_env({TOKEN_ENV: TOKEN, "DATA_AGENT_API_KEY": "k", "PATH": "/bin"}, None)
    assert env == {"DATA_AGENT_API_KEY": "k", "PATH": "/bin"}


# --- A cloud server's runs through a real `data-agent run` --------------------------------------


@dataclass
class Launched:
    args: list[str]
    cwd: Path
    env: dict[str, str]


@dataclass
class Web:
    client: TestClient
    launched: list[Launched]


@contextmanager
def cloud_web(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, env_mode: bool = False
) -> Iterator[Web]:
    """`data-agent web` of a cloud config (or `DATA_AGENT_MODE=cloud`) with a shop source that
    has a dbt project; `uvicorn.run` stood in for, and each run's `Popen` recorded (a sleeper
    runs in its place)."""
    shop = tmp_path / "src" / "shop.duckdb"
    shop.parent.mkdir(parents=True)
    import duckdb  # pyright: ignore[reportMissingImports]

    con = duckdb.connect(str(shop))
    con.execute((FIXTURES / "shop.sql").read_text())
    con.close()
    project = tmp_path / "src" / "dbt_shop"
    shutil.copytree(FIXTURES / "dbt_shop", project)
    source = f'[sources.shop]\nkind = "duckdb"\npath = "{shop}"\ndbt_project = "{project}"\n'
    config = write(tmp_path / "config" / "cloud.toml", text + source)
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    # Cloud mode signs its sessions with it (settings ticket 159).
    monkeypatch.setenv("DATA_AGENT_SESSION_KEY", "ses-" + "Hn3d" + "-made-up-key")
    monkeypatch.setenv("DATA_AGENT_API_KEY", "unused-" + "Wq2m")
    if env_mode:
        monkeypatch.setenv(MODE_ENV, "cloud")
    served: list[Any] = []
    launched: list[Launched] = []
    processes: list[subprocess.Popen[bytes]] = []
    real_popen: Any = subprocess.Popen

    def popen(args: Sequence[str], **kwargs: Any) -> "subprocess.Popen[bytes]":
        launched.append(Launched(list(args)[4:], Path(kwargs["cwd"]), dict(kwargs["env"])))
        process = real_popen([sys.executable, "-c", "import time; time.sleep(60)"])
        processes.append(process)
        return process

    with monkeypatch.context() as patch:
        patch.setattr(uvicorn, "run", lambda app, **_: served.append(app))
        patch.setattr(subprocess, "Popen", popen)
        cli.main(["web", "--runs-dir", str(runs_dir), "--config", str(config)])
        try:
            with TestClient(served[0], headers=bearer()) as client:
                yield Web(client, launched)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=TIMEOUT)


def stop_sessions(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Each session stopped at the transport's `connect`; what it records is the effective
    config its own MCP server would load (`our_server_config`), read while the run's scratch
    directory is still there."""
    seen: list[Any] = []

    async def connect(self: SubprocessCLITransport) -> None:
        seen.append(our_server_config(self._options))  # pyright: ignore[reportPrivateUsage]
        raise CLIConnectionError("stopped by tests/test_server_mode.py")

    def run_docker(args: Sequence[str], timeout: float = 0) -> sandbox.Execution:
        return sandbox.Execution(0, "", "", False)

    monkeypatch.setattr(SubprocessCLITransport, "connect", connect)
    monkeypatch.setattr(sandbox, "run_docker", run_docker)
    return seen


def run_as_launched(
    run: Launched, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Any:
    """The recorded run through `data-agent run`, in its directory and with its environment, up
    to its session: the session is reached, so nothing the server handed it was refused."""
    seen = stop_sessions(monkeypatch)
    with monkeypatch.context() as patch:
        patch.chdir(run.cwd)
        patch.setattr(os, "environ", dict(run.env))
        capsys.readouterr()
        with pytest.raises(SystemExit):
            cli.main(["run", *run.args])
        err = capsys.readouterr().err
    assert len(seen) == 1, f"the run did not reach its session: {cli_reason(err)!r}"
    return seen[0]


def cli_reason(stderr: str) -> str:
    return "\n".join(line for line in stderr.splitlines() if not line.startswith((" ", "usage:")))


def our_server_config(options: ClaudeAgentOptions) -> Any:
    """The `--config` file, `--network` and `--dbt-target` of the run's own MCP server; the
    effective config that server loads with them, under an environment without the mode."""
    servers: Any = options.mcp_servers
    args = next(
        list(server["args"])
        for server in servers.values()
        if isinstance(server, dict) and "mcp-server" in server.get("args", [])
    )
    overrides: dict[str, Any] = {}
    if "--network" in args:
        overrides["sandbox.network"] = True
    if "--dbt-target" in args:
        overrides["policy.dbt_target"] = args[args.index("--dbt-target") + 1]
    path = Path(args[args.index("--config") + 1])
    return load_effective_config([path], {}, overrides)


OPENED = CLOUD + "[sandbox]\nnetwork = true\n"
TURN = "turn"


def ask(web: Web, kind: str, network: bool) -> None:
    if kind == TURN:
        conversation = web.client.post("/api/conversations", json={}).json()["id"]
        path = f"/api/conversations/{conversation}/messages"
        response = web.client.post(path, json={"text": "How many orders?", "network": network})
    else:
        form = {"task": "Count orders", "task_type": kind, "data_source": "shop"}
        response = web.client.post("/api/runs", json={**form, "network": network})
    assert response.status_code == 201, response.text


@pytest.mark.parametrize(
    ("text", "env_mode", "network"),
    [(CLOUD, False, False), (OPENED, False, True), ("", True, False)],
    ids=["closed", "opened", "mode-from-env"],
)
@pytest.mark.parametrize("kind", ["query", "dbt", TURN])
def test_a_cloud_servers_run_is_taken_by_data_agent_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    text: str,
    env_mode: bool,
    network: bool,
    kind: str,
) -> None:
    with cloud_web(tmp_path, monkeypatch, text, env_mode) as web:
        ask(web, kind, network)
        [run] = web.launched
    assert TOKEN_ENV not in run.env
    assert ("--network" in run.args) is network
    served = run_as_launched(run, monkeypatch, capsys)
    assert served.value("server.mode") == "cloud"
    assert served.value("sandbox.network") is network
    assert served.value("policy.dbt_target") == "scratch"
    cli.check_mode(argparse.ArgumentParser(), served)


def test_a_cloud_server_logs_no_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    with cloud_web(tmp_path, monkeypatch, CLOUD) as web:
        web.client.get("/api/runs", headers=bearer("adm-wrong"))
        refused = web.client.post("/api/runs", json={**FORM, "network": True})
        assert refused.status_code == 409
        assert "--no-network" in refused.json()["detail"]
    assert TOKEN not in caplog.text
    assert TOKEN not in refused.text


def test_cloud_mcp_server_refuses_the_local_sandbox(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write(tmp_path / "c.toml", CLOUD)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    shop = tmp_path / "shop.duckdb"
    shop.write_bytes(b"")
    argv = ["mcp-server", "--duckdb", str(shop), "--config", str(config)]
    argv += ["--workspace", str(workspace), "--sandbox", "local"]
    with pytest.raises(SystemExit) as stopped:
        cli.main(argv)
    assert stopped.value.code == 2
    assert "backend" in cli_reason(capsys.readouterr().err)


@pytest.mark.parametrize(
    ("text", "argv"),
    [
        (CLOUD + '[sandbox]\nbackend = "local"\n', []),
        (CLOUD, ["--network"]),
        ('[server]\nhost = "0.0.0.0"\n', []),
    ],
    ids=["local-backend", "network-flag", "host-with-blank-token"],
)
def test_a_refused_startup_holds_no_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    text: str,
    argv: list[str],
) -> None:
    # The last case sets a blank token: set, but no token, so the host is refused.
    monkeypatch.setenv(TOKEN_ENV, "   " if "host" in text else TOKEN)
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    config = write(tmp_path / "c.toml", text)
    served: list[Any] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **_: served.append(app))
    with pytest.raises(SystemExit) as stopped:
        cli.main(["web", "--runs-dir", str(runs_dir), "--config", str(config), *argv])
    assert stopped.value.code == 2 and served == []
    err = capsys.readouterr().err
    assert TOKEN not in err


def test_the_api_schema_pages_hold_no_route_secret(tmp_path: Path) -> None:
    """FastAPI's schema pages are outside `/api`: served without a credential, they hold the
    routes' shapes only, never the token."""
    with app(tmp_path, TOKEN) as served:
        schema = served.client.get("/openapi.json")
    assert TOKEN not in schema.text
