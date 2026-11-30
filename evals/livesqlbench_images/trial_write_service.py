"""The trial-write service of a LiveSQLBench task (ticket 170, plan B): the only place the trial
role's password is. It runs in its own compose service (evals.livesqlbench `compose`, image
`da-lsb-main`), connects to the task's database with the libpq variables its service gets
(PGHOST, PGPORT, PGUSER, PGDATABASE, PGPASSWORD), and answers `POST /trial` for data-agent's
trial_write tool (src/data_agent/gateway.py `ServiceTrialWriter`):

    request  {"statements": [str], "checks": [str], "row_limit": int, "timeout_seconds": number}
    200      {"statements": [command status], "checks": [{"columns": [str], "rows": [[str|null]]}]}
    422      {"error": {"kind": "refused" | "failed", "message": str}}
    400      {"error": {"kind": "failed", "message": str}}: a request it cannot read

`GET /health` answers 200 for the compose health check. Every trial is rolled back here, whoever
sends it: a sandbox command may call this service directly, and still keeps nothing.

`split_sql`, `transaction_control`, `trial_plan`, `watched_execute`, `failure_text`, `reason`
and their constants are src/data_agent/gateway.py's, word for word (this container has no
data-agent); `run_trial` differs only in returning the JSON answer. tests/test_trial_write.py
compares them and runs one table of cases against both `run_trial`s. Needs psycopg and sqlglot
(Dockerfile.main installs both).
"""

import json
import os
import sys
import threading
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import psycopg
import sqlglot
import sqlglot.errors
from sqlglot.tokenizer_core import TokenType

PORT = 8080
MAX_ROWS = 10_000
# The longest statement timeout a request may ask for, and how long a connect may take.
MAX_TIMEOUT_SECONDS = 3600.0
CONNECT_TIMEOUT_SECONDS = 10
TRANSACTION_WORDS = frozenset(
    {"BEGIN", "START", "COMMIT", "END", "ROLLBACK", "ABORT", "SAVEPOINT", "RELEASE"}
)


class TrialRefused(Exception):
    """The trial was refused before any statement ran; the message says why."""


class TrialFailed(Exception):
    """A statement or check failed; the transaction was rolled back. The message names which."""


def split_sql(text: str) -> list[str]:
    """As gateway.split_sql."""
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
    """As gateway.transaction_control."""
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
    """As gateway.trial_plan."""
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


def text_row(row: Sequence[Any]) -> list[str | None]:
    return [None if value is None else str(value) for value in row]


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
) -> dict[str, Any]:
    """As gateway.run_trial; the answer is the 200 body."""
    plan = trial_plan(statements, checks)
    limit = max(1, min(row_limit, MAX_ROWS))
    done: list[str] = []
    results: list[dict[str, Any]] = []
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
                results.append({"columns": columns, "rows": [text_row(row) for row in rows]})
            else:
                done.append(status)
    finally:
        if not con.closed:
            con.rollback()
    return {"statements": done, "checks": results}


def failure_text(label: str, exc: psycopg.Error) -> str:
    """As gateway.failure_text."""
    if exc.sqlstate == "25001":
        return (
            f"{label} cannot run inside a transaction block (as VACUUM, CREATE INDEX "
            "CONCURRENTLY and CREATE DATABASE cannot), so it cannot be previewed. The "
            "transaction was rolled back: nothing was kept."
        )
    message = " ".join(str(exc).split())
    return f"{label} failed: {message}. The transaction was rolled back: nothing was kept."


def reason(exc: psycopg.Error) -> str:
    """libpq's own words without the server address it prefixes them with."""
    text = " ".join(str(exc).split())
    return text.rsplit(" failed: ", 1)[-1] or type(exc).__name__


def connect(timeout_seconds: float) -> psycopg.Connection[tuple[Any, ...]]:
    """A read-write connection from the PG* variables, under the statement timeout."""
    timeout_ms = max(1, int(timeout_seconds * 1000))
    try:
        con = psycopg.connect(
            "",
            options=f"-c statement_timeout={timeout_ms}",
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
        )
    except psycopg.Error as exc:
        raise TrialFailed(f"Could not connect to the Postgres database: {reason(exc)}") from exc
    con.read_only = False
    return con


def request_fields(body: Any) -> tuple[list[str], list[str], int, float]:
    """The request's fields, checked; ValueError names what is wrong."""
    if not isinstance(body, dict):
        raise ValueError("the request is not a JSON object")
    statements, checks = body.get("statements"), body.get("checks", [])
    for name, value in (("statements", statements), ("checks", checks)):
        if not isinstance(value, list) or not all(isinstance(s, str) for s in value):
            raise ValueError(f"{name} is not a list of strings")
    row_limit, timeout = body.get("row_limit", 1000), body.get("timeout_seconds", 150)
    if not isinstance(row_limit, int) or isinstance(row_limit, bool) or row_limit < 1:
        raise ValueError("row_limit is not a positive integer")
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
        raise ValueError("timeout_seconds is not a positive number")
    return statements, checks, row_limit, min(float(timeout), MAX_TIMEOUT_SECONDS)  # pyright: ignore[reportReturnType]


def answer(body: Any) -> tuple[int, dict[str, Any]]:
    """The status and body of the answer to a `POST /trial` with `body`."""
    try:
        statements, checks, row_limit, timeout = request_fields(body)
    except ValueError as exc:
        return 400, {"error": {"kind": "failed", "message": str(exc)}}
    try:
        trial_plan(statements, checks)  # refused before a connection is opened
        con = connect(timeout)
        try:
            return 200, run_trial(con, statements, checks, row_limit, timeout)
        finally:
            con.close()
    except TrialRefused as exc:
        return 422, {"error": {"kind": "refused", "message": str(exc)}}
    except TrialFailed as exc:
        return 422, {"error": {"kind": "failed", "message": str(exc)}}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/health":
            self.reply(200, {"ok": True})
        else:
            self.reply(404, {"error": {"kind": "failed", "message": "no such path"}})

    def do_POST(self) -> None:
        if self.path != "/trial":
            self.reply(404, {"error": {"kind": "failed", "message": "no such path"}})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"null")
        except ValueError:
            self.reply(400, {"error": {"kind": "failed", "message": "the request is not JSON"}})
            return
        self.reply(*answer(body))

    def reply(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        # A line per request on stderr, without the SQL (only the request line is logged); the
        # health checks, every 2 s, are not logged.
        if self.path == "/health":
            return
        sys.stderr.write(f"trial_write_service: {format % args}\n")


def main() -> None:
    port = int(os.environ.get("TRIAL_WRITE_PORT", PORT))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
