"""Memory, the store: candidates checked and stored, approved, edited, deleted, declined, and the
snapshot rendered (.scratch/memory/spec.md "Testing Decisions" 存储与批准; decisions.md M5, M8,
M11-M13, M15, M17, M19).

Written by ticket 174. Every test is marked TICKET_176 (xfail strict) until ticket 176 builds
the store and removes the marks, changing nothing else.

The seam is the store module, `data_agent.settings.memory` (tests/acceptance/memory_support.py,
contract 1), on a store opened with `open_store` in a temporary directory. A run's events are
built as `data-agent run` writes them (`RunEvents`); what is stored is read back through the
module and, where "the store is unchanged" matters, straight from the sqlite file.

Contracts (memory_support.py's docstring holds them in full):

- 1: `normalized`, `ingest`, `approve`, `decline`, `edit`, `delete`, `proposals`, `memories`,
  `render`, `MemoryConflict`; the `Proposal` and `Memory` fields; statuses `pending`,
  `duplicate`, `rejected` (with `reason`), `declined`, and `active`, `replaced`, `deleted`.
- 2: tables `memory_proposals` and `memories`, migration 5.
- 9: `normalized` is NFKC, case folded, whitespace collapsed, stripped, a trailing `.` or `。`
  taken off.
- 10: `render` keeps the order of the `sources` it is given; the trailing sections are dropped.

Capacity (M17) is measured on the rendered text: a section's UTF-8 bytes (6 KB) and lines (40),
the whole snapshot's (24 KB, 190 lines). The tests leave margins either side of each limit, so a
section's exact header or a blank line between sections does not decide them; what decides them
is counting UTF-8 bytes, not characters (a text of 200 CJK characters is 600 bytes).
"""

import sqlite3
import threading
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from memory_support import (
    KINDS,
    LOCAL_SENDER,
    QUERY_TOOL,
    ROOT,
    RunEvents,
    candidate,
    conflict,
    empty_config,
    field_of,
    ingest,
    memory_attr,
    message_uuid,
    new_run_id,
    open_store,
    platform_user,
    raised,
    seed_memories,
    sqlite_tables,
    sqlite_version,
    statuses,
    table_dump,
    user_run,
)

TICKET_176 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="ticket 176: the memory store is not built yet"
)
pytestmark = TICKET_176

SOURCES = ["shop", "crm"]
TABLES = ("memory_proposals", "memories")
BY = platform_user(ROOT)
# 200 CJK characters: 600 bytes of UTF-8, the most text a memory may hold.
CJK = "收入指扣除退款后的订单金额" * 15 + "收入指扣除退款"


def cjk_text(n: int) -> str:
    text = f"{n:03d}{CJK}"[:200]
    assert len(text) == 200 and len(text.encode()) > 590, len(text.encode())
    return text


@pytest.fixture
def store(tmp_path: Path) -> Any:
    return open_store(tmp_path / "settings.sqlite", empty_config(tmp_path))


def db_path(tmp_path: Path) -> Path:
    return tmp_path / "settings.sqlite"


def by_id(rows: list[Any]) -> dict[Any, Any]:
    return {field_of(row, "id"): row for row in rows}


def one(rows: list[Any]) -> Any:
    assert len(rows) == 1, rows
    return rows[0]


# --- The tables (contract 2) --------------------------------------------------------------------


def test_migration_5_adds_the_proposal_and_memory_tables(tmp_path: Path, store: Any) -> None:
    from data_agent.settings import store as store_module

    tables = sqlite_tables(db_path(tmp_path))
    assert "overrides" in tables
    memory_attr("ingest")
    assert store_module.SCHEMA_VERSION == 5, store_module.SCHEMA_VERSION
    assert sqlite_version(db_path(tmp_path)) == 5
    assert set(TABLES) <= set(tables), tables


# --- Checking a candidate (M5, M8) ----------------------------------------------------------------


