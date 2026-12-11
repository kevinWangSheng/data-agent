"""Memory in the settings store (ticket 176; docs/adr/0013-memory.md, .scratch/memory decisions.md
M5, M8, M11-M15, M17, M19, M21): what runs propose, what admins approve, and the MEMORY.md a run
is given.

- A finished run's candidates (its `memory_proposal` events) are checked against the run's own
  events and its open data sources, then stored as proposals (`ingest`): `pending`, `duplicate`
  or `rejected` with a reason. The duplicate check (data source + kind + `normalized` text,
  against pending proposals and active memories) and the quota (`QUOTA` pending per run) are
  decided in the one write transaction that stores them, so concurrent ingests of a run never
  pass either.
- `approve` turns a pending proposal into an active memory in one write transaction, checking
  it is still pending, its data source is still the deployment's (not an orphan, M19), what it
  replaces is still active and of the same source, and the source's section stays within the
  capacity (M17); `MemoryConflict` (and nothing changed) otherwise. `edit` is an admin's new
  memory replacing the old (M12); `delete` and `decline` end a memory or a proposal. Text
  declined or deleted before may be proposed again and is marked so (`previously`, M13).
- `render` writes the snapshot of the given sources (contract 10's order): one section per
  source, the trailing sections dropped whole past the snapshot's capacity.

Memories are kept per data source for the whole deployment (M21). Who may approve, decline,
edit or delete is not checked here: each takes the person who does it (`by`, a platform user id
or `local`, as `access.Identity` names people).
"""

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from data_agent.settings.store import Store, now

KINDS = ("definition", "preference", "table", "pitfall")
# Facts must cite a successful query of their source; the others what the user said (M5).
FACT_KINDS = frozenset({"table", "pitfall"})
STATED_KINDS = frozenset({"definition", "preference"})
MAX_TEXT = 200
# The largest id sqlite's INTEGER holds.
MAX_ID = 2**63 - 1
QUOTA = 3
# A source's section (`## <source>` and its lines) and the whole snapshot, as rendered (M17).
SECTION_BYTES = 6 * 1024
SECTION_LINES = 40
SNAPSHOT_BYTES = 24 * 1024
SNAPSHOT_LINES = 190
# The data server's query tool (agent.QUERY_TOOL, not imported: the settings package does not
# load the agent) and the line it appends to a result's text (sandbox.ResultStore.note,
# mcp_server's query_database): only the last line, so a cell's text never names an id.
QUERY_TOOL = "mcp__data__query_database"
RESULT_ID = re.compile(r"\[result id: (query_\d+)[;\]][^\n]*\Z")
# A decimal id longer than this is no sqlite INTEGER (and int() refuses past 4,300 digits).
MAX_ID_DIGITS = 19
# Proposal statuses that took a place of the run's quota.
SAVED = ("pending", "approved", "declined")


class MemoryConflict(Exception):
    """An approval, decline, edit or delete refused for the store's state (M11): nothing was
    changed."""


class MemoryNotFound(LookupError):
    """No proposal or memory of that id."""


@dataclass(frozen=True)
class Proposal:
    id: int
    run_id: str
    tool_use_id: str | None
    source: str | None
    kind: str | None
    text: str | None
    evidence_refs: tuple[str, ...]
    queries: Mapping[str, str]
    replaces: int | None
    status: str
    reason: str | None
    previously: str | None
    started_by: str
    senders: tuple[str, ...]
    created_at: str
    decided_by: str | None
    decided_at: str | None


@dataclass(frozen=True)
class Memory:
    id: int
    source: str
    kind: str
    text: str
    status: str
    replaces: int | None
    proposal_id: int | None
    created_by: str
    created_at: str
    ended_by: str | None
    ended_at: str | None


@dataclass(frozen=True)
class Snapshot:
    """The MEMORY.md text, and the sources whose sections were dropped (M17), in order."""

    text: str
    dropped: tuple[str, ...]


# --- Text ---------------------------------------------------------------------------------------


def normalized(text: str) -> str:
    """Contract 9: NFKC, case folded, each run of whitespace one space, stripped, one trailing
    `.` or `。` taken off."""
    folded = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    if folded.endswith((".", "。")):
        folded = folded[:-1].rstrip()
    return folded


