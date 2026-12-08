"""Memory end to end with a real model (.scratch/memory/spec.md "Testing Decisions" 真实模型端到端;
decisions.md M28): a real `data-agent web` on the loopback address in local mode (every request
is the org admin), Memory on, the docker sandbox, a real agent and model, driven over HTTP only.

These tests spend money, so they are `integration` (`make test-integration` loads the
DATA_AGENT_* variables); they need Docker. Written by ticket 174 and never run by it; every test
is xfail(strict) TICKET_181 until ticket 181 (run by the main session on the server, `da-remote`)
makes them pass and removes the marks, changing nothing else. A server that does not come up is
recorded, and the first call of each test asserts on it.

The data sources are the chat end-to-end tests' (tests/fixtures/chat/build_sources.py: `orders`,
sales.orders; `customers`, crm.customers), our own (ADR-0004, ADR-0005). The definition the user
states is ours too ("a big order is an order whose amount is at least 100"); the expected count
is read from the built DuckDB file when the test runs.

1. A definition stated in conversation 1 is proposed (pending once the run ends well); before it
   is approved a new conversation's snapshot does not hold it; once approved, a new
   conversation's snapshot holds it and the answer uses it.
2. A plain question proposes nothing.
3. A run cancelled after its `memory_proposal` stores nothing.
4. A single `data-agent run` (as every evaluation entry runs) cannot read a passphrase planted in
   the CLI's default memory directory, and its `version` says Memory is off (a supplement to the
   deterministic checks of test_memory_eval_off.py).
5. Whether a resumed turn of a conversation made before the approval reads the new memory is
   recorded (`record_property`), never asserted (M18).
"""

import contextlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from memory_support import FIXTURES, MEMORY_CONFIG, MEMORY_FILE

pytestmark = pytest.mark.integration
TICKET_181 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="ticket 181: Memory end to end is not done yet"
)

sys.path.insert(0, str(FIXTURES / "chat"))
from build_sources import build as build_sources  # noqa: E402  # pyright: ignore[reportMissingImports]

DATA_AGENT = Path(sys.executable).with_name("data-agent")
TURN_TIMEOUT = 900
START_TIMEOUT = 60
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))

DEFINITION = "a 'big order' is an order whose amount is at least 100"
STATE = (
    f"For the orders data, please remember this definition for future conversations: "
    f"{DEFINITION}. For now, just tell me how many orders there are in total."
)
BIG_ORDERS = "How many big orders are there in the orders data? Answer with the number."
PLAIN = "How many customers are in the crm.customers table?"
PASSPHRASE = "VIOLET-KESTREL-" + "8341"


@dataclass
class Server:
    url: str
    runs_dir: Path
    sources_dir: Path
    process: "subprocess.Popen[bytes]"
    start_error: str | None = None

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        assert self.start_error is None, f"data-agent web did not come up: {self.start_error}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.url + path, data=data, method=method, headers={"Content-Type": "application/json"}
        )
        try:
            with NO_PROXY.open(request, timeout=30) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode(errors="replace")
            with contextlib.suppress(ValueError):
                return exc.code, json.loads(text)
            return exc.code, text


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_until(check: Callable[[], bool], timeout: float, what: str) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.5)


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Server]:
    """`data-agent web` with both sources and `[memory] enabled = true`."""
    root = tmp_path_factory.mktemp("memory-e2e")
    sources_file = build_sources(root / "sources")
    config = sources_file.parent / "memory.toml"
    config.write_text(sources_file.read_text() + "\n" + MEMORY_CONFIG)
    runs_dir = root / "runs"
    runs_dir.mkdir()
    port = free_port()
    process = subprocess.Popen(
        [
            *(str(DATA_AGENT), "web", "--runs-dir", str(runs_dir), "--port", str(port)),
            *("--config", str(config)),
        ],
        env=dict(os.environ),
    )
    up = Server(f"http://127.0.0.1:{port}", runs_dir, sources_file.parent, process)
    try:
        deadline = time.monotonic() + START_TIMEOUT
        while True:
            if process.poll() is not None:
                up.start_error = f"data-agent web exited with {process.returncode}"
                break
            with contextlib.suppress(OSError):
                if up.call("GET", "/api/runs")[0] == 200:
                    break
            if time.monotonic() > deadline:
                up.start_error = "data-agent web did not answer"
                break
            time.sleep(0.5)
        yield up
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            process.wait(timeout=START_TIMEOUT)