def test_a_stated_definition_and_a_queried_fact_are_saved_pending(store: Any) -> None:
    run = RunEvents(new_run_id())
    stated = message_uuid(1)
    run.start(stated, sender=platform_user("U0ALICE01"))
    query = run.query("shop")
    run.propose(candidate("shop", "Revenue means order amount net of refunds.", [stated]))
    run.propose(
        candidate(
            "shop",
            "orders.status 'refunded' marks refunds; checked 2026-12-08 on raw.orders.",
            [query],
            kind="table",
            queries={query: "shop"},
        )
    )
    run.finish()
    rows = ingest(store, run, SOURCES)
    assert statuses(rows) == ["pending", "pending"], rows
    definition, fact = rows
    assert field_of(definition, "kind") == "definition"
    assert field_of(fact, "kind") == "table"
    assert field_of(definition, "run_id") == run.run_id
    assert field_of(definition, "started_by") == LOCAL_SENDER
    assert platform_user("U0ALICE01") in field_of(definition, "senders")
    stored = by_id(memory_attr("proposals")(store))
    assert set(stored) == {field_of(row, "id") for row in rows}
    assert memory_attr("memories")(store) == []


def bad_run(case: str) -> RunEvents:
    """A run proposing one candidate that `case` makes wrong."""
    run = RunEvents(new_run_id())
    stated = message_uuid(7)
    run.start(stated)
    ok_text = "Revenue means order amount net of refunds."
    crm_query = run.query("crm")
    run.query("shop", ok=False)
    errored = run.call_id()
    run.add(
        "tool_start",
        tool=QUERY_TOOL,
        tool_use_id=errored,
        parent=None,
        input={"sql": "SELECT 1", "database": "shop"},
    )
    run.add("sql", tool_use_id=errored, sql="SELECT 1", database="shop")
    run.add(
        "tool_end",
        tool=QUERY_TOOL,
        tool_use_id=errored,
        parent=None,
        is_error=True,
        content="1\n[result id: query_7; list it in sandbox_exec's data_files]",
    )
    cases = {
        "source not open to the run": candidate("billing", ok_text, [stated]),
        "unknown kind": candidate("shop", ok_text, [stated], kind="opinion"),
        "text over 200 characters": candidate("shop", "x" * 201, [stated]),
        "newline in the text": candidate("shop", "Revenue means\nnet of refunds.", [stated]),
        "control character": candidate("shop", "Revenue means\x07 net of refunds.", [stated]),
        "message of another run": candidate("shop", ok_text, [message_uuid(999)]),
        "query of another source": candidate(
            "shop", "orders has 12 rows.", [crm_query], kind="table", queries={crm_query: "crm"}
        ),
        "query that failed": candidate(
            "shop", "orders has 12 rows.", ["query_2"], kind="pitfall", queries={"query_2": "shop"}
        ),
        "query whose call is an error, its text naming the id": candidate(
            "shop", "orders has 12 rows.", ["query_7"], kind="pitfall", queries={"query_7": "shop"}
        ),
        "fact without a query": candidate("shop", "orders has 12 rows.", [stated], kind="table"),
    }
    run.propose(cases[case])
    run.finish()
    return run


@pytest.mark.parametrize(
    "case",
    [
        "source not open to the run",
        "unknown kind",
        "text over 200 characters",
        "newline in the text",
        "control character",
        "message of another run",
        "query of another source",
        "query that failed",
        "query whose call is an error, its text naming the id",
        "fact without a query",
    ],
)
def test_a_wrong_candidate_is_stored_rejected_with_a_reason(store: Any, case: str) -> None:
    row = one(ingest(store, bad_run(case), SOURCES))
    assert field_of(row, "status") == "rejected", (case, row)
    assert field_of(row, "reason"), (case, row)
    assert memory_attr("memories")(store) == []


def test_the_kinds_are_the_four_of_m5() -> None:
    assert tuple(memory_attr("KINDS")) == KINDS


def test_normalized_text_is_nfkc_case_folded_with_whitespace_collapsed() -> None:
    normalized = memory_attr("normalized")
    expected = normalized("revenue means net of refunds")
    assert normalized("  Revenue   MEANS\tnet of refunds. ") == expected
    fullwidth = "".join(chr(ord(c) + 0xFEE0) for c in "REVENUE")
    assert normalized(f"{fullwidth} means net of refunds") == expected
    assert normalized("收入指净额。") == normalized("收入指净额")
    assert normalized("revenue means gross") != expected