def text_problem(text: Any) -> str | None:
    """Why `text` cannot be a memory's (M5); None when it can."""
    if not isinstance(text, str) or not text.strip():
        return "text is empty"
    if len(text) > MAX_TEXT:
        return f"text has {len(text)} characters, over {MAX_TEXT}"
    for char in text:
        # Cc holds the newlines and control characters; Zl / Zp break a line; Cf (bidi overrides,
        # zero-width characters) would hide what an approver reads.
        if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp"):
            return f"text holds a newline or control character (U+{ord(char):04X})"
    return None


def entry_line(memory_id: int, kind: str, text: str) -> str:
    """A memory's line, naming its id so a run can propose a replacement of it (C16)."""
    return f"- [{kind} #{memory_id}] {text}"


def section(source: str, entries: Iterable[tuple[int, str, str]]) -> str:
    """A source's section: its header, then one line per (id, kind, text)."""
    return "\n".join([f"## {source}", *(entry_line(*entry) for entry in entries)])


def fits(text: str, max_bytes: int, max_lines: int) -> bool:
    return len(text.encode()) <= max_bytes and len(text.splitlines()) <= max_lines


# --- A run's events (contracts 1, 6, 8) ---------------------------------------------------------


@dataclass(frozen=True)
class RunFacts:
    """What a candidate may cite of its run: each message id with its sender, and each
    successful `query_database` result id with the data sources it was read from."""

    senders: Mapping[str, str | None]
    queries: Mapping[str, frozenset[str | None]]
    proposals: tuple[Mapping[str, Any], ...]


def mapping_of(value: Any) -> Mapping[str, Any]:
    """`value` when it is a mapping (an event's JSON object), else an empty one."""
    return cast(Mapping[str, Any], value) if isinstance(value, Mapping) else {}


def list_of(value: Any) -> list[Any]:
    """`value` when it is a list (an event's JSON array), else an empty one."""
    return cast(list[Any], value) if isinstance(value, list) else []


def unwrapped(text: str) -> str:
    """The result text the CLI wrapped as `{"result": "..."}` (its newlines escaped onto one
    line, ticket 182): only a JSON object whose one key is a `result` string; any other text as
    it is."""
    try:
        value = json.loads(text)
    except ValueError:
        return text
    wrapper = mapping_of(value)
    result = wrapper.get("result")
    return result if len(wrapper) == 1 and isinstance(result, str) else text


def text_of(content: Any) -> str:
    """A tool result's text: a string, or the content blocks' texts, unwrapped."""
    if isinstance(content, str):
        return unwrapped(content)
    if isinstance(content, list):
        parts: list[str] = []
        for block in list_of(content):
            text = mapping_of(block).get("text")
            if isinstance(text, str):
                parts.append(text)
        return unwrapped("\n".join(parts))
    return ""


def run_facts(events: Iterable[Mapping[str, Any]]) -> RunFacts:
    senders: dict[str, str | None] = {}
    databases: dict[str, str | None] = {}
    queries: dict[str, set[str | None]] = {}
    proposals: list[Mapping[str, Any]] = []
    for event in events:
        kind = event.get("type")
        if kind == "task" and isinstance(event.get("message_id"), str):
            senders[event["message_id"]] = event.get("sender")
        elif kind == "steer_delivered" and isinstance(event.get("id"), str):
            senders[event["id"]] = event.get("sender")
        elif kind == "sql" and isinstance(event.get("tool_use_id"), str):
            databases[event["tool_use_id"]] = event.get("database")
        elif kind == "tool_end" and event.get("tool") == QUERY_TOOL and not event.get("is_error"):
            call = event.get("tool_use_id")
            last_line = text_of(event.get("content")).rstrip().rsplit("\n", 1)[-1]
            for result_id in RESULT_ID.findall(last_line):
                queries.setdefault(result_id, set()).add(
                    databases.get(call) if isinstance(call, str) else None
                )
        elif kind == "memory_proposal":
            proposals.append(event)
    return RunFacts(
        senders, {key: frozenset(value) for key, value in queries.items()}, tuple(proposals)
    )


