"""The LiveSQLBench evaluation script: soft EX on one `Query` task (.scratch/livesqlbench/spec.md
U7, U9, U10; ticket 128), and upstream's test cases on one `Management` task (`evaluate_management`,
ticket 168).

`generate_tasks` (evals.livesqlbench) copies this file into each task's `tests/`, where Harbor runs
it after the agent (`tests/test.sh`) in a separate verifier environment: a fresh copy of the task's
compose environment (`main` image and database), with the agent's `/app/pred.json` uploaded as an
artifact. That image has Python, `psycopg`, `psycopg2` and `json-repair` but not this repo, so the
file needs nothing beyond the standard library, `psycopg`, `psycopg2` (a management task's test
cases and upstream's helpers they call are psycopg2 code; imported on that path only, since the
host imports this file) and `json_repair` (upstream's evaluator.py repairs `pred.json` with it),
and `evals.livesqlbench` re-exports its names (`Result`, `ExecutionError`, `Execute`, `clean_sql`,
`results_match`, `evaluate`) rather than defining them twice. The diagnostics carry the payload's
public `category` (`main`), which reports by category read.

The SQL cleaning and the result comparison are upstream's, copied from LiveSQLBench @ e15cd22
`evaluation/src/test_utils.py` (MIT, below; spec U9). Modified: `remove_round` no longer logs the
SQL it found a ROUND in (upstream's `logging.warning`, which would log the gold SQL, spec U7), and
`ex_base` is split into `results_match` (its comparison, here of fetched results) and `evaluate`
(the execution, as upstream `run_evaluation_phase` and `test_case_default` order it). Upstream logs
every query and result (`evaluation/src/db_utils.py:302-304`); nothing here prints or writes a SQL
statement, a result value or a driver message: the output is the reward and `diagnostics.json`,
which records which side failed and how, never what. The management helpers are copied from the
same commit's `evaluation/src/` (db_config.py, logger.py, db_utils.py, test_utils.py; their
section names the modifications).

    MIT License

    Copyright (c) 2024 bird_sql

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
"""

import contextlib
import io
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Protocol

REWARD_FILE = "reward.txt"
DIAGNOSTICS_FILE = "diagnostics.json"
# Where Harbor puts the task's tests and keeps the verifier's output, and where the agent writes
# its SQL (upstream template/documents/README_TASK.md:19-27).
PAYLOAD = Path("/tests/task_payload.json")
PREDICTION = Path("/app/pred.json")
VERIFIER_DIR = Path("/logs/verifier")
# Upstream db_utils.py: a 60 s statement timeout, at most 10,000 rows fetched per statement.
STATEMENT_TIMEOUT = "60s"
MAX_ROWS = 10000


@dataclass(frozen=True)
class Result:
    """A query's result: its column names and rows, as the database driver returned them."""

    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]


class ExecutionError(Exception):
    """A SQL statement failed or timed out; the message is the driver's."""


class SetupError(Exception):
    """The verifier's own database setup failed (no connection, no process database): no SQL ran,
    so no score (`main`); the message is the driver's."""


# Runs a list of statements on the task's database and returns the last one's result; raises
# ExecutionError. The evaluation script's real one connects with the verifier's credential.
Execute = Callable[[Sequence[str]], Result]


# --- upstream evaluation/src/test_utils.py (MIT, see the module docstring) ---


def remove_round_functions(sql_string: str) -> str:
    """
    Remove all ROUND() function calls from a SQL string, including nested ones.
    This regex properly handles nested functions with commas.
    """

    def find_matching_paren(text: str, start_pos: int) -> int:
        """Find the position of the matching closing parenthesis."""
        paren_count = 0
        for i in range(start_pos, len(text)):
            if text[i] == "(":
                paren_count += 1
            elif text[i] == ")":
                paren_count -= 1
                if paren_count == 0:
                    return i
        return -1

    def find_first_arg_end(text: str, start_pos: int) -> int:
        """Find the end of the first argument, accounting for nested parentheses."""
        paren_count = 0
        for i in range(start_pos, len(text)):
            if text[i] == "(":
                paren_count += 1
            elif text[i] == ")":
                if paren_count == 0:
                    return i  # End of ROUND function
                paren_count -= 1
            elif text[i] == "," and paren_count == 0:
                return i  # End of first argument
        return len(text)

    result = sql_string

    while True:
        # Find ROUND function (case insensitive)
        pattern = re.compile(r"ROUND\s*\(", re.IGNORECASE)
        match = pattern.search(result)

        if not match:
            break

        start_pos = match.start()
        open_paren_pos = match.end() - 1

        # Find the end of the first argument
        first_arg_end = find_first_arg_end(result, open_paren_pos + 1)

        # Find the matching closing parenthesis
        close_paren_pos = find_matching_paren(result, open_paren_pos)

        if close_paren_pos == -1:
            break  # Malformed SQL, can't find closing paren

        # Extract the first argument
        first_arg = result[open_paren_pos + 1 : first_arg_end].strip()

        # Replace ROUND(...) with just the first argument
        result = result[:start_pos] + first_arg + result[close_paren_pos + 1 :]

    return result