# --- Quota and duplicates (M8) --------------------------------------------------------------------


def test_a_run_saves_at_most_three_and_a_duplicate_is_marked(store: Any) -> None:
    texts = [
        "Revenue means order amount net of refunds.",
        "  revenue MEANS order amount net of refunds ",
        "An active customer has an order in the last 90 days.",
        "Fiscal years start on April 1.",
        "Order dates are in UTC.",
    ]
    rows = ingest(store, user_run("shop", texts), SOURCES)
    assert statuses(rows) == ["pending", "duplicate", "pending", "pending", "rejected"], rows
    assert field_of(rows[4], "reason")


def test_a_duplicate_of_a_pending_proposal_or_an_active_memory_is_marked(store: Any) -> None:
    [active] = seed_memories(store, "shop", ["Fiscal years start on April 1."], SOURCES)
    assert field_of(active, "status") == "active"
    first = ingest(store, user_run("shop", ["Order dates are in UTC."]), SOURCES)
    assert statuses(first) == ["pending"]
    again = ingest(
        store,
        user_run("shop", ["order dates are in utc", "fiscal years START on April 1"]),
        SOURCES,
    )
    assert statuses(again) == ["duplicate", "duplicate"], again
    other_source = ingest(store, user_run("crm", ["Order dates are in UTC."]), SOURCES)
    assert statuses(other_source) == ["pending"], other_source


def ingest_concurrently(path: Path, config: Any, run_id: str, workers: int) -> None:
    """`workers` store handles (as separate processes would have) ingesting the same run at once,
    each a different part of its candidates: the shared one, then one of its own."""
    shared = "Revenue means order amount net of refunds."
    stores = [open_store(path, config) for _ in range(workers)]
    barrier = threading.Barrier(workers)
    errors: list[BaseException] = []

    def work(n: int) -> None:
        run = RunEvents(run_id)
        run.calls = 10 * n  # each worker's tool calls have ids of their own
        first = message_uuid(10_000 + n)
        second = message_uuid(20_000 + n)
        run.start(first)
        run.steer(second, "more")
        run.propose(candidate("shop", shared, [first]))
        run.propose(
            candidate("shop", f"Pitfall {n}: customers.email repeats; join on id.", [second])
        )
        run.finish()
        barrier.wait()
        try:
            ingest(stores[n], run, SOURCES)
        except Exception as exc:  # a lock given up on, too, is the store's failure
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not errors, errors


def test_concurrent_ingests_of_one_run_save_at_most_three_and_one_of_each_text(
    tmp_path: Path, store: Any
) -> None:
    config = empty_config(tmp_path / "c")
    for round_ in range(4):
        run_id = new_run_id()
        ingest_concurrently(db_path(tmp_path), config, run_id, workers=6)
        rows = [r for r in memory_attr("proposals")(store) if field_of(r, "run_id") == run_id]
        assert len(rows) == 12, (round_, len(rows))
        counted = Counter(statuses(rows))
        assert counted["pending"] <= 3, (round_, counted)
        shared = [r for r in rows if field_of(r, "text").startswith("Revenue")]
        pending = [r for r in shared if field_of(r, "status") == "pending"]
        assert len(pending) <= 1, (round_, statuses(shared))
        if pending:
            others = [r for r in shared if r is not pending[0]]
            assert set(statuses(others)) == {"duplicate"}, (round_, statuses(shared))


# --- Approving (M11, M19) -----------------------------------------------------------------------


def test_approving_makes_an_active_memory_and_a_second_approval_conflicts(
    tmp_path: Path, store: Any
) -> None:
    [row] = ingest(store, user_run("shop", ["Order dates are in UTC."]), SOURCES)
    approve = memory_attr("approve")
    made = approve(store, field_of(row, "id"), by=BY, sources=SOURCES)
    assert field_of(made, "status") == "active"
    assert (field_of(made, "source"), field_of(made, "text")) == ("shop", "Order dates are in UTC.")
    before = table_dump(db_path(tmp_path), TABLES)
    conflict(raised(lambda: approve(store, field_of(row, "id"), by=BY, sources=SOURCES)), "again")
    assert table_dump(db_path(tmp_path), TABLES) == before