@dataclass(frozen=True)
class Checked:
    """A candidate's fields as stored, and why it is rejected (None when it is not)."""

    tool_use_id: str | None
    source: str | None
    kind: str | None
    text: str | None
    evidence_refs: tuple[str, ...]
    queries: dict[str, str]
    replaces: int | None
    senders: tuple[str, ...]
    reason: str | None


def as_id(value: Any) -> int | None:
    """`value` as a row id (an int, or its decimal string, within sqlite's INTEGER); None when it
    is none."""
    if isinstance(value, bool):
        return None
    if (
        isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and len(value) <= MAX_ID_DIGITS
    ):
        value = int(value)
    if isinstance(value, int) and 0 < value <= MAX_ID:
        return value
    return None


def storable(text: Any) -> str | None:
    """`text` as sqlite can store it: an unpaired surrogate (JSON lets one through) escaped, so a
    rejected candidate is stored rather than failing the run's ingest."""
    if not isinstance(text, str):
        return None
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def check_candidate(event: Mapping[str, Any], facts: RunFacts, sources: Sequence[str]) -> Checked:
    """A `memory_proposal` event's candidate checked against its run (M5), not yet against the
    store."""
    call = event.get("tool_use_id")
    raw = event.get("candidate")
    candidate = mapping_of(raw)
    source, kind, text = (candidate.get(name) for name in ("source", "kind", "text"))
    refs_raw = candidate.get("evidence_refs")
    refs = tuple(str(ref) for ref in list_of(refs_raw))
    queries = {str(k): str(v) for k, v in mapping_of(candidate.get("queries")).items()}
    replaces_raw = candidate.get("replaces")
    replaces = as_id(replaces_raw)
    senders = tuple(
        dict.fromkeys(sender for ref in refs if isinstance(sender := facts.senders.get(ref), str))
    )

    def checked(reason: str | None) -> Checked:
        return Checked(
            storable(call),
            storable(source),
            storable(kind),
            storable(text.strip() if isinstance(text, str) else None),
            refs,
            queries,
            replaces,
            senders,
            reason,
        )

    if not isinstance(raw, Mapping):
        return checked("the event holds no candidate")
    if not isinstance(source, str) or source not in sources:
        return checked(f"data source {source!r} is not one this run was open to")
    if kind not in KINDS:
        return checked(f"kind {kind!r} is not one of {', '.join(KINDS)}")
    problem = text_problem(text)
    if problem is not None:
        return checked(problem)
    if replaces_raw is not None and replaces is None:
        return checked(f"replaces {replaces_raw!r} is no memory id")
    if not refs:
        return checked("no evidence cited")
    messages = queried = 0
    for ref in refs:
        if ref in facts.senders:
            messages += 1
        elif ref in facts.queries:
            read_from = facts.queries[ref]
            if read_from != {source} or queries.get(ref) != source:
                return checked(f"{ref} is not a query of {source}")
            queried += 1
        else:
            return checked(f"{ref} is no message or successful query of this run")
    if kind in FACT_KINDS and not queried:
        return checked(f"a {kind} must cite a successful query of {source}")
    if kind in STATED_KINDS and not messages:
        return checked(f"a {kind} must cite the user's message stating it")
    return checked(None)


# --- Rows ---------------------------------------------------------------------------------------

PROPOSAL_COLUMNS = (
    "id, run_id, tool_use_id, source, kind, text, evidence_refs, queries, replaces, status, "
    "reason, previously, started_by, senders, created_at, decided_by, decided_at"
)
MEMORY_COLUMNS = (
    "id, source, kind, text, status, replaces, proposal_id, created_by, created_at, ended_by, "
    "ended_at"
)


PROPOSAL_FIELDS = tuple(name.strip() for name in PROPOSAL_COLUMNS.split(","))


def proposal_of(row: Sequence[Any]) -> Proposal:
    fields = dict(zip(PROPOSAL_FIELDS, row, strict=True))
    fields["evidence_refs"] = tuple(json.loads(fields["evidence_refs"]))
    fields["queries"] = json.loads(fields["queries"])
    fields["senders"] = tuple(json.loads(fields["senders"]))
    return Proposal(**fields)


