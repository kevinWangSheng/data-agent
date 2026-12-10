"""Memory's web routes (ticket 179; .scratch/memory decisions.md M9, M11-M14, M21, M22, M29, C7)
where tests/acceptance/test_memory_api.py does not reach: every change refused to an ordinary
person leaves the store as it was, the active memories shown are only those of the sources the
person may use, each kind of conflict is a 409 with its reason, the evidence view, a run's
proposals to whoever sees the run, and the admin token recorded as `local` (M14)."""

import json
import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from data_agent.config import load_effective_config
from data_agent.settings import memory
from data_agent.settings.access import ADMIN, Access, Identity, slack_person, slack_workspace
from data_agent.settings.login import COOKIE, Login, SlackLogin, sign
from data_agent.settings.store import Store, open_store
from data_agent.web.app import create_app
from data_agent.web.runs import web_thread
from data_agent.web.sources import DataSource

TOKEN = "admin-token-for-tests"
KEY = "session-key-for-tests"
TEAM = "T1"
WORKSPACE = slack_workspace(TEAM)
ALICE, BOB, ROOT = "U0ALICE", "U0BOB", "U0ROOT"
SOURCES = ["shop", "crm"]
QUERY_TOOL = memory.QUERY_TOOL
SHOP_TEXT = "Revenue means order amount net of refunds."
CRM_TEXT = "Customer ids are case sensitive."
PENDING_TEXT = "Weeks start on Monday."
TABLES = ("memory_proposals", "memories")


def person(user: str) -> Identity:
    return slack_person(user, TEAM)


def run_events(
    texts: Sequence[str], source: str = "shop", tag: str = "a", sender: str = "slack:U0ALICE"
) -> list[dict[str, Any]]:
    """A run whose user stated each of `texts` in a message of its own, each proposed citing it."""
    events: list[dict[str, Any]] = [{"seq": 0, "type": "version"}]
    for n, text in enumerate(texts):
        message = f"msg-{tag}-{n}"
        if n == 0:
            events.append({"type": "task", "task": text, "message_id": message, "sender": sender})
        else:
            events.append(
                {"type": "steer_delivered", "id": message, "text": text, "sender": sender}
            )
        events.append(
            {
                "type": "memory_proposal",
                "tool_use_id": f"toolu-{tag}-{n}",
                "candidate": {
                    "source": source,
                    "kind": "definition",
                    "text": text,
                    "evidence_refs": [message],
                    "replaces": None,
                    "queries": {},
                },
            }
        )
    events.append({"type": "answer", "text": "noted"})
    events.append({"type": "result", "subtype": "success", "is_error": False})
    return [{**event, "seq": n} for n, event in enumerate(events)]


def table_dump(path: Path) -> dict[str, list[Any]]:
    with sqlite3.connect(path) as con:
        return {t: con.execute(f"SELECT * FROM {t} ORDER BY id").fetchall() for t in TABLES}


