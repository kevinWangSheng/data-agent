"""Memory, the switch: one switch decides reading, the `remember` tool and the prompt's section;
off unless the server hands a run its snapshot; refused with the local sandbox or a store or
snapshot inside what a sandbox reaches (.scratch/memory/spec.md "开关与生效条件" and "Testing
Decisions" 开关与评测强制关; decisions.md M23-M26, M28; C5, C8).

Written by ticket 174. Every test is marked TICKET_175 (xfail strict) until ticket 175 builds the
switch and removes the marks, changing nothing else.

Seams:
- `build_options` (data_agent.agent), its `ClaudeAgentOptions` read for the four things
  (memory_support.py `memory_state`): `CLAUDE_CODE_DISABLE_AUTO_MEMORY` in `env`,
  `autoMemoryDirectory` in `settings`, the data server's tool switch `DATA_AGENT_MEMORY` in
  `env`, and whether the system prompt names `mcp__data__remember`.
- `data-agent run` in-process (Docker stubbed, the session stopped at the SDK's client), its
  session and its `version` event.
- `data-agent web --config F` in-process with `uvicorn.run` stood in for (as tickets 151 and 157
  did), for the refusals at start.

Contracts (memory_support.py's docstring holds them in full):

- 3: `[memory]` `enabled`, a deployment key, default false.
- 4: `build_options(..., memory_dir=None)`; `data-agent run --memory-dir DIR`,
  `--memory-dropped NAME`, `--memory-off REASON`; off: `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`,
  `DATA_AGENT_MEMORY` empty, no `autoMemoryDirectory`, no section; on: the variable not `1`,
  `autoMemoryDirectory` the directory, `DATA_AGENT_MEMORY=1`, the section.
- 5: `version.memory = {"enabled", "reason", "dropped"}`; `no_snapshot` for a run given neither
  flag.
- C8: `data-agent web` with `memory.enabled` and `[sandbox].backend = "local"` exits 2 naming
  `sandbox.backend`; `data-agent run --memory-dir` with `--sandbox local` exits 2 naming
  `--memory-dir`. C5: with `memory.enabled`, a `[server].db_path` inside a source's docs
  directory (which a docker sandbox mounts), a `[skills].dirs` or a `[plugins].dirs` directory
  exits 2 naming `server.db_path`; the runs directory there exits 2 naming the runs directory.

A refusal is read only after the command is seen to take the option (`assert_flag`, or the
config file loading), and next to a control that starts, so today's exit 2 for an unknown flag
or key is never taken for it.
"""

import json
from pathlib import Path

import pytest
from memory_support import (
    AUTO_MEMORY_DIRECTORY,
    MEMORY_CONFIG,
    MEMORY_DIR_FLAG,
    MEMORY_DROPPED_FLAG,
    MEMORY_OFF_CONFIG,
    MEMORY_OFF_FLAG,
    assert_flag,
    assert_memory_off,
    assert_memory_on,
    assert_version_off,
    build_query_options,
    build_shop_duckdb,
    load_config,
    memory_of_version,
    memory_state,
    product_config,
    query_run_args,
    run_in_process,
    served,
    session_state,
    stop_sessions,
    toml_path,
    write_file,
)

TICKET_175 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="ticket 175: the memory switch is not built yet"
)
pytestmark = TICKET_175


# --- The key (contract 3) -------------------------------------------------------------------------


def test_memory_enabled_is_a_deployment_key_off_by_default(tmp_path: Path) -> None:
    from data_agent.config import default_config, is_settings_key

    assert not is_settings_key("memory.enabled")
    on = load_config([write_file(tmp_path / "on.toml", MEMORY_CONFIG)], {})
    assert on.value("memory.enabled") is True
    off = load_config([write_file(tmp_path / "off.toml", MEMORY_OFF_CONFIG)], {})
    assert off.value("memory.enabled") is False
    assert default_config().value("memory.enabled") is False


# --- build_options (contract 4) -------------------------------------------------------------------


def test_build_options_without_a_memory_dir_turns_all_four_off(tmp_path: Path) -> None:
    assert_memory_off(memory_state(build_query_options(tmp_path)))


def test_build_options_with_a_memory_dir_turns_on_its_three_175_parts(tmp_path: Path) -> None:
    directory = tmp_path / "runs" / "run-1" / "memory-7f3a"
    directory.mkdir(parents=True)
    (directory / "MEMORY.md").write_text("## shop\n- [definition] Revenue is net.\n")
    options = build_query_options(tmp_path, memory_dir=directory)
    assert_memory_on(memory_state(options), directory)
    settings = json.loads(str(options.settings))
    assert Path(settings[AUTO_MEMORY_DIRECTORY]).is_absolute()


# --- data-agent run -------------------------------------------------------------------------------