def memory_of(row: Sequence[Any]) -> Memory:
    return Memory(*row)


def get_proposal(con: sqlite3.Connection, proposal_id: Any) -> Proposal:
    row = con.execute(
        f"SELECT {PROPOSAL_COLUMNS} FROM memory_proposals WHERE id = ?", (as_id(proposal_id),)
    ).fetchone()
    if row is None:
        raise MemoryNotFound(f"no proposal {proposal_id!r}")
    return proposal_of(row)


def get_memory(con: sqlite3.Connection, memory_id: Any) -> Memory:
    row = con.execute(
        f"SELECT {MEMORY_COLUMNS} FROM memories WHERE id = ?", (as_id(memory_id),)
    ).fetchone()
    if row is None:
        raise MemoryNotFound(f"no memory {memory_id!r}")
    return memory_of(row)


def active_of(con: sqlite3.Connection, source: str) -> list[tuple[int, str, str]]:
    """A source's active memories, (id, kind, text), oldest first."""
    return con.execute(
        "SELECT id, kind, text FROM memories WHERE source = ? AND status = 'active' ORDER BY id",
        (source,),
    ).fetchall()


def previously_of(con: sqlite3.Connection, source: str, kind: str, norm: str) -> str | None:
    """`declined` or `deleted` when the same text was last ended so (M13); None when never."""
    row = con.execute(
        "SELECT what FROM ("
        "SELECT 'declined' AS what, decided_at AS at FROM memory_proposals "
        "WHERE source = ? AND kind = ? AND norm = ? AND status = 'declined' "
        "UNION ALL SELECT 'deleted', ended_at FROM memories "
        "WHERE source = ? AND kind = ? AND norm = ? AND status = 'deleted'"
        ") ORDER BY at DESC LIMIT 1",
        (source, kind, norm, source, kind, norm),
    ).fetchone()
    return None if row is None else row[0]


def is_duplicate(con: sqlite3.Connection, source: str, kind: str, norm: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM memory_proposals WHERE source = ? AND kind = ? AND norm = ? "
        "AND status = 'pending' UNION ALL SELECT 1 FROM memories WHERE source = ? AND kind = ? "
        "AND norm = ? AND status = 'active' LIMIT 1",
        (source, kind, norm, source, kind, norm),
    ).fetchone()
    return row is not None


# --- Ingesting a run's candidates (M8) ----------------------------------------------------------


def ingest(
    store: Store,
    run_id: str,
    events: Iterable[Mapping[str, Any]],
    *,
    sources: Sequence[str],
    started_by: str,
) -> list[Proposal]:
    """A finished run's candidates, in the run's order, each stored as one proposal: `rejected`
    (with a reason) when it fails its checks, else `duplicate` of a pending proposal or an active
    memory, else `pending` while the run has fewer than `QUOTA` saved, else `rejected`. One write
    transaction, so concurrent ingests of a run are decided one after the other. A candidate
    already stored (the same run and `remember` call) is returned as it is."""
    facts = run_facts(events)
    checked = [check_candidate(event, facts, sources) for event in facts.proposals]
    stored: list[int] = []
    with store.writing() as con:
        for item in checked:
            if item.tool_use_id is not None:
                row = con.execute(
                    "SELECT id FROM memory_proposals WHERE run_id = ? AND tool_use_id = ?",
                    (run_id, item.tool_use_id),
                ).fetchone()
                if row is not None:
                    stored.append(row[0])
                    continue
            stored.append(store_candidate(con, run_id, item, started_by))
        rows = [get_proposal(con, id_) for id_ in stored]
    return rows


