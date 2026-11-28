"""classify_text (ticket 70; its unresolved answer, resume_from and text columns, ticket 106): the
product server's tool and its label tables, the DAB server's tool, and how its model calls count
toward the run's spend. The model is `fake_model`'s local stand-in."""

import contextlib
import csv
import dataclasses
import itertools
import json
import os
import re
import shutil
import sqlite3
import sys
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fake_model import FakeModel, by_fixture, fixture_rows, serve
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from test_agent_outcomes import TOOL_RESULT, call, result, run_with
from test_dab import call_local, dab_server, local_dab, logged_calls, make_dab

from data_agent import agent, classify
from data_agent.config import load_effective_config
from data_agent.gateway import DuckDBGateway, QueryResult
from data_agent.mcp_server import build_server
from data_agent.run_config import load_config
from data_agent.tool_spend import LEDGER_ENV, Ledger, RunState, ToolTokens
from evals import dab, spend

CATEGORIES = ["weather", "sport", "cooking", "music"]
API_KEY = "sk-classify-secret-4471"
MODEL = "deepseek-flash"
FLASH = agent.PRICES[MODEL]
# One fake call (fake_model.USAGE) at deepseek-flash's prices.
CALL_USD = (1000 * FLASH.input + 200 * FLASH.cached_input + 50 * FLASH.output) / 1e6
ARTICLES = "SELECT id, body, year FROM articles"


def make_ledger(tmp_path: Path, budget: float = 1.0, spent: float = 0.0) -> Ledger:
    directory = tmp_path / "spend"
    directory.mkdir()
    ledger = Ledger(directory)
    ledger.publish(RunState(budget, spent, FLASH.input, FLASH.cached_input, FLASH.output))
    return ledger


def model_env(model: FakeModel, ledger: Ledger | None) -> dict[str, str]:
    """What the run gives the tool server (agent.build_options)."""
    env = {
        "DATA_AGENT_BASE_URL": model.url,
        "DATA_AGENT_API_KEY": API_KEY,
        "DATA_AGENT_MODEL": MODEL,
    }
    return env | ({LEDGER_ENV: str(ledger.directory)} if ledger else {})


@pytest.fixture
def articles_db(tmp_path: Path) -> Path:
    db = tmp_path / "articles.duckdb"
    con = duckdb.connect(str(db))
    try:
        con.execute("CREATE TABLE articles (id INTEGER, body VARCHAR, year INTEGER)")
        con.executemany(
            "INSERT INTO articles VALUES (?, ?, ?)",
            [(i, text, 2020 + i % 3) for i, text, _ in fixture_rows()],
        )
    finally:
        con.close()
    return db


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "ws"
    path.mkdir()
    return path


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[FakeModel]:
    """The fake model labelling the samples with their own categories, set up for the server."""
    with serve(FakeModel(by_fixture)) as model:
        for name, value in model_env(model, make_ledger(tmp_path)).items():
            monkeypatch.setenv(name, value)
        yield model


def product_server(db: Path, workspace: Path, config: str = "baseline") -> MCPServer:
    return build_server(DuckDBGateway(db), load_config(config), workspace=workspace)


async def call_tool(server: MCPServer, tool: str, arguments: dict[str, Any]) -> CallToolResult:
    """The tool's result; a tool error comes back as an error result, as over stdio."""
    try:
        outcome = await server.call_tool(tool, arguments)
    except ToolError as exc:
        return CallToolResult(content=[TextContent(type="text", text=str(exc))], is_error=True)
    assert isinstance(outcome, CallToolResult)
    return outcome


def text_of(outcome: CallToolResult) -> str:
    return "\n".join(item.text for item in outcome.content if isinstance(item, TextContent))


def classify_args(sql: str = ARTICLES, **overrides: Any) -> dict[str, Any]:
    return {
        "sql": sql,
        "key_column": "id",
        "text_column": "body",
        "categories": CATEGORIES,
    } | overrides


# --- the product server ------------------------------------------------------------------------