def test_approving_a_declined_proposal_conflicts_and_changes_nothing(
    tmp_path: Path, store: Any
) -> None:
    [row] = ingest(store, user_run("shop", ["Order dates are in UTC."]), SOURCES)
    declined = memory_attr("decline")(store, field_of(row, "id"), by=BY)
    assert field_of(declined, "status") == "declined"
    before = table_dump(db_path(tmp_path), TABLES)
    approve = memory_attr("approve")
    conflict(raised(lambda: approve(store, field_of(row, "id"), by=BY, sources=SOURCES)), "it")
    assert table_dump(db_path(tmp_path), TABLES) == before
    assert memory_attr("memories")(store) == []


def replacing_run(source: str, old_id: Any, text: str) -> RunEvents:
    run = RunEvents(new_run_id())
    stated = message_uuid(500)
    run.start(stated)
    run.propose(candidate(source, text, [stated], replaces=old_id))
    run.finish()
    return run


def test_a_replacement_replaces_its_memory_when_approved(store: Any) -> None:
    [old] = seed_memories(store, "shop", ["Revenue means gross order amount."], SOURCES)
    [row] = ingest(
        store, replacing_run("shop", field_of(old, "id"), "Revenue means net of refunds."), SOURCES
    )
    assert field_of(row, "status") == "pending", row
    new = memory_attr("approve")(store, field_of(row, "id"), by=BY, sources=SOURCES)
    assert field_of(new, "replaces") == field_of(old, "id")
    active = memory_attr("memories")(store)
    assert [field_of(m, "text") for m in active] == ["Revenue means net of refunds."]


@pytest.mark.parametrize("gone", ["deleted", "edited"])
def test_approving_a_replacement_of_a_memory_no_longer_active_conflicts(
    tmp_path: Path, store: Any, gone: str
) -> None:
    [old] = seed_memories(store, "shop", ["Revenue means gross order amount."], SOURCES)
    [row] = ingest(
        store, replacing_run("shop", field_of(old, "id"), "Revenue means net of refunds."), SOURCES
    )
    assert field_of(row, "status") == "pending", row
    if gone == "deleted":
        memory_attr("delete")(store, field_of(old, "id"), by=BY)
    else:
        memory_attr("edit")(store, field_of(old, "id"), "Revenue is net.", by=BY, sources=SOURCES)
    before = table_dump(db_path(tmp_path), TABLES)
    approve = memory_attr("approve")
    conflict(raised(lambda: approve(store, field_of(row, "id"), by=BY, sources=SOURCES)), gone)
    assert table_dump(db_path(tmp_path), TABLES) == before


def test_a_replacement_of_another_source_s_memory_never_becomes_active(
    tmp_path: Path, store: Any
) -> None:
    [old] = seed_memories(store, "crm", ["Customer ids are case sensitive."], SOURCES)
    [row] = ingest(
        store, replacing_run("shop", field_of(old, "id"), "Customer ids ignore case."), SOURCES
    )
    if field_of(row, "status") == "pending":
        before = table_dump(db_path(tmp_path), TABLES)
        approve = memory_attr("approve")
        conflict(raised(lambda: approve(store, field_of(row, "id"), by=BY, sources=SOURCES)), "x")
        assert table_dump(db_path(tmp_path), TABLES) == before
    else:
        assert field_of(row, "status") == "rejected", row
    active = memory_attr("memories")(store)
    assert [field_of(m, "text") for m in active] == ["Customer ids are case sensitive."]


def test_an_orphan_s_proposal_cannot_be_approved(tmp_path: Path, store: Any) -> None:
    [row] = ingest(store, user_run("legacy", ["Amounts are in cents."]), ["shop", "legacy"])
    assert field_of(row, "status") == "pending", row
    before = table_dump(db_path(tmp_path), TABLES)
    approve = memory_attr("approve")
    conflict(raised(lambda: approve(store, field_of(row, "id"), by=BY, sources=["shop"])), "x")
    assert table_dump(db_path(tmp_path), TABLES) == before


