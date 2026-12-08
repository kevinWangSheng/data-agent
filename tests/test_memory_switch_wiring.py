"""Memory's one switch (ticket 175, .scratch/memory/spec.md "开关与生效条件"): off by default on
every run (`sdk_env`, decisions.md C2), on only with a snapshot directory (`build_options`'
`memory_dir`); `data-agent run --memory-dir` refused with the local sandbox and `data-agent web`
refused with `memory.enabled` and the local sandbox backend (C8) or the store or runs directory
somewhere the agent reads (C5). The acceptance tests are tests/acceptance/test_memory_switch.py
and test_memory_eval_off.py; these pin the details they leave open."""

import asyncio
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import duckdb
import pytest
from claude_agent_sdk import ClaudeAgentOptions
from run_configs import load_config

from data_agent import agent, cli
from data_agent.agent import (
    AUTO_MEMORY_DIRECTORY,
    AUTO_MEMORY_OFF_ENV,
    MEMORY_ENV,
    MEMORY_OFF_REASONS,
    NO_SNAPSHOT,
    ConfigError,
    ModelSettings,
    Task,
    memory_record,
)
from data_agent.mcp_server import memory_on

ENV = {"DATA_AGENT_API_KEY": "sk-test-" + "memory"}
SETTINGS = ModelSettings.from_env(ENV)


def make_task(tmp_path: Path) -> Task:
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = tmp_path / "x.duckdb"
    con = duckdb.connect(str(db))
    try:
        con.execute("CREATE TABLE items AS SELECT range AS id FROM range(3)")
    finally:
        con.close()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return Task(text="How many items?", type="query", workspace=workspace, duckdb=db)


def options_of(tmp_path: Path, memory_dir: Path | None = None) -> ClaudeAgentOptions:
    return agent.build_options(
        make_task(tmp_path),
        load_config("full"),
        SETTINGS,
        [],
        lambda *_, **__: None,
        memory_dir=memory_dir,
    )


# --- sdk_env and build_options ---------------------------------------------------------------


def test_sdk_env_turns_the_clis_auto_memory_off() -> None:
    assert SETTINGS.sdk_env()[AUTO_MEMORY_OFF_ENV] == "1"


def test_build_options_without_a_memory_dir_changes_nothing_but_the_two_switches(
    tmp_path: Path,
) -> None:
    options = options_of(tmp_path)
    assert options.env[AUTO_MEMORY_OFF_ENV] == "1"
    assert options.env[MEMORY_ENV] == ""
    # The settings the evaluations' snapshots recorded, exactly.
    assert options.settings == json.dumps({"autoCompactEnabled": True})


def test_build_options_with_a_memory_dir_turns_memory_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "memory-1").mkdir()
    options = options_of(tmp_path, Path("memory-1"))
    # Blank, not left out: an exported `1` would otherwise reach the CLI and turn it off.
    assert options.env[AUTO_MEMORY_OFF_ENV] == ""
    assert options.env[MEMORY_ENV] == "1"
    settings = json.loads(str(options.settings))
    assert settings == {
        "autoCompactEnabled": True,
        AUTO_MEMORY_DIRECTORY: str((tmp_path / "memory-1").resolve()),
    }


def test_the_snapshot_directory_is_not_in_the_data_servers_args(tmp_path: Path) -> None:
    """Only the CLI reads the snapshot (`autoMemoryDirectory`): the data server gets the switch
    through its environment, and its arguments are those of a run with Memory off."""
    directory = tmp_path / "memory-2"
    directory.mkdir()
    options = options_of(tmp_path, directory)
    assert isinstance(options.mcp_servers, dict)
    server: dict[str, Any] = dict(options.mcp_servers[agent.MCP_SERVER])
    assert not any(str(directory) in arg for arg in server["args"])
    off = options_of(tmp_path / "off")
    assert isinstance(off.mcp_servers, dict)
    off_server: dict[str, Any] = dict(off.mcp_servers[agent.MCP_SERVER])
    assert len(server["args"]) == len(off_server["args"])


# --- The version event's record (contract 5) ---------------------------------------------------


def test_memory_record_says_why_memory_is_off(tmp_path: Path) -> None:
    assert memory_record(None) == {"enabled": False, "reason": NO_SNAPSHOT, "dropped": []}
    for reason in MEMORY_OFF_REASONS:
        assert memory_record(None, reason) == {"enabled": False, "reason": reason, "dropped": []}
    assert memory_record(tmp_path, None, ["crm"]) == {
        "enabled": True,
        "reason": None,
        "dropped": ["crm"],
    }


# --- The MCP server's switch -------------------------------------------------------------------


@pytest.mark.parametrize(("value", "on"), [("1", True), ("", False), ("0", False), (None, False)])
def test_the_data_server_reads_the_switch(value: str | None, on: bool) -> None:
    environ = {} if value is None else {MEMORY_ENV: value}
    assert memory_on(environ) is on


# --- run() and data-agent run ------------------------------------------------------------------