def store_candidate(con: sqlite3.Connection, run_id: str, item: Checked, started_by: str) -> int:
    reason = item.reason
    status = "rejected"
    norm = None if item.text is None else normalized(item.text)
    previously = None
    if reason is None:
        assert item.source is not None and item.kind is not None and norm is not None
        previously = previously_of(con, item.source, item.kind, norm)
        if item.replaces is not None:
            old = con.execute(
                "SELECT source FROM memories WHERE id = ? AND status = 'active'", (item.replaces,)
            ).fetchone()
            if old is None or old[0] != item.source:
                reason = f"replaces {item.replaces}, no active memory of {item.source}"
    if reason is None:
        assert item.source is not None and item.kind is not None and norm is not None
        saved = con.execute(
            "SELECT count(*) FROM memory_proposals WHERE run_id = ? AND status IN (?, ?, ?)",
            (run_id, *SAVED),
        ).fetchone()[0]
        if is_duplicate(con, item.source, item.kind, norm):
            status = "duplicate"
        elif saved >= QUOTA:
            reason = f"the run already saved {QUOTA} proposals"
        else:
            status = "pending"
    cursor = con.execute(
        "INSERT INTO memory_proposals (run_id, tool_use_id, source, kind, text, norm, "
        "evidence_refs, queries, replaces, status, reason, previously, started_by, senders, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            item.tool_use_id,
            item.source,
            item.kind,
            item.text,
            norm,
            json.dumps(list(item.evidence_refs)),
            json.dumps(item.queries),
            item.replaces,
            status,
            storable(reason),
            previously,
            started_by,
            json.dumps(list(item.senders)),
            now().isoformat(),
        ),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


# --- Approving, declining, editing, deleting (M11-M13, M17, M19) --------------------------------


def check_new_memory(
    con: sqlite3.Connection,
    source: str,
    kind: str,
    text: str,
    replaces: int | None,
    sources: Sequence[str],
) -> None:
    """MemoryConflict unless a new active memory of `source` (replacing `replaces`) may be made
    now: the source is still the deployment's, what it replaces is active and of the source, no
    other active memory has its text, and the section stays within the capacity."""
    if source not in sources:
        raise MemoryConflict(f"data source {source} is no longer configured (an orphan)")
    if replaces is not None:
        old = con.execute(
            "SELECT source, status FROM memories WHERE id = ?", (replaces,)
        ).fetchone()
        if old is None or old[1] != "active":
            raise MemoryConflict(f"memory {replaces} it replaces is no longer active")
        if old[0] != source:
            raise MemoryConflict(f"memory {replaces} it replaces is of another data source")
    norm = normalized(text)
    same = con.execute(
        "SELECT id FROM memories WHERE source = ? AND kind = ? AND norm = ? AND status = 'active'",
        (source, kind, norm),
    ).fetchall()
    if any(id_ != replaces for (id_,) in same):
        raise MemoryConflict(f"{source} already has this {kind} in effect")
    entries = [(id_, k, t) for id_, k, t in active_of(con, source) if id_ != replaces]
    entries.append((next_memory_id(con), kind, text))
    if not fits(section(source, entries) + "\n", SECTION_BYTES, SECTION_LINES):
        raise MemoryConflict(
            f"{source}'s memory would pass {SECTION_BYTES // 1024} KB or {SECTION_LINES} lines"
        )


def next_memory_id(con: sqlite3.Connection) -> int:
    """The id `make_memory` gives the next memory in this write transaction: `memories.id` is
    AUTOINCREMENT, so it is one past the highest ever used (sqlite_sequence), deleted or not."""
    row = con.execute("SELECT seq FROM sqlite_sequence WHERE name = 'memories'").fetchone()
    return (row[0] if row else 0) + 1


def make_memory(
    con: sqlite3.Connection,
    source: str,
    kind: str,
    text: str,
    replaces: int | None,
    proposal_id: int | None,
    by: str,
    at: str,
) -> Memory:
    if replaces is not None:
        con.execute(
            "UPDATE memories SET status = 'replaced', ended_by = ?, ended_at = ? WHERE id = ?",
            (by, at, replaces),
        )
    cursor = con.execute(
        "INSERT INTO memories (source, kind, text, norm, status, replaces, proposal_id, "
        "created_by, created_at) VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?)",
        (source, kind, text, normalized(text), replaces, proposal_id, by, at),
    )
    return get_memory(con, cursor.lastrowid)