def approve_until_conflict(store: Any, texts: list[str], start: int) -> int | None:
    """Ingests and approves `texts` from the `start`-th memory on; the number (1-based) of the
    first one the capacity refuses, None when none is."""
    approve = memory_attr("approve")
    for offset, text in enumerate(texts):
        [row] = ingest(store, user_run("shop", [text]), SOURCES)
        assert field_of(row, "status") == "pending", row
        error = raised(lambda r=row: approve(store, field_of(r, "id"), by=BY, sources=SOURCES))
        if error is not None:
            conflict(error, text[:20])
            return start + offset
    return None


def test_the_capacity_counts_utf8_bytes_of_a_section(tmp_path: Path, store: Any) -> None:
    # Eight texts of 600 bytes are about 4.9 KB; the eleventh passes 6 KB however a line is
    # written, while 11 lines and about 2,300 characters are far inside any other limit.
    seed_memories(store, "shop", [cjk_text(n) for n in range(8)], SOURCES)
    refused = approve_until_conflict(store, [cjk_text(n) for n in range(8, 11)], start=9)
    assert refused is not None, "11 texts of 600 bytes passed the 6 KB section"
    before = table_dump(db_path(tmp_path), TABLES)
    [row] = ingest(store, user_run("shop", [cjk_text(50)]), SOURCES)
    approve = memory_attr("approve")
    after_ingest = table_dump(db_path(tmp_path), TABLES)
    assert after_ingest["memories"] == before["memories"]
    conflict(raised(lambda: approve(store, field_of(row, "id"), by=BY, sources=SOURCES)), "full")
    assert table_dump(db_path(tmp_path), TABLES) == after_ingest
    # Another source has its own section.
    seed_memories(store, "crm", [cjk_text(60)], SOURCES)


def test_the_capacity_counts_the_lines_of_a_section(store: Any) -> None:
    short = [f"Rule {n:02d}: filter test orders." for n in range(45)]
    seed_memories(store, "shop", short[:30], SOURCES)
    refused = approve_until_conflict(store, short[30:], start=31)
    assert refused is not None and refused <= 40, refused


# --- Editing, deleting, declining, proposing again (M12, M13) -------------------------------------


def test_editing_makes_a_new_memory_by_the_editor_replacing_the_old(store: Any) -> None:
    [old] = seed_memories(store, "shop", ["Revenue means gross order amount."], SOURCES)
    new = memory_attr("edit")(
        store, field_of(old, "id"), "Revenue means net.", by=BY, sources=SOURCES
    )
    assert field_of(new, "replaces") == field_of(old, "id")
    assert field_of(new, "text") == "Revenue means net."
    assert field_of(new, "created_by") == BY
    assert field_of(new, "created_at")
    assert field_of(new, "status") == "active"
    everything = {field_of(m, "id"): m for m in memory_attr("memories")(store)}
    assert set(everything) == {field_of(new, "id")}
    rows = memory_attr("proposals")(store)
    assert all(field_of(r, "text") != "Revenue means net." for r in rows)


def test_editing_keeps_the_old_text_and_marks_it_replaced(tmp_path: Path, store: Any) -> None:
    [old] = seed_memories(store, "shop", ["Revenue means gross order amount."], SOURCES)
    memory_attr("edit")(store, field_of(old, "id"), "Revenue means net.", by=BY, sources=SOURCES)
    with sqlite3.connect(db_path(tmp_path)) as con:
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute("SELECT * FROM memories")]
    texts = {r["text"]: r for r in rows}
    assert set(texts) == {"Revenue means gross order amount.", "Revenue means net."}, rows
    assert texts["Revenue means gross order amount."]["status"] == "replaced"


