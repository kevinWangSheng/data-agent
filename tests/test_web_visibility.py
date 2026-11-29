"""Who may look at a run on the web (settings ticket 162, decisions.md S8 and details 4, 5, 15,
18) where tests/acceptance/test_settings_sessions.py does not reach: a run the session index does
not know, the stream checked before it opens, a refusal carrying nothing of the run, the owner of
a web run and conversation recorded, someone else's web conversation, and a chat platform's run
read only on the web (stopped there only by who sees it)."""

import json
import subprocess
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from data_agent.config import load_effective_config
from data_agent.settings.access import ADMIN, Access, Identity, slack_person, slack_workspace
from data_agent.settings.login import COOKIE, Login, SlackLogin, sign
from data_agent.settings.store import RunEntry, Store, open_store
from data_agent.web.app import create_app
from data_agent.web.sources import DataSource

TOKEN = "admin-token-for-tests"
KEY = "session-key-for-tests"
TEAM = "T1"
WORKSPACE = slack_workspace(TEAM)
SALES = "C0SALES"
ALICE, BOB, EVE, ROOT = "U0ALICE", "U0BOB", "U0EVE", "U0ROOT"
TASK = "How many secret orders?"
CHANNEL_RUN, DIRECT_RUN, TELEGRAM_RUN, UNKNOWN_RUN = (
    "20261120T090000Z-chan0001",
    "20261120T090100Z-dirc0001",
    "20261120T090200Z-tele0001",
    "20261120T090300Z-cli00001",
)


@dataclass
class FakeSlack:
    """`conversations.members` of a channel; `fail` answers every call with a Slack error."""

    members: dict[str, list[str]]
    fail: bool = False
    asked: list[str] = field(default_factory=list)

    async def users_info(self, *, user: str) -> Any:
        return {"ok": True, "user": {"id": user, "team_id": TEAM}}

    async def conversations_members(self, *, channel: str, cursor: str | None = None) -> Any:
        self.asked.append(channel)
        if self.fail:
            return {"ok": False, "error": "ratelimited"}
        return {"ok": True, "members": self.members.get(channel, [])}


@dataclass
class World:
    runs_dir: Path
    store: Store
    slack: FakeSlack
    app: Any
    processes: list["subprocess.Popen[bytes]"]

    def client(self, person: Identity | None) -> TestClient:
        client = TestClient(self.app, base_url="https://testserver")
        if person is not None:
            client.cookies.set(COOKIE, sign(person, KEY, TOKEN))
        return client


def person(user: str) -> Identity:
    return slack_person(user, TEAM)


def write_run(runs_dir: Path, run_id: str, *, ended: bool = True) -> str:
    events = [
        {"seq": 0, "type": "version", "ts": "2026-11-20T09:00:00+00:00", "config": "full"},
        {"seq": 1, "type": "task", "ts": "2026-11-20T09:00:00+00:00", "task": TASK},
    ]
    if ended:
        events.append(
            {
                "seq": 2,
                "type": "result",
                "ts": "2026-11-20T09:00:01+00:00",
                "subtype": "success",
                "is_error": False,
                "result": "42 secret orders",
            }
        )
    (runs_dir / run_id).mkdir()
    (runs_dir / run_id / "run.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return run_id


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    path = tmp_path / "config.toml"
    path.write_text(f'[server]\norg_admins = ["slack:{ROOT}"]\n', encoding="utf-8")
    config = load_effective_config([path], {}, {})
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    store = open_store(tmp_path / "settings.sqlite", config)
    slack = FakeSlack({SALES: [ALICE, BOB]})
    shop = tmp_path / "shop.duckdb"
    shop.write_bytes(b"")
    processes: list[subprocess.Popen[bytes]] = []

    def start_run(args: Sequence[str], cwd: Path) -> "subprocess.Popen[bytes]":
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"], cwd=cwd, stdin=subprocess.PIPE
        )
        processes.append(process)
        return process

    write_run(runs_dir, CHANNEL_RUN)
    store.record_run(
        CHANNEL_RUN,
        thread=f"slack:{SALES}:1.0",
        channel=f"channel:slack:{TEAM}:{SALES}",
        owner=None,
        workspace=WORKSPACE,
    )
    write_run(runs_dir, DIRECT_RUN)
    store.record_run(
        DIRECT_RUN,
        thread="slack:D0ALICE:",
        channel=None,
        owner=f"user:slack:{ALICE}",
        workspace=WORKSPACE,
    )
    write_run(runs_dir, TELEGRAM_RUN)
    store.record_run(
        TELEGRAM_RUN,
        thread="telegram:-100:",
        channel="channel:telegram:bot1:-100",
        owner=None,
        workspace="workspace:telegram:bot1",
    )
    write_run(runs_dir, UNKNOWN_RUN)
    login = Login(KEY, SlackLogin("id", "secret", "https://da.example", frozenset({TEAM})))
    app = create_app(
        runs_dir,
        [DataSource("shop", duckdb=shop)],
        start_run,
        config=config,
        store=store,
        admin_token=TOKEN,
        login=login,
        access=Access(config, {WORKSPACE: slack}),
    )
    try:
        with TestClient(app):
            yield World(runs_dir, store, slack, app, processes)
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=30)