def approve(store: Store, proposal_id: Any, *, by: str, sources: Sequence[str]) -> Memory:
    """The pending proposal made an active memory by `by` (M11); the memory it replaces becomes
    `replaced`. MemoryConflict, nothing changed, when it is no longer pending, an orphan's, its
    replaced memory is not active or of another source, or the capacity would pass."""
    with store.writing() as con:
        proposal = get_proposal(con, proposal_id)
        if proposal.status != "pending":
            raise MemoryConflict(f"proposal {proposal.id} is {proposal.status}, not pending")
        assert proposal.source and proposal.kind and proposal.text
        check_new_memory(
            con, proposal.source, proposal.kind, proposal.text, proposal.replaces, sources
        )
        at = now().isoformat()
        made = make_memory(
            con,
            proposal.source,
            proposal.kind,
            proposal.text,
            proposal.replaces,
            proposal.id,
            by,
            at,
        )
        con.execute(
            "UPDATE memory_proposals SET status = 'approved', decided_by = ?, decided_at = ? "
            "WHERE id = ?",
            (by, at, proposal.id),
        )
    return made


def decline(store: Store, proposal_id: Any, *, by: str) -> Proposal:
    """The pending proposal declined by `by`; MemoryConflict when it is not pending."""
    with store.writing() as con:
        proposal = get_proposal(con, proposal_id)
        if proposal.status != "pending":
            raise MemoryConflict(f"proposal {proposal.id} is {proposal.status}, not pending")
        con.execute(
            "UPDATE memory_proposals SET status = 'declined', decided_by = ?, decided_at = ? "
            "WHERE id = ?",
            (by, now().isoformat(), proposal.id),
        )
        return get_proposal(con, proposal.id)


def edit(store: Store, memory_id: Any, text: str, *, by: str, sources: Sequence[str]) -> Memory:
    """A new active memory by `by` with `text`, replacing the active memory `memory_id`, which
    keeps its text as `replaced` (M12). ValueError for a text no memory may hold; MemoryConflict
    when the old one is not active, an orphan's, or the capacity would pass."""
    problem = text_problem(text)
    if problem is not None:
        raise ValueError(problem)
    text = text.strip()
    with store.writing() as con:
        old = get_memory(con, memory_id)
        if old.status != "active":
            raise MemoryConflict(f"memory {old.id} is {old.status}, not active")
        check_new_memory(con, old.source, old.kind, text, old.id, sources)
        return make_memory(con, old.source, old.kind, text, old.id, None, by, now().isoformat())


def delete(store: Store, memory_id: Any, *, by: str) -> None:
    """The active memory `memory_id` deleted by `by`; MemoryConflict when it is not active."""
    with store.writing() as con:
        old = get_memory(con, memory_id)
        if old.status != "active":
            raise MemoryConflict(f"memory {old.id} is {old.status}, not active")
        con.execute(
            "UPDATE memories SET status = 'deleted', ended_by = ?, ended_at = ? WHERE id = ?",
            (by, now().isoformat(), old.id),
        )


# --- Reading ------------------------------------------------------------------------------------


def proposals(store: Store) -> list[Proposal]:
    """Every proposal, oldest first."""
    with store.reading() as con:
        rows = con.execute(f"SELECT {PROPOSAL_COLUMNS} FROM memory_proposals ORDER BY id")
        return [proposal_of(row) for row in rows.fetchall()]


def memories(store: Store) -> list[Memory]:
    """The active memories, oldest first."""
    with store.reading() as con:
        rows = con.execute(
            f"SELECT {MEMORY_COLUMNS} FROM memories WHERE status = 'active' ORDER BY id"
        )
        return [memory_of(row) for row in rows.fetchall()]


def render(store: Store, sources: Sequence[str]) -> Snapshot:
    """The MEMORY.md of `sources`' active memories (M15): a section per source that has any, in
    the order given (contract 10), a blank line between. Past `SNAPSHOT_BYTES` or
    `SNAPSHOT_LINES`, the section that passes and every one after it are dropped whole (M17)."""
    with store.reading() as con:
        sections = [
            (source, section(source, active))
            for source in dict.fromkeys(sources)
            if (active := active_of(con, source))
        ]
    kept: list[str] = []
    dropped: list[str] = []
    for source, text in sections:
        if not dropped and fits("\n\n".join([*kept, text]) + "\n", SNAPSHOT_BYTES, SNAPSHOT_LINES):
            kept.append(text)
        else:
            dropped.append(source)
    return Snapshot("\n\n".join(kept) + "\n" if kept else "", tuple(dropped))
