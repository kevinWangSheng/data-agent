"""Memory, writing: the `remember` tool, the `memory_proposal` event, message ids and senders,
and the server storing a run's candidates once it has ended well (.scratch/memory/spec.md "写入"
and "Testing Decisions" 写入; decisions.md M4-M10, M14; C3, C4, C9).

Written by ticket 174. Every test is marked TICKET_178 (xfail strict) until ticket 178 builds
writing and removes the marks, changing nothing else.

Seams:
- The tool: `data_agent.mcp_server.data_server` built in-process with the tool switch
  (`DATA_AGENT_MEMORY=1` in the environment, as `CHAT_ENV` switches the clarification tool) and
  called through `MCPServer.call_tool`.
- `record_message` (data_agent.agent) fed SDK message objects, writing to an `EventLog`.
- The senders: `create_app` with a `TestClient` (local mode: the sender is `local`) and the IM
  adapter on a Slack platform in memory, with the app's real conversations; what a run is handed
  is read from its arguments, its stdin, and the conversation index (`Conversations.index`).
- Storing: a recording `start_run` whose run (tests/fixtures/memory/fake_memory_run.py) writes a
  prepared event file and exits; the proposals are read through the store module.

Contracts (memory_support.py's docstring holds them in full):

- 6: `memory_proposal` = `{"tool_use_id", "candidate"}`, right after a successful
  `mcp__data__remember` call's `tool_end`; none after a failed one.
- 7: `remember(source, kind, text, evidence_refs, replaces=None)` returns JSON
  `{"candidate": {...}, "message": RECEIVED}`; the candidate holds `source`, `kind`, `text`,
  `evidence_refs`, `replaces` and `queries` (`query_N` to its data source). A wrong argument is a
  tool error. `RECEIVED` = "Candidate received; the server checks and saves it after the run
  ends successfully. It is not saved and not in effect now."
- 8: message ids are UUIDs the server makes; `--message-id`, `--sender` for the first message;
  a steer's stdin line and index entry `{"id", "text", "sender"}`; the index's turn
  `message_id` and `sender`; senders `slack:<user id>` or `local`; with Memory on the model reads
  `[message id: <id>]` before each message. `query_N` is resolved in the MCP server, from
  `query_database` results only (C9).
- C3: a run ended well has a `result` event with `subtype` `success`, not `is_error`, and an
  `answer` event; only its candidates are stored, and the event file is never written again.
"""

import asyncio
import json
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from memory_support import (
    ALICE,
    LOCAL_SENDER,
    MEMORY_CONFIG,
    MEMORY_ENV,
    MESSAGE_ID_FLAG,
    RECEIVED,
    REMEMBER,
    REMEMBER_TOOL,
    ROOT,
    SALES,
    SENDER_FLAG,
    UUID,
    WEB_TIMEOUT,
    FakePlatform,
    FakeSlack,
    assert_memory_on,
    build_query_options,
    build_shop_duckdb,
    cloud_config_text,
    cloud_env,
    field_of,
    flag_value,
    https_client,
    incoming,
    load_config,
    memory_attr,
    memory_state,
    message_id_line,
    open_store,
    patch_async_web_client,
    platform_user,
    product_config,
    read_events,
    replay_run,
    served,
    signed_in,
    start_bot,
    steered_replay,
    stop_sessions,
    wait_until,
    web_app,
)

TICKET_178 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="ticket 178: writing Memory is not built yet"
)
pytestmark = TICKET_178

TEXT = "Revenue means order amount net of refunds."


# --- The tool (M5, M6; C9) ----------------------------------------------------------------------


def tool_server(tmp_path: Path, sandbox: bool = False) -> Any:
    """The data server of a run on two sources, `shop` and `crm`, with query ids on."""
    from data_agent.config import load_effective_config
    from data_agent.gateway import DuckDBGateway
    from data_agent.mcp_server import data_server
    from data_agent.run_config import LAYERS_DIR
    from data_agent.run_config import load_config as run_config
    from data_agent.sandbox import LocalSandbox

    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    gateways = {
        "shop": DuckDBGateway(build_shop_duckdb(tmp_path / "shop.duckdb")),
        "crm": DuckDBGateway(build_shop_duckdb(tmp_path / "crm.duckdb")),
    }
    config = run_config(load_effective_config([LAYERS_DIR / "no-context.toml"], {}, {}))
    box = LocalSandbox(workspace, tmp_path / "skills") if sandbox else None
    server, _ = data_server(gateways, config, workspace, {}, box, charts=True)
    return server


