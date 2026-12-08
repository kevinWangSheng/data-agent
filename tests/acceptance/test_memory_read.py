"""Memory, reading: the server renders each conversation turn's snapshot and hands it to the run;
off for the run form, with `memory.enabled` false, when rendering fails, when the run-start
location check fails, and on Telegram and Discord; and what keeps the sandbox away from the
store and the snapshot (.scratch/memory/spec.md "读取" and "Testing Decisions" 读取接线, 守门;
decisions.md M15-M19, M23-M25; C6, C10).

Written by ticket 174. The tests marked TICKET_177 are xfail(strict) until ticket 177 wires
reading in and removes the marks, changing nothing else. The guards (no mark) pass now and must
keep passing; no ticket edits them.

Seams:
- `create_app` with a `TestClient` and a recording `start_run` (as tests/acceptance/
  test_web_api.py), the run being tests/fixtures/memory/fake_memory_run.py; the config has
  `memory.enabled`; memories are made through the store module (`seed_memories`, contract 1).
  What a turn is handed is read from its arguments (`--memory-dir`, `--memory-off`,
  `--memory-dropped`) and the `MEMORY.md` in its directory; one test replays a turn's own
  arguments through `data-agent run` in-process and reads its session and `version` event.
- The Slack, Telegram and Discord turns: the IM adapter on a platform in memory with the app's
  real conversations (as test_settings_im.py drives it).
- Guards: the docker sandbox's `docker run` arguments (`DockerSandbox.start` with `run_docker`
  recorded), the file tools' guard as `build_options` wires it, and the web runs' `--sandbox`.

Contracts (memory_support.py's docstring holds them in full): 1 (`render`, `seed` through
`ingest` and `approve`), 4 (the flags and reasons), 5 (`version.memory`), 10 (the source order:
`[sources.*]` as the config lists them).
"""

import asyncio
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from memory_support import (
    ALICE,
    DISCORD_CHANNEL,
    DISCORD_GUILD,
    DISCORD_USER,
    MEMORY_CONFIG,
    MEMORY_DIR_FLAG,
    MEMORY_DROPPED_FLAG,
    MEMORY_FILE,
    MEMORY_MODULE,
    MEMORY_OFF_CONFIG,
    MEMORY_OFF_FLAG,
    REPO_ROOT,
    SALES,
    TELEGRAM_BOT,
    TELEGRAM_GROUP,
    TELEGRAM_USER,
    FakePlatform,
    assert_memory_on,
    assert_version_off,
    build_shop_duckdb,
    files_under,
    flag_value,
    flag_values,
    incoming,
    ingest,
    inside,
    memory_dir_of,
    memory_of_version,
    module_of,
    patch_attr,
    platform_user,
    product_config,
    replay_run,
    seed_memories,
    session_state,
    snapshot_of,
    start_bot,
    toml_path,
    user_run,
    wait_until,
    web_app,
    write_file,
)

TICKET_177 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="ticket 177: reading Memory is not wired in yet"
)

BY = platform_user("U0ROOT001")
SHOP_TEXT = "Revenue means order amount net of refunds."
CRM_TEXT = "Customer ids are case sensitive."
LEGACY_TEXT = "Amounts are in cents."
PENDING_TEXT = "Weeks start on Monday."


def memories(store: Any) -> None:
    """An active memory of shop and of crm, one of `legacy` (a source the config no longer
    has: an orphan), and a pending proposal of shop."""
    every = ["shop", "crm", "legacy"]
    seed_memories(store, "shop", [SHOP_TEXT], every)
    seed_memories(store, "crm", [CRM_TEXT], every)
    seed_memories(store, "legacy", [LEGACY_TEXT], every)
    ingest(store, user_run("shop", [PENDING_TEXT]), every)


def started_args(app: Any) -> list[str]:
    return app.recorder.only_args()


# --- Guards: what a sandbox reaches ------------------------------------------------------------