async def test_rows_are_counted_per_category_and_kept_for_later_sql(
    fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    server = product_server(articles_db, workspace)
    outcome = await call_tool(server, "classify_text", classify_args())
    text = text_of(outcome)
    assert not outcome.is_error, text
    assert "20 rows fetched; 20 labeled with a category." in text
    for category in CATEGORIES:
        assert f"  {category}: 5" in text
    assert "Rows without a category" not in text
    # 20 rows are one batch, sent at temperature 0 with the run's key as a bearer token.
    [request] = fake.requests
    assert request["path"] == "/anthropic/v1/messages"
    assert request["body"]["temperature"] == 0
    assert request["body"]["model"] == MODEL
    assert request["headers"]["Authorization"] == f"Bearer {API_KEY}"

    # Later SQL reads the label table, with the query's other columns kept.
    later = await call_tool(
        server,
        "query_labels",
        {"sql": "SELECT year, label, count(*) AS n FROM labels_1 GROUP BY ALL ORDER BY ALL"},
    )
    assert not later.is_error, text_of(later)
    expected: dict[tuple[int, str], int] = {}
    for i, _, category in fixture_rows():
        expected[(2020 + i % 3, category)] = expected.get((2020 + i % 3, category), 0) + 1
    lines = text_of(later).splitlines()[2:-1]
    assert lines == [f"{y} | {c} | {n}" for (y, c), n in sorted(expected.items())]
    # And the file in the workspace: every row's key and label.
    with (workspace / "data_agent_labels" / "labels_1.csv").open(newline="") as f:
        stored = list(csv.DictReader(f))
    assert list(stored[0]) == ["id", "year", "label", "outcome", "model_label"]
    assert {int(r["id"]): r["label"] for r in stored} == {i: c for i, _, c in fixture_rows()}
    assert {r["outcome"] for r in stored} == {"labeled"}


async def test_rows_past_the_gateway_cap_come_in_pages(
    monkeypatch: pytest.MonkeyPatch, fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    monkeypatch.setattr(classify, "MAX_ROWS", 6)
    monkeypatch.setattr(classify, "BATCH_ROWS", 7)
    server = product_server(articles_db, workspace)
    outcome = await call_tool(server, "classify_text", classify_args())
    assert "20 rows fetched; 20 labeled with a category." in text_of(outcome)
    assert len(fake.requests) == 3
    sent = [text for request in fake.requests for text in fake.texts(request)]
    assert sorted(sent) == sorted(text for _, text, _ in fixture_rows())


async def test_too_many_rows_is_an_error_before_any_model_call(
    monkeypatch: pytest.MonkeyPatch, fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    monkeypatch.setattr(classify, "ROW_LIMIT", 19)
    server = product_server(articles_db, workspace)
    outcome = await call_tool(server, "classify_text", classify_args())
    assert outcome.is_error
    assert "the query returns 20 rows; classify_text classifies at most 19 rows" in text_of(outcome)
    assert fake.requests == []
    assert not (workspace / "data_agent_labels").exists()


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (classify_args(key_column="year"), "key_column 'year' must identify each row"),
        (classify_args(text_column="missing"), "no column 'missing'"),
        (classify_args(categories=[]), "non-empty list"),
        (classify_args(categories=["a", "a "]), "must not repeat"),
        (classify_args("SELECT id, body, 1 AS label FROM articles"), "rename the query's column"),
    ],
)
async def test_bad_requests_fail_before_any_model_call(
    args: dict[str, Any], error: str, fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    outcome = await call_tool(product_server(articles_db, workspace), "classify_text", args)
    assert outcome.is_error
    assert error in text_of(outcome)
    assert fake.requests == []


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM articles",
        "SELECT id, body FROM articles; DROP TABLE articles",
        "SELECT 1 AS id, content AS body FROM read_text('/etc/hosts')",
    ],
)
async def test_the_gateway_blocks_writes_and_file_reads(
    sql: str, fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    outcome = await call_tool(
        product_server(articles_db, workspace), "classify_text", classify_args(sql)
    )
    assert outcome.is_error
    assert "blocked by the read-only gateway" in text_of(outcome)
    assert fake.requests == []
    con = duckdb.connect(str(articles_db), read_only=True)
    try:
        assert con.execute("SELECT count(*) FROM articles").fetchone() == (20,)
    finally:
        con.close()


async def test_labels_outside_the_categories_and_failed_calls_count_in_no_category(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    monkeypatch.setattr(classify, "BATCH_ROWS", 1)

    def label(text: str) -> str | None:
        if "cello" in text:
            # Not a category, and quoting the key (the model never sees it; masked all the same).
            return f"chamber music {API_KEY}"
        if "fog" in text:
            return None  # left out of the reply
        return by_fixture(text)

    model = FakeModel(label, fail=lambda texts: any("record" in t for t in texts))
    sql = f"{ARTICLES} UNION ALL SELECT 99, NULL, 2020"
    with serve(model):
        for name, value in model_env(model, make_ledger(tmp_path)).items():
            monkeypatch.setenv(name, value)
        server = product_server(articles_db, workspace)
        outcome = await call_tool(server, "classify_text", classify_args(sql))
        table = await call_tool(
            server,
            "query_labels",
            {
                "sql": "SELECT id, label, outcome, model_label FROM labels_1 WHERE label IS NULL "
                "ORDER BY id"
            },
        )
    text = text_of(outcome)
    assert not outcome.is_error, text
    assert "21 rows fetched; 17 labeled with a category." in text
    assert "  weather: 4" in text and "  sport: 4" in text
    assert "  cooking: 5" in text and "  music: 4" in text
    assert "  outside_categories: 1 " in text
    assert "  no_label: 1 " in text
    assert "  failed: 1 " in text
    assert "  empty_text: 1 " in text
    assert "Labels outside the categories: 'chamber music [REDACTED]' x1" in text
    # The failed call's error is reported, the key it quoted masked.
    assert "fake failure for Bearer [REDACTED]" in text
    assert API_KEY not in text
    # 20 calls: the empty text was not sent.
    assert len(model.requests) == 20
    assert API_KEY not in (workspace / "data_agent_labels" / "labels_1.csv").read_text()
    assert text_of(table).splitlines()[2:-1] == [
        "4 | None | outside_categories | chamber music [REDACTED]",
        "6 | None | failed | None",
        "9 | None | no_label | None",
        "99 | None | empty_text | None",
    ]


async def classify_with(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db: Path, workspace: Path
) -> str:
    """The product server's classify_text reply for the articles, with `model` as the endpoint."""
    with serve(model):
        for name, value in model_env(model, make_ledger(tmp_path)).items():
            monkeypatch.setenv(name, value)
        outcome = await call_tool(product_server(db, workspace), "classify_text", classify_args())
    text = text_of(outcome)
    assert not outcome.is_error, text
    return text


async def test_every_batch_asks_for_no_thinking_at_temperature_0(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    monkeypatch.setattr(classify, "BATCH_ROWS", 7)
    model = FakeModel(by_fixture)
    text = await classify_with(model, monkeypatch, tmp_path, articles_db, workspace)
    assert "20 rows fetched; 20 labeled with a category." in text
    assert len(model.requests) == 3
    for request in model.requests:
        assert request["body"]["thinking"] == {"type": "disabled"}
        assert request["body"]["temperature"] == 0


async def test_a_reply_cut_at_the_output_limit_is_reported_as_cut(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    # The output limit reached inside the JSON: no closing brace, nothing readable.
    model = FakeModel(
        by_fixture, rewrite=lambda text: text[: len(text) // 2], stop_reason="max_tokens"
    )
    text = await classify_with(model, monkeypatch, tmp_path, articles_db, workspace)
    assert "20 rows fetched; 0 labeled with a category." in text
    assert "  failed: 20 " in text
    assert f"cut off at the output limit ({classify.MAX_OUTPUT_TOKENS} tokens)" in text
    assert "has no JSON object" not in text
    rows = list(csv.DictReader((workspace / "data_agent_labels" / "labels_1.csv").open()))
    assert {r["outcome"] for r in rows} == {"failed"}


async def test_a_reply_without_json_that_was_not_cut_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    model = FakeModel(by_fixture, rewrite=lambda text: "I cannot classify these.")
    text = await classify_with(model, monkeypatch, tmp_path, articles_db, workspace)
    assert "  failed: 20 " in text
    assert "unreadable reply: the reply has no JSON object" in text
    assert "output limit" not in text


async def test_only_the_text_block_is_read_when_the_endpoint_thinks_anyway(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    # The thinking holds a JSON object of its own, with labels the text block does not give.
    model = FakeModel(by_fixture, thinking='Maybe {"1": "music", "2": "music"}? Check again.')
    text = await classify_with(model, monkeypatch, tmp_path, articles_db, workspace)
    assert "20 rows fetched; 20 labeled with a category." in text
    for category in CATEGORIES:
        assert f"  {category}: 5" in text


async def test_the_budget_stops_the_classification_and_keeps_what_is_done(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    monkeypatch.setattr(classify, "BATCH_ROWS", 5)
    monkeypatch.setattr(classify, "MAX_CONCURRENT_BATCHES", 1)
    # The run has spent half a call already: after one call it is under the budget, after two
    # over it.
    ledger = make_ledger(tmp_path, budget=2 * CALL_USD, spent=0.5 * CALL_USD)
    with serve(FakeModel(by_fixture)) as model:
        for name, value in model_env(model, ledger).items():
            monkeypatch.setenv(name, value)
        server = product_server(articles_db, workspace)
        outcome = await call_tool(server, "classify_text", classify_args())
        kept = await call_tool(
            server, "query_labels", {"sql": "SELECT count(*) AS n FROM labels_1"}
        )
    text = text_of(outcome)
    assert len(model.requests) == 2
    assert "20 rows fetched; 10 labeled with a category." in text
    assert "  not classified: 10 (the run's budget of $" in text
    assert text_of(kept).splitlines()[2] == "10"
    assert ledger.tool_tokens() == ToolTokens(2000, 400, 100)
    # The run's spend, read after the last batch, has passed the budget.
    spent, budget = run_spend(text)
    assert budget == 2 * CALL_USD
    assert spent >= budget


RUN_SPEND = re.compile(
    r"^Run spend so far: \$(\d+\.\d{4}) of the run's \$(\S+) budget \(US dollars at this run's "
    r"model prices, this tool's calls included\)\. The run ends with no answer once its spend "
    r"passes the budget\.$"
)


def run_spend(text: str) -> tuple[float, float]:
    """The reply's last line: the run's spend so far and its budget."""
    match = RUN_SPEND.match(text.splitlines()[-1])
    assert match, text.splitlines()[-1]
    return float(match[1]), float(match[2])


async def test_the_reply_ends_with_the_runs_spend_and_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    ledger = make_ledger(tmp_path, budget=1.0, spent=0.25)
    with serve(FakeModel(by_fixture)) as model:
        for name, value in model_env(model, ledger).items():
            monkeypatch.setenv(name, value)
        server = product_server(articles_db, workspace)
        first = text_of(await call_tool(server, "classify_text", classify_args()))
        second = text_of(await call_tool(server, "classify_text", classify_args()))
    assert len(model.requests) == 2  # one batch per call
    assert run_spend(first) == (round(0.25 + CALL_USD, 4), 1.0)
    # The second call's spend includes the first's.
    assert run_spend(second) == (round(0.25 + 2 * CALL_USD, 4), 1.0)


NO_ANSWER = "Once the spend passes the budget the run ends at once with no answer"


async def test_the_product_description_states_the_ledgers_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    monkeypatch.setenv(LEDGER_ENV, str(make_ledger(tmp_path, budget=0.75).directory))
    tools = {tool.name: tool for tool in await product_server(articles_db, workspace).list_tools()}
    description = tools["classify_text"].description or ""
    assert "this run's budget of $0.75 (US dollars at this run's model prices)" in description
    assert NO_ANSWER in description


async def test_without_a_ledger_the_tool_is_served_without_a_budget(
    monkeypatch: pytest.MonkeyPatch, articles_db: Path, workspace: Path
) -> None:
    monkeypatch.delenv(LEDGER_ENV, raising=False)
    tools = {tool.name: tool for tool in await product_server(articles_db, workspace).list_tools()}
    description = tools["classify_text"].description or ""
    assert "budget of $" not in description
    assert NO_ANSWER not in description


async def test_concurrent_batches_keep_to_the_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    """Ten batches fit eight at a time, but the budget holds two and a half calls: the first call
    runs alone to learn a call's cost, then each running batch reserves that much."""
    monkeypatch.setattr(classify, "BATCH_ROWS", 2)
    ledger = make_ledger(tmp_path, budget=2.5 * CALL_USD)
    with serve(FakeModel(by_fixture)) as model:
        for name, value in model_env(model, ledger).items():
            monkeypatch.setenv(name, value)
        outcome = await call_tool(
            product_server(articles_db, workspace), "classify_text", classify_args()
        )
    assert 2 <= len(model.requests) <= 3, text_of(outcome)
    state = ledger.run_state()
    assert state is not None
    assert ledger.spent_usd(state) <= state.budget_usd + CALL_USD


async def test_an_empty_result_classifies_nothing(
    fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    server = product_server(articles_db, workspace)
    outcome = await call_tool(server, "classify_text", classify_args(f"{ARTICLES} WHERE id < 0"))
    assert "0 rows fetched; 0 labeled with a category." in text_of(outcome)
    assert fake.requests == []


async def test_without_a_ledger_the_tool_classifies_and_its_cost_is_unknown(
    monkeypatch: pytest.MonkeyPatch, articles_db: Path, workspace: Path
) -> None:
    """A run whose models have no price gives the server no ledger (decisions.md Q8): the tool
    still calls the model, and its reply says the cost is unknown."""
    with serve(FakeModel(by_fixture)) as model:
        for name, value in model_env(model, None).items():
            monkeypatch.setenv(name, value)
        monkeypatch.delenv(LEDGER_ENV, raising=False)
        outcome = await call_tool(
            product_server(articles_db, workspace), "classify_text", classify_args()
        )
    text = text_of(outcome)
    assert not outcome.is_error, text
    assert model.requests
    assert f"{len(fixture_rows())} labeled with a category" in text
    assert "the cost is unknown: the model has no price" in text
    assert "Run spend so far" not in text


def test_without_a_ledger_batches_run_concurrently() -> None:
    """With no ledger there is no budget to reserve a call's cost against, so the first batch does
    not run alone to learn it: batches start up to MAX_CONCURRENT_BATCHES at once."""
    lock = threading.Lock()
    active = 0
    peak = 0
    met = threading.Barrier(2, timeout=2)

    def model(system: str, user: str) -> classify.Reply:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        # Two batches in flight at once, or a timeout when they run one by one.
        with contextlib.suppress(threading.BrokenBarrierError):
            met.wait()
        with lock:
            active -= 1
        count = user.count("<text id=")
        labels = {str(n): "weather" for n in range(1, count + 1)}
        return classify.Reply(json.dumps(labels), ToolTokens(10, 0, 5), "end_turn")

    rows = [(i, f"text {i}") for i in range(classify.BATCH_ROWS * 4)]
    result = QueryResult(["id", "body"], rows)
    setup = classify.Setup(model, None, [])
    outcome = classify.classify(result, "id", "body", CATEGORIES, "", setup)
    assert outcome.calls == 4
    assert outcome.not_run == 0
    assert peak > 1


async def test_a_ledger_without_the_runs_state_calls_no_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    """A priced run's ledger it has not written to yet: the calls could not be counted."""
    empty = tmp_path / "spend"
    empty.mkdir()
    with serve(FakeModel(by_fixture)) as model:
        for name, value in model_env(model, None).items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv(LEDGER_ENV, str(empty))
        outcome = await call_tool(
            product_server(articles_db, workspace), "classify_text", classify_args()
        )
    assert outcome.is_error
    assert "spend ledger has no state" in text_of(outcome)
    assert model.requests == []


async def test_the_classify_role_is_the_model_the_tool_calls(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    """`[roles].classify` names a model with its own endpoint and key: the run gives the server
    those (`ModelSettings.tool_env`), and the tool's calls go there, for that model."""
    monkeypatch.setenv("DATA_AGENT_TEST_CLASSIFY_KEY", "classify-" + "Zq81")
    with serve(FakeModel(by_fixture)) as model:
        path = tmp_path / "config.toml"
        path.write_text(
            "[models.acme-label]\n"
            f'base_url = "{model.url}"\n'
            'api_key = "${DATA_AGENT_TEST_CLASSIFY_KEY}"\n\n'
            '[roles]\nclassify = "acme-label"\n'
        )
        config = load_effective_config([path], os.environ, {})
        settings = agent.ModelSettings.from_config(config, {"DATA_AGENT_API_KEY": API_KEY})
        assert settings.model == MODEL
        for name, value in settings.tool_env().items():
            monkeypatch.setenv(name, value)
        monkeypatch.delenv(LEDGER_ENV, raising=False)
        outcome = await call_tool(
            product_server(articles_db, workspace), "classify_text", classify_args()
        )
    assert not outcome.is_error, text_of(outcome)
    assert model.requests
    assert {request["body"]["model"] for request in model.requests} == {"acme-label"}
    headers = [{k.lower(): v for k, v in r["headers"].items()} for r in model.requests]
    assert {h.get("authorization") for h in headers} == {"Bearer classify-" + "Zq81"}


SWITCHES = list(itertools.product([False, True], repeat=3))


@pytest.mark.parametrize(("skill", "verifiers", "context"), SWITCHES)
async def test_every_switch_combination_serves_the_tools(
    skill: bool, verifiers: bool, context: bool, articles_db: Path, workspace: Path
) -> None:
    config = dataclasses.replace(
        load_config("full"), skill=skill, verifiers=verifiers, context=context
    )
    server = build_server(DuckDBGateway(articles_db), config, workspace=workspace)
    names = {tool.name for tool in await server.list_tools()}
    assert {"classify_text", "query_labels"} <= names


async def test_query_labels_reads_only_the_label_tables(
    fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    server = product_server(articles_db, workspace)
    await call_tool(server, "classify_text", classify_args())
    for sql, error in [
        ("SELECT * FROM articles", "Query error"),
        ("DROP TABLE labels_1", "blocked by the read-only gateway"),
        (f"SELECT * FROM read_csv('{workspace}/data_agent_labels/labels_1.csv')", "blocked"),
    ]:
        outcome = await call_tool(server, "query_labels", {"sql": sql})
        assert outcome.is_error, sql
        assert error in text_of(outcome), sql


async def test_the_server_gets_the_model_and_ledger_over_stdio(
    tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    """The variables the run sets reach the server's process (no argv, no MCP config)."""
    with serve(FakeModel(by_fixture)) as model:
        env = {**os.environ, **model_env(model, make_ledger(tmp_path))}
        params = StdioServerParameters(
            command=str(Path(sys.executable).with_name("data-agent")),
            args=[
                *("mcp-server", "--config", "baseline", "--duckdb", str(articles_db)),
                *("--workspace", str(workspace)),
            ],
            env=env,
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            outcome = await session.call_tool("classify_text", classify_args())
    assert "20 rows fetched; 20 labeled with a category." in text_of(outcome)


# --- the DAB server ----------------------------------------------------------------------------


def add_notes(root: Path) -> None:
    """A table of the sample texts in toyset's SQLite database."""
    import sqlite3

    with sqlite3.connect(root / "query_toyset" / "query_dataset" / "prices.db") as conn:
        conn.execute("CREATE TABLE notes (id INTEGER, body TEXT)")
        conn.executemany("INSERT INTO notes VALUES (?, ?)", [(i, t) for i, t, _ in fixture_rows()])


@asynccontextmanager
async def dab_with_model(
    root: Path, log: Path, model: FakeModel, ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[ClientSession]:
    for name, value in model_env(model, ledger).items():
        monkeypatch.setenv(name, value)
    async with dab_server(root, log) as session:
        yield session


async def test_dab_classifies_sql_rows_into_a_result_for_data_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Ticket 100: the label table gets a result id, as a query result does, and sandbox_exec
    reads it through `data_files` (in place of DAB's Python variables)."""
    root = make_dab(tmp_path / "dab")
    add_notes(root)
    log = tmp_path / "tools.jsonl"
    with serve(FakeModel(by_fixture)) as model:
        for name, value in model_env(model, make_ledger(tmp_path)).items():
            monkeypatch.setenv(name, value)
        server = local_dab(root, tmp_path / "workspace")
        names = {tool.name for tool in await server.list_tools()}
        args = classify_args("SELECT id, body FROM notes") | {"db_name": "prices_db"}
        text = await call_local(server, "classify_text", args)
        command = "test -s data/query_1.csv"
        ran = await call_local(
            server, "sandbox_exec", {"command": command, "data_files": ["query_1"]}
        )
    assert "classify_text" in names
    assert "20 rows fetched; 20 labeled with a category." in text
    assert "Label table: [result id: query_1;" in text
    assert ran == "exit_code: 0"
    with (tmp_path / "workspace" / "data" / "query_1.csv").open() as f:
        labels = [(int(row["id"]), row["label"]) for row in csv.DictReader(f)]
    assert labels == [(i, c) for i, _, c in fixture_rows()]
    # The rows came through DAB's query tool, the count first.
    queries = [c["args"]["query"] for c in logged_calls(log) if c["tool_name"] == "query_db"]
    assert queries[0].startswith("SELECT COUNT(*) AS n FROM (")


async def test_the_dab_description_states_the_ledgers_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = make_dab(tmp_path / "dab")
    ledger = make_ledger(tmp_path, budget=0.75)
    with serve(FakeModel(by_fixture)) as model:
        async with dab_with_model(root, tmp_path / "tools.jsonl", model, ledger, monkeypatch) as s:
            tools = {tool.name: tool for tool in (await s.list_tools()).tools}
    description = tools["classify_text"].description or ""
    assert "this run's budget of $0.75 (US dollars at this run's model prices)" in description
    assert NO_ANSWER in description


async def test_without_a_ledger_dab_serves_the_tool_without_a_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = make_dab(tmp_path / "dab")
    monkeypatch.delenv(LEDGER_ENV, raising=False)
    async with dab_server(root, tmp_path / "tools.jsonl") as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
    description = tools["classify_text"].description or ""
    assert "budget of $" not in description
    assert NO_ANSWER not in description


async def test_dab_classifies_mongo_documents(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = make_dab(tmp_path / "dab")
    documents = [{"_id": i, "body": t} for i, t, _ in fixture_rows()[:4]]
    query = json.dumps({"collection": "articles", "documents": documents})
    with serve(FakeModel(by_fixture)) as model:
        async with dab_with_model(
            root, tmp_path / "t.jsonl", model, make_ledger(tmp_path), monkeypatch
        ) as session:
            args = classify_args(query, key_column="_id") | {"db_name": "articles_db"}
            outcome = await session.call_tool("classify_text", args)
    text = text_of(outcome)
    assert "4 rows fetched; 4 labeled with a category." in text
    assert "  weather: 1" in text and "  music: 1" in text


@pytest.mark.parametrize(
    ("db_name", "query"),
    [
        ("prices_db", "SELECT id, body FROM notes WHERE id < 0"),
        ("articles_db", json.dumps({"collection": "articles", "documents": []})),
    ],
)
async def test_dab_classifies_an_empty_result_as_zero_rows(
    db_name: str, query: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """DAB's rows are dicts, so an empty result has no column names to check."""
    root = make_dab(tmp_path / "dab")
    add_notes(root)
    with serve(FakeModel(by_fixture)) as model:
        ledger = make_ledger(tmp_path)
        async with dab_with_model(
            root, tmp_path / "t.jsonl", model, ledger, monkeypatch
        ) as session:
            args = classify_args(query) | {"db_name": db_name}
            outcome = await session.call_tool("classify_text", args)
    assert not outcome.is_error, text_of(outcome)
    assert "0 rows fetched; 0 labeled with a category." in text_of(outcome)
    assert model.requests == []


async def test_dab_blocks_writes_before_they_reach_dab(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = make_dab(tmp_path / "dab")
    log = tmp_path / "tools.jsonl"
    with serve(FakeModel(by_fixture)) as model:
        async with dab_with_model(root, log, model, make_ledger(tmp_path), monkeypatch) as session:
            args = classify_args("DROP TABLE prices") | {"db_name": "prices_db"}
            outcome = await session.call_tool("classify_text", args)
    assert outcome.is_error
    assert "blocked by the read-only gateway" in text_of(outcome)
    assert logged_calls(log) == []
    assert model.requests == []


async def test_dab_masks_the_key_in_tool_output_and_logs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = make_dab(tmp_path / "dab")
    add_notes(root)
    log = tmp_path / "tools.jsonl"
    model = FakeModel(by_fixture, fail=lambda texts: True)
    with serve(model):
        async with dab_with_model(root, log, model, make_ledger(tmp_path), monkeypatch) as session:
            args = classify_args("SELECT id, body FROM notes") | {"db_name": "prices_db"}
            outcome = await session.call_tool("classify_text", args)
    text = text_of(outcome)
    assert "  failed: 20 " in text
    assert "Bearer [REDACTED]" in text
    assert API_KEY not in text
    assert API_KEY not in log.read_text()


# --- the run's spend ---------------------------------------------------------------------------


def tool_call_then(*after: Any, tokens: ToolTokens, seen: list[Any]) -> Any:
    """A scripted session: a main call that uses a tool, during which the tool server records
    `tokens` in the run's ledger, then the tool's result and `after`."""

    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        seen.append(options)
        ledger = Ledger(Path(options.env[LEDGER_ENV]))
        for message in call("m1", 10, input_tokens=100):
            yield message
        seen.append(ledger.run_state())
        ledger.record("classify_text", tokens)
        yield TOOL_RESULT
        for message in after:
            yield message

    return fake_query


async def test_tool_tokens_count_in_cost_and_stop_the_run_at_the_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[Any] = []
    # $1.20 of tool input passes the $1 budget; the next main call must never start.
    fake = tool_call_then(*call("m2", 10), result(), tokens=ToolTokens(4_000_000, 0, 0), seen=seen)
    env = {"DATA_AGENT_API_KEY": API_KEY, "DATA_AGENT_BASE_URL": "https://llm.example/x"}
    outcome, events = await run_with(
        monkeypatch, tmp_path, fake, env=env, config=load_config("baseline")
    )
    options, state = seen
    # The tool server gets the model and the ledger through the environment only.
    assert options.env["DATA_AGENT_API_KEY"] == API_KEY
    assert options.env["DATA_AGENT_MODEL"] == MODEL
    assert API_KEY not in json.dumps(options.mcp_servers)
    # The ledger had the run's budget and its first call's spend when the tool ran.
    main_usd = (100 * FLASH.input + 10 * FLASH.output) / 1e6
    assert state.spent_usd == pytest.approx(main_usd)
    assert state == RunState(1.0, state.spent_usd, FLASH.input, FLASH.cached_input, FLASH.output)
    assert not outcome.finished
    final = events[-1]
    assert final["type"] == "result"
    assert final["terminal_reason"] == "budget_exhausted"
    assert final["tool_uncached_input_tokens"] == 4_000_000
    assert final["tool_cost_usd"] == pytest.approx(1.2)
    assert final["cost_usd"] == pytest.approx(main_usd + 1.2)
    assert not [e for e in events if e["type"] == "text" and "m2" in json.dumps(e)]
    # The batch guard reads the same cost.
    assert float(spend.file_spend(outcome.events_path).listed) == pytest.approx(main_usd + 1.2)
    assert API_KEY not in outcome.events_path.read_text()
    # The ledger lived outside the workspace and is gone with the run.
    ledger_dir = Path(options.env[LEDGER_ENV])
    assert tmp_path not in ledger_dir.parents
    assert not ledger_dir.exists()


async def test_tool_spend_adds_to_a_run_the_sdk_ended(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[Any] = []
    fake = tool_call_then(result(), tokens=ToolTokens(1000, 0, 100), seen=seen)
    _, events = await run_with(monkeypatch, tmp_path, fake, config=load_config("baseline"))
    final = events[-1]
    tool_usd = (1000 * FLASH.input + 100 * FLASH.output) / 1e6
    assert final["tool_cost_usd"] == pytest.approx(tool_usd)
    # result()'s own tokens (3 input, 5 cached, 7 output) plus the tool's.
    sdk_usd = (3 * FLASH.input + 5 * FLASH.cached_input + 7 * FLASH.output) / 1e6
    assert final["cost_usd"] == pytest.approx(sdk_usd + tool_usd)


async def test_a_dab_run_gives_its_server_the_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = make_dab(tmp_path / "dab")
    seen: list[Any] = []
    monkeypatch.setattr(
        dab, "query", tool_call_then(result(), tokens=ToolTokens(1000, 0, 0), seen=seen)
    )
    monkeypatch.setattr(dab, "git_commit", lambda: "c0ffee")
    query = dab.load_query(root, "toyset", "1", hints=False)
    env = {"DATA_AGENT_API_KEY": API_KEY}
    await dab.run_query(root, query, load_config("no-context"), tmp_path / "out", 1, env)
    options = seen[0]
    assert options.env[LEDGER_ENV]
    assert API_KEY not in json.dumps(options.mcp_servers)
    trace = dab.run_dir(tmp_path / "out", "toyset", "1", 0) / "events.jsonl"
    final = json.loads(trace.read_text().splitlines()[-1])
    assert final["tool_cost_usd"] == pytest.approx(1000 * FLASH.input / 1e6)
    assert API_KEY not in trace.read_text()


# --- ticket 106: unresolved, resume_from, several text columns ----------------------------------
# (ideas from Stela's semantic-analysis; see classify's docstring)

MARK = classify.UNRESOLVED_MARK
TEXTS = {i: t for i, t, _ in fixture_rows()}
FOG = next(i for i, t in TEXTS.items() if "fog" in t)
RECORD = next(i for i, t in TEXTS.items() if "record" in t)
CELLO = next(i for i, t in TEXTS.items() if "cello" in t)

# The system prompt and reply format before ticket 106, word for word.
OLD_SYSTEM = """\
You sort texts into categories. You get a list of categories, possibly instructions on how to \
choose, and numbered texts. Give every text exactly one category from the list, written exactly \
as it is in the list. Reply with only a JSON object that maps each text's number to its category, \
for example {"1": "<category>", "2": "<category>"}, and nothing else.
"""
OLD_REPLY = [
    "20 rows fetched; 18 labeled with a category.",
    "Rows per category:",
    "  weather: 4",
    "  sport: 5",
    "  cooking: 5",
    "  music: 4",
    "Rows without a category (counted in no category above):",
    "  outside_categories: 1 (the model answered a label outside the categories)",
    "  no_label: 1 (the model's reply had no label for them)",
    f"Labels outside the categories: {MARK!r} x1",
    "Label table: `labels_1` (read it with query_labels), also the file "
    "`data_agent_labels/labels_1.csv` in the workspace. Columns: id, year, label, outcome, "
    "model_label; `label` is a category or null, `outcome` is one of labeled, "
    "outside_categories, no_label, failed, empty_text.",
    "Model calls: 1 (1000 input, 200 cached input, 50 output tokens; $0.0004, counted in the "
    "run's spend).",
]


def setenv(monkeypatch: pytest.MonkeyPatch, model: FakeModel, tmp_path: Path) -> Any:
    ledger = make_ledger(tmp_path)
    for name, value in model_env(model, ledger).items():
        monkeypatch.setenv(name, value)
    return ledger


def label_table(workspace: Path, name: str) -> dict[int, dict[str, str]]:
    with (workspace / "data_agent_labels" / f"{name}.csv").open(newline="") as f:
        return {int(row["id"]): row for row in csv.DictReader(f)}


def sent(model: FakeModel) -> list[str]:
    return [text for request in model.requests for text in model.texts(request)]


# --- unresolved --------------------------------------------------------------------------------


def unsure_of_fog(text: str) -> str | None:
    return MARK if "fog" in text else by_fixture(text)


async def test_an_unresolved_answer_counts_apart_from_every_category(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    with serve(FakeModel(unsure_of_fog)) as model:
        setenv(monkeypatch, model, tmp_path)
        outcome = await call_tool(
            product_server(articles_db, workspace),
            "classify_text",
            classify_args(allow_unresolved=True),
        )
    text = text_of(outcome)
    assert not outcome.is_error, text
    assert "20 rows fetched; 19 labeled with a category." in text
    assert "  weather: 4" in text  # the fog text is a weather text, counted in no category
    assert sum(int(n) for n in re.findall(r"^  \w+: (\d+)$", text, re.M)) == 19
    assert "  unresolved: 1 (the model answered it could not tell which category fits)" in text
    assert "outside_categories" not in text.split("Label table:")[0]
    assert "Labels outside the categories" not in text
    assert "`outcome` is one of labeled, unresolved," in text
    row = label_table(workspace, "labels_1")[FOG]
    assert (row["label"], row["outcome"], row["model_label"]) == ("", "unresolved", MARK)
    # The system prompt names the mark.
    [request] = model.requests
    assert MARK in request["body"]["system"]


async def test_the_mark_may_not_be_a_category(
    fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    args = classify_args(categories=[*CATEGORIES, MARK], allow_unresolved=True)
    outcome = await call_tool(product_server(articles_db, workspace), "classify_text", args)
    assert outcome.is_error
    assert MARK in text_of(outcome)
    assert fake.requests == []


async def test_without_the_new_parameters_prompt_and_reply_are_as_before(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    """The mark is an ordinary label outside the categories when unresolved is not allowed."""

    def label(text: str) -> str | None:
        return None if "cello" in text else unsure_of_fog(text)

    with serve(FakeModel(label)) as model:
        setenv(monkeypatch, model, tmp_path)
        outcome = await call_tool(
            product_server(articles_db, workspace), "classify_text", classify_args()
        )
    text = text_of(outcome)
    assert text.splitlines()[:-1] == OLD_REPLY
    [request] = model.requests
    assert request["body"]["system"] == OLD_SYSTEM
    prompt = request["body"]["messages"][0]["content"]
    blocks = "\n".join(f'<text id="{i}">\n{TEXTS[i]}\n</text>' for i in sorted(TEXTS))
    assert prompt == f'Categories: ["weather", "sport", "cooking", "music"]\n\nTexts:\n{blocks}'
    assert list(label_table(workspace, "labels_1")[1]) == [
        "id",
        "year",
        "label",
        "outcome",
        "model_label",
    ]


# --- resume ------------------------------------------------------------------------------------


def flaky(text: str) -> str | None:
    """No label for the fog text, the mark for the cello text; the rest by the fixture."""
    if "fog" in text:
        return None
    if "cello" in text:
        return MARK
    return by_fixture(text)


async def test_a_resume_sends_only_the_rows_without_a_label(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    monkeypatch.setattr(classify, "BATCH_ROWS", 1)
    first_model = FakeModel(flaky, fail=lambda texts: any("record" in t for t in texts))
    with serve(first_model):
        setenv(monkeypatch, first_model, tmp_path)
        server = product_server(articles_db, workspace)
        first = text_of(
            await call_tool(server, "classify_text", classify_args(allow_unresolved=True))
        )
    assert "  failed: 1 " in first and "  no_label: 1 " in first and "  unresolved: 1 " in first
    with serve(FakeModel(by_fixture)) as model:
        for name, value in model_env(model, None).items():
            monkeypatch.setenv(name, value)  # the new endpoint, the same ledger
        outcome = await call_tool(server, "classify_text", classify_args(resume_from="labels_1"))
    text = text_of(outcome)
    assert not outcome.is_error, text
    # Only the failed and no-label rows went to the model; the unresolved one was kept.
    assert sorted(sent(model)) == sorted([TEXTS[FOG], TEXTS[RECORD]])
    assert "20 rows fetched; 19 labeled with a category." in text
    assert "  unresolved: 1 " in text
    assert (
        "Resumed from labels_1: 2 rows sent to the model (failed or no_label there, or not in "
        "it); 18 rows kept as they were." in text
    )
    first_rows, merged = label_table(workspace, "labels_1"), label_table(workspace, "labels_2")
    assert set(merged) == set(TEXTS)
    for key, row in merged.items():
        if key in (FOG, RECORD):
            assert (row["label"], row["outcome"]) == (by_fixture(TEXTS[key]), "labeled")
        else:
            assert row == first_rows[key]


async def test_a_resume_may_retry_the_unresolved_rows_too(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    with serve(FakeModel(flaky)) as model:
        setenv(monkeypatch, model, tmp_path)
        server = product_server(articles_db, workspace)
        await call_tool(server, "classify_text", classify_args(allow_unresolved=True))
        model.label = by_fixture
        model.requests.clear()
        args = classify_args(resume_from="labels_1", retry_unresolved=True)
        text = text_of(await call_tool(server, "classify_text", args))
    assert sorted(sent(model)) == sorted([TEXTS[FOG], TEXTS[CELLO]])
    assert "20 rows fetched; 20 labeled with a category." in text
    assert "2 rows sent to the model (failed, no_label or unresolved there, or not in it)" in text


async def test_a_resume_classifies_the_rows_a_budget_stop_left_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    """The first call stops at the budget with 10 rows left; the resume, with room for one more
    batch, labels 5 of them, stops again and keeps every label it had."""
    monkeypatch.setattr(classify, "BATCH_ROWS", 5)
    monkeypatch.setattr(classify, "MAX_CONCURRENT_BATCHES", 1)
    ledger = make_ledger(tmp_path, budget=2 * CALL_USD, spent=0.5 * CALL_USD)
    with serve(FakeModel(by_fixture)) as model:
        for name, value in model_env(model, ledger).items():
            monkeypatch.setenv(name, value)
        server = product_server(articles_db, workspace)
        first = text_of(await call_tool(server, "classify_text", classify_args()))
        assert "  not classified: 10 " in first
        # 2.5 calls spent; room for one more.
        ledger.publish(RunState(3.4 * CALL_USD, 0.5 * CALL_USD, *FLASH_PRICES))
        model.requests.clear()
        text = text_of(
            await call_tool(server, "classify_text", classify_args(resume_from="labels_1"))
        )
    assert len(model.requests) == 1
    assert "20 rows fetched; 15 labeled with a category." in text
    assert "  not classified: 5 (the run's budget of $" in text
    assert "5 rows sent to the model" in text
    first_rows, merged = label_table(workspace, "labels_1"), label_table(workspace, "labels_2")
    assert len(merged) == 15
    assert all(merged[key] == row for key, row in first_rows.items())


FLASH_PRICES = (FLASH.input, FLASH.cached_input, FLASH.output)


async def test_retried_rows_the_budget_leaves_out_keep_their_old_outcome(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    monkeypatch.setattr(classify, "BATCH_ROWS", 5)
    monkeypatch.setattr(classify, "MAX_CONCURRENT_BATCHES", 1)
    ledger = make_ledger(tmp_path)
    with serve(FakeModel(lambda text: None)) as model:
        for name, value in model_env(model, ledger).items():
            monkeypatch.setenv(name, value)
        server = product_server(articles_db, workspace)
        first = text_of(await call_tool(server, "classify_text", classify_args()))
        assert "  no_label: 20 " in first
        # 4 calls spent; room for one more.
        ledger.publish(RunState(4.9 * CALL_USD, 0.0, *FLASH_PRICES))
        model.label = by_fixture
        model.requests.clear()
        text = text_of(
            await call_tool(server, "classify_text", classify_args(resume_from="labels_1"))
        )
    assert len(model.requests) == 1
    assert "20 rows fetched; 5 labeled with a category." in text
    assert "  no_label: 15 " in text
    assert "not classified" not in text
    assert "5 rows sent to the model" in text and "15 rows kept as they were" in text
    assert "was reached before 15 of the rows to retry were sent: they keep their outcome" in text
    merged = label_table(workspace, "labels_2")
    assert sorted(r["outcome"] for r in merged.values()) == ["labeled"] * 5 + ["no_label"] * 15


@pytest.mark.parametrize(
    ("resume_from", "sql", "error"),
    [
        ("labels_9", ARTICLES, "no label table 'labels_9'"),
        ("labels_1", "SELECT id, body FROM articles", "its columns are"),
    ],
)
async def test_a_resume_from_an_unknown_or_different_table_fails_before_any_call(
    resume_from: str, sql: str, error: str, fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    server = product_server(articles_db, workspace)
    await call_tool(server, "classify_text", classify_args())
    fake.requests.clear()
    outcome = await call_tool(server, "classify_text", classify_args(sql, resume_from=resume_from))
    assert outcome.is_error
    assert error in text_of(outcome)
    assert fake.requests == []


async def test_a_resume_holds_only_the_rows_its_query_returns(
    fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    """Rows of the resumed table that this query no longer returns are not carried over: the
    label table and the counts are this query's rows."""
    server = product_server(articles_db, workspace)
    await call_tool(server, "classify_text", classify_args())
    fake.requests.clear()
    sql = f"{ARTICLES} WHERE id <= 10"
    text = text_of(
        await call_tool(server, "classify_text", classify_args(sql, resume_from="labels_1"))
    )
    assert fake.requests == []
    assert "10 rows fetched; 10 labeled with a category." in text
    assert "0 rows sent to the model" in text and "10 rows kept as they were" in text
    counts = [
        int(line.rsplit(": ", 1)[1])
        for line in text.splitlines()
        if line.startswith("  ") and line.strip().split(":")[0] in CATEGORIES
    ]
    assert sum(counts) == 10
    assert set(label_table(workspace, "labels_2")) == {key for key in TEXTS if key <= 10}


# --- several text columns ----------------------------------------------------------------------


async def test_several_text_columns_go_in_one_text_by_column_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    def label(text: str) -> str | None:
        return by_fixture(text.split("\n")[0].removeprefix("body: "))

    sql = "SELECT id, body, 'Title ' || id AS title, year FROM articles"
    with serve(FakeModel(label)) as model:
        setenv(monkeypatch, model, tmp_path)
        args = classify_args(sql, text_column=["body", "title"])
        text = text_of(
            await call_tool(product_server(articles_db, workspace), "classify_text", args)
        )
    assert "20 rows fetched; 20 labeled with a category." in text
    assert sorted(sent(model)) == sorted(f"body: {t}\ntitle: Title {i}" for i, t in TEXTS.items())
    assert "Columns: id, year, label, outcome, model_label;" in text


async def test_text_columns_must_exist_and_differ_from_the_key(
    fake: FakeModel, articles_db: Path, workspace: Path
) -> None:
    server = product_server(articles_db, workspace)
    for columns, error in [
        (["body", "missing"], "no column 'missing'"),
        (["body", "id"], "key_column and text_column must be different columns"),
        (["body", "body"], "text_column must not repeat"),
        ([], "text_column must name at least one column"),
    ]:
        outcome = await call_tool(server, "classify_text", classify_args(text_column=columns))
        assert outcome.is_error, columns
        assert error in text_of(outcome), columns
    assert fake.requests == []


# --- both servers ------------------------------------------------------------------------------

NEW_PARAMETERS = {"allow_unresolved", "resume_from", "retry_unresolved"}


def takes_a_list(schema: dict[str, Any]) -> bool:
    return any(option.get("type") == "array" for option in schema.get("anyOf", [schema]))


async def test_both_servers_register_the_new_parameters(
    fake: FakeModel, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    product = {t.name: t for t in await product_server(articles_db, workspace).list_tools()}
    root = make_dab(tmp_path / "dab")
    dab_tools = {t.name: t for t in await local_dab(root, tmp_path / "dabws").list_tools()}
    for tools in (product, dab_tools):
        tool = tools["classify_text"]
        properties = tool.input_schema["properties"]
        assert properties.keys() >= NEW_PARAMETERS
        assert takes_a_list(properties["text_column"])
        assert set(tool.input_schema["required"]).isdisjoint(NEW_PARAMETERS)
        for name in ("resume_from", "retry_unresolved", "allow_unresolved", MARK):
            assert name in (tool.description or ""), name


async def test_dab_resumes_from_a_result_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = make_dab(tmp_path / "dab")
    add_notes(root)
    base = classify_args("SELECT id, body FROM notes") | {"db_name": "prices_db"}
    with serve(FakeModel(flaky)) as model:
        setenv(monkeypatch, model, tmp_path)
        server = local_dab(root, tmp_path / "workspace")
        first = await call_local(server, "classify_text", base)
        assert "Label table: [result id: query_1;" in first
        model.label = by_fixture
        model.requests.clear()
        text = await call_local(server, "classify_text", base | {"resume_from": "query_1"})
        listed = await call_local(
            server, "query_database", {"db_name": "prices_db", "sql": "SELECT 1 AS x"}
        )
        plain = listed.splitlines()[-1].split()[2][:-1]
        bad = await call_tool(server, "classify_text", base | {"resume_from": plain})
    # Without allow_unresolved the cello's mark is outside the categories: not retried.
    assert sent(model) == [TEXTS[FOG]]
    assert "19 labeled with a category." in text
    assert "Resumed from query_1: 1 rows sent to the model" in text
    assert "Label table: [result id: query_2;" in text
    assert bad.is_error
    assert f"there is no label table {plain!r} from classify_text" in text_of(bad)


async def test_dab_resumes_only_from_a_table_this_tool_made(
    fake: FakeModel, tmp_path: Path
) -> None:
    """A query result shaped like a label table is not one: as on the product server, only a
    table classify_text stored can be resumed."""
    root = make_dab(tmp_path / "dab")
    add_notes(root)
    server = local_dab(root, tmp_path / "workspace")
    sql = "SELECT id, 'sport' AS label, 'labeled' AS outcome, NULL AS model_label FROM notes"
    listed = await call_local(server, "query_database", {"db_name": "prices_db", "sql": sql})
    lookalike = listed.splitlines()[-1].split()[2][:-1]
    base = classify_args("SELECT id, body FROM notes") | {"db_name": "prices_db"}
    outcome = await call_tool(server, "classify_text", base | {"resume_from": lookalike})
    assert outcome.is_error
    assert f"there is no label table {lookalike!r} from classify_text" in text_of(outcome)
    assert fake.requests == []


async def test_dab_resumes_only_on_the_database_the_table_came_from(
    fake: FakeModel, tmp_path: Path
) -> None:
    """Two databases of one run with the same columns and keys: a label table from one is not
    the other's labels, so resuming it on the other is refused before any model call (the
    product server binds a label table to its database the same way)."""

    root = make_dab(tmp_path / "dab")
    add_notes(root)
    dataset = root / "query_toyset"
    shutil.copy(dataset / "query_dataset" / "prices.db", dataset / "query_dataset" / "copy.db")
    config = json.loads((dataset / "db_config.yaml").read_text())
    config["db_clients"]["copy_db"] = {"db_type": "sqlite", "db_path": "query_dataset/copy.db"}
    (dataset / "db_config.yaml").write_text(json.dumps(config))
    with sqlite3.connect(dataset / "query_dataset" / "copy.db") as conn:
        conn.execute("UPDATE notes SET body = 'Fog closed the harbour.'")
    server = local_dab(root, tmp_path / "workspace")
    base = classify_args("SELECT id, body FROM notes")
    first = await call_local(server, "classify_text", base | {"db_name": "prices_db"})
    assert "Label table: [result id: query_1;" in first
    fake.requests.clear()
    other = base | {"db_name": "copy_db", "resume_from": "query_1"}
    outcome = await call_tool(server, "classify_text", other)
    assert outcome.is_error
    assert "'query_1' was made from database 'prices_db', not 'copy_db'" in text_of(outcome)
    assert fake.requests == []


# --- the real model (make test-integration; the main session runs it) ---------------------------


@pytest.mark.integration
async def test_the_run_model_classifies_the_samples(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, articles_db: Path, workspace: Path
) -> None:
    settings = agent.ModelSettings.from_env(os.environ)
    price = agent.PRICES.get(settings.model)
    if price is None:
        pytest.skip(f"{settings.model} has no price, so classify_text refuses to run")
    directory = tmp_path / "spend"
    directory.mkdir()
    ledger = Ledger(directory)
    ledger.publish(RunState(0.05, 0.0, price.input, price.cached_input, price.output))
    for name, value in (settings.tool_env() | {LEDGER_ENV: str(directory)}).items():
        monkeypatch.setenv(name, value)
    server = product_server(articles_db, workspace)
    outcome = await call_tool(server, "classify_text", classify_args())
    text = text_of(outcome)
    print(text)  # the counts and the call's tokens and cost, for the cost per 1,000 rows
    assert not outcome.is_error, text
    later = await call_tool(server, "query_labels", {"sql": "SELECT id, label FROM labels_1"})
    labels = dict(line.split(" | ") for line in text_of(later).splitlines()[2:-1])
    right = sum(labels.get(str(i)) == c for i, _, c in fixture_rows())
    assert right >= 18, text
    assert any(ledger.tool_tokens())