def result_text(result: Any) -> str:
    content = getattr(result, "content", result)
    if isinstance(content, tuple):
        content = content[0]
    texts = [getattr(item, "text", "") for item in content or []]
    return "\n".join(t for t in texts if t)


async def call(server: Any, name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
    """(is_error, text) of one tool call; a call the server raises on is an error too."""
    try:
        result = await server.call_tool(name, arguments)
    except Exception as exc:
        return True, str(exc)
    error = bool(getattr(result, "isError", False) or getattr(result, "is_error", False))
    return error, result_text(result)


async def tool_names(server: Any) -> set[str]:
    return {tool.name for tool in await server.list_tools()}


async def queried(server: Any, source: str) -> str:
    error, text = await call(
        server,
        "query_database",
        {"sql": "SELECT count(*) AS n FROM raw.orders", "database": source},
    )
    if error or "[result id: " not in text:
        raise RuntimeError(f"the query failed: {text}")
    return text.rsplit("[result id: ", 1)[1].split(";")[0].split("]")[0]


async def test_the_tool_is_served_only_with_the_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MEMORY_ENV, "")
    assert REMEMBER not in await tool_names(tool_server(tmp_path / "off"))
    monkeypatch.delenv(MEMORY_ENV)
    assert REMEMBER not in await tool_names(tool_server(tmp_path / "unset"))
    monkeypatch.setenv(MEMORY_ENV, "1")
    assert REMEMBER in await tool_names(tool_server(tmp_path / "on"))


async def test_a_good_call_returns_the_candidate_and_says_it_is_not_saved_yet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MEMORY_ENV, "1")
    server = tool_server(tmp_path)
    assert REMEMBER in await tool_names(server)
    query = await queried(server, "crm")
    fact = "raw.orders has 12 rows; checked 2026-12-08 with no filter."
    arguments = {"source": "crm", "kind": "table", "text": fact, "evidence_refs": [query]}
    error, text = await call(server, REMEMBER, arguments)
    assert not error, text
    body = json.loads(text)
    assert body["message"] == RECEIVED
    got = body["candidate"]
    assert (got["source"], got["kind"], got["text"]) == ("crm", "table", fact)
    assert got["evidence_refs"] == [query]
    assert got.get("replaces") is None
    assert got["queries"] == {query: "crm"}
    message = str(uuid.uuid4())
    stated = {"source": "shop", "kind": "definition", "text": TEXT, "evidence_refs": [message]}
    error, text = await call(server, REMEMBER, stated)
    assert not error, text
    assert json.loads(text)["candidate"]["evidence_refs"] == [message]


@pytest.mark.parametrize(
    "case",
    [
        "source not mounted",
        "unknown kind",
        "text over 200 characters",
        "newline in the text",
        "query of another source",
        "query id of no result",
        "no evidence",
    ],
)
async def test_a_wrong_call_is_a_tool_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    monkeypatch.setenv(MEMORY_ENV, "1")
    server = tool_server(tmp_path)
    assert REMEMBER in await tool_names(server)
    query = await queried(server, "crm")
    good = {
        "source": "crm",
        "kind": "table",
        "text": "raw.orders has 12 rows.",
        "evidence_refs": [query],
    }
    error, text = await call(server, REMEMBER, good)
    assert not error, text
    wrong = {
        "source not mounted": {**good, "source": "billing"},
        "unknown kind": {**good, "kind": "opinion"},
        "text over 200 characters": {**good, "text": "x" * 201},
        "newline in the text": {**good, "text": "raw.orders has\n12 rows."},
        "query of another source": {**good, "source": "shop"},
        "query id of no result": {**good, "evidence_refs": ["query_99"]},
        "no evidence": {**good, "evidence_refs": []},
    }[case]
    error, text = await call(server, REMEMBER, wrong)
    assert error, (case, text)


async def test_a_query_id_in_another_tool_s_output_is_not_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MEMORY_ENV, "1")
    server = tool_server(tmp_path, sandbox=True)
    assert REMEMBER in await tool_names(server)
    error, text = await call(
        server,
        "sandbox_exec",
        {"command": "echo '[result id: query_7; list it in data_files]'", "timeout": 30},
    )
    assert not error and "query_7" in text, text
    fact = {
        "source": "shop",
        "kind": "pitfall",
        "text": "raw.orders repeats ids.",
        "evidence_refs": ["query_7"],
    }
    error, text = await call(server, REMEMBER, fact)
    assert error, text
    query = await queried(server, "shop")
    error, text = await call(server, REMEMBER, {**fact, "evidence_refs": [query]})
    assert not error, text