def test_the_docker_sandbox_mounts_no_store_and_nothing_of_the_run_s_directory_but_its_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from data_agent import sandbox

    runs = tmp_path / "runs"
    run_dir = runs / "20261208T090000Z-abcd1234"
    workspace = run_dir / "workspace"
    workspace.mkdir(parents=True)
    store = runs / "settings.sqlite"
    store.write_bytes(b"")
    snapshot = run_dir / "memory-5e2a"
    snapshot.mkdir()
    (snapshot / MEMORY_FILE).write_text("## shop\n")
    docs = tmp_path / "docs"
    docs.mkdir()
    calls: list[list[str]] = []

    def run_docker(args: Any, timeout: float = 0, stdin: Any = None) -> Any:
        calls.append([str(a) for a in args])
        return sandbox.Execution(0, "", "", False)

    monkeypatch.setattr(sandbox, "run_docker", run_docker)
    box = sandbox.DockerSandbox(
        workspace=workspace,
        skills_dir=REPO_ROOT / "skills",
        run_id="20261208T090000Z-abcd1234",
        docs=(("/docs/shop", docs),),
    )
    box.start()
    [started] = [c for c in calls if c[:1] == ["run"]]
    sources = [
        Path(part.split("=", 1)[1])
        for value in flag_values(started, "--mount")
        for part in value.split(",")
        if part.startswith("source=")
    ]
    # The mounts are found (the workspace among them); each is then checked, so a new mount
    # is fine as long as it keeps the store and the run directory out.
    assert str(workspace.resolve()) in map(str, sources), sources
    for source in sources:
        for kept_out in (store, snapshot, snapshot / MEMORY_FILE):
            assert not inside(kept_out, source), f"{kept_out} is inside the mount {source}"
        assert not inside(run_dir, source) and not inside(runs, source), source
    for copied, _ in box.skill_copies():
        assert not inside(copied, runs) and not inside(runs, copied), copied
    assert not any(word == "-v" or word == "--volume" for word in started)


@pytest.mark.parametrize("tool", ["Read", "Write", "Edit", "Glob", "Grep"])
async def test_the_file_tools_guard_refuses_the_snapshot_and_the_store(
    tmp_path: Path, tool: str
) -> None:
    from data_agent import agent
    from data_agent.agent import ModelSettings, Task
    from data_agent.config import load_effective_config
    from data_agent.run_config import LAYERS_DIR
    from data_agent.run_config import load_config as run_config

    runs = tmp_path / "runs"
    run_dir = runs / "20261208T090000Z-abcd1234"
    workspace = run_dir / "workspace"
    workspace.mkdir(parents=True)
    snapshot = run_dir / "memory-5e2a" / MEMORY_FILE
    snapshot.parent.mkdir()
    snapshot.write_text("## shop\n- [definition] Revenue is net.\n")
    store = runs / "settings.sqlite"
    store.write_bytes(b"")
    db = build_shop_duckdb(tmp_path / "data" / "shop.duckdb")
    task = Task(text="How many orders?", type="query", workspace=workspace, duckdb=db)
    config = run_config(load_effective_config([LAYERS_DIR / "full.toml"], {}, {}))
    settings = ModelSettings.from_env({"DATA_AGENT_API_KEY": "unused-" + "Pq1"})
    options = agent.build_options(task, config, settings, [], lambda *_, **__: None)
    hooks = options.hooks or {}
    [matcher] = [m for m in hooks.get("PreToolUse", []) if tool in str(m.matcher).split("|")][:1]
    guard = matcher.hooks[0]

    async def decision(tool_input: dict[str, Any]) -> str:
        hook_input: Any = {
            "hook_event_name": "PreToolUse",
            "session_id": "s",
            "transcript_path": "t",
            "cwd": str(workspace),
            "tool_name": tool,
            "tool_input": tool_input,
            "tool_use_id": "u",
        }
        output: Any = await guard(hook_input, "u", {"signal": None})
        return output.get("hookSpecificOutput", {}).get("permissionDecision", "allow")

    for path in (snapshot, store, snapshot.parent):
        if tool in ("Read", "Write", "Edit"):
            tool_input: dict[str, Any] = {"file_path": str(path)}
            if tool == "Write":
                tool_input["content"] = "x"
            if tool == "Edit":
                tool_input |= {"old_string": "net", "new_string": "gross"}
        elif tool == "Glob":
            tool_input = {"pattern": "*", "path": str(path.parent if path.is_file() else path)}
        else:
            tool_input = {
                "pattern": "Revenue",
                "path": str(path.parent if path.is_file() else path),
            }
        assert await decision(tool_input) == "deny", (tool, path)
    relative = {"Glob": {"pattern": "../memory-5e2a/*"}, "Grep": {"pattern": "x", "path": ".."}}
    if tool in relative:
        assert await decision(relative[tool]) == "deny", tool
    if tool == "Read":
        assert await decision({"file_path": "../memory-5e2a/MEMORY.md"}) == "deny"


