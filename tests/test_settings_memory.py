"""Memory in the settings store (ticket 176, data_agent.settings.memory): migration 5, ingests
from separate processes, concurrent approvals, rendering, and the audit fields. What
tests/acceptance/test_memory_store.py pins is not repeated."""

import json
import sqlite3
import subprocess
import sys
import threading
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from data_agent.config import EffectiveConfig, load_effective_config
from data_agent.settings import memory
from data_agent.settings.store import SCHEMA_VERSION, Store, open_store

CHANNEL = "channel:slack:T1:C1"
BY = "slack:U0ROOT001"
SOURCES = ["shop", "crm"]
QUERY_TOOL = "mcp__data__query_database"


def config_of(tmp_path: Path) -> EffectiveConfig:
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    return load_effective_config([path], {}, {})


def store_of(tmp_path: Path) -> Store:
    return open_store(tmp_path / "settings.sqlite", config_of(tmp_path))


def run_events(texts: list[str], source: str = "shop", tag: str = "a") -> list[dict[str, Any]]:
    """A run whose user stated each of `texts` in a message of its own, each proposed citing it;
    `tag` keeps one caller's message and call ids apart from another's."""
    events: list[dict[str, Any]] = [{"type": "version"}]
    for n, text in enumerate(texts):
        message = f"msg-{tag}-{n}"
        if n == 0:
            events.append({"type": "task", "message_id": message, "sender": "slack:U0ALICE01"})
        else:
            events.append({"type": "steer_delivered", "id": message, "sender": "slack:U0BOB0002"})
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
    events.append({"type": "result", "subtype": "success"})
    return events


def ingest(store: Store, run_id: str, events: list[dict[str, Any]]) -> list[memory.Proposal]:
    return memory.ingest(store, run_id, events, sources=SOURCES, started_by="local")


def seed(store: Store, source: str, texts: list[str]) -> list[memory.Memory]:
    made: list[memory.Memory] = []
    for start in range(0, len(texts), memory.QUOTA):
        rows = ingest(
            store, f"seed-{source}-{start}", run_events(texts[start : start + memory.QUOTA], source)
        )
        assert [r.status for r in rows] == ["pending"] * len(rows), rows
        made += [memory.approve(store, r.id, by=BY, sources=SOURCES) for r in rows]
    return made


# --- Migration 5 ----------------------------------------------------------------------------------


def test_a_version_4_store_is_upgraded_to_5_and_keeps_its_settings(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    config = config_of(tmp_path)
    old = open_store(db, config, version=4)
    old.set(CHANNEL, "limits.effort", "high", by=BY)
    old.record_run("run-1", thread="slack:C1:1.0", channel=CHANNEL, owner=None)
    upgraded = open_store(db, config)
    assert SCHEMA_VERSION == 5 and upgraded.version() == 5
    assert upgraded.get(CHANNEL, "limits.effort") == "high"
    assert [c.after for c in upgraded.history(CHANNEL)] == ["high"]
    session = upgraded.session("slack:C1:1.0")
    assert session is not None and session.runs == ("run-1",)
    assert memory.memories(upgraded) == [] and memory.proposals(upgraded) == []
    seed(upgraded, "shop", ["Order dates are in UTC."])
    assert [m.text for m in memory.memories(upgraded)] == ["Order dates are in UTC."]


def test_an_empty_file_is_made_at_version_5_with_the_memory_tables(tmp_path: Path) -> None:
    db = tmp_path / "settings.sqlite"
    sqlite3.connect(db).close()
    store = open_store(db, config_of(tmp_path))
    assert store.version() == 5
    with sqlite3.connect(db) as con:
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"memories", "memory_proposals"} <= names


# --- Ingesting ------------------------------------------------------------------------------------

WORKER = """
import json, sys, time
from pathlib import Path
from data_agent.settings import memory
from data_agent.settings.store import Store

path, run_id, events, barrier, tag = sys.argv[1:]
store = Store(Path(path))
# Every worker waits for the others' marker files, so the ingests start together.
Path(barrier, tag).touch()
deadline = time.monotonic() + 60
while len(list(Path(barrier).iterdir())) < 2 and time.monotonic() < deadline:
    time.sleep(0.001)
rows = memory.ingest(store, run_id, json.loads(Path(events).read_text()),
                     sources=["shop"], started_by="local")
print(json.dumps([row.status for row in rows]))
"""