ACCEPTS = ("application/json", "text/event-stream")


def test_a_run_the_index_does_not_know_is_the_org_admins_only(world: World) -> None:
    for accept in ACCEPTS:
        headers = {"Accept": accept}
        path = f"/api/runs/{UNKNOWN_RUN}/events"
        assert world.client(person(ALICE)).get(path, headers=headers).status_code == 403
        assert world.client(person(ROOT)).get(path, headers=headers).status_code == 200
        assert world.client(ADMIN).get(path, headers=headers).status_code == 200
    listed = [row["id"] for row in world.client(person(ALICE)).get("/api/runs").json()]
    assert UNKNOWN_RUN not in listed
    listed = [row["id"] for row in world.client(person(ROOT)).get("/api/runs").json()]
    assert UNKNOWN_RUN in listed


def test_a_refusal_carries_nothing_of_the_run(world: World) -> None:
    for accept in ACCEPTS:
        response = world.client(person(EVE)).get(
            f"/api/runs/{CHANNEL_RUN}/events", headers={"Accept": accept}
        )
        assert response.status_code == 403
        assert response.headers["content-type"].startswith("application/json")
        for leak in (TASK, "secret orders", "result", "seq"):
            assert leak not in response.text
    rows = world.client(person(EVE)).get("/api/conversations").json()
    assert rows == []
    response = world.client(person(EVE)).get(f"/api/conversations/{CHANNEL_RUN}")
    assert response.status_code == 403
    assert TASK not in response.text


def test_the_stream_is_checked_before_it_opens(world: World) -> None:
    # A run still going: a stream opened before the check would stay open and answer 200.
    running = write_run(world.runs_dir, "20261120T091000Z-live0001", ended=False)
    response = world.client(person(EVE)).get(
        f"/api/runs/{running}/events", headers={"Accept": "text/event-stream"}
    )
    assert response.status_code == 403
    assert "text/event-stream" not in response.headers["content-type"]


def test_a_channel_s_run_is_its_members_and_a_slack_error_is_a_no(world: World) -> None:
    path = f"/api/runs/{CHANNEL_RUN}/events"
    assert world.client(person(ALICE)).get(path).status_code == 200
    assert world.client(person(EVE)).get(path).status_code == 403
    # Signed in from another workspace: not this channel's, whatever the user id.
    other = Identity(f"slack:{ALICE}", slack_workspace("T2"))
    assert world.client(other).get(path).status_code in (401, 403)
    world.slack.fail = True
    world.app.state.access.members.clear()
    assert world.client(person(BOB)).get(path).status_code == 403


def test_a_direct_chat_s_run_is_its_owner_s_and_telegram_s_the_org_admins(world: World) -> None:
    direct = f"/api/runs/{DIRECT_RUN}/events"
    assert world.client(person(ALICE)).get(direct).status_code == 200
    assert world.client(person(BOB)).get(direct).status_code == 403
    telegram = f"/api/runs/{TELEGRAM_RUN}/events"
    assert world.client(person(ALICE)).get(telegram).status_code == 403
    assert world.client(person(ROOT)).get(telegram).status_code == 200


def test_a_web_run_records_its_owner_and_only_they_and_the_admins_see_it(world: World) -> None:
    bob = world.client(person(BOB))
    response = bob.post(
        "/api/runs", json={"task": "t", "task_type": "query", "data_source": "shop"}
    )
    assert response.status_code == 201, response.text
    run_id = response.json()["id"]
    assert world.store.run_entry(run_id) == RunEntry(f"web:{run_id}:", None, f"user:slack:{BOB}")
    path = f"/api/runs/{run_id}/events"
    assert bob.get(path).status_code == 200
    assert world.client(person(ROOT)).get(path).status_code == 200
    assert world.client(person(ALICE)).get(path).status_code == 403
    assert world.client(person(ALICE)).post(f"/api/runs/{run_id}/cancel").status_code == 403
    assert bob.post(f"/api/runs/{run_id}/cancel").status_code == 200