@pytest.mark.parametrize("how", ["declined", "deleted"])
def test_text_declined_or_deleted_before_can_be_proposed_again_and_is_marked(
    store: Any, how: str
) -> None:
    text = "Order dates are in UTC."
    if how == "declined":
        [row] = ingest(store, user_run("shop", [text]), SOURCES)
        memory_attr("decline")(store, field_of(row, "id"), by=BY)
    else:
        [made] = seed_memories(store, "shop", [text], SOURCES)
        memory_attr("delete")(store, field_of(made, "id"), by=BY)
    assert memory_attr("memories")(store) == []
    [again] = ingest(store, user_run("shop", ["order dates are in UTC"]), SOURCES)
    assert field_of(again, "status") == "pending", again
    assert field_of(again, "previously") == how
    [fresh] = ingest(store, user_run("shop", ["Fiscal years start on April 1."]), SOURCES)
    assert field_of(fresh, "previously") is None


# --- Rendering the snapshot (M15, M17, M19; contract 10) ------------------------------------------


def test_the_snapshot_holds_only_active_memories_of_the_given_sources_by_section(
    store: Any,
) -> None:
    every = ["shop", "crm", "legacy"]
    seed_memories(store, "shop", ["Revenue means net of refunds."], every)
    seed_memories(store, "crm", ["Customer ids are case sensitive."], every)
    seed_memories(store, "legacy", ["Amounts are in cents."], every)
    [deleted] = seed_memories(store, "shop", ["Prices include VAT."], every)
    memory_attr("delete")(store, field_of(deleted, "id"), by=BY)
    [old] = seed_memories(store, "shop", ["Weeks start on Sunday."], every)
    memory_attr("edit")(store, field_of(old, "id"), "Weeks start on Monday.", by=BY, sources=every)
    ingest(store, user_run("shop", ["Pending text is never shown."]), every)
    [declined] = ingest(store, user_run("crm", ["Declined text is never shown."]), every)
    memory_attr("decline")(store, field_of(declined, "id"), by=BY)

    render = memory_attr("render")
    snapshot = render(store, ["shop", "crm"])
    text = field_of(snapshot, "text")
    lines = text.splitlines()
    assert "## shop" in lines and "## crm" in lines, text
    assert lines.index("## shop") < lines.index("## crm")
    shop = text[text.index("## shop") : text.index("## crm")]
    assert "Revenue means net of refunds." in shop and "Weeks start on Monday." in shop
    assert "Customer ids are case sensitive." in text[text.index("## crm") :]
    for absent in (
        "Amounts are in cents.",
        "Prices include VAT.",
        "Weeks start on Sunday.",
        "Pending text is never shown.",
        "Declined text is never shown.",
        "## legacy",
    ):
        assert absent not in text, absent
    assert list(field_of(snapshot, "dropped")) == []
    reordered = field_of(render(store, ["crm", "shop"]), "text").splitlines()
    assert reordered.index("## crm") < reordered.index("## shop")
    assert field_of(render(store, []), "text").strip() == ""


def test_past_24_kb_the_trailing_sections_are_dropped_whole(store: Any) -> None:
    names = ["a", "b", "c", "d", "e"]
    for i, name in enumerate(names):
        seed_memories(store, name, [cjk_text(100 * i + n) for n in range(9)], names)
    snapshot = memory_attr("render")(store, names)
    text = field_of(snapshot, "text")
    assert list(field_of(snapshot, "dropped")) == ["e"]
    assert len(text.encode()) <= 24 * 1024
    lines = text.splitlines()
    assert all(f"## {name}" in lines for name in names[:4]), lines[:3]
    assert "## e" not in lines
    assert cjk_text(400) not in text
    assert sum(cjk_text(300 + n) in text for n in range(9)) == 9


def test_past_190_lines_the_trailing_sections_are_dropped_whole(store: Any) -> None:
    names = ["a", "b", "c", "d", "e", "f"]
    for name in names:
        texts = [f"{name} rule {n:02d}: filter test rows." for n in range(35)]
        seed_memories(store, name, texts, names)
    snapshot = memory_attr("render")(store, names)
    text = field_of(snapshot, "text")
    assert list(field_of(snapshot, "dropped")) == ["f"]
    assert len(text.splitlines()) <= 190
    assert "f rule 00: filter test rows." not in text
    assert "e rule 34: filter test rows." in text
