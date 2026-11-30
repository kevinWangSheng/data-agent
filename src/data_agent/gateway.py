"""Read-only gateway: every SQL statement against a data source passes the engine's AST check first.

The engine (copied from SignalPilot) blocks DDL, DML, statement stacking and dangerous functions,
and caps the row count. Only then does the statement reach the database, over a read-only
connection.
"""

import contextlib
import hashlib
import json
import threading
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import duckdb
import psycopg
import sqlglot
import sqlglot.errors
from psycopg.conninfo import conninfo_to_dict
from sqlglot.tokenizer_core import TokenType

from data_agent.engine import inject_limit, validate_sql

MAX_ROWS = 10_000
TIMEOUT_SECONDS = 150  # upstream query_database's timeout_seconds
# Per DuckDB instance (every gateway connection is one). Unset, DuckDB takes 80% of the
# container's memory.max (6.2 GiB) and 90% of free disk for spills, each instance its own share;
# the eval host has 7.7 GB and runs 3 trials. Values from ticket 56's server check: one trial's
# processes peaked at 1762 MiB; 64G disk free. Binary units: DuckDB's "GB" means 1000^3.
DUCKDB_MEMORY_LIMIT = "2GiB"
DUCKDB_MAX_TEMP_DIRECTORY_SIZE = "4GiB"
# How long a Postgres connect may take (libpq `connect_timeout`).
POSTGRES_CONNECT_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class SourceLimits:
    """A data source's limits (`[sources.<name>]`, ticket 144), each the code's own when the
    config leaves it out. `query_timeout_seconds` bounds each statement; `max_rows` is the most
    rows query_database returns (the gateway's own cap, MAX_ROWS, stays the page size the
    harness reads the catalog and classify_text's rows in); the DuckDB limits go into each
    connection's configuration; `include_schemas`/`exclude_schemas` narrow the schemas the
    agent's catalog, listing and dictionary see (`db_facts.HiddenSchemas`)."""

    query_timeout_seconds: float = TIMEOUT_SECONDS
    max_rows: int = MAX_ROWS
    memory_limit: str = DUCKDB_MEMORY_LIMIT
    max_temp_directory_size: str = DUCKDB_MAX_TEMP_DIRECTORY_SIZE
    include_schemas: tuple[str, ...] = ()
    exclude_schemas: tuple[str, ...] = ()


# How the MCP tools word a statement the gateway refused (`mcp_server.tool_error`); the run's
# event file reads it back to mark the call rejected by the gateway (`agent.rejected_by`).
BLOCKED_PREFIX = "Query blocked by the read-only gateway"


class QueryBlocked(Exception):
    """The gateway refused the statement; the message says why."""


class QueryFailed(Exception):
    """The statement passed the gateway but the database rejected it."""


class QueryTimedOut(QueryFailed):
    """The statement ran past the gateway's timeout and was stopped."""


class QueryInterrupted(QueryFailed):
    """The session was interrupted: the running statement was stopped and no more may run."""


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]


class Session(Protocol):
    """One read-only connection held open for a batch of statements (the dictionary build).
    Each statement passes the gateway's check and timeout like any other; `interrupt` (from any
    thread) stops the running statement and makes later ones fail; `close` releases the
    connection and must be called by the thread that queries."""

    def query(self, sql: str, row_limit: int = MAX_ROWS) -> QueryResult: ...

    def interrupt(self) -> None: ...

    def close(self) -> None: ...


class Gateway(Protocol):
    dialect: str

    def query(self, sql: str, row_limit: int = MAX_ROWS) -> QueryResult: ...

    def explain(self, sql: str, row_limit: int = MAX_ROWS) -> QueryResult: ...

    def session(self, timeout_seconds: float) -> Session:
        """Open one read-only connection for a batch of statements; raises QueryFailed."""
        ...

    def catalog_key(self) -> object | None:
        """A value that changes whenever the database's catalog may have changed, for the catalog
        cache; None when the gateway has no cheap way to tell and the cache must expire by age."""
        ...


def check(sql: str, dialect: str, row_limit: int) -> str:
    """The statement as it may run: blocked ones raise, the rest get the row cap."""
    verdict = validate_sql(sql, dialect=dialect)
    if not verdict.ok:
        raise QueryBlocked(verdict.blocked_reason or "Blocked by the read-only gateway")
    limit = max(1, min(row_limit, MAX_ROWS))
    return inject_limit(sql, max_rows=limit, dialect=dialect)