def test_a_single_run_is_off_and_its_version_says_why(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    replay = run_in_process(tmp_path, query_run_args(tmp_path), capsys, monkeypatch)
    assert_memory_off(session_state(replay.session()))
    assert_version_off(replay.version(), "no_snapshot")


def test_a_run_given_a_memory_dir_is_on_and_records_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert_flag(capsys, "run", MEMORY_DIR_FLAG)
    assert_flag(capsys, "run", MEMORY_DROPPED_FLAG)
    directory = tmp_path / "rundir" / "memory-9c1e"
    directory.mkdir(parents=True)
    (directory / "MEMORY.md").write_text("## shop\n- [definition] Revenue is net.\n")
    args = query_run_args(
        tmp_path, "docker", MEMORY_DIR_FLAG, str(directory), MEMORY_DROPPED_FLAG, "crm"
    )
    replay = run_in_process(tmp_path, args, capsys, monkeypatch)
    assert_memory_on(session_state(replay.session()), directory)
    memory = memory_of_version(replay.version())
    assert memory["enabled"] is True and memory.get("reason") is None, memory
    assert memory.get("dropped") == ["crm"], memory


@pytest.mark.parametrize("reason", ["disabled", "snapshot_failed", "unsafe_location", "platform"])
def test_a_run_told_why_memory_is_off_records_that_reason(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    assert_flag(capsys, "run", MEMORY_OFF_FLAG)
    args = query_run_args(tmp_path, "docker", MEMORY_OFF_FLAG, reason)
    replay = run_in_process(tmp_path, args, capsys, monkeypatch)
    assert_memory_off(session_state(replay.session()))
    assert_version_off(replay.version(), reason)


def test_a_run_given_a_memory_dir_refuses_the_local_sandbox(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert_flag(capsys, "run", MEMORY_DIR_FLAG)
    directory = tmp_path / "memory-1"
    directory.mkdir()
    (directory / "MEMORY.md").write_text("")
    docker = run_in_process(
        tmp_path / "docker",
        query_run_args(tmp_path / "docker", "docker", MEMORY_DIR_FLAG, str(directory)),
        capsys,
        monkeypatch,
    )
    docker.session()
    local = run_in_process(
        tmp_path / "local",
        query_run_args(tmp_path / "local", "local", MEMORY_DIR_FLAG, str(directory)),
        capsys,
        monkeypatch,
    )
    assert local.run.code == 2, (local.run.code, local.run.stderr[-1000:])
    assert MEMORY_DIR_FLAG in local.run.stderr, local.run.stderr[-1000:]
    assert local.sessions == []


# --- data-agent web refuses to start (C5, C8) -----------------------------------------------------


def test_the_server_refuses_memory_with_the_local_sandbox(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    stop_sessions(monkeypatch, tmp_path / "home")
    local = '[sandbox]\nbackend = "local"\n\n'
    docker = '[sandbox]\nbackend = "docker"\n\n'
    off_local = product_config(tmp_path / "a", MEMORY_OFF_CONFIG + local)
    with served(tmp_path / "a" / "srv", monkeypatch, capsys, ["--config", str(off_local)]) as s:
        assert s.uvicorn is not None, f"memory off, local: did not start ({s.code}): {s.stderr}"
    on_docker = product_config(tmp_path / "b", MEMORY_CONFIG + docker)
    load_config([on_docker])
    with served(tmp_path / "b" / "srv", monkeypatch, capsys, ["--config", str(on_docker)]) as s:
        assert s.uvicorn is not None, f"memory on, docker: did not start ({s.code}): {s.stderr}"
    on_local = product_config(tmp_path / "c", MEMORY_CONFIG + local)
    with served(tmp_path / "c" / "srv", monkeypatch, capsys, ["--config", str(on_local)]) as s:
        assert s.code == 2, (s.code, s.stderr)
        assert "sandbox.backend" in s.stderr, s.stderr
        assert "memory" in s.stderr, s.stderr
        assert s.uvicorn is None


@pytest.mark.parametrize("what", ["store", "runs"])
@pytest.mark.parametrize("place", ["docs", "skills", "plugins"])
def test_the_server_refuses_memory_with_the_store_or_runs_inside_a_directory_the_agent_reads(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    place: str,
    what: str,
) -> None:
    """C5: the store (`[server].db_path`) or the runs directory the snapshots go under, inside a
    source's docs, a `[skills].dirs` or a `[plugins].dirs` directory."""
    stop_sessions(monkeypatch, tmp_path / "home")
    folder = tmp_path / place
    folder.mkdir()
    (folder / "orders.md").write_text("One row per order.\n")
    db = build_shop_duckdb(tmp_path / "sources" / "shop.duckdb")
    docs = f"docs = {toml_path(folder)}\n" if place == "docs" else ""
    dirs = "" if place == "docs" else f"[{place}]\ndirs = [{toml_path(folder)}]\n\n"
    (tmp_path / "state").mkdir()
    store_outside = tmp_path / "state" / "settings.sqlite"

    def config(name: str, db_path: Path, memory: str) -> Path:
        text = (
            f'[sources.shop]\nkind = "duckdb"\npath = {toml_path(db)}\n{docs}\n{dirs}'
            f"[server]\ndb_path = {toml_path(db_path)}\n\n{memory}"
        )
        return write_file(tmp_path / name / "config.toml", text)

    # `served` runs the server with `--runs-dir <root>/runs`.
    inside = folder / "settings.sqlite" if what == "store" else store_outside
    root = (
        (lambda name: tmp_path / name / "srv") if what == "store" else (lambda name: folder / name)
    )
    off = config("off", inside, MEMORY_OFF_CONFIG)
    with served(root("off"), monkeypatch, capsys, ["--config", str(off)]) as s:
        assert s.uvicorn is not None, f"memory off: did not start ({s.code}): {s.stderr}"
    (folder / "settings.sqlite").unlink(missing_ok=True)
    store_outside.unlink(missing_ok=True)
    outside = config("ok", store_outside, MEMORY_CONFIG)
    load_config([outside])
    with served(tmp_path / "ok" / "srv", monkeypatch, capsys, ["--config", str(outside)]) as s:
        assert s.uvicorn is not None, f"all outside: did not start ({s.code}): {s.stderr}"
    bad = config("bad", inside, MEMORY_CONFIG)
    with served(root("bad"), monkeypatch, capsys, ["--config", str(bad)]) as s:
        assert s.code == 2, (s.code, s.stderr)
        named = ["server.db_path"] if what == "store" else ["runs_dir", "runs-dir"]
        assert any(name in s.stderr for name in named), s.stderr
        assert s.uvicorn is None