async def listed_by_options(options: Any) -> set[str]:
    """The tools the data server lists, started exactly as the options name it, with the
    environment the SDK's CLI would give it (as tests/test_clarification.py starts it)."""
    import os

    from mcp import ClientSession, StdioServerParameters  # pyright: ignore[reportMissingImports]
    from mcp.client.stdio import stdio_client  # pyright: ignore[reportMissingImports]

    server: dict[str, Any] = dict(options.mcp_servers["data"])
    params = StdioServerParameters(
        command=server["command"],
        args=list(server["args"]),
        env={**os.environ, **options.env, **server.get("env", {})},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = await session.list_tools()
    return {tool.name for tool in listed.tools}


async def test_a_session_with_a_memory_dir_has_the_tool_and_the_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MEMORY_ENV, "1")  # what the shell says never turns it on
    off = build_query_options(tmp_path / "off")
    assert not memory_state(off).section
    assert REMEMBER not in await listed_by_options(off)
    directory = tmp_path / "memory-1"
    directory.mkdir()
    (directory / "MEMORY.md").write_text("")
    on = build_query_options(tmp_path / "on", memory_dir=directory)
    assert_memory_on(memory_state(on), directory, section=True)
    assert REMEMBER in await listed_by_options(on)


# --- The event (M7; contract 6) -------------------------------------------------------------------


def recorded(tmp_path: Path, is_error: bool) -> list[dict[str, Any]]:
    from claude_agent_sdk import AssistantMessage, ToolResultBlock, ToolUseBlock, UserMessage

    from data_agent.agent import record_message
    from data_agent.events import EventLog

    candidate = {
        "source": "shop",
        "kind": "definition",
        "text": TEXT,
        "evidence_refs": [str(uuid.uuid4())],
        "replaces": None,
        "queries": {},
    }
    arguments = {k: candidate[k] for k in ("source", "kind", "text", "evidence_refs")}
    content = (
        "Error executing tool remember: kind must be one of definition, preference, table, pitfall"
        if is_error
        else json.dumps({"candidate": candidate, "message": RECEIVED})
    )
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "events.jsonl"
    tools: dict[str, str] = {}
    with EventLog(path, secrets=[]) as log:
        record_message(
            log,
            AssistantMessage(
                content=[ToolUseBlock(id="toolu_r1", name=REMEMBER_TOOL, input=arguments)],
                model="m",
                message_id="msg_1",
            ),
            tools,
            sources=["shop"],
        )
        record_message(
            log,
            UserMessage(
                content=[
                    ToolResultBlock(
                        tool_use_id="toolu_r1",
                        content=[{"type": "text", "text": content}],
                        is_error=is_error,
                    )
                ]
            ),
            tools,
            sources=["shop"],
        )
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert [e["type"] for e in events][:2] == ["tool_start", "tool_end"], events
    return events


def test_a_successful_remember_call_is_followed_by_its_memory_proposal(tmp_path: Path) -> None:
    events = recorded(tmp_path, is_error=False)
    types = [e["type"] for e in events]
    assert types == ["tool_start", "tool_end", "memory_proposal"], types
    proposal = events[2]
    assert proposal["tool_use_id"] == "toolu_r1"
    content = events[1]["content"]
    text = content if isinstance(content, str) else content[0]["text"]
    assert proposal["candidate"] == json.loads(text)["candidate"]


def test_a_failed_remember_call_has_no_memory_proposal(tmp_path: Path) -> None:
    failed = [e["type"] for e in recorded(tmp_path / "failed", is_error=True)]
    assert "memory_proposal" not in failed, failed
    ok = [e["type"] for e in recorded(tmp_path / "ok", is_error=False)]
    assert "memory_proposal" in ok, ok


# --- Message ids and senders (M10, M14; contract 8) -----------------------------------------------


def index_turn(app: Any, conversation: str) -> dict[str, Any]:
    index = app.conversations.index(conversation)
    assert index is not None, conversation
    [turn] = index["turns"]
    return turn