def explain_statement(sql: str, dialect: str, row_limit: int = MAX_ROWS) -> str:
    """EXPLAIN (never ANALYZE: the query is planned, not run) of the statement as the gateway would
    run it. The statement itself passes the gateway's check first; EXPLAIN is only put in front."""
    return f"EXPLAIN {check(sql, dialect, row_limit)}"


class DuckDBGateway:
    dialect = "duckdb"

    def __init__(
        self,
        path: Path,
        timeout_seconds: float = TIMEOUT_SECONDS,
        memory_limit: str = DUCKDB_MEMORY_LIMIT,
        max_temp_directory_size: str = DUCKDB_MAX_TEMP_DIRECTORY_SIZE,
    ) -> None:
        self.path = path
        self.timeout_seconds = timeout_seconds
        self.memory_limit = memory_limit
        self.max_temp_directory_size = max_temp_directory_size

    def query(self, sql: str, row_limit: int = MAX_ROWS) -> QueryResult:
        return self._execute(check(sql, self.dialect, row_limit))

    def explain(self, sql: str, row_limit: int = MAX_ROWS) -> QueryResult:
        return self._execute(explain_statement(sql, self.dialect, row_limit))

    def catalog_key(self) -> object | None:
        """(mtime_ns, size) of the database file and of its write-ahead log: a write by any
        process (`dbt run`) changes one of them, so the catalog is re-read without a TTL."""
        return tuple(
            file_stamp(path) for path in (self.path, self.path.with_name(self.path.name + ".wal"))
        )

    def identity(self) -> str:
        """Which database this is, for a cache key (`agent.cached_dictionary`)."""
        return f"duckdb:{self.path.resolve()}"

    def session(self, timeout_seconds: float) -> "DuckDBSession":
        return DuckDBSession(
            self.path, timeout_seconds, self.memory_limit, self.max_temp_directory_size
        )

    def _execute(self, governed: str) -> QueryResult:
        # A connection per statement: DuckDB lets one process hold the write lock, and holding a
        # read-only connection open would keep `dbt run` (the only write path) from writing.
        con = connect_duckdb(self.path, self.memory_limit, self.max_temp_directory_size)
        try:
            return run_duckdb(con, governed, self.timeout_seconds)
        finally:
            con.close()


def connect_duckdb(
    path: Path,
    memory_limit: str = DUCKDB_MEMORY_LIMIT,
    max_temp_directory_size: str = DUCKDB_MAX_TEMP_DIRECTORY_SIZE,
) -> duckdb.DuckDBPyConnection:
    """A read-only connection. External access off: a file or network reader the denylist
    misses still cannot run. Memory and spill limits go in here: the configuration is locked."""
    try:
        return duckdb.connect(
            str(path),
            read_only=True,
            config={
                "enable_external_access": False,
                "memory_limit": memory_limit,
                "max_temp_directory_size": max_temp_directory_size,
                "lock_configuration": True,
            },
        )
    except duckdb.Error as exc:
        raise QueryFailed(str(exc)) from exc


def run_duckdb(
    con: duckdb.DuckDBPyConnection, governed: str, timeout_seconds: float
) -> QueryResult:
    # DuckDB has no statement timeout; interrupt the connection from a timer thread instead.
    timer = threading.Timer(timeout_seconds, con.interrupt)
    timer.start()
    try:
        cursor = con.execute(governed)
        columns = [column[0] for column in cursor.description or []]
        return QueryResult(columns=columns, rows=cursor.fetchall())
    except duckdb.InterruptException as exc:
        raise QueryTimedOut(f"Query timed out after {timeout_seconds}s") from exc
    except duckdb.Error as exc:
        raise QueryFailed(str(exc)) from exc
    finally:
        timer.cancel()