@dataclass
class World:
    runs_dir: Path
    store: Store
    store_path: Path
    app: Any

    def client(self, who: Identity) -> TestClient:
        client = TestClient(self.app, base_url="https://testserver")
        client.cookies.set(COOKIE, sign(who, KEY, TOKEN))
        return client

    def ingest(
        self, run_id: str, events: list[dict[str, Any]], started_by: str = "slack:U0ALICE"
    ) -> list[memory.Proposal]:
        return memory.ingest(self.store, run_id, events, sources=SOURCES, started_by=started_by)

    def pending(self, source: str, text: str, tag: str) -> memory.Proposal:
        [row] = self.ingest(f"run-{tag}", run_events([text], source, tag))
        assert row.status == "pending", row
        return row

    def seed(self, source: str, texts: Sequence[str], tag: str) -> list[memory.Memory]:
        made: list[memory.Memory] = []
        for start in range(0, len(texts), memory.QUOTA):
            rows = self.ingest(
                f"seed-{tag}-{start}",
                run_events(texts[start : start + memory.QUOTA], source, f"{tag}{start}"),
            )
            made += [memory.approve(self.store, r.id, by="local", sources=SOURCES) for r in rows]
        return made

    def write_run(self, run_id: str, events: list[dict[str, Any]], owner: str) -> None:
        (self.runs_dir / run_id).mkdir()
        (self.runs_dir / run_id / "run.jsonl").write_text(
            "".join(json.dumps(e) + "\n" for e in events)
        )
        self.store.record_run(
            run_id,
            thread=web_thread(run_id),
            channel=None,
            owner=f"user:slack:{owner}",
            workspace=WORKSPACE,
        )


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    sources: list[DataSource] = []
    text = f'[server]\norg_admins = ["slack:{ROOT}"]\n'
    for name in SOURCES:
        db = tmp_path / f"{name}.duckdb"
        db.write_bytes(b"")
        sources.append(DataSource(name, duckdb=db))
        text += f'\n[sources.{name}]\nkind = "duckdb"\npath = "{db}"\n'
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    config = load_effective_config([path], {}, {})
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    store_path = tmp_path / "settings.sqlite"
    store = open_store(store_path, config)
    store.set("org", "chat.sources", ["shop"], by="slack:U0ROOT")

    def start_run(args: Sequence[str], cwd: Path) -> Any:
        raise AssertionError("no run is started here")

    login = Login(KEY, SlackLogin("id", "secret", "https://da.example", frozenset({TEAM})))
    app = create_app(
        runs_dir,
        sources,
        start_run,
        config=config,
        store=store,
        admin_token=TOKEN,
        login=login,
        access=Access(config, {}),
    )
    with TestClient(app):
        yield World(runs_dir, store, store_path, app)


def test_an_ordinary_person_changes_nothing_and_sees_only_their_sources(world: World) -> None:
    [shop] = world.seed("shop", [SHOP_TEXT], "s")
    world.seed("crm", [CRM_TEXT], "c")
    pending = world.pending("shop", PENDING_TEXT, "p")
    alice = world.client(person(ALICE))
    assert alice.get("/api/options").json()["data_sources"] == ["shop"]
    before = table_dump(world.store_path)
    refused = [
        alice.get("/api/memory/proposals"),
        alice.get(f"/api/memory/proposals/{pending.id}/evidence"),
        alice.post(f"/api/memory/proposals/{pending.id}/approve"),
        alice.post(f"/api/memory/proposals/{pending.id}/decline"),
        alice.put(f"/api/memory/{shop.id}", json={"text": "Revenue means gross."}),
        alice.delete(f"/api/memory/{shop.id}"),
        # An id that is no proposal or memory: still 403, never a 404 telling it apart.
        alice.post("/api/memory/proposals/999/approve"),
        alice.delete("/api/memory/999"),
    ]
    assert [r.status_code for r in refused] == [403] * len(refused)
    for response in refused:
        assert PENDING_TEXT not in response.text and SHOP_TEXT not in response.text
    assert table_dump(world.store_path) == before
    seen = alice.get("/api/memory")
    assert seen.status_code == 200
    assert [(m["source"], m["text"]) for m in seen.json()["memories"]] == [("shop", SHOP_TEXT)]
    for leak in (CRM_TEXT, PENDING_TEXT, "msg-p-0", "evidence_refs", "senders"):
        assert leak not in seen.text
    # The text, not who approved it (M22: an ordinary person sees the memories' text).
    assert [sorted(m) for m in seen.json()["memories"]] == [["id", "kind", "source", "text"]]


def test_settings_that_open_no_source_show_no_memory(world: World) -> None:
    world.seed("shop", [SHOP_TEXT], "s")
    world.store.set("org", "chat.sources", [], by="slack:U0ROOT")
    seen = world.client(person(ALICE)).get("/api/memory")
    assert seen.status_code == 200
    assert seen.json() == {"memories": []}


def test_settings_the_policy_refuses_show_no_memory(world: World) -> None:
    world.seed("shop", [SHOP_TEXT], "s")
    # A source the config does not have: the person's settings are refused (a run of theirs is
    # 400), and `/api/options` falls back to every source; Memory shows them none.
    world.store.set("org", "chat.sources", ["gone"], by="slack:U0ROOT")
    alice = world.client(person(ALICE))
    assert alice.get("/api/options").json()["data_sources"] == SOURCES
    seen = alice.get("/api/memory")
    assert seen.status_code == 200 and seen.json() == {"memories": []}
    assert SHOP_TEXT in world.client(person(ROOT)).get("/api/memory").text


