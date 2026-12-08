"""Memory, the web backend: who sees which memories, who approves, and a run's proposal status
(.scratch/memory/spec.md "作用域与权限" and "Testing Decisions" 网页接口; decisions.md M9, M11-M13,
M21, M22, M29; C7).

Written by ticket 174. Every test is marked TICKET_179 (xfail strict) until ticket 179 builds the
routes and removes the marks, changing nothing else.

The seam: `data-agent web --config F` in cloud mode, in-process (`uvicorn.run` stood in for), its
app driven with a `TestClient` on `https://testserver`, people signed in with Slack through the
app's own routes against a stand-in Slack (ticket 157's login stand-ins, copied into
memory_support.py). ROOT is in `[server].org_admins`; ALICE is an ordinary person. The
organisation's `chat.sources` opens only `shop` (C7: what a person may use is what
`/api/options` offers them). Memories and proposals are made through the store module in the
server's own store file (contract 1).

Contract 11 (memory_support.py's docstring holds it in full): `GET /api/memory`; `GET
/api/memory/proposals`; `GET /api/memory/proposals/{id}/evidence`; `POST
/api/memory/proposals/{id}/approve`; `POST /api/memory/proposals/{id}/decline`; `PUT
/api/memory/{id}` `{"text"}`; `DELETE /api/memory/{id}`; `GET /api/runs/{run_id}/memory`. Only
org admins reach the proposals, the evidence and the changes (403 to anyone else); a
`MemoryConflict` is 409.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from memory_support import (
    ALICE,
    BOB,
    MEMORY_CONFIG,
    ROOT,
    TEAM,
    FakeSlack,
    RunEvents,
    candidate,
    cloud_config_text,
    cloud_env,
    field_of,
    https_client,
    ingest,
    load_config,
    message_uuid,
    new_run_id,
    open_store,
    patch_async_web_client,
    platform_user,
    product_config,
    seed_memories,
    served,
    signed_in,
    stop_sessions,
    table_dump,
    user_run,
)

TICKET_179 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="ticket 179: the memory routes are not built yet"
)
pytestmark = TICKET_179

SOURCES = ["shop", "crm"]
TABLES = ("memory_proposals", "memories")
SHOP_TEXT = "Revenue means order amount net of refunds."
CRM_TEXT = "Customer ids are case sensitive."
PENDING_TEXT = "Weeks start on Monday."


@dataclass
class Cloud:
    app: Any
    store: Any
    store_path: Path
    runs: Path
    slack: FakeSlack

    def client(self, person: str) -> Any:
        client = https_client(self.app)
        signed_in(client, self.slack, person)
        return client


@contextmanager
def cloud_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Iterator[Cloud]:
    """The cloud server (in the test's body, not a fixture: a config refused today is the
    test's expected failure, not a setup error)."""
    stop_sessions(monkeypatch, tmp_path / "home")
    cloud_env(monkeypatch)
    slack = FakeSlack()
    patch_async_web_client(monkeypatch, slack)
    config_path = product_config(tmp_path, cloud_config_text(MEMORY_CONFIG), names=SOURCES)
    load_config([config_path])
    root = tmp_path / "srv"
    with served(root, monkeypatch, capsys, ["--config", str(config_path)]) as server:
        if server.app is None:
            raise RuntimeError(f"the server did not start ({server.code}): {server.stderr}")
        store_path = root / "runs" / "settings.sqlite"
        store = open_store(store_path, load_config([config_path]))
        store.set("org", "chat.sources", ["shop"], by=platform_user(ROOT))
        yield Cloud(server.app, store, store_path, root / "runs", slack)


def made(cloud: Cloud) -> dict[str, Any]:
    """An active memory of shop and of crm, a pending proposal of shop and one of crm."""
    [shop] = seed_memories(cloud.store, "shop", [SHOP_TEXT], SOURCES)
    [crm] = seed_memories(cloud.store, "crm", [CRM_TEXT], SOURCES)
    [pending] = ingest(cloud.store, user_run("shop", [PENDING_TEXT]), SOURCES)
    [other] = ingest(cloud.store, user_run("crm", ["Regions are upper case."]), SOURCES)
    return {"shop": shop, "crm": crm, "pending": pending, "other": other}


def texts(body: Any, key: str) -> list[str]:
    rows = body[key] if isinstance(body, dict) else body
    return [row["text"] for row in rows]


def test_an_ordinary_person_sees_only_their_sources_memories_and_nothing_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with cloud_server(tmp_path, monkeypatch, capsys) as cloud:
        rows = made(cloud)
        alice = cloud.client(ALICE)
        options = alice.get("/api/options")
        assert options.status_code == 200 and options.json()["data_sources"] == ["shop"]
        pending, memory = field_of(rows["pending"], "id"), field_of(rows["shop"], "id")
        before = table_dump(cloud.store_path, TABLES)
        refused = {
            "list proposals": alice.get("/api/memory/proposals"),
            "evidence": alice.get(f"/api/memory/proposals/{pending}/evidence"),
            "approve": alice.post(f"/api/memory/proposals/{pending}/approve"),
            "decline": alice.post(f"/api/memory/proposals/{pending}/decline"),
            "edit": alice.put(f"/api/memory/{memory}", json={"text": "Revenue means gross."}),
            "delete": alice.delete(f"/api/memory/{memory}"),
        }
        assert table_dump(cloud.store_path, TABLES) == before
        seen = alice.get("/api/memory")
        assert seen.status_code == 200, f"{seen.status_code} {seen.text}"
        assert texts(seen.json(), "memories") == [SHOP_TEXT]
        assert CRM_TEXT not in seen.text and PENDING_TEXT not in seen.text
        statuses = {what: response.status_code for what, response in refused.items()}
        assert set(statuses.values()) == {403}, statuses


def test_an_org_admin_lists_approves_declines_edits_and_deletes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with cloud_server(tmp_path, monkeypatch, capsys) as cloud:
        rows = made(cloud)
        root = cloud.client(ROOT)
        everything = root.get("/api/memory")
        assert everything.status_code == 200, f"{everything.status_code} {everything.text}"
        # An org admin sees every source's memories, not only those chat.sources opens.
        assert sorted(texts(everything.json(), "memories")) == sorted([SHOP_TEXT, CRM_TEXT])
        listed = root.get("/api/memory/proposals")
        assert listed.status_code == 200, f"{listed.status_code} {listed.text}"
        pending = {row["text"]: row for row in listed.json()["proposals"]}
        assert {PENDING_TEXT, "Regions are upper case."} <= set(pending)
        assert pending[PENDING_TEXT]["status"] == "pending"
        assert "previously" in pending[PENDING_TEXT]
        shop_pending = field_of(rows["pending"], "id")
        evidence = root.get(f"/api/memory/proposals/{shop_pending}/evidence")
        assert evidence.status_code == 200, evidence.text
        approved = root.post(f"/api/memory/proposals/{shop_pending}/approve")
        assert approved.status_code == 200, approved.text
        assert approved.json()["text"] == PENDING_TEXT
        again = root.post(f"/api/memory/proposals/{shop_pending}/approve")
        assert again.status_code == 409, again.text
        declined = root.post(f"/api/memory/proposals/{field_of(rows['other'], 'id')}/decline")
        assert declined.status_code == 200, declined.text
        edited = root.put(
            f"/api/memory/{field_of(rows['shop'], 'id')}", json={"text": "Revenue is net."}
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["text"] == "Revenue is net."
        deleted = root.delete(f"/api/memory/{field_of(rows['crm'], 'id')}")
        assert deleted.status_code in (200, 204), deleted.text
        active = root.get("/api/memory")
        assert active.status_code == 200
        assert sorted(texts(active.json(), "memories")) == sorted([PENDING_TEXT, "Revenue is net."])


def test_a_change_that_conflicts_is_409_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with cloud_server(tmp_path, monkeypatch, capsys) as cloud:
        rows = made(cloud)
        root = cloud.client(ROOT)
        shop = field_of(rows["shop"], "id")
        run = RunEvents(new_run_id())
        stated = message_uuid(42)
        run.start(stated)
        run.propose(candidate("shop", "Revenue means net, as of 2026.", [stated], replaces=shop))
        run.finish()
        [replacing] = ingest(cloud.store, run, SOURCES)
        assert field_of(replacing, "status") == "pending", replacing
        deleted = root.delete(f"/api/memory/{shop}")
        assert deleted.status_code in (200, 204), deleted.text
        before = table_dump(cloud.store_path, TABLES)
        stale = root.post(f"/api/memory/proposals/{field_of(replacing, 'id')}/approve")
        assert stale.status_code == 409, stale.text
        edit_gone = root.put(f"/api/memory/{shop}", json={"text": "x"})
        assert edit_gone.status_code == 409, edit_gone.text
        assert table_dump(cloud.store_path, TABLES) == before


def finished_run(cloud: Cloud, owner: str) -> RunEvents:
    """A run of `owner` that ended well, with a stored proposal, in the server's runs directory
    and its session index (as the web records a run it starts)."""
    from data_agent.web.runs import web_thread

    run = user_run("shop", [PENDING_TEXT], sender=platform_user(owner))
    run_dir = cloud.runs / run.run_id
    run_dir.mkdir(parents=True)
    path = run_dir / f"run-{run.run_id[:16]}-mem.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in run.events))
    cloud.store.record_run(
        run.run_id,
        thread=web_thread(run.run_id),
        channel=None,
        owner=f"user:{platform_user(owner)}",
        workspace=f"workspace:slack:{TEAM}",
    )
    ingest(cloud.store, run, SOURCES)
    return run


def test_a_run_s_proposal_status_is_shown_to_whoever_sees_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with cloud_server(tmp_path, monkeypatch, capsys) as cloud:
        own = finished_run(cloud, ALICE)
        bobs = finished_run(cloud, BOB)
        alice = cloud.client(ALICE)
        assert alice.get(f"/api/runs/{own.run_id}/events").status_code == 200
        assert alice.get(f"/api/runs/{bobs.run_id}/events").status_code == 403
        mine = alice.get(f"/api/runs/{own.run_id}/memory")
        theirs = alice.get(f"/api/runs/{bobs.run_id}/memory")
        assert mine.status_code == 200, f"{mine.status_code} {mine.text}"
        [row] = mine.json()["proposals"]
        assert (row["status"], row["text"]) == ("pending", PENDING_TEXT)
        assert theirs.status_code == 403, theirs.text
        root = cloud.client(ROOT)
        assert root.get(f"/api/runs/{bobs.run_id}/memory").status_code == 200