def test_a_web_turn_and_its_steer_carry_server_made_ids_and_their_sender(tmp_path: Path) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)
    with web_app(tmp_path, config, script="gated") as app:
        conversation, run_id = app.turn("How many orders are there?")
        steered = app.client.post(
            f"/api/conversations/{conversation}/messages", json={"text": "Only 2024, please."}
        )
        assert steered.status_code == 202, steered.text
        turn = index_turn(app, conversation)
        [steer] = turn["steers"]
        try:
            wait_until(
                lambda: (
                    steer["id"]
                    in "".join(path.read_text() for path in app.run_dir(run_id).glob("run-*.jsonl"))
                ),
                WEB_TIMEOUT,
                "the run to take the steer in",
            )
        except RuntimeError as exc:  # a steer that never reaches the run: the behaviour failing
            raise AssertionError(str(exc)) from exc
        app.recorder.release()
        app.recorder.wait()
    assert steer["text"] == "Only 2024, please."
    assert UUID.match(steer["id"]), steer
    args = app.recorder.only_args()
    assert steer.get("sender") == LOCAL_SENDER, steer
    assert UUID.match(turn.get("message_id", "")), turn
    assert turn.get("sender") == LOCAL_SENDER, turn
    assert flag_value(args, MESSAGE_ID_FLAG) == turn["message_id"]
    assert flag_value(args, SENDER_FLAG) == LOCAL_SENDER
    stdin = (app.run_dir(run_id) / "fake-stdin.txt").read_text().splitlines()
    lines = [json.loads(line) for line in stdin if line.strip()]
    assert {"id": steer["id"], "text": steer["text"], "sender": LOCAL_SENDER} in lines, lines


def test_with_memory_on_the_model_reads_each_message_after_its_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)
    with web_app(tmp_path, config) as app:
        conversation, _ = app.turn("How many orders are there?")
        app.recorder.wait()
        turn = index_turn(app, conversation)
    message_id = turn.get("message_id")
    assert message_id, turn
    replay = replay_run(tmp_path / "replay", app.recorder.only_args(), capsys, monkeypatch)
    prompt = replay.session().prompt
    assert message_id_line(message_id) in prompt, prompt[:500]
    assert "How many orders are there?" in prompt


def test_with_memory_on_the_model_reads_a_steer_after_its_id_and_its_event_has_the_sender(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)
    with web_app(tmp_path, config) as app:
        app.turn("How many orders are there?")
        app.recorder.wait()
    steer = {"id": str(uuid.uuid4()), "text": "Only 2024, please.", "sender": LOCAL_SENDER}
    replay, session = steered_replay(
        tmp_path / "replay", app.recorder.only_args(), [json.dumps(steer)], capsys, monkeypatch
    )
    assert session.uuids[1:] == [steer["id"]], (session.uuids, replay.run.stderr[-2000:])
    assert message_id_line(steer["id"]) in session.prompts[1], session.prompts[1]
    assert steer["text"] in session.prompts[1]
    delivered = [e for e in read_events(replay.events_dir) if e["type"] == "steer_delivered"]
    assert [(e["id"], e.get("sender")) for e in delivered] == [(steer["id"], LOCAL_SENDER)]


async def test_a_slack_turn_carries_the_slack_person_as_its_sender(tmp_path: Path) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)
    with web_app(tmp_path, config) as app:
        platform = FakePlatform("slack")
        await start_bot(
            app.runs_dir, platform, app.conversations, (ALICE,), store=app.store, config=app.config
        )
        await platform.deliver(incoming("How many orders?", person=ALICE, chat=SALES))
        await asyncio.to_thread(
            wait_until, lambda: len(app.recorder.started) == 1, 30, "the Slack turn to start"
        )
        app.recorder.wait()
        [index] = app.conversations.indexes()
    [turn] = index["turns"]
    args = app.recorder.only_args()
    assert turn.get("sender") == platform_user(ALICE), turn
    assert flag_value(args, SENDER_FLAG) == platform_user(ALICE)
    assert flag_value(args, MESSAGE_ID_FLAG) == turn["message_id"]