class DuckDBSession:
    """One read-only connection for a batch of statements; see `Session`. The connection is
    opened here, so the caller holds it from construction to `close`."""

    dialect = "duckdb"

    def __init__(
        self,
        path: Path,
        timeout_seconds: float,
        memory_limit: str = DUCKDB_MEMORY_LIMIT,
        max_temp_directory_size: str = DUCKDB_MAX_TEMP_DIRECTORY_SIZE,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self._interrupted = False
        self._con = connect_duckdb(path, memory_limit, max_temp_directory_size)

    def query(self, sql: str, row_limit: int = MAX_ROWS) -> QueryResult:
        governed = check(sql, self.dialect, row_limit)
        if self._interrupted:
            raise QueryInterrupted("Session interrupted")
        try:
            return run_duckdb(self._con, governed, self.timeout_seconds)
        except QueryTimedOut as exc:
            if self._interrupted:
                raise QueryInterrupted("Session interrupted") from exc
            raise

    def interrupt(self) -> None:
        self._interrupted = True
        self._con.interrupt()

    def close(self) -> None:
        self._con.close()


class PostgresGateway:
    """`url` is a libpq connection string. One connection serves every statement, each in its own
    READ ONLY transaction that is rolled back afterwards, with the server's statement timeout. The
    MCP server runs tool calls on worker threads, so one statement's transaction is held at a time.
    """

    dialect = "postgres"

    def __init__(self, url: str, timeout_seconds: float = TIMEOUT_SECONDS) -> None:
        self._url = url
        self.timeout_seconds = timeout_seconds
        self._con: psycopg.Connection[tuple[Any, ...]] | None = None
        self._lock = threading.Lock()

    def query(self, sql: str, row_limit: int = MAX_ROWS) -> QueryResult:
        governed = check(sql, self.dialect, row_limit)
        with self._lock:
            return self._run(governed)

    def explain(self, sql: str, row_limit: int = MAX_ROWS) -> QueryResult:
        statement = explain_statement(sql, self.dialect, row_limit)
        with self._lock:
            return self._run(statement)

    def catalog_key(self) -> object | None:
        return None  # No cheap change signal: the catalog cache expires by age instead.

    def _run(self, governed: str) -> QueryResult:
        con = self._connect()
        try:
            return run_postgres(con, governed, self.timeout_seconds)
        finally:
            if con.closed:
                self._con = None

    def identity(self) -> str:
        """Which database this is, for a cache key: the URL's hash, never the URL."""
        return "postgres:" + hashlib.sha256(self._url.encode()).hexdigest()

    def session(self, timeout_seconds: float) -> "PostgresSession":
        return PostgresSession(self._url, timeout_seconds)

    def _connect(self) -> psycopg.Connection[tuple[Any, ...]]:
        if self._con is not None and not self._con.closed:
            return self._con
        self._con = connect_postgres(self._url, self.timeout_seconds)
        return self._con


def connect_postgres(url: str, timeout_seconds: float) -> psycopg.Connection[tuple[Any, ...]]:
    """A read-only connection whose statements the server stops after `timeout_seconds`."""
    timeout_ms = max(1, int(timeout_seconds * 1000))
    try:
        # Added to the URL's own options (a search_path, say) rather than replacing them.
        given = str(conninfo_to_dict(url).get("options") or "")
        options = f"{given} -c statement_timeout={timeout_ms}".strip()
        con = psycopg.connect(
            url, options=options, connect_timeout=POSTGRES_CONNECT_TIMEOUT_SECONDS
        )
    except psycopg.Error as exc:
        raise QueryFailed(f"Could not connect to the Postgres database: {reason(exc)}") from exc
    con.read_only = True
    return con


def run_postgres(
    con: psycopg.Connection[tuple[Any, ...]], governed: str, timeout_seconds: float
) -> QueryResult:
    """One statement in a READ ONLY transaction that is rolled back afterwards."""
    try:
        # Not LiteralString: the statement is the agent's, and the gateway has just checked it.
        cursor = con.execute(governed)  # pyright: ignore[reportArgumentType, reportCallIssue]
        columns = [column.name for column in cursor.description or []]
        return QueryResult(columns=columns, rows=cursor.fetchall())
    except psycopg.errors.QueryCanceled as exc:
        raise QueryTimedOut(f"Query timed out after {timeout_seconds}s") from exc
    except psycopg.Error as exc:
        raise QueryFailed(str(exc).strip()) from exc
    finally:
        if not con.closed:
            con.rollback()


class PostgresSession:
    """One read-only connection of its own for a batch of statements; see `Session`."""

    dialect = "postgres"

    def __init__(self, url: str, timeout_seconds: float) -> None:
        self.timeout_seconds = timeout_seconds
        self._interrupted = False
        self._con = connect_postgres(url, timeout_seconds)

    def query(self, sql: str, row_limit: int = MAX_ROWS) -> QueryResult:
        governed = check(sql, self.dialect, row_limit)
        if self._interrupted:
            raise QueryInterrupted("Session interrupted")
        try:
            return run_postgres(self._con, governed, self.timeout_seconds)
        except QueryTimedOut as exc:
            if self._interrupted:
                raise QueryInterrupted("Session interrupted") from exc
            raise

    def interrupt(self) -> None:
        self._interrupted = True
        # Cancels over a connection of its own, so it is safe from another thread; an error means
        # the connection is already gone and nothing is running on it.
        with contextlib.suppress(psycopg.Error):
            self._con.cancel_safe()

    def close(self) -> None:
        self._con.close()


# --- Trial writes (ticket 170) ------------------------------------------------------------------
#
# The trial_write tool runs changes in one transaction and rolls it back. Here: the direct backend
# (`PostgresTrialWriter`, a write URL the run holds in a variable) and the client of the service
# backend (`ServiceTrialWriter`, which holds the credential itself: LiveSQLBench's
# evals/livesqlbench_images/trial_write_service.py). The service has no data-agent, so it repeats
# `split_sql`, `transaction_control`, `trial_plan`, `watched_execute`, `failure_text` and `reason`
# word for word, and their constants; its `run_trial` differs only in returning the JSON answer.
# tests/test_trial_write.py compares those functions and constants and runs one table of cases
# against both `run_trial`s.

# The words that open a statement changing the transaction's state; PREPARE TRANSACTION and SET
# TRANSACTION / SET SESSION CHARACTERISTICS are matched by their first words too.
TRANSACTION_WORDS = frozenset(
    {"BEGIN", "START", "COMMIT", "END", "ROLLBACK", "ABORT", "SAVEPOINT", "RELEASE"}
)


class TrialRefused(Exception):
    """The trial was refused before any statement ran; the message says why."""


class TrialFailed(Exception):
    """A statement or check failed; the transaction was rolled back. The message names which."""


@dataclass(frozen=True)
class TrialResult:
    """Each statement's command status (`UPDATE 3`) and each check's rows, every value as text
    (None stays None) so both backends return the same thing."""

    statements: list[str]
    checks: list[QueryResult]


class TrialWriter(Protocol):
    def trial(
        self, statements: Sequence[str], checks: Sequence[str], row_limit: int
    ) -> TrialResult:
        """Run `statements`, then `checks`, in one transaction, and roll it back. Raises
        TrialRefused before anything runs, or TrialFailed."""
        ...


def split_sql(text: str) -> list[str]:
    """The statements of `text`, split at the semicolons Postgres's tokenizer (sqlglot's) finds
    outside quotes, dollar quotes and comments; a part with no token (blank, or a comment) is
    dropped. Raises TrialRefused when the text cannot be tokenized."""
    try:
        tokens = sqlglot.tokenize(text, read="postgres")
    except sqlglot.errors.TokenError as exc:
        raise TrialRefused(f"cannot split into statements: {exc}") from exc
    parts: list[str] = []
    start, seen = 0, False
    for token in tokens:
        if token.token_type == TokenType.SEMICOLON:
            if seen:
                parts.append(text[start : token.start].strip())
            start, seen = token.end + 1, False
        else:
            seen = True
    if seen:
        parts.append(text[start:].strip())
    return parts


def transaction_control(statement: str) -> str | None:
    """The opening words of `statement` when they change the transaction's state (COMMIT,
    SAVEPOINT, PREPARE TRANSACTION, SET TRANSACTION, ...); None otherwise."""
    tokens = sqlglot.tokenize(statement, read="postgres")
    words = " ".join(token.text for token in tokens[:4]).upper().split()[:3]
    if not words:
        return None
    if words[0] in TRANSACTION_WORDS:
        return words[0]
    if words[:2] == ["PREPARE", "TRANSACTION"]:
        return "PREPARE TRANSACTION"
    if words[0] == "SET" and (
        "TRANSACTION" in words[1:3] or words[1:3] == ["SESSION", "CHARACTERISTICS"]
    ):
        return " ".join(words[:2])
    return None


def trial_plan(statements: Sequence[str], checks: Sequence[str]) -> list[tuple[str, str]]:
    """(label, SQL) of every statement, then every check, each list item split into its
    statements (`split_sql`): `statement 2`, or `statement 2, part 1` for an item of several.
    Raises TrialRefused, before anything runs, when any of them controls the transaction."""
    plan: list[tuple[str, str]] = []
    for kind, items in (("statement", statements), ("check", checks)):
        for number, item in enumerate(items, start=1):
            parts = split_sql(item)
            if not parts:
                raise TrialRefused(f"{kind} {number} is empty")
            for part_number, part in enumerate(parts, start=1):
                label = f"{kind} {number}" + (f", part {part_number}" if len(parts) > 1 else "")
                if (words := transaction_control(part)) is not None:
                    raise TrialRefused(
                        f"{label} is transaction control ({words}): the tool runs everything in "
                        "one transaction and rolls it back itself. Nothing was run."
                    )
                plan.append((label, part))
    if not any(label.startswith("statement") for label, _ in plan):
        raise TrialRefused("no statements to run")
    return plan


def text_row(row: Sequence[Any]) -> tuple[str | None, ...]:
    return tuple(None if value is None else str(value) for value in row)


# How long past the server's statement timeout the trial cancels a statement itself: a statement
# may lift the server's (`SET statement_timeout = 0`), the trial's own limit holds anyway.
CANCEL_SLACK_SECONDS = 1.0


def watched_execute(con: Any, sql: str, timeout_seconds: float) -> Any:
    """`sql` on `con` over the extended protocol, cancelled from here when it runs
    CANCEL_SLACK_SECONDS past `timeout_seconds` (psycopg then raises QueryCanceled)."""
    timer = threading.Timer(timeout_seconds + CANCEL_SLACK_SECONDS, con.cancel_safe)
    timer.daemon = True
    timer.start()
    try:
        return con.execute(sql, prepare=True)
    finally:
        timer.cancel()


def run_trial(
    con: Any,
    statements: Sequence[str],
    checks: Sequence[str],
    row_limit: int,
    timeout_seconds: float,
) -> TrialResult:
    """`trial_plan`'s statements and checks on `con` (a psycopg connection outside a transaction,
    not autocommit), one at a time over the extended protocol (`prepare=True`: the server takes
    one statement per call, so a part the split missed fails instead of running), in the one
    transaction psycopg opens; then the transaction is rolled back, whatever happened. A check
    returns at most `row_limit` rows; a statement running past `timeout_seconds` is cancelled
    (`watched_execute`) even when it lifted the server's timeout. After each call the transaction
    must still be open: one that is not (a commit the refusal missed) ends the trial with an
    error."""
    plan = trial_plan(statements, checks)
    limit = max(1, min(row_limit, MAX_ROWS))
    done: list[str] = []
    results: list[QueryResult] = []
    try:
        for label, sql in plan:
            try:
                cursor = watched_execute(con, sql, timeout_seconds)
                status = cursor.statusmessage or ""
                rows = cursor.fetchmany(limit) if cursor.description else []
            except psycopg.errors.QueryCanceled as exc:
                raise TrialFailed(
                    f"{label} timed out after {timeout_seconds:g}s. The transaction was rolled "
                    "back: nothing was kept."
                ) from exc
            except psycopg.Error as exc:
                raise TrialFailed(failure_text(label, exc)) from exc
            if con.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
                raise TrialFailed(
                    f"{label} ended the transaction ({status}); what ran before it may have "
                    "been kept."
                )
            if label.startswith("check"):
                columns = [column.name for column in cursor.description or []]
                results.append(QueryResult(columns, [text_row(row) for row in rows]))
            else:
                done.append(status)
    finally:
        if not con.closed:
            con.rollback()
    return TrialResult(done, results)


def failure_text(label: str, exc: psycopg.Error) -> str:
    if exc.sqlstate == "25001":
        return (
            f"{label} cannot run inside a transaction block (as VACUUM, CREATE INDEX "
            "CONCURRENTLY and CREATE DATABASE cannot), so it cannot be previewed. The "
            "transaction was rolled back: nothing was kept."
        )
    message = " ".join(str(exc).split())
    return f"{label} failed: {message}. The transaction was rolled back: nothing was kept."


class PostgresTrialWriter:
    """The direct backend: each trial on a connection of its own to `url` (a role that may
    write), every statement under the server's `timeout_seconds` statement timeout."""

    def __init__(self, url: str, timeout_seconds: float = TIMEOUT_SECONDS) -> None:
        self._url = url
        self.timeout_seconds = timeout_seconds

    def trial(
        self, statements: Sequence[str], checks: Sequence[str], row_limit: int
    ) -> TrialResult:
        trial_plan(statements, checks)  # refused before a connection is opened
        con = connect_writer(self._url, self.timeout_seconds)
        try:
            return run_trial(con, statements, checks, row_limit, self.timeout_seconds)
        finally:
            con.close()


def connect_writer(url: str, timeout_seconds: float) -> psycopg.Connection[tuple[Any, ...]]:
    """A read-write connection whose statements the server stops after `timeout_seconds`."""
    timeout_ms = max(1, int(timeout_seconds * 1000))
    try:
        given = str(conninfo_to_dict(url).get("options") or "")
        options = f"{given} -c statement_timeout={timeout_ms}".strip()
        con = psycopg.connect(
            url, options=options, connect_timeout=POSTGRES_CONNECT_TIMEOUT_SECONDS
        )
    except psycopg.Error as exc:
        raise TrialFailed(f"Could not connect to the Postgres database: {reason(exc)}") from exc
    con.read_only = False
    return con


# How long the service may take beyond its statements' own timeouts.
SERVICE_SLACK_SECONDS = 30.0


class ServiceTrialWriter:
    """The client of a trial-write service at `url` (`POST <url>/trial`, JSON): the service holds
    the write credential and does the work of `run_trial` itself; this sends the trial and reads
    the answer. 200: `{"statements": [...], "checks": [{"columns", "rows"}]}`; 422:
    `{"error": {"kind": "refused" | "failed", "message"}}`."""

    def __init__(self, url: str, timeout_seconds: float = TIMEOUT_SECONDS) -> None:
        self.url = url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def trial(
        self, statements: Sequence[str], checks: Sequence[str], row_limit: int
    ) -> TrialResult:
        body = {
            "statements": list(statements),
            "checks": list(checks),
            "row_limit": row_limit,
            "timeout_seconds": self.timeout_seconds,
        }
        request = urllib.request.Request(
            f"{self.url}/trial",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # Refused here as there, before a request; the wait counts each split part.
        parts = len(trial_plan(statements, checks))
        wait = (self.timeout_seconds + CANCEL_SLACK_SECONDS) * parts + SERVICE_SLACK_SECONDS
        try:
            with urllib.request.urlopen(request, timeout=wait) as response:
                answer = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            answer = service_error(exc)
        except (OSError, ValueError) as exc:
            raise TrialFailed(f"The trial-write service did not answer: {exc}") from exc
        if "error" in answer:
            error = answer["error"]
            kind = TrialRefused if error.get("kind") == "refused" else TrialFailed
            raise kind(str(error.get("message", "")))
        return TrialResult(
            [str(s) for s in answer["statements"]],
            [
                QueryResult(list(c["columns"]), [tuple(row) for row in c["rows"]])
                for c in answer["checks"]
            ],
        )


def service_error(exc: urllib.error.HTTPError) -> dict[str, Any]:
    """The service's error answer; a status without one is a failure in its own words."""
    try:
        answer = json.loads(exc.read())
    except ValueError:
        answer = None
    if isinstance(answer, dict) and isinstance(answer.get("error"), dict):
        return answer  # pyright: ignore[reportUnknownVariableType]
    return {"error": {"kind": "failed", "message": f"The trial-write service answered {exc}"}}


def file_stamp(path: Path) -> tuple[int, int] | None:
    """(mtime_ns, size) of a file; None when there is no such file."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def reason(exc: psycopg.Error) -> str:
    """libpq's own words without the server address it prefixes them with."""
    text = " ".join(str(exc).split())
    return text.rsplit(" failed: ", 1)[-1] or type(exc).__name__