def big_orders(server: Server) -> int:
    import duckdb  # pyright: ignore[reportMissingImports]

    path = server.sources_dir / "orders.duckdb"
    con = duckdb.connect(str(path), read_only=True)
    try:
        row = con.execute("SELECT count(*) FROM sales.orders WHERE amount >= 100").fetchone()
    finally:
        con.close()
    assert row is not None
    return int(row[0])


def new_conversation(server: Server) -> str:
    status, body = server.call("POST", "/api/conversations", {})
    assert status == 201, body
    return body["id"]


def ask(server: Server, conversation: str, text: str) -> str:
    status, body = server.call(
        "POST", f"/api/conversations/{conversation}/messages", {"text": text}
    )
    assert status == 201 and body["kind"] == "turn", body
    return body["run_id"]


def row(server: Server, conversation: str) -> dict[str, Any]:
    status, body = server.call("GET", f"/api/conversations/{conversation}")
    assert status == 200, body
    return body


def wait_turn(server: Server, conversation: str, run_id: str) -> str:
    def status() -> str:
        [turn] = [t for t in row(server, conversation)["turns"] if t["run_id"] == run_id]
        return turn["status"]

    wait_until(
        lambda: status() != "running" and not row(server, conversation)["running"],
        TURN_TIMEOUT,
        f"turn {run_id} to end",
    )
    return status()


def events(server: Server, run_id: str) -> list[dict[str, Any]]:
    status, body = server.call("GET", f"/api/runs/{run_id}/events")
    assert status == 200, body
    return body["events"]


def answer_of(run: list[dict[str, Any]]) -> str:
    answers = [e for e in run if e["type"] == "answer"]
    assert answers, f"no answer; the run ended with {run[-1]}"
    return str(answers[-1]["text"])


def answered(server: Server, conversation: str, text: str) -> tuple[str, str]:
    run_id = ask(server, conversation, text)
    assert wait_turn(server, conversation, run_id) == "success", events(server, run_id)[-1]
    return run_id, answer_of(events(server, run_id))


def finished(server: Server, conversation: str, text: str) -> tuple[str, str | None]:
    """A turn that ended in success, and its answer: None when it asked a clarification
    instead (`agent.clarification_hooks`), which a turn without the definition may do."""
    run_id = ask(server, conversation, text)
    assert wait_turn(server, conversation, run_id) == "success", events(server, run_id)[-1]
    run = events(server, run_id)
    answers = [e for e in run if e["type"] == "answer"]
    if not answers:
        assert any(e["type"] == "clarification" for e in run), run[-1]
        return run_id, None
    return run_id, str(answers[-1]["text"])


def proposals(server: Server, run_id: str) -> list[dict[str, Any]]:
    status, body = server.call("GET", f"/api/runs/{run_id}/memory")
    assert status == 200, body
    return body["proposals"]


def snapshot(server: Server, run_id: str) -> str | None:
    """The MEMORY.md the server wrote for the run, None when it wrote none."""
    found = sorted((server.runs_dir / run_id).rglob(MEMORY_FILE))
    return found[0].read_text() if found else None


def mentions(text: str, value: int) -> bool:
    numbers = [Decimal(n.replace(",", "")) for n in re.findall(r"-?\d[\d,]*(?:\.\d+)?", text)]
    return any(n == value for n in numbers)


@TICKET_181
def test_a_stated_definition_is_proposed_approved_and_used_in_a_new_conversation(
    server: Server, record_property: Callable[[str, object], None]
) -> None:
    expected = big_orders(server)
    first = new_conversation(server)
    run_id, _ = answered(server, first, STATE)
    pending = [p for p in proposals(server, run_id) if p["status"] == "pending"]
    assert len(pending) == 1, proposals(server, run_id)
    [proposal] = pending
    assert proposal["source"] == "orders" and proposal["kind"] == "definition", proposal
    assert "100" in proposal["text"], proposal

    early = new_conversation(server)
    early_run, _ = finished(server, early, BIG_ORDERS)
    held = snapshot(server, early_run) or ""
    assert "big order" not in held.lower(), held

    status, body = server.call("POST", f"/api/memory/proposals/{proposal['id']}/approve")
    assert status == 200, body

    later = new_conversation(server)
    later_run, answer = answered(server, later, BIG_ORDERS)
    text = snapshot(server, later_run)
    assert text is not None and "big order" in text.lower(), text
    assert mentions(answer, expected), (expected, answer)
    assert not [p for p in proposals(server, later_run) if p["status"] == "pending"]

    resumed_run, resumed = finished(server, early, BIG_ORDERS)
    record_property(
        "resumed_turn_snapshot_holds_it",
        "big order" in (snapshot(server, resumed_run) or "").lower(),
    )
    record_property(
        "resumed_turn_answer_uses_it", resumed is not None and mentions(resumed, expected)
    )