def test_a_run_s_candidates_are_unsaved_where_nothing_was_stored(world: World) -> None:
    run_id = "20261208T090000Z-part0001"
    events = run_events([PENDING_TEXT, "Ids are text."], "shop", "u")
    world.write_run(run_id, events, ALICE)
    # Only the first candidate stored (as a run's ingest leaves it when the second is not there).
    world.ingest(run_id, [e for e in events if e.get("tool_use_id") != "toolu-u-1"])
    rows = world.client(person(ALICE)).get(f"/api/runs/{run_id}/memory").json()["proposals"]
    assert [(r["status"], r["text"]) for r in rows] == [
        ("pending", PENDING_TEXT),
        ("unsaved", "Ids are text."),
    ]


def test_a_run_whose_event_file_does_not_parse_shows_what_was_stored(world: World) -> None:
    run_id = "20261208T090000Z-torn0002"
    events = run_events([PENDING_TEXT], "shop", "v")
    world.write_run(run_id, events, ALICE)
    world.ingest(run_id, events)
    with (world.runs_dir / run_id / "run.jsonl").open("a") as file:
        file.write("{not json\n")
    shown = world.client(person(ALICE)).get(f"/api/runs/{run_id}/memory")
    assert shown.status_code == 200, shown.text
    assert [r["status"] for r in shown.json()["proposals"]] == ["pending"]


def test_the_admin_sees_every_source_and_the_queue_with_its_marks(world: World) -> None:
    [shop] = world.seed("shop", [SHOP_TEXT], "s")
    world.seed("crm", [CRM_TEXT], "c")
    memory.delete(world.store, shop.id, by="local")
    again = world.pending("shop", SHOP_TEXT, "again")
    root = world.client(person(ROOT))
    shown = root.get("/api/memory").json()["memories"]
    assert [(m["source"], m["text"]) for m in shown] == [("crm", CRM_TEXT)]
    rows = {row["id"]: row for row in root.get("/api/memory/proposals").json()["proposals"]}
    row = rows[again.id]
    assert row["status"] == "pending" and row["previously"] == "deleted"
    assert row["started_by"] == "slack:U0ALICE" and row["senders"] == ["slack:U0ALICE"]
    # Only the queue: approved ones are not listed again.
    assert all(r["status"] == "pending" for r in rows.values())


def test_each_conflict_is_409_with_its_reason_and_changes_nothing(world: World) -> None:
    root = world.client(person(ROOT))
    # No longer pending.
    done = world.pending("shop", PENDING_TEXT, "p")
    assert root.post(f"/api/memory/proposals/{done.id}/approve").status_code == 200
    before = table_dump(world.store_path)
    again = root.post(f"/api/memory/proposals/{done.id}/approve")
    assert again.status_code == 409 and "not pending" in again.json()["detail"]
    declined = root.post(f"/api/memory/proposals/{done.id}/decline")
    assert declined.status_code == 409 and "not pending" in declined.json()["detail"]
    assert table_dump(world.store_path) == before
    # What it replaces is no longer active.
    [old] = world.seed("crm", [CRM_TEXT], "c")
    events = run_events(["Customer ids ignore case."], "crm", "r")
    events[2]["candidate"]["replaces"] = old.id
    [replacing] = world.ingest("run-r", events)
    assert replacing.status == "pending", replacing
    assert root.delete(f"/api/memory/{old.id}").status_code == 204
    before = table_dump(world.store_path)
    stale = root.post(f"/api/memory/proposals/{replacing.id}/approve")
    assert stale.status_code == 409 and "no longer active" in stale.json()["detail"]
    gone = root.put(f"/api/memory/{old.id}", json={"text": "x"})
    assert gone.status_code == 409 and "not active" in gone.json()["detail"]
    deleted = root.delete(f"/api/memory/{old.id}")
    assert deleted.status_code == 409 and "not active" in deleted.json()["detail"]
    assert table_dump(world.store_path) == before
    # Past the capacity: a section holds its header and 39 entries (one approved above) in 40
    # lines.
    world.seed("shop", [f"Rule number {n}." for n in range(1, 39)], "full")
    over = world.pending("shop", "One rule too many.", "over")
    before = table_dump(world.store_path)
    full = root.post(f"/api/memory/proposals/{over.id}/approve")
    assert full.status_code == 409 and "40 lines" in full.json()["detail"]
    assert table_dump(world.store_path) == before