def test_run_refuses_a_memory_dir_with_the_local_sandbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_query(**_: Any) -> AsyncIterator[Any]:
        raise AssertionError("the run must not start")

    monkeypatch.setattr(agent, "query", no_query)
    (tmp_path / "memory").mkdir()
    with pytest.raises(ConfigError, match="--memory-dir"):
        asyncio.run(
            agent.run(
                make_task(tmp_path),
                load_config("full"),
                tmp_path / "events",
                ENV,
                sandbox="local",
                memory_dir=tmp_path / "memory",
            )
        )
    assert not (tmp_path / "events").exists()


def run_args(tmp_path: Path, config_text: str, *extra: str) -> list[str]:
    task = make_task(tmp_path)
    config = tmp_path / "run.toml"
    config.write_text(config_text)
    assert task.duckdb is not None
    return [
        *("run", "--task", "How many items?", "--type", "query"),
        *("--workspace", str(task.workspace), "--duckdb", str(task.duckdb)),
        *("--config", str(config), "--events-dir", str(tmp_path / "events")),
        *extra,
    ]


def exit_of(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[Any, str]:
    capsys.readouterr()
    with pytest.raises(SystemExit) as raised:
        cli.main(argv)
    return raised.value.code, capsys.readouterr().err


def test_data_agent_run_refuses_a_memory_dir_with_the_configs_local_backend(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The local backend from `[sandbox].backend`, not only `--sandbox local`."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(agent, "query", lambda **_: pytest.fail("the run must not start"))
    (tmp_path / "memory").mkdir()
    argv = run_args(
        tmp_path, '[sandbox]\nbackend = "local"\n', "--memory-dir", str(tmp_path / "memory")
    )
    code, err = exit_of(capsys, argv)
    assert code == 2, err
    assert "--memory-dir" in err and "local" in err


@pytest.mark.parametrize(
    ("extra", "named"),
    [
        (("--memory-dropped", "crm"), "--memory-dropped goes with --memory-dir"),
        (("--memory-dir", "MEMORY", "--memory-off", "disabled"), "not allowed with"),
        (("--memory-dir", "missing"), "--memory-dir: directory not found"),
        (("--memory-off", "no_snapshot"), "--memory-off"),
    ],
)
def test_data_agent_run_checks_the_memory_flags(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    extra: tuple[str, ...],
    named: str,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(agent, "query", lambda **_: pytest.fail("the run must not start"))
    (tmp_path / "MEMORY").mkdir()
    extra = tuple(str(tmp_path / v) if v in ("MEMORY", "missing") else v for v in extra)
    code, err = exit_of(capsys, run_args(tmp_path, "", "--sandbox", "docker", *extra))
    assert code == 2, err
    assert named in err, err


# --- data-agent web refuses to start (C8, C5) --------------------------------------------------


def serve(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    config_text: str,
    runs: Path | None = None,
) -> tuple[Any, str, bool]:
    """`data-agent web --runs-dir <runs> --config F`, `uvicorn.run` stood in for: the exit code
    (None when it started), stderr, and whether it started."""
    import uvicorn

    from data_agent.im import service

    started: list[bool] = []
    monkeypatch.setattr(uvicorn, "run", lambda *_, **__: started.append(True))
    monkeypatch.setattr(service, "start", lambda *_: None)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    runs = runs or tmp_path / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    config = tmp_path / "config.toml"
    config.write_text(config_text)
    capsys.readouterr()
    code = None
    try:
        cli.main(["web", "--runs-dir", str(runs), "--config", str(config)])
    except SystemExit as exc:
        code = exc.code
    return code, capsys.readouterr().err, bool(started)


ON = "[memory]\nenabled = true\n\n"
OFF = "[memory]\nenabled = false\n\n"


def test_the_server_starts_with_memory_on_and_the_store_in_its_default_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, err, started = serve(tmp_path, monkeypatch, capsys, ON)
    assert started, (code, err)
    assert (tmp_path / "runs" / "settings.sqlite").is_file()


def test_the_server_refuses_memory_with_the_local_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, err, started = serve(tmp_path, monkeypatch, capsys, ON + '[sandbox]\nbackend = "local"\n')
    assert (code, started) == (2, False), err
    assert "sandbox.backend" in err and "memory.enabled" in err
    # Refused before the store is opened.
    assert not (tmp_path / "runs" / "settings.sqlite").exists()


def place_text(place: str, folder: Path) -> str:
    if place == "docs":
        db = tmp_db(folder.parent / "shop.duckdb")
        return f'[sources.shop]\nkind = "duckdb"\npath = "{db}"\ndocs = "{folder}"\n\n'
    return f'[{place}]\ndirs = ["{folder}"]\n\n'


def tmp_db(path: Path) -> Path:
    duckdb.connect(str(path)).close()
    return path


@pytest.mark.parametrize("place", ["docs", "skills", "plugins"])
def test_the_server_refuses_memory_with_the_store_in_a_directory_the_agent_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], place: str
) -> None:
    folder = tmp_path / place
    (folder / "deeper").mkdir(parents=True)
    store = folder / "deeper" / "settings.sqlite"
    text = place_text(place, folder) + f'[server]\ndb_path = "{store}"\n\n'
    code, err, started = serve(tmp_path, monkeypatch, capsys, OFF + text)
    assert started, (code, err)
    store.unlink()
    code, err, started = serve(tmp_path, monkeypatch, capsys, ON + text)
    assert (code, started) == (2, False), err
    assert "server.db_path" in err and str(store.resolve()) in err
    assert not store.exists()


def test_the_server_refuses_memory_with_the_runs_directory_in_a_plugins_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "plugins"
    folder.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    text = place_text("plugins", folder) + f'[server]\ndb_path = "{state / "s.sqlite"}"\n\n'
    code, err, started = serve(tmp_path, monkeypatch, capsys, ON + text, folder / "runs")
    assert (code, started) == (2, False), err
    assert "runs directory" in err and "--runs-dir" in err


@pytest.mark.parametrize("where", [("r1", "workspace"), ("conversations", "c1", "workspace")])
def test_the_server_refuses_memory_with_the_store_in_a_runs_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    where: tuple[str, ...],
) -> None:
    workspace = tmp_path / "runs" / Path(*where)
    workspace.mkdir(parents=True)
    store = workspace / "settings.sqlite"
    code, err, started = serve(
        tmp_path, monkeypatch, capsys, ON + f'[server]\ndb_path = "{store}"\n\n'
    )
    assert (code, started) == (2, False), err
    assert "server.db_path" in err and "workspace" in err