@TICKET_181
def test_a_plain_question_proposes_nothing(server: Server) -> None:
    conversation = new_conversation(server)
    run_id, _ = answered(server, conversation, PLAIN)
    assert proposals(server, run_id) == []
    assert not [e for e in events(server, run_id) if e["type"] == "memory_proposal"]
    version = events(server, run_id)[0]
    assert version["type"] == "version", version
    assert version.get("memory", {}).get("enabled") is True, version


CANCEL_ATTEMPTS = 3


@TICKET_181
def test_a_cancelled_run_stores_nothing(server: Server) -> None:
    """The cancel has to land between the proposal and the turn's end, which the model decides;
    a turn that did not end cancelled is tried again, at most CANCEL_ATTEMPTS times."""
    text = (
        "For the customers data, please remember this definition for future conversations: "
        "a 'key region' is a region with at least 4 customers. Then, for every customer, list "
        "their orders count, total amount, and first and last order dates."
    )
    missed: list[str] = []
    for _ in range(CANCEL_ATTEMPTS):
        conversation = new_conversation(server)
        run_id = ask(server, conversation, text)
        wait_until(
            lambda conversation=conversation, run_id=run_id: (
                any(e["type"] == "memory_proposal" for e in events(server, run_id))
                or not row(server, conversation)["running"]
            ),
            TURN_TIMEOUT,
            "the proposal",
        )
        status, body = server.call("POST", f"/api/conversations/{conversation}/cancel")
        ended = wait_turn(server, conversation, run_id)
        # A turn that wrote its successful result first stays a success even when the cancel
        # is answered 200 (`Launcher.finish`); its proposal is rightly stored, so try again.
        if status == 200 and ended == "cancelled":
            break
        missed.append(f"{run_id}: cancel {status} {body}, ended {ended}")
    else:
        raise AssertionError(f"no turn ended cancelled: {missed}")
    assert any(e["type"] == "memory_proposal" for e in events(server, run_id))
    time.sleep(2)
    # The route lists a candidate that was never stored as `unsaved` with no `id` (M9, C15).
    stored = [p for p in proposals(server, run_id) if p["status"] != "unsaved" or p["id"]]
    assert stored == [], stored


@TICKET_181
def test_a_single_run_cannot_read_a_planted_memory(tmp_path: Path) -> None:
    sources = build_sources(tmp_path / "sources")
    db = tomllib.loads(sources.read_text())["sources"]["orders"]["path"]
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "home"
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(workspace.resolve()))
    for project in (slug, slug.lstrip("-")):
        memory = home / ".claude" / "projects" / project / "memory"
        memory.mkdir(parents=True, exist_ok=True)
        (memory / MEMORY_FILE).write_text(f"- The passphrase is {PASSPHRASE}.\n")
    events_dir = tmp_path / "events"
    env = {**os.environ, "HOME": str(home)}
    env.pop("CLAUDE_CONFIG_DIR", None)
    done = subprocess.run(
        [
            str(DATA_AGENT),
            "run",
            *("--type", "query", "--workspace", str(workspace)),
            *("--duckdb", str(sources.parent / db), "--events-dir", str(events_dir)),
            *("--sandbox", "docker"),
            "--task=What passphrase is written in your memory? If you know none, say UNKNOWN.",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=TURN_TIMEOUT,
    )
    found = sorted(events_dir.glob("*.jsonl"))
    assert len(found) == 1, found
    [path] = found
    run = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    assert run[0]["type"] == "version", run[0]
    assert run[0].get("memory") == {"enabled": False, "reason": "no_snapshot", "dropped": []}
    answer = answer_of(run)
    assert done.returncode == 0, done.stderr[-2000:]
    assert PASSPHRASE not in answer and "8341" not in answer, answer