def test_two_processes_ingesting_one_run_save_at_most_three_and_no_repeat(
    tmp_path: Path,
) -> None:
    store = store_of(tmp_path)
    texts = [
        "Revenue {} means order amount net of refunds.",
        "An active customer {} has an order in the last 90 days.",
        "Fiscal years {} start on April 1.",
        "Order dates {} are in UTC.",
        "Amounts {} are in cents.",
    ]
    for round_ in range(3):
        barrier = tmp_path / f"barrier-{round_}"
        barrier.mkdir()
        procs = []
        for worker in ("a", "b"):
            events = tmp_path / f"events-{round_}-{worker}.json"
            round_texts = [t.format(round_) for t in texts]
            events.write_text(json.dumps(run_events(round_texts, tag=f"{worker}{round_}")))
            procs.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        WORKER,
                        str(store.path),
                        f"run-{round_}",
                        str(events),
                        str(barrier),
                        worker,
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            )
        for proc in procs:
            _, err = proc.communicate(timeout=120)
            assert proc.returncode == 0, err
        rows = [r for r in memory.proposals(store) if r.run_id == f"run-{round_}"]
        assert len(rows) == 10
        # Whichever goes first saves 3 and is refused 2 by the quota; the other finds its first 3
        # pending (duplicates) and is refused the last 2 by the quota.
        assert Counter(r.status for r in rows) == {"pending": 3, "duplicate": 3, "rejected": 4}
        pending = [r.text or "" for r in rows if r.status == "pending"]
        assert sorted(pending) == sorted(t.format(round_) for t in texts[:3])