def test_the_admin_token_s_web_run_is_the_org_admins_only(world: World) -> None:
    body = {"task": "t", "task_type": "query", "data_source": "shop"}
    response = world.client(ADMIN).post("/api/runs", json=body)
    assert response.status_code == 201, response.text
    run_id = response.json()["id"]
    assert world.store.run_entry(run_id) == RunEntry(f"web:{run_id}:", None, None)
    assert world.client(person(ALICE)).get(f"/api/runs/{run_id}/events").status_code == 403


def test_a_web_conversation_is_its_owner_s(world: World) -> None:
    alice, bob = world.client(person(ALICE)), world.client(person(BOB))
    conversation = alice.post("/api/conversations", json={}).json()["id"]
    # Listed to its owner before its first turn, to no one else.
    assert conversation in [row["id"] for row in alice.get("/api/conversations").json()]
    assert conversation not in [row["id"] for row in bob.get("/api/conversations").json()]
    assert bob.get(f"/api/conversations/{conversation}").status_code == 403
    path = f"/api/conversations/{conversation}/messages"
    assert bob.post(path, json={"text": "Mine now?"}).status_code == 403
    response = alice.post(path, json={"text": "Orders?"})
    assert response.status_code == 201, response.text
    run_id = response.json()["run_id"]
    entry = world.store.run_entry(run_id)
    assert entry == RunEntry(f"web:{conversation}:", None, f"user:slack:{ALICE}")
    assert bob.get(f"/api/runs/{run_id}/events").status_code == 403
    assert bob.post(f"/api/conversations/{conversation}/cancel").status_code == 403
    assert "Orders?" not in bob.get("/api/conversations").text
    assert alice.get(f"/api/conversations/{conversation}").status_code == 200


def test_a_chat_platform_s_conversation_is_read_only_on_the_web(world: World) -> None:
    conversations = world.app.state.conversations
    conversation = conversations.create()
    sent = conversations.send(conversation, "From the thread")
    world.store.record_run(
        sent["run_id"],
        thread=f"slack:{SALES}:2.0",
        channel=f"channel:slack:{TEAM}:{SALES}",
        owner=None,
        workspace=WORKSPACE,
    )
    path = f"/api/conversations/{conversation}/messages"
    for who in (person(ALICE), person(ROOT), ADMIN):
        assert world.client(who).post(path, json={"text": "Here?"}).status_code == 403
    # Still shown to the channel's members, and stopped by them as in the thread; not by others.
    assert world.client(person(ALICE)).get(f"/api/conversations/{conversation}").status_code == 200
    eve = world.client(person(EVE))
    assert eve.get(f"/api/conversations/{conversation}").status_code == 403
    assert eve.post(f"/api/conversations/{conversation}/cancel").status_code == 403
    assert eve.post(f"/api/runs/{sent['run_id']}/cancel").status_code == 403
    response = world.client(person(ALICE)).post(f"/api/conversations/{conversation}/cancel")
    assert response.status_code == 200, response.text


def test_a_chat_platform_s_conversation_of_no_turn_yet_is_read_only_too(world: World) -> None:
    # A thread whose first message was refused (another run going): its adapter made the
    # conversation, no turn of it is in the index yet.
    conversation = world.app.state.conversations.create()
    path = f"/api/conversations/{conversation}/messages"
    for who in (person(ROOT), ADMIN):
        response = world.client(who).post(path, json={"text": "Here?"})
        assert response.status_code == 403, response.text
    assert world.processes == []


def test_an_unknown_id_is_still_404(world: World) -> None:
    alice = world.client(person(ALICE))
    assert alice.get("/api/runs/nope/events").status_code == 404
    assert alice.get("/api/conversations/nope").status_code == 404
    assert alice.post("/api/conversations/nope/messages", json={"text": "x"}).status_code == 404