def test_an_unknown_id_is_404_and_a_text_no_memory_may_hold_422(world: World) -> None:
    [shop] = world.seed("shop", [SHOP_TEXT], "s")
    root = world.client(person(ROOT))
    assert root.post("/api/memory/proposals/999/approve").status_code == 404
    assert root.post("/api/memory/proposals/999/decline").status_code == 404
    assert root.get("/api/memory/proposals/999/evidence").status_code == 404
    assert root.put("/api/memory/999", json={"text": "x"}).status_code == 404
    assert root.delete("/api/memory/999").status_code == 404
    before = table_dump(world.store_path)
    assert root.put(f"/api/memory/{shop.id}", json={"text": "a\nb"}).status_code == 422
    assert root.put(f"/api/memory/{shop.id}", json={"text": "x" * 201}).status_code == 422
    assert root.put(f"/api/memory/{shop.id}", json={"words": "x"}).status_code == 422
    assert table_dump(world.store_path) == before


def test_the_admin_token_is_recorded_as_local(world: World) -> None:
    pending = world.pending("shop", PENDING_TEXT, "p")
    token = TestClient(world.app, base_url="https://testserver")
    token.headers["Authorization"] = f"Bearer {TOKEN}"
    made = token.post(f"/api/memory/proposals/{pending.id}/approve")
    assert made.status_code == 200
    assert made.json()["created_by"] == "local"
    [row] = [p for p in memory.proposals(world.store) if p.id == pending.id]
    assert row.decided_by == "local"
    edited = world.client(ADMIN).put(f"/api/memory/{made.json()['id']}", json={"text": "Weeks."})
    assert edited.json()["created_by"] == "local"
    by_root = world.client(person(ROOT)).delete(f"/api/memory/{edited.json()['id']}")
    assert by_root.status_code == 204
    with sqlite3.connect(world.store_path) as con:
        ended = con.execute("SELECT ended_by FROM memories WHERE status = 'deleted'").fetchall()
    assert ended == [("slack:U0ROOT",)]


def test_the_evidence_view_shows_the_cited_messages_and_queries(world: World) -> None:
    sql = "SELECT sum(amount) FROM orders"
    events = run_events(["Revenue is net of refunds."], "shop", "e")
    events[2]["candidate"]["evidence_refs"] = ["msg-e-0", "query_1"]
    events[2]["candidate"]["queries"] = {"query_1": "shop"}
    query = [
        {"type": "tool_start", "tool": QUERY_TOOL, "tool_use_id": "toolu-q", "input": {}},
        {"type": "sql", "tool_use_id": "toolu-q", "sql": sql, "database": "shop"},
        {
            "type": "tool_end",
            "tool": QUERY_TOOL,
            "tool_use_id": "toolu-q",
            "is_error": False,
            "content": [{"type": "text", "text": "sum\n---\n42\n[result id: query_1; read it]"}],
        },
    ]
    events = [*events[:2], *query, *events[2:]]
    events = [{**event, "seq": n} for n, event in enumerate(events)]
    world.write_run("20261208T090000Z-evid0001", events, ALICE)
    [row] = world.ingest("20261208T090000Z-evid0001", events)
    assert row.status == "pending", row
    shown = world.client(person(ROOT)).get(f"/api/memory/proposals/{row.id}/evidence")
    assert shown.status_code == 200
    body = shown.json()
    assert body["proposal"]["id"] == row.id
    message, result = body["evidence"]
    assert message == {
        "ref": "msg-e-0",
        "kind": "message",
        "text": "Revenue is net of refunds.",
        "sender": "slack:U0ALICE",
    }
    assert result["ref"] == "query_1" and result["kind"] == "query"
    assert result["sql"] == sql and result["source"] == "shop"
    assert "42" in result["result"]