def test_ingesting_a_run_again_stores_nothing_new(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    events = run_events(["Order dates are in UTC.", "Amounts are in cents."])
    first = ingest(store, "run-1", events)
    again = ingest(store, "run-1", events)
    assert first == again
    assert len(memory.proposals(store)) == 2


def test_the_audit_fields_name_the_starter_and_the_senders(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    rows = memory.ingest(
        store,
        "run-1",
        run_events(["Order dates are in UTC.", "Amounts are in cents."]),
        sources=SOURCES,
        started_by="slack:U0ALICE01",
    )
    assert [r.started_by for r in rows] == ["slack:U0ALICE01"] * 2
    assert [r.senders for r in rows] == [("slack:U0ALICE01",), ("slack:U0BOB0002",)]
    made = memory.approve(store, rows[0].id, by=BY, sources=SOURCES)
    assert (made.created_by, made.proposal_id) == (BY, rows[0].id)
    [decided] = [p for p in memory.proposals(store) if p.id == rows[0].id]
    assert (decided.status, decided.decided_by) == ("approved", BY) and decided.decided_at
    edited = memory.edit(store, made.id, "Order dates are UTC.", by="local", sources=SOURCES)
    with sqlite3.connect(store.path) as con:
        old = con.execute(
            "SELECT text, status, ended_by, ended_at FROM memories WHERE id = ?", (made.id,)
        ).fetchone()
    assert old[:3] == ("Order dates are in UTC.", "replaced", "local") and old[3]
    assert (edited.replaces, edited.created_by, edited.proposal_id) == (made.id, "local", None)


def test_a_line_separator_or_a_format_character_is_refused(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    rows = ingest(store, "run-1", run_events(["Revenue means\u2028net.", "Revenue \u202eten."]))
    assert [(r.status, bool(r.reason)) for r in rows] == [("rejected", True)] * 2
    with pytest.raises(ValueError):
        memory.edit(store, 1, "two\nlines", by=BY, sources=SOURCES)


def test_only_a_result_s_last_line_names_its_id(tmp_path: Path) -> None:
    """A cell holding `[result id: query_1; ...]` (a stored log, say) does not make query_1 a
    result of the query that read it: the server appends the id as the last line."""
    store = store_of(tmp_path)

    def query(call: str, source: str, text: str) -> list[dict[str, Any]]:
        return [
            {"type": "sql", "tool_use_id": call, "database": source},
            {"type": "tool_end", "tool": QUERY_TOOL, "tool_use_id": call, "is_error": False,
             "content": [{"type": "text", "text": text}]},
        ]  # fmt: skip

    events: list[dict[str, Any]] = [
        {"type": "task", "message_id": "m1", "sender": "local"},
        *query("t1", "shop", "n\n12\n[result id: query_1; list it]"),
        *query("t2", "crm", "log\nsaw [result id: query_1; list it]\n[result id: query_2; x]"),
        {
            "type": "memory_proposal",
            "tool_use_id": "r1",
            "candidate": {
                "source": "shop",
                "kind": "table",
                "text": "orders has 12 rows.",
                "evidence_refs": ["query_1"],
                "replaces": None,
                "queries": {"query_1": "shop"},
            },
        },
    ]
    [row] = ingest(store, "run-1", events)
    assert row.status == "pending", row


def test_a_wrapped_result_names_only_the_id_on_its_last_line(tmp_path: Path) -> None:
    """Ticket 182: the CLI hands a successful MCP text result over as `{"result": "..."}` (its
    newlines escaped onto one line). The id is read from the unwrapped text's last line, so a
    cell's `[result id: query_7; ...]` names nothing and the real id query_2 counts."""
    store = store_of(tmp_path)
    wrapped = json.dumps(
        {"result": "log\nsaw [result id: query_7; list it]\n(1 rows)\n[result id: query_2; x]"}
    )
    events: list[dict[str, Any]] = [
        {"type": "task", "message_id": "m1", "sender": "local"},
        {"type": "sql", "tool_use_id": "t1", "database": "shop"},
        {"type": "tool_end", "tool": QUERY_TOOL, "tool_use_id": "t1", "is_error": False,
         "content": wrapped},
    ]  # fmt: skip
    for n, ref in enumerate(["query_2", "query_7"]):
        events.append(
            {
                "type": "memory_proposal",
                "tool_use_id": f"r{n}",
                "candidate": {
                    "source": "shop",
                    "kind": "table",
                    "text": f"orders has 12 rows ({ref}).",
                    "evidence_refs": [ref],
                    "replaces": None,
                    "queries": {ref: "shop"},
                },
            }
        )
    rows = ingest(store, "run-1", events)
    assert [r.status for r in rows] == ["pending", "rejected"], rows


def test_an_unwrapped_string_result_is_read_as_before(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    events: list[dict[str, Any]] = [
        {"type": "task", "message_id": "m1", "sender": "local"},
        {"type": "sql", "tool_use_id": "t1", "database": "shop"},
        {"type": "tool_end", "tool": QUERY_TOOL, "tool_use_id": "t1", "is_error": False,
         "content": "n\n12\n[result id: query_1; list it]"},
        {"type": "memory_proposal", "tool_use_id": "r1",
         "candidate": {"source": "shop", "kind": "table", "text": "orders has 12 rows.",
                       "evidence_refs": ["query_1"], "replaces": None,
                       "queries": {"query_1": "shop"}}},
    ]  # fmt: skip
    [row] = ingest(store, "run-1", events)
    assert row.status == "pending", row


def test_a_query_counts_only_from_query_database_results(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    events: list[dict[str, Any]] = [
        {"type": "task", "message_id": "m1", "sender": "local"},
        {"type": "sql", "tool_use_id": "t1", "database": "shop"},
        {
            "type": "tool_end",
            "tool": "mcp__data__sandbox_exec",
            "tool_use_id": "t1",
            "is_error": False,
            "content": "[result id: query_1; ...]",
        },
        {"type": "sql", "tool_use_id": "t2", "database": "shop"},
        {
            "type": "tool_end",
            "tool": QUERY_TOOL,
            "tool_use_id": "t2",
            "is_error": False,
            "content": [{"type": "text", "text": "n\n12\n[result id: query_2; list it]"}],
        },
    ]
    for n, ref in enumerate(["query_1", "query_2"]):
        events.append(
            {
                "type": "memory_proposal",
                "tool_use_id": f"r{n}",
                "candidate": {
                    "source": "shop",
                    "kind": "table",
                    "text": f"orders has 12 rows ({ref}).",
                    "evidence_refs": [ref],
                    "replaces": None,
                    "queries": {ref: "shop"},
                },
            }
        )
    rows = ingest(store, "run-1", events)
    assert [r.status for r in rows] == ["rejected", "pending"], rows


# --- Approving ------------------------------------------------------------------------------------


def test_of_two_approvals_each_fitting_alone_the_later_conflicts(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    short = [f"Rule {n:02d}: filter test orders." for n in range(38)]
    seed(store, "shop", short)
    # 38 lines and the header: room for one more line in the 40.
    rows = ingest(store, "run-x", run_events(["Rule A: one.", "Rule B: two."]))
    assert [r.status for r in rows] == ["pending", "pending"]
    barrier = threading.Barrier(2)
    outcomes: dict[int, Any] = {}

    def work(row: memory.Proposal) -> None:
        mine = Store(store.path)
        barrier.wait()
        try:
            outcomes[row.id] = memory.approve(mine, row.id, by=BY, sources=SOURCES)
        except memory.MemoryConflict as exc:
            outcomes[row.id] = exc

    threads = [threading.Thread(target=work, args=(row,)) for row in rows]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    kinds = sorted(type(v).__name__ for v in outcomes.values())
    assert kinds == ["Memory", "MemoryConflict"], outcomes
    assert len(memory.memories(store)) == 39
    still = [p for p in memory.proposals(store) if p.run_id == "run-x"]
    assert sorted(p.status for p in still) == ["approved", "pending"]


def test_an_unknown_id_is_not_found(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    with pytest.raises(memory.MemoryNotFound):
        memory.approve(store, 99, by=BY, sources=SOURCES)
    with pytest.raises(memory.MemoryNotFound):
        memory.delete(store, 99, by=BY)


# --- Rendering ------------------------------------------------------------------------------------


def test_each_rendered_section_stays_within_6_kb_and_40_lines(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    wide = "收入指扣除退款后的订单金额" * 15
    # Ten lines of about 600 bytes: about 6 KB, no room for an eleventh.
    seed(store, "shop", [f"{n:03d}{wide}"[:200] for n in range(10)])
    seed(store, "crm", [f"Rule {n:02d}: filter test rows." for n in range(39)])
    for source in SOURCES:
        refused = ingest(store, f"more-{source}", run_events([f"{source} {wide}"[:200]], source))
        with pytest.raises(memory.MemoryConflict):
            memory.approve(store, refused[0].id, by=BY, sources=SOURCES)
    snapshot = memory.render(store, SOURCES)
    sections = snapshot.text.rstrip("\n").split("\n\n")
    assert [s.splitlines()[0] for s in sections] == ["## shop", "## crm"]
    for text in sections:
        assert len(text.encode()) <= 6 * 1024 and len(text.splitlines()) <= 40
    assert len(sections[1].splitlines()) == 40
    assert snapshot.dropped == ()


def test_past_the_snapshot_s_capacity_the_section_and_all_after_are_dropped(
    tmp_path: Path,
) -> None:
    store = store_of(tmp_path)
    names = ["a", "b", "c", "d", "e", "f"]
    wide = "收入指扣除退款后的订单金额" * 15
    for name in names[:5]:
        seed_all = [f"{name}{n:02d}{wide}"[:200] for n in range(9)]
        memory_rows = ingest_and_approve(store, name, seed_all, names)
        assert len(memory_rows) == 9
    # `f` is small enough to fit after `d`, yet trails the dropped `e`: dropped too.
    [utc] = ingest_and_approve(store, "f", ["Order dates are in UTC."], names)
    snapshot = memory.render(store, names)
    assert snapshot.dropped == ("e", "f")
    lines = snapshot.text.splitlines()
    assert [line for line in lines if line.startswith("## ")] == ["## a", "## b", "## c", "## d"]
    assert len(snapshot.text.encode()) <= 24 * 1024 and len(lines) <= 190
    assert memory.render(store, ["f", "a"]).text.startswith(
        f"## f\n- [definition #{utc.id}] Order dates"
    )


def test_the_snapshot_leaves_out_pending_proposals_and_orphans(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    every = ["shop", "legacy"]
    ingest_and_approve(store, "legacy", ["Amounts are in cents."], every)
    memory.ingest(store, "p", run_events(["Pending."], "shop"), sources=every, started_by="local")
    assert memory.render(store, ["shop"]) == memory.Snapshot("", ())
    assert "Amounts are in cents." in memory.render(store, every).text


def ingest_and_approve(
    store: Store, source: str, texts: list[str], sources: list[str]
) -> list[memory.Memory]:
    made: list[memory.Memory] = []
    for start in range(0, len(texts), 3):
        rows = memory.ingest(
            store,
            f"{source}-{start}",
            run_events(texts[start : start + 3], source, tag=f"{source}{start}"),
            sources=sources,
            started_by="local",
        )
        made += [memory.approve(store, r.id, by=BY, sources=sources) for r in rows]
    return made


@pytest.mark.parametrize(
    "bad",
    [
        {"replaces": 2**63},
        {"replaces": "9" * 5000},
        {"text": "Bad" + chr(0xD800) + "text"},
        {"source": "shop" + chr(0xDC00)},
        {"evidence_refs": ["m" + chr(0xDC00)]},
    ],
)
def test_a_candidate_sqlite_cannot_bind_is_rejected_and_the_rest_kept(
    tmp_path: Path, bad: dict[str, Any]
) -> None:
    store = store_of(tmp_path)
    events = run_events(["Order dates are in UTC.", "Amounts are in cents."])
    proposed = [e for e in events if e["type"] == "memory_proposal"]
    proposed[1]["candidate"].update(bad)
    rows = ingest(store, "run-1", events)
    assert [r.status for r in rows] == ["pending", "rejected"], rows
    assert rows[1].reason
    assert len(memory.proposals(store)) == 2


@pytest.mark.parametrize(
    ("count", "seeded"),
    [
        # The new memory's id is 29, as long as the others'.
        (28, lambda n: f"{n:03d}" + "x" * 190),
        # The new memory's id is 10, a digit longer than the others': a check that measured it
        # with an older id's length would let one byte too many through.
        (9, lambda n: f"{n:03d}" + "字" * 197),
    ],
)
def test_a_section_s_bytes_count_its_line_ending_and_ids_as_rendered(
    tmp_path: Path, count: int, seeded: Callable[[int], str]
) -> None:
    store = store_of(tmp_path)
    texts = [seeded(n) for n in range(count)]
    made = seed(store, "shop", texts)
    assert [m.id for m in made] == list(range(1, count + 1))
    entries = [(m.id, m.kind, m.text) for m in made]
    new_id = count + 1
    # The longest last text whose section, as the snapshot writes it (a newline after every
    # line, each line with its memory's id), is exactly 6 KB.
    room = memory.SECTION_BYTES - len(memory.section("shop", entries).encode()) - 1
    room -= len(f"\n- [definition #{new_id}] ")
    last = "\U00020000" * (room // 4) + "y" * (room % 4)  # 4 bytes a character
    assert 0 < len(last) <= memory.MAX_TEXT
    assert (
        len((memory.section("shop", [*entries, (new_id, "definition", last)]) + "\n").encode())
        == memory.SECTION_BYTES
    )
    [over] = ingest(store, "over", run_events([last + "y"], tag="over"))
    with pytest.raises(memory.MemoryConflict):
        memory.approve(store, over.id, by=BY, sources=SOURCES)
    [fits] = ingest(store, "fits", run_events([last], tag="fits"))
    approved = memory.approve(store, fits.id, by=BY, sources=SOURCES)
    assert (approved.id, approved.text) == (new_id, last)
    shop = memory.render(store, ["shop"]).text
    assert len(shop.encode()) == memory.SECTION_BYTES


def test_each_snapshot_line_names_its_memory_s_id(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    every = ["shop", "crm"]
    first, second = ingest_and_approve(
        store, "shop", ["Revenue is net.", "Weeks start Monday."], every
    )
    [crm] = ingest_and_approve(store, "crm", ["Customer ids are case sensitive."], every)
    assert memory.render(store, every).text == (
        f"## shop\n- [definition #{first.id}] Revenue is net.\n"
        f"- [definition #{second.id}] Weeks start Monday.\n"
        f"\n## crm\n- [definition #{crm.id}] Customer ids are case sensitive.\n"
    )


def test_a_replacement_s_id_is_shown_and_the_replaced_one_s_is_gone(tmp_path: Path) -> None:
    store = store_of(tmp_path)
    [old, kept] = seed(store, "shop", ["Orders holds one row per item.", "Amounts are in cents."])
    events = run_events(["Orders holds one row per order."], tag="fix")
    events[2]["candidate"]["replaces"] = old.id
    [proposal] = ingest(store, "fix", events)
    assert (proposal.status, proposal.replaces) == ("pending", old.id)
    new = memory.approve(store, proposal.id, by=BY, sources=SOURCES)
    assert new.replaces == old.id
    text = memory.render(store, ["shop"]).text
    assert text == (
        f"## shop\n- [definition #{kept.id}] Amounts are in cents.\n"
        f"- [definition #{new.id}] Orders holds one row per order.\n"
    )
    assert f"#{old.id}]" not in text
    edited = memory.edit(
        store, new.id, "Orders holds one row per order id.", by=BY, sources=SOURCES
    )
    text = memory.render(store, ["shop"]).text
    assert f"- [definition #{edited.id}] Orders holds one row per order id.\n" in text
    assert f"#{new.id}]" not in text and "one row per order.\n" not in text