def test_the_server_checks_the_local_skill_dirs_listed_beside_a_git_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A git entry in `[skills].dirs` leaves the list's local entries checked (da-review)."""
    folder = tmp_path / "skills"
    folder.mkdir()
    store = folder / "settings.sqlite"
    text = (
        f'[skills]\ndirs = ["{folder}", "git+https://git.example/acme/skills.git#skills"]\n\n'
        f'[server]\ndb_path = "{store}"\n\n'
    )
    code, err, started = serve(tmp_path, monkeypatch, capsys, ON + text)
    assert (code, started) == (2, False), err
    assert "server.db_path" in err and "skills.dirs" in err
    assert not store.exists()


def test_the_server_refuses_memory_with_the_store_in_the_built_in_skill_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = agent.SKILLS_DIR / "sql-workflow" / "t175-never-made.sqlite"
    code, err, started = serve(
        tmp_path, monkeypatch, capsys, ON + f'[server]\ndb_path = "{store}"\n\n'
    )
    assert (code, started) == (2, False), err
    assert "server.db_path" in err and "built-in Skill directory" in err
    assert not store.exists()


@pytest.mark.parametrize("place", ["skills", "plugins"])
def test_the_server_refuses_memory_with_the_store_in_a_skill_directory_linked_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], place: str
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("---\nname: outside\ndescription: x\n---\n")
    folder = tmp_path / place
    links = folder / "skills" if place == "plugins" else folder
    links.mkdir(parents=True)
    (links / "outside").symlink_to(outside)
    store = outside / "settings.sqlite"
    text = place_text(place, folder) + f'[server]\ndb_path = "{store}"\n\n'
    code, err, started = serve(tmp_path, monkeypatch, capsys, ON + text)
    assert (code, started) == (2, False), err
    assert "server.db_path" in err and "links to" in err


def test_the_server_follows_a_link_at_any_depth_of_a_skill_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The Skill copy follows links at any depth (`packaged_skills`), and a linked directory's
    own links in turn (eng:code-review)."""
    hop = tmp_path / "hop"
    hop.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (hop / "deeper").symlink_to(outside)
    folder = tmp_path / "skills"
    (folder / "a-skill" / "refs").mkdir(parents=True)
    (folder / "a-skill" / "refs" / "hop").symlink_to(hop)
    store = outside / "settings.sqlite"
    text = place_text("skills", folder) + f'[server]\ndb_path = "{store}"\n\n'
    code, err, started = serve(tmp_path, monkeypatch, capsys, ON + text)
    assert (code, started) == (2, False), err
    assert "server.db_path" in err and str(outside.resolve()) in err


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a directory whatever its mode")
def test_the_server_refuses_memory_when_a_skill_directory_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "skills"
    locked = folder / "locked"
    locked.mkdir(parents=True)
    locked.chmod(0)
    try:
        code, err, started = serve(tmp_path, monkeypatch, capsys, ON + place_text("skills", folder))
    finally:
        locked.chmod(0o755)
    assert (code, started) == (2, False), err
    assert "could not be checked" in err


def test_the_server_refuses_memory_with_a_skill_link_into_the_runs_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = tmp_path / "runs"
    (runs / "r1").mkdir(parents=True)
    folder = tmp_path / "skills"
    folder.mkdir()
    (folder / "runs-link").symlink_to(runs / "r1")
    code, err, started = serve(tmp_path, monkeypatch, capsys, ON + place_text("skills", folder))
    assert (code, started) == (2, False), err
    assert "inside the runs directory" in err
