"""Ticket 178: writing Memory. The `remember` tool, the `memory_proposal` event, message ids and
senders, and the server storing a run's candidates once it ended well (.scratch/memory/spec.md
"写入"; decisions.md M4-M10, M14, C3, C9). The acceptance tests are
tests/acceptance/test_memory_write.py; these cover what they leave out: a one-database server,
the whole way from a tool result to a stored proposal, and the launcher's checks one by one."""

import json
import subprocess
import sys
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import duckdb
import pytest
from claude_agent_sdk import AssistantMessage, ToolResultBlock, ToolUseBlock, UserMessage
from run_configs import load_config

from data_agent.agent import (
    MEMORY_ENV,
    MEMORY_PROMPT,
    QUERY_TOOL,
    REMEMBER_TOOL,
    Task,
    record_message,
    steer_message,
    system_prompt,
)
from data_agent.config import load_effective_config
from data_agent.events import EventLog
from data_agent.gateway import DuckDBGateway
from data_agent.mcp_server import REMEMBER_DESCRIPTION, build_server
from data_agent.settings import memory
from data_agent.settings.access import ADMIN, Identity
from data_agent.settings.store import open_store
from data_agent.web.conversations import Conversations
from data_agent.web.launcher import Launcher, MemoryRun, Running, ended_well
from data_agent.web.runs import RunsDir
from data_agent.web.sources import DataSource

SHOP = "shop"
# A tool result text as `ToolResultBlock.content`.
ToContent = Callable[[str], Any]


def make_db(path: Path) -> Path:
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE orders AS SELECT * FROM range(12) t(id)")
    con.close()
    return path