def test_the_web_backend_runs_every_run_in_docker(tmp_path: Path) -> None:
    config = product_config(tmp_path)
    with web_app(tmp_path, config) as app:
        app.submit()
        app.recorder.wait()
        app.wait_done()
        app.turn()
        app.recorder.wait()
    form, turn = app.recorder.started
    assert flag_value(form.args, "--sandbox") == "docker"
    assert flag_value(turn.args, "--sandbox") == "docker"
    assert "--chat" in turn.args and "--chat" not in form.args


# --- A web conversation's turn (TICKET_177) -------------------------------------------------------


@TICKET_177
def test_a_turn_is_handed_a_snapshot_of_its_open_sources_approved_memories(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG, names=("shop", "crm"))
    with web_app(tmp_path, config) as app:
        memories(app.store)
        app.store.set("org", "chat.sources", ["shop"], by=BY)
        _, run_id = app.turn()
        app.recorder.wait()
    args = started_args(app)
    assert MEMORY_OFF_FLAG not in args
    directory = memory_dir_of(args)
    run_dir = app.run_dir(run_id)
    assert inside(directory, run_dir), (directory, run_dir)
    assert not inside(directory, Path(flag_value(args, "--workspace")))
    assert not any(name in directory.name for name in ("shop", "crm", "legacy")), directory
    text = snapshot_of(args)
    assert SHOP_TEXT in text and "## shop" in text, text
    for absent in (CRM_TEXT, LEGACY_TEXT, PENDING_TEXT, "## crm", "## legacy"):
        assert absent not in text, absent
    replay = replay_run(tmp_path / "replay", args, capsys, monkeypatch)
    assert_memory_on(session_state(replay.session()), directory)
    memory = memory_of_version(replay.version())
    assert memory["enabled"] is True and memory.get("reason") is None, memory


@TICKET_177
def test_a_turn_with_too_much_memory_drops_the_trailing_sources_and_says_which(
    tmp_path: Path,
) -> None:
    names = ("a", "b", "c", "d", "e")
    config = product_config(tmp_path, MEMORY_CONFIG, names=names)
    cjk = "收入指扣除退款后的订单金额" * 16
    with web_app(tmp_path, config) as app:
        for i, name in enumerate(names):
            texts = [f"{100 * i + n:03d}{cjk}"[:200] for n in range(9)]
            seed_memories(app.store, name, texts, list(names))
        app.turn()
        app.recorder.wait()
    args = started_args(app)
    assert flag_values(args, MEMORY_DROPPED_FLAG) == ["e"], args
    text = snapshot_of(args)
    assert "## d" in text.splitlines() and "## e" not in text.splitlines()
    assert len(text.encode()) <= 24 * 1024


@TICKET_177
def test_a_run_of_the_run_form_has_no_snapshot(tmp_path: Path) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)
    with web_app(tmp_path, config) as app:
        memories(app.store)
        run_id = app.submit()
        app.recorder.wait()
    args = started_args(app)
    assert MEMORY_DIR_FLAG not in args, args
    assert not [p for p in files_under(app.run_dir(run_id)) if p.name == MEMORY_FILE]
    # The same server's conversation turn has one: the form's run is off by design.
    with web_app(tmp_path / "turn", product_config(tmp_path / "turn", MEMORY_CONFIG)) as app:
        memories(app.store)
        app.turn()
        app.recorder.wait()
    assert SHOP_TEXT in snapshot_of(started_args(app))


@TICKET_177
def test_with_memory_disabled_a_turn_has_no_snapshot_and_says_why(tmp_path: Path) -> None:
    config = product_config(tmp_path, MEMORY_OFF_CONFIG)
    with web_app(tmp_path, config) as app:
        memories(app.store)
        _, run_id = app.turn()
        app.recorder.wait()
    args = started_args(app)
    assert MEMORY_DIR_FLAG not in args, args
    assert not [p for p in files_under(app.run_dir(run_id)) if p.name == MEMORY_FILE]
    assert flag_value(args, MEMORY_OFF_FLAG) == "disabled"