def remove_round(sql_list: Sequence[str]) -> list[str]:
    """
    Remove ROUND function calls while preserving the inner expression.
    For example:
    - ROUND(column, 2) -> column
    - ROUND(ROUND(price, 2), 1) -> ROUND(price, 2) -> price (handles nested ROUNDs)
    """
    # Modified: upstream logs each SQL still holding "ROUND" here; that would log the gold SQL.
    return [remove_round_functions(sql) for sql in sql_list]


def process_decimals_recursive(item: Any, decimal_places: int) -> Any:
    """
    Recursively process decimals in any data structure (list, dict, tuple).
    Returns a new structure with all decimals rounded to specified places.
    """
    quantizer = Decimal(1).scaleb(-decimal_places)

    if isinstance(item, Decimal):
        return float(item.quantize(quantizer, rounding=ROUND_HALF_UP))
    elif isinstance(item, float):
        return float(Decimal(str(item)).quantize(quantizer, rounding=ROUND_HALF_UP))
    elif isinstance(item, (list, tuple)):
        return type(item)(process_decimals_recursive(x, decimal_places) for x in item)  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
    elif isinstance(item, dict):
        return {k: process_decimals_recursive(v, decimal_places) for k, v in item.items()}  # pyright: ignore[reportUnknownVariableType]
    else:
        return item


def preprocess_results(
    results: Sequence[Sequence[Any]], decimal_places: int = 2
) -> list[tuple[Any, ...]]:
    """
    Process the result set:
    - Replace dates with normalized string: YYYY-MM-DD
    - Convert tuples to lists for JSON serializability
    - Convert any unhashable types (dicts, lists) to their string representation for comparison
    - Process decimals recursively in all nested structures
    """
    processed: list[tuple[Any, ...]] = []
    for result in results:
        processed_result: list[Any] = []
        for item in result:
            if isinstance(item, (date, datetime)):
                processed_result.append(item.strftime("%Y-%m-%d"))
            else:
                # Process decimals recursively first
                processed_item = process_decimals_recursive(item, decimal_places)
                if isinstance(processed_item, (dict, list)):
                    # Convert unhashable types to their string representation with sorted keys
                    processed_result.append(json.dumps(processed_item, sort_keys=True))
                else:
                    processed_result.append(processed_item)
        processed.append(tuple(processed_result))
    return processed


def remove_distinct(sql_list: Sequence[str]) -> list[str]:
    """
    Remove all occurrences of the DISTINCT keyword (in any case form)
    from a single list of SQL query strings, but preserve DISTINCT ON clauses.

    This function uses regex to:
    - Remove standalone DISTINCT keywords
    - Preserve DISTINCT ON (column_list) clauses
    - Handle case-insensitive matching
    """
    cleaned_queries: list[str] = []
    for query in sql_list:
        # Pattern to match DISTINCT but not DISTINCT ON
        # \b ensures word boundaries, so "DISTINCT" matches but "DISTINCTON" doesn't
        # (?![^()]*\bON\b) negative lookahead ensures we don't match if ON follows
        # This handles cases like "DISTINCT ON (col1, col2)" - we keep the whole thing
        pattern = r"\bDISTINCT\b(?![^()]*\bON\b)"
        cleaned_query = re.sub(pattern, "", query, flags=re.IGNORECASE)

        # Clean up any extra whitespace that might be left
        cleaned_query = re.sub(r"\s+", " ", cleaned_query).strip()
        cleaned_queries.append(cleaned_query)

    return cleaned_queries


def remove_comments(sql_list: Sequence[str]) -> list[str]:
    """
    Remove all SQL comments from each query string in the list.
    - Block comments: /* ... */
    - Line comments: -- ... (to end of line)
    Also collapses multiple blank lines into one, and strips leading/trailing whitespace.
    """
    cleaned: list[str] = []
    for sql in sql_list:
        # remove block comments
        no_block = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
        # remove line comments, keep newline
        no_line = re.sub(r"--.*?(\r\n|\r|\n)", r"\1", no_block)
        # collapse extra blank lines
        no_blank = re.sub(r"\n\s*\n+", "\n", no_line)
        cleaned.append(no_blank.strip())
    return cleaned


# --- end of the upstream code ---


# --- upstream evaluation/src/{db_config,logger,db_utils,test_utils}.py (MIT, see the module
# docstring), what a `Management` task's test cases call (evaluation.py `run_test_case`'s
# `global_env`), on psycopg2 as upstream. Modified: psycopg2 is imported inside each function
# (the host imports this file and the `main` image alone has psycopg2 2.9.9); the configuration
# is set without upstream's `set_global_db_config`, which prints every value, the password too;
# `NullLogger` and `PrintLogger` keep only what is called here; unused variables, commented-out
# code and the docstrings' argument lists are left out; type annotations added. ---

DEFAULT_MINCONN = 1
DEFAULT_MAXCONN = 5
GLOBAL_CONFIG: dict[str, Any] = {
    "host": "postgresql",
    "port": 5432,
    "user": "",
    "password": "",
    "minconn": DEFAULT_MINCONN,
    "maxconn": DEFAULT_MAXCONN,
}


def get_db_config() -> dict[str, Any]:
    return GLOBAL_CONFIG.copy()