def test_a_signed_in_web_turn_is_sent_by_the_person_signed_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cloud mode: the web's sender is the person signed in (M10), not `local`."""
    stop_sessions(monkeypatch, tmp_path / "home")
    cloud_env(monkeypatch)
    slack = FakeSlack()
    patch_async_web_client(monkeypatch, slack)
    config_path = product_config(tmp_path, cloud_config_text(MEMORY_CONFIG))
    load_config([config_path])
    root = tmp_path / "srv"
    with served(root, monkeypatch, capsys, ["--config", str(config_path)]) as server:
        if server.app is None:
            raise RuntimeError(f"the server did not start ({server.code}): {server.stderr}")
        store = open_store(root / "runs" / "settings.sqlite", load_config([config_path]))
        store.set("org", "chat.sources", ["shop"], by=platform_user(ROOT))
        client = https_client(server.app)
        signed_in(client, slack, ALICE)
        made = client.post("/api/conversations", json={})
        assert made.status_code == 201, made.text
        conversation = made.json()["id"]
        sent = client.post(
            f"/api/conversations/{conversation}/messages", json={"text": "How many orders?"}
        )
        assert sent.status_code == 201, f"{sent.status_code} {sent.text}"
        server.recorder.wait()
    args = server.recorder.only_args()
    assert flag_value(args, SENDER_FLAG) == platform_user(ALICE), args
    assert UUID.match(flag_value(args, MESSAGE_ID_FLAG)), args


# --- Storing a run's candidates (M8, M9; C3) ------------------------------------------------------


def run_proposals(store: Any, run_id: str) -> list[Any]:
    return [r for r in memory_attr("proposals")(store) if field_of(r, "run_id") == run_id]


def event_file(app: Any, run_id: str) -> Path:
    [path] = sorted(app.run_dir(run_id).glob("*.jsonl"))
    return path


def test_a_run_that_ended_well_has_its_candidate_stored_pending(tmp_path: Path) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)
    with web_app(tmp_path, config, script="proposal_success") as app:
        _, run_id = app.turn(f"{TEXT} What was revenue?")
        app.recorder.wait()
        app.wait_done()
        wait_until(
            lambda: bool(run_proposals(app.store, run_id)),
            30,
            "the proposal to be stored",
            behaviour=True,
        )
        [row] = run_proposals(app.store, run_id)
        written = (app.run_dir(run_id) / "fake-written.bin").read_bytes()
        assert event_file(app, run_id).read_bytes() == written
    assert field_of(row, "status") == "pending", row
    assert (field_of(row, "source"), field_of(row, "kind")) == ("shop", "definition")
    assert field_of(row, "text") == TEXT
    assert field_of(row, "started_by") == LOCAL_SENDER
    assert list(field_of(row, "senders")) == [LOCAL_SENDER]


@pytest.mark.parametrize(
    "script", ["proposal_error", "proposal_timeout", "proposal_no_answer", "proposal_died"]
)
def test_a_run_that_did_not_end_well_has_nothing_stored(tmp_path: Path, script: str) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)
    with web_app(tmp_path, config, script=script) as app:
        _, run_id = app.turn(f"{TEXT} What was revenue?")
        app.recorder.wait()
        app.wait_done()
        # A store that would take the candidate has had the time it takes after a good run.
        time.sleep(1.5)
        stored = run_proposals(app.store, run_id)
        written = (app.run_dir(run_id) / "fake-written.bin").read_bytes()
        assert event_file(app, run_id).read_bytes() == written
    assert stored == [], (script, stored)
    good = tmp_path / "control"
    with web_app(good, product_config(good, MEMORY_CONFIG), script="proposal_success") as app:
        _, run_id = app.turn(f"{TEXT} What was revenue?")
        app.recorder.wait()
        app.wait_done()
        wait_until(
            lambda: bool(run_proposals(app.store, run_id)),
            30,
            "the control's proposal",
            behaviour=True,
        )


def test_a_cancelled_run_has_nothing_stored(tmp_path: Path) -> None:
    config = product_config(tmp_path, MEMORY_CONFIG)
    with web_app(tmp_path, config, script="proposal_gated") as app:
        conversation, run_id = app.turn(f"{TEXT} What was revenue?")
        wait_until(
            lambda: any(
                '"memory_proposal"' in path.read_text()
                for path in app.run_dir(run_id).glob("*.jsonl")
            ),
            30,
            "the proposal event",
        )
        cancelled = app.client.post(f"/api/conversations/{conversation}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        app.wait_done()
        time.sleep(1.5)
        stored = run_proposals(app.store, run_id)
    assert stored == []
    good = tmp_path / "control"
    with web_app(good, product_config(good, MEMORY_CONFIG), script="proposal_success") as app:
        _, run_id = app.turn(f"{TEXT} What was revenue?")
        app.recorder.wait()
        app.wait_done()
        wait_until(
            lambda: bool(run_proposals(app.store, run_id)),
            30,
            "the control's proposal",
            behaviour=True,
        )