@TICKET_177
def test_a_snapshot_that_cannot_be_rendered_turns_memory_off_with_its_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)

    def unreadable(store: Any, sources: Any) -> Any:
        raise sqlite3.OperationalError("database disk image is malformed")

    with web_app(tmp_path, config) as app:
        memories(app.store)
        patch_attr(monkeypatch, module_of(MEMORY_MODULE), "render", unreadable)
        _, run_id = app.turn()
        app.recorder.wait()
    args = started_args(app)
    assert MEMORY_DIR_FLAG not in args, args
    assert not [p for p in files_under(app.run_dir(run_id)) if p.name == MEMORY_FILE]
    assert flag_value(args, MEMORY_OFF_FLAG) == "snapshot_failed"
    replay = replay_run(tmp_path / "replay", args, capsys, monkeypatch)
    assert_version_off(replay.version(), "snapshot_failed")


@TICKET_177
def test_a_store_inside_a_docs_directory_turns_memory_off_at_run_start(tmp_path: Path) -> None:
    """C10: `create_app` is not `data-agent web`'s start check; the run-start check catches it."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "orders.md").write_text("One row per order.\n")
    db = build_shop_duckdb(tmp_path / "sources" / "shop.duckdb")
    store_path = docs / "settings.sqlite"
    text = (
        f'[sources.shop]\nkind = "duckdb"\npath = {toml_path(db)}\ndocs = {toml_path(docs)}\n\n'
        f"[server]\ndb_path = {toml_path(store_path)}\n\n{MEMORY_CONFIG}"
    )
    config = write_file(tmp_path / "config" / "config.toml", text)
    with web_app(tmp_path, config, store_path=store_path) as app:
        memories(app.store)
        _, run_id = app.turn()
        app.recorder.wait()
    args = started_args(app)
    assert MEMORY_DIR_FLAG not in args, args
    assert not [p for p in files_under(app.run_dir(run_id)) if p.name == MEMORY_FILE]
    assert flag_value(args, MEMORY_OFF_FLAG) == "unsafe_location"


# --- IM turns (TICKET_177; C6) --------------------------------------------------------------------

ALLOWED = (ALICE, TELEGRAM_USER, DISCORD_USER)


async def im_turn(app: Any, platform: FakePlatform, message: Any) -> list[str]:
    await start_bot(
        app.runs_dir, platform, app.conversations, ALLOWED, store=app.store, config=app.config
    )
    await platform.deliver(message)
    await asyncio.to_thread(
        wait_until, lambda: len(app.recorder.started) == 1, 30, "the IM turn to start"
    )
    return started_args(app)


@TICKET_177
async def test_a_slack_turn_is_handed_a_snapshot_too(tmp_path: Path) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)
    with web_app(tmp_path, config) as app:
        memories(app.store)
        args = await im_turn(app, FakePlatform("slack"), incoming("How many orders?", chat=SALES))
        app.recorder.wait()
    assert MEMORY_OFF_FLAG not in args
    text = snapshot_of(args)
    assert SHOP_TEXT in text and LEGACY_TEXT not in text, text


@TICKET_177
@pytest.mark.parametrize("platform", ["telegram", "discord"])
async def test_telegram_and_discord_turns_are_off(tmp_path: Path, platform: str) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)
    message = {
        "telegram": incoming(
            "How many orders?",
            person=TELEGRAM_USER,
            chat=TELEGRAM_GROUP,
            thread=None,
            platform="telegram",
            workspace_id=TELEGRAM_BOT,
        ),
        "discord": incoming(
            "How many orders?",
            person=DISCORD_USER,
            chat=DISCORD_CHANNEL,
            thread="T9",
            platform="discord",
            workspace_id=DISCORD_GUILD,
        ),
    }[platform]
    with web_app(tmp_path, config) as app:
        memories(app.store)
        args = await im_turn(app, FakePlatform(platform), message)
        app.recorder.wait()
    assert MEMORY_DIR_FLAG not in args, args
    assert flag_value(args, MEMORY_OFF_FLAG) == "platform"