class NullLogger:
    """A Logger implementation that does not output any logs"""

    def info(self, *args: Any, **kwargs: Any) -> None:
        pass

    def error(self, *args: Any, **kwargs: Any) -> None:
        pass

    def warning(self, *args: Any, **kwargs: Any) -> None:
        pass


class PrintLogger:
    """A Logger implementation that prints messages to stdout."""

    def info(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        print(f"[INFO] {msg}", *args, **kwargs)

    def error(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        print(f"[ERROR] {msg}", *args, **kwargs)

    def warning(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        print(f"[WARNING] {msg}", *args, **kwargs)


def log_section_header(section_title: str, logger: Any) -> None:
    separator = f"{'=' * 20} {section_title} {'=' * 20}"
    logger.info(f"\n\n{separator}\n")


def log_section_footer(logger: Any) -> None:
    separator = f"{'=' * 60}"
    logger.info(f"\n\n{separator}\n")


_postgresql_pools: dict[str, Any] = {}


def _get_or_init_pool(db_name: str) -> Any:
    """
    Returns a connection pool for the given database name, creating one if it does not exist.
    """
    from psycopg2.pool import SimpleConnectionPool

    if db_name not in _postgresql_pools:
        config = get_db_config().copy()
        config.update({"dbname": db_name})
        _postgresql_pools[db_name] = SimpleConnectionPool(
            config["minconn"],
            config["maxconn"],
            dbname=config["dbname"],
            user=config["user"],
            password=config["password"],
            host=config["host"],
            port=config["port"],
        )
    return _postgresql_pools[db_name]


def perform_query_on_postgresql_databases(query: str, db_name: str, conn: Any = None) -> Any:
    """
    Executes the given query on the specified database, returns (result, conn).
    Automatically commits if the query is recognized as a write operation.

    Returns:
        (result, conn):
            result: list of tuples, each tuple is a row of the result
            conn: the connection used to execute the query
    """
    import psycopg2

    MAX_ROWS = 10000
    pool = _get_or_init_pool(db_name)

    if conn is None:
        conn = pool.getconn()

    cursor = conn.cursor()
    cursor.execute("SET statement_timeout = '60s';")  # 60s query timeout

    try:
        cursor.execute(query)
        conn.commit()

        try:
            rows = cursor.fetchmany(MAX_ROWS + 1)
            if len(rows) > MAX_ROWS:
                rows = rows[:MAX_ROWS]
            result = rows
        except psycopg2.ProgrammingError:
            result = None
        return (result, conn)

    except Exception as e:
        conn.rollback()
        raise e
    finally:
        cursor.close()


def close_postgresql_connection(db_name: str, conn: Any) -> None:
    """
    Release a connection back to the pool when you are done with it.
    """
    if db_name in _postgresql_pools:
        pool = _postgresql_pools[db_name]
        pool.putconn(conn)


def close_postgresql_pool(db_name: str) -> None:
    """
    Close the pool for a specific db_name and remove its reference.
    """
    if db_name in _postgresql_pools:
        pool = _postgresql_pools.pop(db_name)
        pool.closeall()


def get_connection_for_phase(db_name: str, logger: Any) -> Any:
    """
    Acquire a new connection (borrowed from the connection pool) for a specific phase.
    """
    logger.info(f"Acquiring dedicated connection for phase on db: {db_name}")
    _result, conn = perform_query_on_postgresql_databases("SELECT 1", db_name, conn=None)
    return conn


def execute_queries(
    queries: Any, db_name: str, conn: Any, logger: Any = None, section_title: str = ""
) -> tuple[Any, bool, bool]:
    """
    Execute a list of queries using the SAME connection (conn).
    Returns (query_result, execution_error_flag, timeout_flag).
    Once the first error occurs, we break out and return immediately.
    """
    import psycopg2
    from psycopg2 import OperationalError

    if logger is None:
        logger = PrintLogger()

    log_section_header(section_title, logger)
    query_result = None
    execution_error = False
    timeout_error = False

    if isinstance(queries, str):
        queries = [queries]

    for i, query in enumerate(queries):
        try:
            logger.info(f"Executing query {i + 1}/{len(queries)}: {query}")
            query_result, conn = perform_query_on_postgresql_databases(query, db_name, conn=conn)
            logger.info(f"Query result: {query_result}")

        except psycopg2.errors.QueryCanceled as e:
            # Timeout error
            logger.error(f"Timeout error executing query {i + 1}: {e}")
            timeout_error = True
            break

        except OperationalError as e:
            # Operational errors (e.g., server not available, etc.)
            logger.error(f"OperationalError executing query {i + 1}: {e}")
            execution_error = True
            break

        except psycopg2.Error as e:
            # Other psycopg2 errors (e.g., syntax errors, constraint violations)
            logger.error(f"psycopg2 Error executing query {i + 1}: {e}")
            execution_error = True
            break

        except Exception as e:
            # Any other generic error
            logger.error(f"Generic error executing query {i + 1}: {e}")
            execution_error = True
            break

        finally:
            logger.info(f"[{section_title}] DB: {db_name}, conn info: {conn}")

        # If an error is flagged, don't continue subsequent queries
        if execution_error or timeout_error:
            break

    log_section_footer(logger)
    return query_result, execution_error, timeout_error


def check_sql_function_usage(sqls: Sequence[str], required_keywords: Sequence[str]) -> int:
    """
    Check if the list of predicted SQL queries uses all of the specified keywords or functions.
    Returns 1 if all required keywords appear; otherwise returns 0.
    """
    # Return 0 immediately if sqls is empty or None
    if not sqls:
        return 0

    # Combine all SQL queries into one string and convert to lowercase
    combined_sql = " ".join(sql.lower() for sql in sqls)

    # Check if all required keywords appear in combined_sql
    for kw in required_keywords:
        if kw.lower() not in combined_sql:
            return 0

    return 1


def ex_base(
    pred_sqls: Sequence[str],
    sol_sqls: Sequence[str],
    db_name: str,
    conn: Any,
    conditions: Mapping[str, Any] | None = None,
) -> int:
    """
    Compare result-sets of two lists of SQL queries:
    - Strip comments, DISTINCT, and ORDER BY
    - Execute
    - Normalize dates and optionally round decimals
    - Check equality (either ordered or unordered based on conditions)
    Return 1 on match, else 0.
    """
    if not pred_sqls or not sol_sqls:
        return 0

    # execute
    predicted_res, pred_err, pred_to = execute_queries(pred_sqls, db_name, conn, None, "")
    ground_res, gt_err, gt_to = execute_queries(sol_sqls, db_name, conn, None, "")
    if any([pred_err, pred_to, gt_err, gt_to]):
        return 0

    predicted_res = preprocess_results(predicted_res)
    ground_res = preprocess_results(ground_res)
    if not predicted_res or not ground_res:
        return 0

    # Check if we should compare with order
    if conditions is not None and conditions.get("order", False):
        # Compare as lists to preserve order
        return 1 if predicted_res == ground_res else 0
    else:
        # Default: compare as sets (order doesn't matter)
        return 1 if set(predicted_res) == set(ground_res) else 0


def performance_compare_by_qep(
    old_sqls: Sequence[str], sol_sqls: Sequence[str], db_name: str, conn: Any
) -> int:
    """
    Compare total plan cost of old_sqls vs. sol_sqls in one connection,
    by using transactions + ROLLBACK to ensure each group sees the same initial state.

    Returns 1 if sol_sqls total plan cost is lower, otherwise 0.
    """
    import psycopg2

    if not old_sqls or not sol_sqls:
        print("Either old_sqls or sol_sqls is empty. Returning 0.")
        return 0
    print(f"Old SQLs are {old_sqls}")
    print(f"New SQLs are {sol_sqls}")

    def measure_sqls_cost(sql_list: Sequence[str]) -> float:
        """
        Measure the sum of 'Total Cost' for each DML statement in sql_list
        via EXPLAIN (FORMAT JSON). Non-DML statements are just executed, but not included in the
        total cost.
        """
        total_cost = 0.0
        for sql in sql_list:
            upper_sql = sql.strip().upper()
            # We only measure DML cost for SELECT/INSERT/UPDATE/DELETE
            if not (
                upper_sql.startswith("SELECT")
                or upper_sql.startswith("INSERT")
                or upper_sql.startswith("UPDATE")
                or upper_sql.startswith("DELETE")
            ):
                print(f"[measure_sqls_cost] Skip EXPLAIN for non-DML: {sql}")
                try:
                    perform_query_on_postgresql_databases(sql, db_name, conn=conn)
                except Exception as exc:
                    print(f"[measure_sqls_cost] Error executing non-DML '{sql}': {exc}")
                continue

            explain_sql = f"EXPLAIN (FORMAT JSON) {sql}"
            try:
                result_rows, _ = perform_query_on_postgresql_databases(
                    explain_sql, db_name, conn=conn
                )
                if not result_rows:
                    print(f"[measure_sqls_cost] No result returned for EXPLAIN: {sql}")
                    continue

                explain_json = result_rows[0][0]
                if isinstance(explain_json, str):
                    explain_json = json.loads(explain_json)

                if isinstance(explain_json, list) and len(explain_json) > 0:  # pyright: ignore[reportUnknownArgumentType]
                    plan_info = explain_json[0].get("Plan", {})  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                    total_cost_part = plan_info.get("Total Cost", 0.0)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                else:
                    print(
                        f"[measure_sqls_cost] Unexpected EXPLAIN JSON format for {sql}, skip cost."
                    )
                    total_cost_part = 0.0

                total_cost += float(total_cost_part)  # pyright: ignore[reportUnknownArgumentType]

            except psycopg2.Error as e:
                print(f"[measure_sqls_cost] psycopg2 Error on SQL '{sql}': {e}")
            except Exception as e:
                print(f"[measure_sqls_cost] Unexpected error on SQL '{sql}': {e}")

        return total_cost

    # Measure cost for old_sqls
    try:
        perform_query_on_postgresql_databases("BEGIN", db_name, conn=conn)
        old_total_cost = measure_sqls_cost(old_sqls)
        print(f"Old SQLs total plan cost: {old_total_cost}")
    finally:
        perform_query_on_postgresql_databases("ROLLBACK", db_name, conn=conn)

    # Measure cost for sol_sqls
    try:
        perform_query_on_postgresql_databases("BEGIN", db_name, conn=conn)
        sol_total_cost = measure_sqls_cost(sol_sqls)
        print(f"Solution SQLs total plan cost: {sol_total_cost}")
    finally:
        perform_query_on_postgresql_databases("ROLLBACK", db_name, conn=conn)

    # Compare final costs
    print(f"[performance_compare_by_qep] Compare old({old_total_cost}) vs. sol({sol_total_cost})")
    return 1 if sol_total_cost < old_total_cost else 0


# --- end of the upstream psycopg2 code ---


# What upstream's test cases are given (evaluation.py:62-72, `pred_query_result` added per call).
TEST_CASE_HELPERS: dict[str, Any] = {
    "perform_query_on_postgresql_databases": perform_query_on_postgresql_databases,
    "execute_queries": execute_queries,
    "ex_base": ex_base,
    "performance_compare_by_qep": performance_compare_by_qep,
    "check_sql_function_usage": check_sql_function_usage,
    "remove_distinct": remove_distinct,
    "remove_comments": remove_comments,
    "remove_round": remove_round,
    "preprocess_results": preprocess_results,
}


def clean_sql(sqls: Sequence[str]) -> list[str]:
    """Upstream soft EX's cleaning of a SQL list, in its order (`evaluation/src/test_utils.py`
    `test_case_default`, :398-403): remove comments, then `DISTINCT` (keeping `DISTINCT ON`), then
    `ROUND(...)` (keeping its first argument, nested ones too)."""
    return remove_round(remove_distinct(remove_comments(sqls)))


def results_match(predicted: Result, gold: Result, conditions: Mapping[str, Any] | None) -> bool:
    """Upstream `ex_base`'s comparison (test_utils.py:276-285) of two fetched results: both
    go through `preprocess_results` (dates as `YYYY-MM-DD`, decimals and floats rounded half up
    to 2 places, dicts and lists as sorted-key JSON); an empty side does not match; rows compare
    as a list when `conditions["order"]` is true, otherwise as a set; column names are not
    compared."""
    predicted_res = preprocess_results(predicted.rows)
    ground_res = preprocess_results(gold.rows)
    if not predicted_res or not ground_res:
        return False
    if conditions is not None and conditions.get("order", False):
        return predicted_res == ground_res
    return set(predicted_res) == set(ground_res)


def statements(value: Any) -> list[str]:
    """A record's SQL field as a list of statements: upstream `split_field` takes a list or one
    string; an empty or missing field is no statement."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    return [str(s) for s in value if str(s).strip()]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


def write_output(out: Path, reward: int, diagnostics: Mapping[str, Any]) -> int:
    out.mkdir(parents=True, exist_ok=True)
    (out / REWARD_FILE).write_text(f"{reward}\n")
    (out / DIAGNOSTICS_FILE).write_text(json.dumps({"reward": reward, **diagnostics}, indent=2))
    return reward


def evaluate(
    payload: Mapping[str, Any], predicted_sql: Sequence[str], execute: Execute, out: Path
) -> int:
    """Score one `Query` task (the evaluation script's entry): run `payload`'s `preprocess_sql`,
    then the predicted and the gold SQL (`payload["sol_sql"]`), both through `clean_sql`, and
    compare with `results_match` under `payload["conditions"]`. An `ExecutionError` on either side
    scores 0. Writes the reward (`1` or `0`) to `out/reward.txt` and returns it.

    As upstream orders it (`evaluation/src/evaluation.py` `run_evaluation_phase`, then
    `test_case_default`): the predicted SQL first runs as given, and an error there scores 0
    before the cleaned lists run. A payload without `sol_sql` (the answers are not in hand, ticket
    128) scores 0 without running anything, and its diagnostics say there is no gold answer: that
    0 is no score. No predicted SQL also scores 0 without running anything (upstream: a
    `pred.json` without a non-empty `predicted_sql` list).

    Whatever it writes under `out`, prints or logs is the reward and diagnostics without the
    answer: `out/diagnostics.json` names the outcome and, on an error, which side failed and the
    error's class, never a SQL statement, a result value or the driver's message (spec U7).
    """
    gold_sql = statements(payload.get("sol_sql"))
    if not gold_sql:
        return write_output(out, 0, {"gold_answer": "missing", "outcome": "no_gold_answer"})
    found: dict[str, Any] = {"gold_answer": "present"}
    if not predicted_sql:
        return write_output(out, 0, found | {"outcome": "no_prediction"})
    # Upstream `run_preprocessing` ignores the flags its `execute_queries` returns: a failed
    # preprocess statement is noted and the evaluation goes on.
    if preprocess := statements(payload.get("preprocess_sql")):
        try:
            execute(preprocess)
        except ExecutionError as exc:
            found["preprocess_error"] = kind(exc)
    try:
        execute(list(predicted_sql))
    except ExecutionError as exc:
        return write_output(out, 0, found | {"outcome": "predicted_error", "error": kind(exc)})
    results: dict[str, Result] = {}
    for side, sqls in (("predicted", clean_sql(predicted_sql)), ("gold", clean_sql(gold_sql))):
        try:
            results[side] = execute(sqls)
        except ExecutionError as exc:
            return write_output(out, 0, found | {"outcome": f"{side}_error", "error": kind(exc)})
    try:
        matched = results_match(results["predicted"], results["gold"], payload.get("conditions"))
    except Exception as exc:
        # Upstream `run_test_case` catches any exception of the test case and scores it failed:
        # a value `preprocess_results` cannot take (a list of dates, an infinite float) is a 0,
        # not the verifier's own failure (ticket 136 parity).
        return write_output(out, 0, found | {"outcome": "compare_error", "error": kind(exc)})
    found["predicted_rows"] = len(results["predicted"].rows)
    return write_output(out, int(matched), found | {"outcome": "match" if matched else "mismatch"})


@dataclass(frozen=True)
class Ran:
    """What running a SQL list did, as upstream `execute_queries` tells it, with the error's
    class and SQLSTATE (never its message): the last statement's rows, or the first failure
    (an execution error, or a timeout: `QueryCanceled`), after which nothing more ran."""

    rows: Any
    error: str | None = None
    sqlstate: str | None = None


class ManagementSession(Protocol):
    """A `Management` task's database session: `open` makes the process database (`SetupError`
    when it cannot); `execute` runs statements on `conn` as upstream does; `db_name` and `conn`
    are what the test cases get, `helpers()` upstream's functions they call (evaluation.py
    `run_test_case`'s `global_env`). `PostgresManagement` is the real one."""

    db_name: str
    conn: Any

    def open(self) -> None: ...

    def execute(self, sqls: Sequence[str]) -> Ran: ...

    def helpers(self) -> dict[str, Any]: ...


def sql_list(value: Any) -> list[str]:
    """Upstream `split_field` (evaluation/src/utils.py): a list as it is, one string as a list."""
    if not value:
        return []
    return [value] if isinstance(value, str) else list(value)


def run_test_case(
    test_code: str,
    session: ManagementSession,
    result: Any,
    pred_sqls: Sequence[str],
    sol_sqls: Sequence[str],
) -> str | None:
    """One test case as upstream `run_test_case` runs it (evaluation.py:56-116): the code after
    `from datetime import date`, then a call of its `test_case`, executed with upstream's helpers
    and `pred_query_result` as the globals and the connection, the SQL lists, the database name
    and no kwargs (a `Management` task's) as the locals, in two dicts as upstream keeps them.
    None when it passed, else the class of what it raised; its stdout and stderr are dropped
    (upstream logs them; they may hold the answer)."""
    code = "from datetime import date\n" + test_code
    code += "\n__test_case_result__ = test_case(pred_sqls, sol_sqls, db_name, conn, **kwargs)"
    global_env = session.helpers() | {"pred_query_result": result}
    local_env = {
        "conn": session.conn,
        "pred_sqls": list(pred_sqls),
        "sol_sqls": list(sol_sqls),
        "db_name": session.db_name,
        "kwargs": {},
    }
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            exec(code, global_env, local_env)
    except Exception as exc:
        return type(exc).__name__
    return None


def evaluate_management(
    payload: Mapping[str, Any],
    predicted_sql: Sequence[str],
    session: ManagementSession,
    out: Path,
) -> int:
    """Score one `Management` task as upstream (LiveSQLBench-CLI template/tests/evaluator.py and
    evaluation/src/evaluation.py `run_evaluation_phase`): run `payload`'s `preprocess_sql` (its
    failure noted, the evaluation going on), then the predicted statements, an error or a timeout
    there scoring 0; then each of `payload["test_cases"]` (`run_test_case`): 1 when all pass.
    With no test case, a prediction that ran scores 1 (upstream's `and test_cases`). As
    `evaluate`: a payload without `sol_sql` scores 0 and runs nothing (no gold answer), so does
    no prediction. Writes the reward to `out/reward.txt` and returns it; the diagnostics name the
    outcome, the test cases' count and which failed with what class, never a SQL statement, a
    test case's text or output, or a driver message."""
    sol_sqls = sql_list(payload.get("sol_sql"))
    if not statements(sol_sqls):
        return write_output(out, 0, {"gold_answer": "missing", "outcome": "no_gold_answer"})
    found: dict[str, Any] = {"gold_answer": "present"}
    if not predicted_sql:
        return write_output(out, 0, found | {"outcome": "no_prediction"})
    session.open()
    if preprocess := sql_list(payload.get("preprocess_sql")):
        ran = session.execute(preprocess)
        if ran.error is not None:
            found["preprocess_error"] = ran.error
    ran = session.execute(list(predicted_sql))
    if ran.error is not None:
        failed = {"outcome": "predicted_error", "error": ran.error}
        if ran.sqlstate:
            failed["sqlstate"] = ran.sqlstate
        return write_output(out, 0, found | failed)
    test_cases = [str(t) for t in sql_list(payload.get("test_cases"))]
    found["test_cases"] = len(test_cases)
    if not test_cases:
        return write_output(out, 1, found | {"outcome": "executed"})
    failures: list[dict[str, Any]] = []
    for number, test_code in enumerate(test_cases, start=1):
        error = run_test_case(test_code, session, ran.rows, predicted_sql, sol_sqls)
        if error is not None:
            failures.append({"test": number, "error": error})
    found["tests_passed"] = len(test_cases) - len(failures)
    if not failures:
        return write_output(out, 1, found | {"outcome": "passed"})
    asserted = all(f["error"] == "AssertionError" for f in failures)
    outcome = "test_failed" if asserted else "test_error"
    return write_output(out, 0, found | {"outcome": outcome, "failed_tests": failures})


def kind(exc: BaseException) -> str:
    """An error's class, and the driver's class beneath an ExecutionError or SetupError: never
    its message."""
    cause = exc.__cause__
    return type(cause).__name__ if cause is not None else type(exc).__name__


# --- the script: Harbor's verifier runs it in the task's separate verifier environment ---


def read_prediction(path: Path) -> tuple[str, list[str]]:
    """The agent's SQL from `pred.json` (`{"instance_id", "predicted_sql": [...]}`) and its state:
    `missing`; `ok`; `repaired` (not JSON as written, but JSON after upstream's repair: evaluator.py
    reads `json.loads(repair_json(pred_text))`, json-repair 0.58.5 as its requirements.txt pins);
    or `unparsable` (not JSON even repaired, or no non-empty `predicted_sql` list of strings, where
    upstream also scores 0, or fails on a non-object)."""
    if not path.is_file():
        return "missing", []
    text = path.read_text(encoding="utf-8", errors="replace")
    state = "ok"
    try:
        data = json.loads(text)
    except ValueError:
        from json_repair import repair_json  # in the task's `main` image, pinned (Dockerfile.main)

        state = "repaired"
        try:
            data = json.loads(repair_json(text))  # pyright: ignore[reportArgumentType]
        except ValueError:
            return "unparsable", []
    sqls = data.get("predicted_sql") if isinstance(data, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(sqls, list) or not sqls or not all(isinstance(s, str) for s in sqls):  # pyright: ignore[reportUnknownVariableType]
        return "unparsable", []
    return state, [str(s) for s in sqls]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


def last_result(cur: Any) -> Result:
    """The rows of the last statement a cursor ran, at most MAX_ROWS. An entry of a SQL list may
    hold several statements; psycopg 3 starts at the first one's result, where upstream's psycopg2
    keeps the last, so the cursor moves on to its last result set first."""
    while cur.nextset():
        pass
    if cur.description is None:
        return Result(columns=(), rows=())
    columns = tuple(str(c.name) for c in cur.description)
    return Result(columns=columns, rows=tuple(cur.fetchmany(MAX_ROWS)))


class PostgresExecute:
    """The real `Execute`: on first use, a fresh `<db>_process_1` cloned from the image's
    `<db>_template` with the verifier's (write) role, as upstream `template/tests/evaluator.py`
    makes one; each statement runs there under a 60 s timeout and is committed, and the last
    statement's rows are returned, at most 10,000 (upstream db_utils.py). `close` drops it."""

    def __init__(self, database: str, env: Mapping[str, str]) -> None:
        self.base = database
        self.process = f"{database}_process_1"
        self.settings = {
            "host": env.get("PGHOST", "postgresql"),
            "port": env.get("PGPORT", "5432"),
            "user": env.get("PGUSER", ""),
            "password": env.get("PGPASSWORD", ""),
            "connect_timeout": 10,
        }
        self.conn: Any = None

    def _admin(self, *statements: tuple[str, str]) -> None:
        import psycopg
        from psycopg import sql

        with psycopg.connect(dbname="postgres", autocommit=True, **self.settings) as admin:  # pyright: ignore[reportArgumentType]
            for template, name in statements:
                admin.execute(sql.SQL(template).format(sql.Identifier(name)))  # pyright: ignore[reportArgumentType]

    def _connect(self) -> Any:
        import psycopg
        from psycopg import sql

        terminate = (
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = {} AND pid <> pg_backend_pid()"
        )
        with psycopg.connect(dbname="postgres", autocommit=True, **self.settings) as admin:  # pyright: ignore[reportArgumentType]
            admin.execute(sql.SQL(terminate).format(sql.Literal(self.process)))
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(self.process))
            )
            admin.execute(
                sql.SQL("CREATE DATABASE {} WITH TEMPLATE {}").format(
                    sql.Identifier(self.process), sql.Identifier(f"{self.base}_template")
                )
            )
        return psycopg.connect(dbname=self.process, **self.settings)  # pyright: ignore[reportArgumentType]

    def __call__(self, sqls: Sequence[str]) -> Result:
        import psycopg

        try:
            if self.conn is None:
                try:
                    self.conn = self._connect()
                except psycopg.Error as exc:
                    raise SetupError(str(exc)) from exc
            result = Result(columns=(), rows=())
            for query in sqls:
                with self.conn.cursor() as cur:
                    cur.execute(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'")
                    try:
                        cur.execute(query)  # pyright: ignore[reportArgumentType]
                    except psycopg.Error:
                        self.conn.rollback()
                        raise
                    self.conn.commit()
                    result = last_result(cur)
            return result
        except SetupError:
            raise
        except Exception as exc:
            # Upstream `execute_queries` counts any exception of a statement as an execution
            # error, not only the driver's (ticket 136 parity).
            raise ExecutionError(str(exc)) from exc

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None
            self._admin(("DROP DATABASE IF EXISTS {}", self.process))


class PostgresManagement:
    """The real `ManagementSession`: `open` makes a fresh `<db>_process_1` from `<db>_template`
    as `PostgresExecute` does, then borrows a psycopg2 connection to it from upstream's pool
    (`get_connection_for_phase`), with the verifier's (write) role; statements run through
    upstream's `perform_query_on_postgresql_databases` (60 s timeout, a commit after each), and
    an error is classed as upstream's `execute_queries` classes it. `close` returns the
    connection, closes the pool and drops the database."""

    def __init__(self, database: str, env: Mapping[str, str]) -> None:
        self.clone = PostgresExecute(database, env)
        self.db_name = self.clone.process
        self.settings = env
        self.conn: Any = None
        self.created = False

    def open(self) -> None:
        GLOBAL_CONFIG.update(
            host=self.settings.get("PGHOST", "postgresql"),
            port=int(self.settings.get("PGPORT", "5432")),
            user=self.settings.get("PGUSER", ""),
            password=self.settings.get("PGPASSWORD", ""),
        )
        try:
            import psycopg

            # Before the clone: a clone made but not reached is still dropped by `close`.
            self.created = True
            try:
                self.clone._connect().close()  # pyright: ignore[reportPrivateUsage]
            except psycopg.Error as exc:
                raise SetupError(str(exc)) from exc
            self.conn = get_connection_for_phase(self.db_name, NullLogger())
        except SetupError:
            raise
        except Exception as exc:
            raise SetupError(str(exc)) from exc

    def execute(self, sqls: Sequence[str]) -> Ran:
        """Upstream `execute_queries` on the session's connection, the first failure's class and
        SQLSTATE kept (a timeout is `QueryCanceled`, SQLSTATE 57014)."""
        rows: Any = None
        for query in sqls:
            try:
                rows, self.conn = perform_query_on_postgresql_databases(
                    query, self.db_name, conn=self.conn
                )
            except Exception as exc:
                return Ran(
                    rows=None,
                    error=type(exc).__name__,
                    sqlstate=getattr(exc, "pgcode", None),
                )
        return Ran(rows=rows)

    def helpers(self) -> dict[str, Any]:
        return dict(TEST_CASE_HELPERS)

    def close(self) -> None:
        # As upstream evaluator.py's cleanup: each step on its own, a failure leaving the rest.
        if self.conn is not None:
            with contextlib.suppress(Exception):
                close_postgresql_connection(self.db_name, self.conn)
            self.conn = None
        with contextlib.suppress(Exception):
            close_postgresql_pool(self.db_name)
        if self.created:
            self.created = False
            self.clone._admin(("DROP DATABASE IF EXISTS {}", self.db_name))  # pyright: ignore[reportPrivateUsage]


def main(
    payload_path: Path = PAYLOAD, prediction: Path = PREDICTION, out: Path = VERIFIER_DIR
) -> int:
    """Score the task and write the reward and diagnostics to `out`; the diagnostics add the
    state of `pred.json`. A failure of the script itself or of its database setup (`SetupError`:
    no connection, no process database) is no score: it writes the diagnostics, recorded by the
    error's class only, and no reward, so Harbor records `RewardFileNotFoundError` and the trial
    has no reward (`ablate`'s smoke stops on it) instead of a 0 that reads as the agent's; by
    the `verifier_error` outcome a report counts it as infrastructure and `ablate` reruns it
    (evals.report `verifier_failed`, ticket 136). Neither the output nor Harbor's copy of it
    carries a SQL statement or a value."""
    state = "missing"
    category: Any = None
    try:
        payload = json.loads(payload_path.read_text(encoding="utf-8"))
        category = payload.get("category")
        state, predicted = read_prediction(prediction)
        database = str(payload["selected_database"])
        session: PostgresExecute | PostgresManagement
        if category == "Management":
            session = PostgresManagement(database, os.environ)
        else:
            session = PostgresExecute(database, os.environ)
        try:
            if isinstance(session, PostgresManagement):
                reward = evaluate_management(payload, predicted, session, out)
            else:
                reward = evaluate(payload, predicted, session, out)
        finally:
            # As upstream evaluator.py's cleanup: a failed drop leaves the reward as it is.
            with contextlib.suppress(Exception):
                session.close()
    except Exception as exc:
        reward = None
        out.mkdir(parents=True, exist_ok=True)
        (out / REWARD_FILE).unlink(missing_ok=True)
        failed: dict[str, Any] = {"reward": None, "outcome": "verifier_error", "error": kind(exc)}
        if isinstance(exc, SetupError):
            # No database setup: the parity check tells it from the script's own failure.
            failed["setup_error"] = True
        (out / DIAGNOSTICS_FILE).write_text(json.dumps(failed))
    path = out / DIAGNOSTICS_FILE
    diagnostics = json.loads(path.read_text()) | {"pred_json": state}
    if isinstance(category, str):
        # A public field (no answer), for reports by category (evals.report, ticket 168).
        diagnostics["category"] = category
    path.write_text(json.dumps(diagnostics, indent=2))
    print(f"reward {reward} ({diagnostics.get('outcome')}, pred.json {state})")
    return 0 if reward is not None else 1


if __name__ == "__main__":
    sys.exit(main())