def one_database_server(tmp_path: Path, source_name: str | None = SHOP) -> Any:
    """The server `data-agent mcp-server --duckdb` builds for a run of one data source."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = make_db(tmp_path / "shop.duckdb")
    config = load_config("no-context")
    return build_server(DuckDBGateway(db), config, tmp_path, charts=True, source_name=source_name)


async def call(server: Any, name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
    try:
        result = await server.call_tool(name, arguments)
    except Exception as exc:
        return True, str(exc)
    content = result[0] if isinstance(result, tuple) else getattr(result, "content", result)
    text = "\n".join(getattr(item, "text", "") for item in content)
    return bool(getattr(result, "isError", False)), text


async def tool_names(server: Any) -> set[str]:
    return {tool.name for tool in await server.list_tools()}


def query_task(tmp_path: Path) -> Task:
    return Task(text="How many orders?", type="query", workspace=tmp_path, duckdb=tmp_path / "x")


# --- Off: no tool, no section -------------------------------------------------------------------


async def test_without_the_switch_there_is_no_remember_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(MEMORY_ENV, raising=False)
    assert "remember" not in await tool_names(one_database_server(tmp_path))
    monkeypatch.setenv(MEMORY_ENV, "1")
    assert "remember" in await tool_names(one_database_server(tmp_path / "on"))


def test_the_prompt_has_the_memory_section_only_with_memory_on(tmp_path: Path) -> None:
    config = load_config("full")
    task = query_task(tmp_path)
    off = system_prompt(task, config, chat=True, charts=True)
    on = system_prompt(task, config, chat=True, charts=True, memory=True)
    assert REMEMBER_TOOL not in off
    assert on.startswith(off)
    assert REMEMBER_TOOL in on[len(off) :]


def test_the_prompt_and_the_tool_say_where_a_memory_s_id_is_for_replaces() -> None:
    # Ticket 183 (decisions.md C16): the snapshot's line format, as `render` writes it.
    line = memory.entry_line(7, "table", "orders holds one row per item.")
    assert line == "- [table #7] orders holds one row per item."
    for text in (MEMORY_PROMPT, REMEMBER_DESCRIPTION):
        assert "`- [<kind> #<id>] <text>`" in text
        assert "the number after `#`" in text
        assert "`replaces`" in text


def test_the_prompt_and_the_tool_make_a_stated_definition_a_must_propose() -> None:
    # Ticket 184 (decisions.md C17): a definition the user states is proposed without being asked
    # to remember it; "the bar is high" bounds facts only.
    for text in (MEMORY_PROMPT, REMEMBER_DESCRIPTION):
        assert "even when they did not ask you to remember it" in text
        assert "Your own reading of a term" in text or "your own reading of a term" in text
        assert "bar is high: most runs propose nothing" not in " ".join(text.split())
    assert "Facts are different, and their bar is high" in MEMORY_PROMPT
    assert "For facts (`table`, `pitfall`) the bar is high" in REMEMBER_DESCRIPTION


# --- One database: the tool, the event and the store agree on the source's name -----------------


def recorded(
    path: Path,
    calls: Sequence[tuple[str, str, dict[str, Any], str, bool]],
    to_content: ToContent | None = None,
) -> list[Any]:
    """The events `record_message` writes for each (id, tool, input, result text, is_error).
    `to_content` turns a result text into the `ToolResultBlock.content` the SDK hands the run;
    by default one text block."""
    tools: dict[str, str] = {}
    content_of = to_content or (lambda text: [{"type": "text", "text": text}])
    with EventLog(path, secrets=[]) as log:
        for call_id, tool, arguments, text, is_error in calls:
            record_message(
                log,
                AssistantMessage(
                    content=[ToolUseBlock(id=call_id, name=tool, input=arguments)], model="m"
                ),
                tools,
                sources=[SHOP],
            )
            record_message(
                log,
                UserMessage(
                    content=[
                        ToolResultBlock(
                            tool_use_id=call_id,
                            content=content_of(text),
                            is_error=is_error,
                        )
                    ]
                ),
                tools,
                sources=[SHOP],
            )
    return [json.loads(line) for line in path.read_text().splitlines()]


def as_the_cli_delivers(text: str) -> str:
    """A string MCP tool's result as the real run's `ToolResultBlock.content` holds it: the
    server's structured output `{"result": <text>}`, serialized (recorded in real event files,
    e.g. a `query_database` `tool_end` content `{"result":"Result `var_1`:\\n[...]"}`)."""
    return json.dumps({"result": text}, separators=(",", ":"))


@pytest.mark.parametrize(
    "to_content", [None, as_the_cli_delivers], ids=["text-block", "as-the-cli-delivers"]
)
async def test_a_fact_from_a_one_database_run_is_stored_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, to_content: ToContent | None
) -> None:
    monkeypatch.setenv(MEMORY_ENV, "1")
    server = one_database_server(tmp_path)
    sql = {"sql": "SELECT count(*) AS n FROM orders"}
    error, rows = await call(server, "query_database", sql)
    assert not error, rows
    assert "[result id: query_1;" in rows
    fact = {
        "source": SHOP,
        "kind": "table",
        "text": "orders has 12 rows; checked 2026-12-08, no filter.",
        "evidence_refs": ["query_1"],
    }
    error, reply = await call(server, "remember", fact)
    assert not error, reply
    assert json.loads(reply)["candidate"]["queries"] == {"query_1": SHOP}

    events = recorded(
        tmp_path / "events.jsonl",
        [
            ("toolu_q", QUERY_TOOL, sql, rows, False),
            ("toolu_r", REMEMBER_TOOL, fact, reply, False),
        ],
        to_content,
    )
    [proposal] = [e for e in events if e["type"] == "memory_proposal"]
    assert proposal["tool_use_id"] == "toolu_r"
    assert proposal["candidate"]["queries"] == {"query_1": SHOP}
    config = load_effective_config([], {}, {})
    store = open_store(tmp_path / "settings.sqlite", config)
    [row] = memory.ingest(store, "run-1", events, sources=[SHOP], started_by="local")
    assert (row.status, row.reason) == ("pending", None)


async def test_a_one_database_server_without_its_name_takes_no_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MEMORY_ENV, "1")
    server = one_database_server(tmp_path, source_name=None)
    message = str(uuid.uuid4())
    stated = {"source": SHOP, "kind": "definition", "text": "x.", "evidence_refs": [message]}
    error, _ = await call(server, "remember", stated)
    assert error


@pytest.mark.parametrize(
    ("kind", "refs", "problem"),
    [
        ("table", ["query_5"], "no query_database result"),
        ("table", ["MESSAGE"], "must cite a query_database result"),
        ("definition", ["query_1"], "must cite the id of the user's message"),
        ("definition", ["not-an-id"], "neither a message id nor a query result id"),
    ],
)
async def test_evidence_that_cannot_hold_is_a_tool_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, refs: list[str], problem: str
) -> None:
    monkeypatch.setenv(MEMORY_ENV, "1")
    server = one_database_server(tmp_path)
    error, _ = await call(server, "query_database", {"sql": "SELECT 1 AS n"})
    assert not error
    refs = [str(uuid.uuid4()) if ref == "MESSAGE" else ref for ref in refs]
    arguments = {"source": SHOP, "kind": kind, "text": "orders has ids.", "evidence_refs": refs}
    error, text = await call(server, "remember", arguments)
    assert error
    assert problem in text


def test_only_a_successful_remember_result_is_a_proposal(tmp_path: Path) -> None:
    candidate = {"source": SHOP, "kind": "definition", "text": "x.", "evidence_refs": ["m"]}
    body = json.dumps({"candidate": candidate, "message": "received"})
    events = recorded(
        tmp_path / "events.jsonl",
        [
            ("toolu_1", REMEMBER_TOOL, candidate, "kind must be one of ...", True),
            ("toolu_2", QUERY_TOOL, {"sql": "SELECT 1"}, body, False),
            ("toolu_3", REMEMBER_TOOL, candidate, "not JSON", False),
            ("toolu_4", REMEMBER_TOOL, candidate, body, False),
        ],
    )
    proposals = [e for e in events if e["type"] == "memory_proposal"]
    assert [(e["tool_use_id"], e["candidate"]) for e in proposals] == [("toolu_4", candidate)]


# --- Steering lines carry their sender ------------------------------------------------------------


def test_a_steering_line_keeps_its_sender_and_a_line_without_one_still_steers() -> None:
    with_sender = steer_message(json.dumps({"id": "a", "text": "t", "sender": "slack:U1"}))
    without = steer_message(json.dumps({"id": "b", "text": "t"}))
    assert not isinstance(with_sender, str) and with_sender.sender == "slack:U1"
    assert not isinstance(without, str) and without.sender is None


# --- Senders and message ids (M10, M14) -----------------------------------------------------------


class Started:
    def __init__(self) -> None:
        self.args: list[list[str]] = []
        self.processes: list[subprocess.Popen[bytes]] = []

    def __call__(self, args: Sequence[str], cwd: Path) -> "subprocess.Popen[bytes]":
        self.args.append(list(args))
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"], cwd=cwd, stdin=subprocess.PIPE
        )
        self.processes.append(process)
        return process

    def stop(self) -> None:
        for process in self.processes:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=30)


def flag(args: Sequence[str], name: str) -> str:
    return args[list(args).index(name) + 1]


@pytest.fixture
def chat(tmp_path: Path) -> Any:
    shop = tmp_path / "shop.duckdb"
    shop.write_bytes(b"")
    runs = tmp_path / "runs"
    runs.mkdir()
    started = Started()
    sources = [DataSource(SHOP, duckdb=shop)]
    launcher = Launcher(RunsDir(runs), sources, started)
    try:
        yield Conversations(RunsDir(runs), launcher, sources), started
    finally:
        started.stop()


@pytest.mark.parametrize(
    ("send", "sender"),
    [
        ({}, "local"),
        ({"owner": ADMIN}, "local"),
        ({"owner": Identity("slack:U0ALICE01", "workspace:slack:T1")}, "slack:U0ALICE01"),
        ({"sender": "slack:U0BOB0002", "platform": "slack"}, "slack:U0BOB0002"),
    ],
)
def test_each_message_gets_a_server_id_and_its_sender(
    chat: Any, send: dict[str, Any], sender: str
) -> None:
    conversations, started = chat
    conversation = conversations.create()
    conversations.send(conversation, "How many orders?", **send)
    conversations.send(conversation, "Only 2024.", **send)
    [turn] = conversations.index(conversation)["turns"]
    [args] = started.args
    assert uuid.UUID(turn["message_id"])
    assert (turn["sender"], flag(args, "--sender")) == (sender, sender)
    assert flag(args, "--message-id") == turn["message_id"]
    [steer] = turn["steers"]
    assert steer["sender"] == sender
    assert steer["id"] != turn["message_id"]


def test_the_unscoped_send_of_the_im_adapter_still_works(chat: Any) -> None:
    conversations, started = chat
    conversation = conversations.create()
    sent = conversations.send(conversation, "How many orders?")
    assert sent["kind"] == "turn"
    assert flag(started.args[0], "--sender") == "local"
    [row_turn] = conversations.row(conversation)["turns"]
    # The row a client reads keeps its steers' shape; the index has their senders.
    assert row_turn["steers"] == []


# --- Storing after the run (M8, M9; C3) -----------------------------------------------------------

TEXT = "Revenue means order amount net of refunds."


def run_events(message: str, ending: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidate = {
        "source": SHOP,
        "kind": "definition",
        "text": TEXT,
        "evidence_refs": [message],
        "replaces": None,
        "queries": {},
    }
    return [
        {"type": "version"},
        {"type": "task", "task": TEXT, "message_id": message, "sender": "local"},
        {"type": "memory_proposal", "tool_use_id": "toolu_1", "candidate": candidate},
        *ending,
    ]


ANSWER = {"type": "answer", "text": "1474.50"}
SUCCESS = {"type": "result", "subtype": "success", "is_error": False}
ERROR = {"type": "result", "subtype": "error_during_execution", "is_error": True}
DEADLINE = {
    "type": "result",
    "subtype": "error_deadline",
    "is_error": True,
    "terminal_reason": "deadline",
}


@pytest.mark.parametrize(
    ("ending", "stored"),
    [
        ([ANSWER, SUCCESS], True),
        ([ANSWER, ERROR], False),
        ([ANSWER, DEADLINE], False),
        ([SUCCESS], False),  # no answer
        ([ANSWER], False),  # killed or cancelled before its result
    ],
)
def test_only_a_run_that_ended_well_has_its_candidates_stored_and_its_file_is_untouched(
    tmp_path: Path, ending: list[dict[str, Any]], stored: bool
) -> None:
    runs = tmp_path / "runs"
    run_dir = runs / "run-1"
    run_dir.mkdir(parents=True)
    events = run_events(str(uuid.uuid4()), ending)
    assert ended_well(events) is stored
    path = run_dir / "run-x.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    before = path.read_bytes()
    config = load_effective_config([], {}, {})
    store = open_store(tmp_path / "settings.sqlite", config)
    launcher = Launcher(RunsDir(runs), [], Started(), store=store)
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait(timeout=30)
    running = Running("run-1", process, False, {}, memory=MemoryRun([SHOP], "local"))
    launcher.store_proposals(running)
    assert path.read_bytes() == before
    rows = memory.proposals(store)
    assert [(r.status, r.started_by) for r in rows] == ([("pending", "local")] if stored else [])


def test_a_run_without_memory_has_nothing_stored(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    (runs / "run-1").mkdir(parents=True)
    events = run_events(str(uuid.uuid4()), [ANSWER, SUCCESS])
    (runs / "run-1" / "run-x.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    store = open_store(tmp_path / "settings.sqlite", load_effective_config([], {}, {}))
    launcher = Launcher(RunsDir(runs), [], Started(), store=store)
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait(timeout=30)
    launcher.store_proposals(Running("run-1", process, False, {}))
    assert memory.proposals(store) == []


@pytest.mark.parametrize("replaces", [0, -1, 2**63])
async def test_a_replaces_that_is_no_memory_id_is_a_tool_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replaces: int
) -> None:
    monkeypatch.setenv(MEMORY_ENV, "1")
    server = one_database_server(tmp_path)
    stated = {
        "source": SHOP,
        "kind": "definition",
        "text": "Revenue is net of refunds.",
        "evidence_refs": [str(uuid.uuid4())],
    }
    error, text = await call(server, "remember", {**stated, "replaces": replaces})
    assert error, text
    assert "replaces" in text
    error, text = await call(server, "remember", {**stated, "replaces": 7})
    assert not error, text