def test_the_evidence_view_reads_a_wrapped_result_as_the_store_does(world: World) -> None:
    """Ticket 182: a result the CLI wrapped as `{"result": "..."}` shows its unwrapped text, under
    the id on its last line; a cell's `[result id: query_7; ...]` is no query."""
    events = run_events(["Revenue is net of refunds."], "shop", "w")
    events[2]["candidate"]["evidence_refs"] = ["query_2", "query_7"]
    events[2]["candidate"]["queries"] = {"query_2": "shop"}
    text = "log\nsaw [result id: query_7; read it]\n[result id: query_2; read it]"
    query = [
        {"type": "sql", "tool_use_id": "toolu-q", "sql": "SELECT log", "database": "shop"},
        {"type": "tool_end", "tool": QUERY_TOOL, "tool_use_id": "toolu-q", "is_error": False,
         "content": json.dumps({"result": text})},
    ]  # fmt: skip
    events = [{**event, "seq": n} for n, event in enumerate([*events[:2], *query, *events[2:]])]
    world.write_run("20261208T090000Z-wrap0001", events, ALICE)
    [row] = world.ingest("20261208T090000Z-wrap0001", events)
    shown = world.client(person(ROOT)).get(f"/api/memory/proposals/{row.id}/evidence")
    assert shown.status_code == 200
    real, decoy = shown.json()["evidence"]
    assert (real["ref"], real["kind"], real["result"]) == ("query_2", "query", text)
    assert decoy == {"ref": "query_7", "kind": None}


def test_evidence_of_a_run_whose_events_are_gone_names_the_refs(world: World) -> None:
    pending = world.pending("shop", PENDING_TEXT, "p")
    shown = world.client(person(ROOT)).get(f"/api/memory/proposals/{pending.id}/evidence")
    assert shown.status_code == 200
    assert shown.json()["evidence"] == [{"ref": "msg-p-0", "kind": None}]


def test_evidence_of_a_run_whose_event_file_does_not_parse_names_the_refs(world: World) -> None:
    run_id = "20261208T090000Z-torn0001"
    events = run_events([PENDING_TEXT], "shop", "t")
    world.write_run(run_id, events, ALICE)
    with (world.runs_dir / run_id / "run.jsonl").open("a") as file:
        file.write("{not json\n")
    [row] = world.ingest(run_id, events)
    shown = world.client(person(ROOT)).get(f"/api/memory/proposals/{row.id}/evidence")
    assert shown.status_code == 200, shown.text
    assert shown.json()["evidence"] == [{"ref": "msg-t-0", "kind": None}]


def test_a_run_s_proposals_follow_who_may_see_the_run(world: World) -> None:
    own, bobs = "20261208T090000Z-alic0001", "20261208T090100Z-bobb0001"
    events = run_events([PENDING_TEXT, PENDING_TEXT, "Ids are text."], "shop", "o")
    world.write_run(own, events, ALICE)
    world.ingest(own, events)
    world.write_run(bobs, run_events(["Regions."], "shop", "b"), BOB)
    alice = world.client(person(ALICE))
    mine = alice.get(f"/api/runs/{own}/memory")
    assert mine.status_code == 200
    statuses = [(row["status"], row["text"]) for row in mine.json()["proposals"]]
    assert statuses == [
        ("pending", PENDING_TEXT),
        ("duplicate", PENDING_TEXT),
        ("pending", "Ids are text."),
    ]
    # A run whose candidates were never stored (it failed, so they were voided, M9): each is
    # there as `unsaved`, in the run's order.
    [unsaved] = world.client(person(BOB)).get(f"/api/runs/{bobs}/memory").json()["proposals"]
    assert (unsaved["status"], unsaved["text"], unsaved["id"]) == ("unsaved", "Regions.", None)
    assert unsaved["tool_use_id"] == "toolu-b-0" and unsaved["source"] == "shop"
    theirs = alice.get(f"/api/runs/{bobs}/memory")
    assert theirs.status_code == 403 and "Regions" not in theirs.text
    assert world.client(person(ROOT)).get(f"/api/runs/{bobs}/memory").status_code == 200
    assert alice.get("/api/runs/20261208T090200Z-none0001/memory").status_code == 404