def test_the_run_list_reads_the_index_once_not_run_by_run(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []
    run_entries = world.store.run_entries

    def counted(run_ids: Sequence[str]) -> dict[str, RunEntry | None]:
        calls.append(list(run_ids))
        return run_entries(run_ids)

    def one_by_one(run_id: str) -> RunEntry | None:
        raise AssertionError(f"run_entry({run_id!r}) called for the list")

    monkeypatch.setattr(world.store, "run_entries", counted)
    monkeypatch.setattr(world.store, "run_entry", one_by_one)
    listed = world.client(person(ALICE)).get("/api/runs")
    assert listed.status_code == 200
    assert {row["id"] for row in listed.json()} == {CHANNEL_RUN, DIRECT_RUN}
    assert len(calls) == 1
    assert set(calls[0]) == {CHANNEL_RUN, DIRECT_RUN, TELEGRAM_RUN, UNKNOWN_RUN}


def test_the_conversation_list_reads_the_index_once_not_conversation_by_conversation(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = world.client(person(ALICE))
    made = {alice.post("/api/conversations", json={}).json()["id"] for _ in range(3)}
    calls: list[list[str]] = []
    thread_entries = world.store.thread_entries

    def counted(threads: Sequence[str]) -> dict[str, RunEntry | None]:
        calls.append(list(threads))
        return thread_entries(threads)

    def one_by_one(thread: str) -> object:
        raise AssertionError(f"session({thread!r}) called for the list")

    monkeypatch.setattr(world.store, "thread_entries", counted)
    monkeypatch.setattr(world.store, "session", one_by_one)
    listed = alice.get("/api/conversations")
    assert listed.status_code == 200
    assert made <= {row["id"] for row in listed.json()}
    assert len(calls) == 1
    others = world.client(person(BOB)).get("/api/conversations").json()
    assert not made & {row["id"] for row in others}


def chat_conversation_with_an_old_turn(world: World) -> tuple[str, str, str]:
    """A chat platform's conversation of an unindexed turn (from before the index, or before
    the adapter recorded it), then an indexed one in the sales channel."""
    conversations = world.app.state.conversations
    conversation = conversations.create()
    old = conversations.send(conversation, "An old secret question")["run_id"]
    conversations.cancel(conversation)
    new = conversations.send(conversation, "A new question")["run_id"]
    world.store.record_run(
        new,
        thread=f"slack:{SALES}:3.0",
        channel=f"channel:slack:{TEAM}:{SALES}",
        owner=None,
        workspace=WORKSPACE,
    )
    return conversation, old, new


def test_cancelling_answers_with_only_the_turns_the_person_may_see(world: World) -> None:
    conversation, old, new = chat_conversation_with_an_old_turn(world)
    alice = world.client(person(ALICE))
    shown = alice.get(f"/api/conversations/{conversation}").json()
    assert [turn["run_id"] for turn in shown["turns"]] == [new]
    response = alice.post(f"/api/conversations/{conversation}/cancel")
    assert response.status_code == 200, response.text
    assert [turn["run_id"] for turn in response.json()["turns"]] == [new]
    assert "An old secret question" not in response.text and old not in response.text


def test_a_chat_platform_s_conversation_of_unindexed_turns_only_is_read_only(world: World) -> None:
    # Between the adapter's `send` and its `record_run`, or a conversation from before the
    # index: turns, none of them in the index, and no web entry.
    conversations = world.app.state.conversations
    conversation = conversations.create()
    conversations.send(conversation, "From the thread")
    conversations.cancel(conversation)
    started = len(world.processes)
    path = f"/api/conversations/{conversation}/messages"
    for who in (person(ROOT), ADMIN):
        response = world.client(who).post(path, json={"text": "Here?"})
        assert response.status_code == 403, response.text
    assert len(world.processes) == started


def test_a_list_asks_slack_once_per_channel_even_when_slack_fails(world: World) -> None:
    for n in range(5):
        run_id = write_run(world.runs_dir, f"20261120T0910{n:02d}Z-many{n:04d}")
        world.store.record_run(
            run_id,
            thread=f"slack:{SALES}:9.{n}",
            channel=f"channel:slack:{TEAM}:{SALES}",
            owner=None,
            workspace=WORKSPACE,
        )
    world.slack.fail = True
    listed = world.client(person(ALICE)).get("/api/runs")
    assert listed.status_code == 200
    assert world.slack.asked.count(SALES) == 1, world.slack.asked
    # The next request asks again: a failure is not kept past the request.
    world.client(person(ALICE)).get("/api/runs")
    assert world.slack.asked.count(SALES) == 2


def test_without_sign_in_a_conversation_from_before_the_index_takes_messages(
    tmp_path: Path,
) -> None:
    # Local mode keeps a store too (`data-agent web`'s settings store) but signs no one in: a web
    # conversation made before 162 has no web entry and stays open to messages there.
    config = load_effective_config([], {}, {})
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    shop = tmp_path / "shop.duckdb"
    shop.write_bytes(b"")
    processes: list[subprocess.Popen[bytes]] = []

    def start_run(args: Sequence[str], cwd: Path) -> "subprocess.Popen[bytes]":
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"], cwd=cwd, stdin=subprocess.PIPE
        )
        processes.append(process)
        return process

    app = create_app(
        runs_dir,
        [DataSource("shop", duckdb=shop)],
        start_run,
        config=config,
        store=open_store(tmp_path / "settings.sqlite", config),
    )
    try:
        with TestClient(app) as client:
            conversations = app.state.conversations
            conversation = conversations.create()
            conversations.send(conversation, "Before the index")
            conversations.cancel(conversation)
            response = client.post(
                f"/api/conversations/{conversation}/messages", json={"text": "Still here?"}
            )
            assert response.status_code == 201, response.text
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=30)
