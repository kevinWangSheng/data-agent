"""How a run ends when the SDK reports failure: exit class, terminal event, diagnostics.

The SDK's `query()` is replaced by a scripted stream, so these run without a model; the happy path
is covered by seam A with a real model.
"""

import asyncio
import dataclasses
import json
from collections.abc import AsyncIterator, Callable
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import duckdb
import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ResultError,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from run_configs import load_config, tool_off_config

from data_agent import agent
from data_agent.agent import Outcome, Task
from data_agent.config import load_effective_config
from data_agent.run_config import RunConfig

ENV = {"DATA_AGENT_API_KEY": "sk-test-secret", "DATA_AGENT_BASE_URL": "https://llm.example/x"}


def result(**overrides: Any) -> ResultMessage:
    fields: dict[str, Any] = {
        "subtype": "success",
        "duration_ms": 1,
        "duration_api_ms": 1,
        "is_error": False,
        "num_turns": 1,
        "session_id": "s",
        "usage": {"input_tokens": 3, "cache_read_input_tokens": 5, "output_tokens": 7},
        "total_cost_usd": 0.01,
        "result": "42",
    } | overrides
    return ResultMessage(**fields)


def scripted(
    *messages: Any, then: BaseException | None = None
) -> Callable[..., AsyncIterator[Any]]:
    async def fake_query(**_: Any) -> AsyncIterator[Any]:
        for message in messages:
            yield message
        if then is not None:
            raise then

    return fake_query


async def run_with(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake: Callable[..., AsyncIterator[Any]],
    env: dict[str, str] = ENV,
    config: RunConfig | None = None,
) -> tuple[Outcome, list[dict[str, Any]]]:
    monkeypatch.setattr(agent, "query", fake)
    db = tmp_path / "x.duckdb"
    duckdb.connect(str(db)).close()
    task = Task(text="q", type="query", workspace=tmp_path, duckdb=db)
    outcome = await agent.run(task, config or load_config("full"), tmp_path / "events", env)
    lines = outcome.events_path.read_text().splitlines()
    return outcome, [json.loads(line) for line in lines]


async def test_success(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    outcome, events = await run_with(monkeypatch, tmp_path, scripted(result()))
    assert (outcome.finished, outcome.infra_error, outcome.answer) == (True, False, "42")
    assert events[-1]["type"] == "result"
    assert events[-1]["uncached_input_tokens"] == 3
    assert events[-1]["cached_input_tokens"] == 5


async def test_without_a_trace_the_result_still_records_the_runs_end(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Ticket 122: `ended_ts` is there whether or not the trace export ran."""
    _, events = await run_with(monkeypatch, tmp_path, scripted(result()))
    *_, answer, end = events
    assert (answer["type"], end["type"]) == ("answer", "result")
    ended = datetime.fromisoformat(end["ended_ts"])
    assert datetime.fromisoformat(answer["ts"]) <= ended <= datetime.fromisoformat(end["ts"])


MILLION_TOKENS = {
    "input_tokens": 600_000,
    "cache_creation_input_tokens": 400_000,
    "cache_read_input_tokens": 2_000_000,
    "output_tokens": 1_000_000,
}


async def test_cost_is_priced_from_tokens_at_the_models_upper_list_price(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """deepseek-flash at its upper prices: $0.30 input, $0.006 cache read, $1.20 output per 1M."""
    final = result(usage=MILLION_TOKENS, total_cost_usd=9.9)
    _, events = await run_with(monkeypatch, tmp_path, scripted(final))
    assert events[-1]["cost_usd"] == pytest.approx(0.30 + 2 * 0.006 + 1.20)
    assert events[-1]["sdk_cost_usd"] == 9.9
    assert events[-1]["cost_basis"] == "price_table"


async def test_cost_of_a_model_without_a_price_is_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """decisions.md Q8: the SDK's figure (Claude rates) is kept, but it is not the cost."""
    final = result(usage=MILLION_TOKENS, total_cost_usd=9.9)
    env = ENV | {"DATA_AGENT_MODEL": "some-unpriced-model"}
    _, events = await run_with(monkeypatch, tmp_path, scripted(final), env)
    assert (events[-1]["cost_usd"], events[-1]["sdk_cost_usd"]) == (None, 9.9)
    assert events[-1]["cost_basis"] == "unknown"
    warned = [event for event in events if event["type"] == "warning"]
    assert [event["model"] for event in warned] == ["some-unpriced-model"]


async def test_turn_limit_is_an_unfinished_agent_with_its_errors_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    final = result(
        subtype="error_max_turns",
        is_error=True,
        terminal_reason="max_turns",
        result=None,
        errors=["Reached maximum number of turns (50)"],
    )
    then = ResultError("max turns", data={"subtype": "error_max_turns"})
    outcome, events = await run_with(monkeypatch, tmp_path, scripted(final, then=then))
    assert (outcome.finished, outcome.infra_error) == (False, False)
    assert outcome.errors == ["Reached maximum number of turns (50)"]
    assert events[-1]["type"] == "result"
    assert events[-1]["errors"] == ["Reached maximum number of turns (50)"]


async def test_api_error_without_http_status_is_infrastructure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Connection failures and timeouts end with terminal_reason api_error and no HTTP status."""
    final = result(
        is_error=True, terminal_reason="api_error", result="API Error: Connection error."
    )
    outcome, _ = await run_with(monkeypatch, tmp_path, scripted(final))
    assert outcome.infra_error


async def test_result_event_keeps_the_http_status_of_a_failed_api_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The Harbor adapter tells rate limits and server errors (retried) from the rest by it."""
    final = result(is_error=True, api_error_status=429, result="API Error: 429 rate limited")
    outcome, events = await run_with(monkeypatch, tmp_path, scripted(final))
    assert outcome.infra_error
    assert events[-1]["api_error_status"] == 429
    _, events = await run_with(monkeypatch, tmp_path, scripted(result()))
    assert events[-1]["api_error_status"] is None


async def test_result_event_keeps_the_message_of_a_failed_api_call_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without an HTTP status the CLI's message is what tells a timeout from a dropped
    connection (the Harbor adapter retries only the latter); an answer is never copied."""
    message = "API Error: Request timed out. Check your internet connection and proxy settings"
    final = result(is_error=True, terminal_reason="api_error", result=message)
    _, events = await run_with(monkeypatch, tmp_path, scripted(final))
    assert events[-1]["api_error"] == message
    _, events = await run_with(monkeypatch, tmp_path, scripted(result()))
    assert events[-1]["api_error"] is None


async def test_sdk_failure_outside_its_error_types_still_ends_the_event_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The SDK raises a plain Exception when the CLI never answers `initialize`."""
    then = Exception("Control request timeout: initialize")
    outcome, events = await run_with(monkeypatch, tmp_path, scripted(then=then))
    assert outcome.infra_error
    assert [e["type"] for e in events[-2:]] == ["error", "result"]
    assert "initialize" in events[-2]["error"]


async def test_error_text_is_masked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    then = Exception("401 from https://llm.example/x with key sk-test-secret")
    outcome, _ = await run_with(monkeypatch, tmp_path, scripted(then=then))
    text = outcome.events_path.read_text()
    assert "sk-test-secret" not in text
    assert "llm.example" not in text


async def test_tokens_and_cost_cover_the_subagents(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`usage` counts the main thread only; `model_usage` covers the session, verifiers included."""
    model_usage = {
        "deepseek-flash": {
            "inputTokens": 600_000,
            "cacheCreationInputTokens": 400_000,
            "cacheReadInputTokens": 2_000_000,
            "outputTokens": 1_000_000,
            "webSearchRequests": 0,
            "costUSD": 9.9,
            "contextWindow": 0,
            "maxOutputTokens": 0,
        }
    }
    final = result(model_usage=model_usage, total_cost_usd=9.9)
    _, events = await run_with(monkeypatch, tmp_path, scripted(final))
    assert events[-1]["uncached_input_tokens"] == 1_000_000
    assert events[-1]["cached_input_tokens"] == 2_000_000
    assert events[-1]["output_tokens"] == 1_000_000
    assert events[-1]["cost_usd"] == pytest.approx(0.30 + 2 * 0.006 + 1.20)


def usage(input_tokens: int = 0, output_tokens: int = 0) -> dict[str, int]:
    return {"input_tokens": input_tokens, "output_tokens": output_tokens}


def stream_event(event: dict[str, Any], parent: str | None = None) -> StreamEvent:
    return StreamEvent(uuid="u", session_id="s", event=event, parent_tool_use_id=parent)


def call(
    message_id: str,
    output_tokens: int,
    *,
    input_tokens: int = 0,
    tool: bool = True,
    text: str = "...",
    stop_reason: str | None = None,
) -> list[Any]:
    """One main-thread model call as the CLI streams it with partial messages: message_start
    (usage before any output), one message per content block (the same usage), message_delta
    (the final usage). deepseek-flash costs $0.30 input and $1.20 output per 1M tokens."""
    blocks: list[Any] = [TextBlock(text=text)]
    if tool:
        blocks.append(ToolUseBlock(id=f"toolu_{message_id}", name="Agent", input={}))
    start = usage(input_tokens)
    return [
        stream_event({"type": "message_start", "message": {"id": message_id, "usage": start}}),
        *(
            AssistantMessage(
                content=[block],
                model="deepseek-flash",
                usage=start,
                message_id=message_id,
            )
            for block in blocks
        ),
        stream_event(
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason or ("tool_use" if tool else "end_turn")},
                "usage": usage(input_tokens, output_tokens),
            }
        ),
    ]


TOOL_RESULT = UserMessage(content=[])
TRANSCRIPT = Path(__file__).parent / "fixtures" / "subagent_transcript.jsonl"
# The fixture is a real verifier transcript (CLI 2.1.301, scrubbed): 4 calls, 9678 uncached
# input, 26112 cache-read and 7201 output tokens. It keeps 2.1.301's earlier lines without the
# final usage; from 2.1.307 every line has it (`agent.transcript_usage`), read the same way.
TRANSCRIPT_USD = (9678 * 0.30 + 26112 * 0.006 + 7201 * 1.2) / 1e6


@dataclasses.dataclass
class SubagentStart:
    """In a scripted stream: the CLI calls the SubagentStart hooks for a new subagent."""

    agent_id: str = "a1"
    agent_type: str = "verifier"


@dataclasses.dataclass
class SubagentStop:
    """In a scripted stream: the CLI calls the SubagentStop hooks for a finished subagent."""

    transcript: Path
    agent_id: str = "a1"
    agent_type: str = "verifier"


async def call_hooks(options: Any, event: str, **fields: Any) -> None:
    hook_input = {"hook_event_name": event, "agent_type": "verifier", **fields}
    for matcher in options.hooks.get(event, []):
        for hook in matcher.hooks:
            await hook(hook_input, None, {"signal": None})


async def stop_subagent(
    options: Any, transcript: Path, agent_id: str = "a1", agent_type: str = "verifier"
) -> None:
    """What the CLI does when a subagent ends: call the SubagentStop hooks."""
    await call_hooks(
        options,
        "SubagentStop",
        agent_id=agent_id,
        agent_type=agent_type,
        agent_transcript_path=str(transcript),
    )


def capped_script(
    *steps: Any, closed: list[bool] | None = None
) -> Callable[..., AsyncIterator[Any]]:
    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        try:
            for step in steps:
                if isinstance(step, SubagentStart):
                    await call_hooks(
                        options, "SubagentStart", agent_id=step.agent_id, agent_type=step.agent_type
                    )
                elif isinstance(step, SubagentStop):
                    await stop_subagent(options, step.transcript, step.agent_id, step.agent_type)
                else:
                    yield step
        finally:
            if closed is not None:
                closed.append(True)

    return fake_query


def budget(usd: float) -> RunConfig:
    return dataclasses.replace(load_config("full"), max_budget_usd=usd)


async def test_run_stops_after_the_main_call_whose_output_passes_the_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Output is billed from message_delta: the per-block messages carry the usage from the start
    of the response, with no output. Two calls of $0.60 pass the $1 cap; the SDK stream is closed
    before the tools of the second run or a third call is made."""
    closed: list[bool] = []
    fake = capped_script(
        *call("m1", 500_000),
        TOOL_RESULT,
        *call("m2", 500_000),
        UserMessage(content=[ToolResultBlock(tool_use_id="toolu_m2", content="never reached")]),
        *call("m3", 1, text="never reached"),
        result(),
        closed=closed,
    )
    outcome, events = await run_with(monkeypatch, tmp_path, fake)
    assert (outcome.finished, outcome.infra_error) == (False, False)
    assert closed == [True]
    assert "never reached" not in outcome.events_path.read_text()
    last = events[-1]
    assert last["type"] == "result"
    assert (last["subtype"], last["is_error"]) == ("error_max_budget_usd", True)
    assert last["terminal_reason"] == "budget_exhausted"
    assert last["cost_usd"] == pytest.approx(1.20)
    assert last["cost_basis"] == "price_table"
    assert last["output_tokens"] == 1_000_000
    assert last["num_turns"] == 2
    assert outcome.errors == last["errors"]
    assert len(outcome.errors) == 1


async def test_cap_is_checked_only_between_main_calls(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A call whose input already passes the cap still runs to its end: every content block of
    it is recorded before the run stops."""
    fake = capped_script(*call("m1", 1_000, input_tokens=100_000, text="first block"), result())
    outcome, events = await run_with(monkeypatch, tmp_path, fake, config=budget(0.005))
    assert not outcome.finished
    assert [e["type"] for e in events if e["type"] in ("text", "tool_start")] == [
        "text",
        "tool_start",
    ]
    assert events[-1]["terminal_reason"] == "budget_exhausted"
    assert events[-1]["cost_usd"] == pytest.approx((100_000 * 0.30 + 1_000 * 1.2) / 1e6)


async def test_final_answer_that_passes_the_cap_still_ends_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Only a further model call is stopped; the answer that crossed the cap is kept."""
    fake = capped_script(*call("m1", 1_000_000, tool=False, text="the answer"), result())
    outcome, events = await run_with(monkeypatch, tmp_path, fake)
    assert (outcome.finished, outcome.answer) == (True, "42")
    assert events[-1]["subtype"] == "success"


async def test_response_cut_at_its_output_limit_is_not_a_final_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A response that hit max_tokens without a tool call is followed by the CLI's recovery call;
    the cap is checked before it."""
    fake = capped_script(
        *call("m1", 10_000, tool=False, stop_reason="max_tokens"),
        *call("m2", 1, tool=False, text="never reached"),
        result(),
    )
    outcome, events = await run_with(monkeypatch, tmp_path, fake, config=budget(0.01))
    assert not outcome.finished
    assert "never reached" not in outcome.events_path.read_text()
    assert events[-1]["terminal_reason"] == "budget_exhausted"


async def test_verifier_spend_is_read_from_its_transcript(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The verifier's calls are counted when it stops, from the transcript the CLI wrote; the run
    stops on the next message instead of making another main call."""
    fake = capped_script(
        *call("m1", 1_000),
        SubagentStop(TRANSCRIPT),
        TOOL_RESULT,
        *call("m2", 1, text="never reached"),
        result(),
    )
    outcome, events = await run_with(monkeypatch, tmp_path, fake, config=budget(0.01))
    assert not outcome.finished
    assert "never reached" not in outcome.events_path.read_text()
    last = events[-1]
    assert last["terminal_reason"] == "budget_exhausted"
    assert last["cost_usd"] == pytest.approx(1_000 * 1.2 / 1e6 + TRANSCRIPT_USD)
    assert (last["uncached_input_tokens"], last["cached_input_tokens"]) == (9678, 26112)
    assert last["output_tokens"] == 1_000 + 7201
    assert last["num_turns"] == 1


async def test_subagents_still_running_are_let_finish(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Two verifiers run side by side; the first to stop passes the cap. The run stops only once
    the second has stopped too, so both are counted from their transcripts."""
    second = tmp_path / "agent-a2.jsonl"  # the same calls under other message ids
    second.write_text(TRANSCRIPT.read_text().replace('"message":{"id":"', '"message":{"id":"a2-'))
    fake = capped_script(
        *call("m1", 1_000),
        SubagentStart("a1"),
        SubagentStart("a2"),
        SubagentStop(TRANSCRIPT, "a1"),
        TOOL_RESULT,
        AssistantMessage(
            content=[TextBlock(text="second verifier still at work")],
            model="deepseek-flash",
            parent_tool_use_id="toolu_m1",
        ),
        SubagentStop(second, "a2"),
        TOOL_RESULT,
        *call("m2", 1, text="never reached"),
        result(),
    )
    outcome, events = await run_with(monkeypatch, tmp_path, fake, config=budget(0.01))
    text = outcome.events_path.read_text()
    assert "second verifier still at work" in text
    assert "never reached" not in text
    assert events[-1]["terminal_reason"] == "budget_exhausted"
    assert events[-1]["output_tokens"] == 1_000 + 2 * 7201


async def test_other_subagents_leave_the_cap_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The CLI's own subagents (activity summaries, compaction; anthropics/claude-code#91910)
    also call the SubagentStart/SubagentStop hooks, with no transcript of the verifiers' format
    to read. Only the verifiers are priced from their transcripts: another subagent neither
    turns the cap off nor holds back its check, and leaves no error event."""
    fake = capped_script(
        *call("m1", 1_000),
        SubagentStart("s1", agent_type="other"),
        SubagentStop(tmp_path / "missing.jsonl", "s1", agent_type="other"),
        TOOL_RESULT,
        *call("m2", 1_000_000),
        SubagentStart("s2", agent_type="other"),
        TOOL_RESULT,
        *call("m3", 1, text="never reached"),
        result(),
    )
    outcome, events = await run_with(monkeypatch, tmp_path, fake)
    assert not outcome.finished
    assert "never reached" not in outcome.events_path.read_text()
    assert [e for e in events if e["type"] == "error"] == []
    assert events[-1]["terminal_reason"] == "budget_exhausted"
    assert events[-1]["output_tokens"] == 1_001_000


async def test_spend_the_cap_did_not_count_is_in_the_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Another subagent's calls reach only the SDK's `model_usage`: a run the SDK ends prices
    that, and its result says how much of it the cap had not counted."""
    model_usage = {
        "deepseek-flash": {
            "inputTokens": 101_000,
            "cacheCreationInputTokens": 0,
            "cacheReadInputTokens": 0,
            "outputTokens": 2_000,
        }
    }
    fake = capped_script(
        *call("m1", 1_000, input_tokens=1_000, tool=False),
        result(model_usage=model_usage),
    )
    outcome, events = await run_with(monkeypatch, tmp_path, fake)
    assert outcome.finished
    assert events[-1]["cost_usd"] == pytest.approx((101_000 * 0.30 + 2_000 * 1.2) / 1e6)
    assert events[-1]["unmetered_cost_usd"] == pytest.approx((100_000 * 0.30 + 1_000 * 1.2) / 1e6)


async def test_result_has_no_gap_when_the_cap_counted_everything(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    model_usage = {
        "deepseek-flash": {
            "inputTokens": 1_000,
            "cacheCreationInputTokens": 0,
            "cacheReadInputTokens": 0,
            "outputTokens": 1_000,
        }
    }
    fake = capped_script(
        *call("m1", 1_000, input_tokens=1_000, tool=False),
        result(model_usage=model_usage),
    )
    _, events = await run_with(monkeypatch, tmp_path, fake)
    assert "unmetered_cost_usd" not in events[-1]


def test_transcript_usage_reads_the_clis_line_format() -> None:
    """Each content block of a call is its own line; the call's last line has its final usage.
    If the CLI changes the format, this fails rather than the cap counting nothing."""
    calls = agent.transcript_usage(TRANSCRIPT)
    assert len(calls) == 4
    assert tuple(map(sum, zip(*calls.values(), strict=True))) == (9678, 26112, 7201)


@pytest.mark.parametrize(
    "content",
    [
        "not json\n",
        '{"type": "assistant", "message": {"id": "x"}}\n',
        '{"type": "user", "message": {"role": "user"}}\n',
    ],
    ids=["not-json", "no-usage", "no-calls"],
)
def test_transcript_in_another_format_is_an_error(tmp_path: Path, content: str) -> None:
    path = tmp_path / "agent.jsonl"
    path.write_text(content)
    with pytest.raises(agent.TranscriptError):
        agent.transcript_usage(path)


def without_last_usage() -> tuple[str, str]:
    """The fixture split before the line with the last call's final usage, as the CLI may still
    be writing it when SubagentStop comes."""
    lines = TRANSCRIPT.read_text().splitlines(keepends=True)
    final = max(i for i, line in enumerate(lines) if '"stop_reason":"end_turn"' in line)
    return "".join(lines[:final]), "".join(lines[final:])


async def test_transcript_still_being_written_is_waited_for(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The subagent's last call gets its final usage line only after SubagentStop; the hook waits
    for it instead of counting that call without its output."""
    path = tmp_path / "agent.jsonl"
    head, tail = without_last_usage()
    path.write_text(head)

    async def finish_writing() -> None:
        await asyncio.sleep(0.05)
        with path.open("a") as f:
            f.write(tail)

    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        for message in call("m1", 1_000):
            yield message
        writer = asyncio.create_task(finish_writing())
        await stop_subagent(options, path)
        await writer
        yield TOOL_RESULT
        yield result()

    _, events = await run_with(monkeypatch, tmp_path, fake_query, config=budget(0.01))
    assert events[-1]["terminal_reason"] == "budget_exhausted"
    assert events[-1]["output_tokens"] == 1_000 + 7201


@pytest.mark.parametrize("finished", [False, True], ids=["unfinished", "missing"])
async def test_transcript_failure_falls_back_to_the_sdks_model_usage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, finished: bool
) -> None:
    """Without the verifier's own usage the price-table figure would understate the spend, so it
    stops capping: the failure is an event, the run ends through the SDK (its cap still on), and
    the result prices the SDK's `model_usage`."""
    monkeypatch.setattr(agent, "TRANSCRIPT_WAIT_S", 0.05)
    path = tmp_path / "agent.jsonl"
    if not finished:
        path.write_text(without_last_usage()[0])
    model_usage = {
        "deepseek-flash": {
            "inputTokens": 100_000,
            "cacheCreationInputTokens": 0,
            "cacheReadInputTokens": 0,
            "outputTokens": 10_000,
        }
    }
    fake = capped_script(
        *call("m1", 1_000),
        SubagentStart(),
        SubagentStop(path),
        TOOL_RESULT,
        *call("m2", 1_000_000),
        TOOL_RESULT,
        result(model_usage=model_usage),
    )
    outcome, events = await run_with(monkeypatch, tmp_path, fake, config=budget(0.005))
    errors = [e for e in events if e["type"] == "error"]
    assert [e["source"] for e in errors] == ["spend"]
    assert str(path) in errors[0]["error"]
    assert ("unfinished" in errors[0]["error"]) is not finished
    assert outcome.finished
    assert events[-1]["subtype"] == "success"
    assert events[-1]["cost_usd"] == pytest.approx((100_000 * 0.30 + 10_000 * 1.2) / 1e6)


async def test_transcript_failure_without_an_sdk_backstop_stops_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A model with a free rate gets no SDK backstop (decisions.md "145 实测后定" 2), and a
    verifier whose transcript cannot be read leaves the price-table cap blind to that verifier's
    spend: the run has no cap left that counts it, so it stops (ticket 165, return round 1),
    even with the spend it can read under the budget. The event and the result's error name the
    verifier and say the run has no other cap."""
    monkeypatch.setattr(agent, "TRANSCRIPT_WAIT_S", 0.05)
    path = tmp_path / "config.toml"
    path.write_text(
        "[models.free-cache]\ninput_price = 0.30\ncache_read_price = 0.0\noutput_price = 1.2\n"
        '[roles]\nmain = "free-cache"\n'
    )
    models = agent.ModelSettings.from_config(load_effective_config([path], ENV, {}), ENV)
    seen: list[ClaudeAgentOptions] = []
    script = capped_script(
        *call("m1", 1_000),
        SubagentStart(agent_id="v7"),
        SubagentStop(tmp_path / "missing.jsonl", agent_id="v7"),
        TOOL_RESULT,
        *call("m2", 1, text="never reached"),
        TOOL_RESULT,
        result(),
    )

    async def fake(*, prompt: str, options: ClaudeAgentOptions) -> AsyncIterator[Any]:
        seen.append(options)
        async for message in script(prompt=prompt, options=options):
            yield message

    monkeypatch.setattr(agent, "query", fake)
    db = tmp_path / "x.duckdb"
    duckdb.connect(str(db)).close()
    task = Task(text="q", type="query", workspace=tmp_path, duckdb=db)
    outcome = await agent.run(task, budget(1.0), tmp_path / "events", ENV, models=models)
    events = [json.loads(line) for line in outcome.events_path.read_text().splitlines()]

    assert seen[0].max_budget_usd is None
    errors = [e for e in events if e["type"] == "error"]
    assert [e["source"] for e in errors] == ["spend"]
    assert outcome.errors
    for text in (errors[0]["error"], *outcome.errors):
        assert "verifier v7" in text
        assert "no other cap" in text
    assert "never reached" not in outcome.events_path.read_text()
    assert not outcome.finished
    last = events[-1]
    assert (last["subtype"], last["terminal_reason"]) == (
        "error_during_execution",
        "verifier_spend_unread",
    )
    assert last["cost_usd"] == pytest.approx(1_000 * 1.2 / 1e6)
    assert last["cost_basis"] == "price_table"


async def test_unpriced_model_is_not_stopped_by_the_price_table(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without a price there is no cap at all (decisions.md Q8)."""
    fake = capped_script(*call("m1", 5_000_000), TOOL_RESULT, *call("m2", 5_000_000), result())
    env = ENV | {"DATA_AGENT_MODEL": "some-unpriced-model"}
    outcome, events = await run_with(monkeypatch, tmp_path, fake, env)
    assert outcome.finished
    assert events[-1]["cost_basis"] == "unknown"


async def sdk_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, model: str, budget: float
) -> float | None:
    """The `max_budget_usd` a run hands the SDK."""
    seen: list[Any] = []

    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        seen.append(options)
        yield result()

    config = dataclasses.replace(load_config("full"), max_budget_usd=budget)
    env = ENV | {"DATA_AGENT_MODEL": model}
    await run_with(monkeypatch, tmp_path, fake_query, env, config)
    return seen[0].max_budget_usd


async def test_sdk_cap_of_a_priced_model_is_a_backstop_scaled_to_claude_rates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The CLI prices a model it does not know at $6.25 cache write, $0.50 cache read, $25 output
    per 1M. The backstop is the cap times the largest ratio of that to our price, so the SDK's
    figure cannot reach it while ours is under the cap: deepseek-flash's cache read 0.50/0.006."""
    flash = await sdk_cap(monkeypatch, tmp_path, "deepseek-flash", 1.0)
    assert flash == pytest.approx(0.50 / 0.006)
    pro = await sdk_cap(monkeypatch, tmp_path, "deepseek-v4-pro", 2.0)
    assert pro == pytest.approx(2.0 * 25 / 3.96)


async def test_an_unpriced_model_passes_the_sdk_no_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """decisions.md Q8: the SDK would price it at its fallback rates, about 30 times ours."""
    assert await sdk_cap(monkeypatch, tmp_path, "some-unpriced-model", 1.0) is None


async def test_closing_the_query_ends_the_sdk_session_before_it_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stopped run closes the SDK's stream; the session (its CLI subprocess) must be closed
    when that returns, not later by the event loop's async-generator finalizer."""
    closed: list[bool] = []

    class FakeClient:
        def __init__(self, options: ClaudeAgentOptions) -> None:
            pass

        async def connect(self) -> None:
            pass

        async def query(self, prompt: str) -> None:
            pass

        async def receive_response(self) -> AsyncIterator[Any]:
            yield StreamEvent(uuid="u", session_id="s", event={}, parent_tool_use_id=None)
            yield result()

        async def disconnect(self) -> None:
            closed.append(True)

    monkeypatch.setattr(agent, "ClaudeSDKClient", FakeClient)
    stream = agent.query(prompt="q", options=ClaudeAgentOptions())
    async for _ in stream:
        break
    await stream.aclose()
    assert closed == [True]


# Ticket 74: the fields the web UI reads. Each is only added; the events around them are unchanged.


async def test_task_event_follows_the_version_event(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A DuckDB run names its data source by the file name, never the path."""
    _, events = await run_with(monkeypatch, tmp_path, scripted(result()))
    assert [e["type"] for e in events[:3]] == ["version", "config", "task"]
    task = events[2]
    assert (task["task"], task["task_type"], task["data_source"]) == ("q", "query", "x.duckdb")


def test_data_source_is_the_variable_name_or_the_name_given(tmp_path: Path) -> None:
    """A Postgres run is named by its variable, not the URL it holds; a given name wins."""
    postgres = Task(text="q", type="query", workspace=tmp_path, postgres_env="SHOP_URL")
    assert postgres.data_source_name == "SHOP_URL"
    named = dataclasses.replace(postgres, data_source="shop")
    assert named.data_source_name == "shop"


async def test_task_event_text_is_masked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(agent, "query", scripted(result()))
    db = tmp_path / "x.duckdb"
    duckdb.connect(str(db)).close()
    task = Task(text="ask sk-test-secret", type="query", workspace=tmp_path, duckdb=db)
    outcome = await agent.run(task, load_config("full"), tmp_path / "events", ENV)
    [event] = [
        json.loads(line)
        for line in outcome.events_path.read_text().splitlines()
        if json.loads(line)["type"] == "task"
    ]
    assert event["task"] == "ask [REDACTED]"


# Ticket 83: the version event names the Skills injected into the main agent's system prompt.


async def system_prompt_and_version(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    task_type: Literal["dbt", "query"],
    dialect: str,
    config: str,
) -> tuple[str, dict[str, Any]]:
    prompts: list[str] = []

    async def fake_query(*, options: ClaudeAgentOptions, **_: Any) -> AsyncIterator[Any]:
        prompts.append(str(options.system_prompt))
        yield result()

    monkeypatch.setattr(agent, "query", fake_query)
    monkeypatch.setattr(agent.shutil, "which", lambda *_, **__: "/usr/bin/dbt")
    # The context layer's dictionary build would connect to the database.
    monkeypatch.setattr(agent, "prebuilt_dictionary", lambda *_, **__: nullcontext())
    if dialect == "postgres":
        task = Task(text="q", type=task_type, workspace=tmp_path, postgres_env="DA_TEST_URL")
        env = ENV | {"DA_TEST_URL": "postgresql://someone:pw@127.0.0.1:1/nowhere"}
    else:
        db = tmp_path / "x.duckdb"
        duckdb.connect(str(db)).close()
        task = Task(text="q", type=task_type, workspace=tmp_path, duckdb=db)
        env = ENV
    # The preloaded Skills, as an evaluation has them (the Skill tool off).
    outcome = await agent.run(task, tool_off_config(config), tmp_path / "events", env)
    version = json.loads(outcome.events_path.read_text().splitlines()[0])
    assert version["type"] == "version"
    return prompts[0], version


@pytest.mark.parametrize(
    ("task_type", "dialect", "config", "skills"),
    [
        ("query", "duckdb", "full", ["sql-workflow", "duckdb-sql"]),
        ("dbt", "postgres", "full", ["dbt-workflow", "dbt-write", "dbt-debugging", "postgres-sql"]),
        ("query", "duckdb", "no-skill", []),
        ("dbt", "postgres", "no-skill", []),
        ("dbt", "duckdb", "baseline", []),
    ],
)
async def test_version_event_names_the_skills_in_the_system_prompt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    task_type: Literal["dbt", "query"],
    dialect: str,
    config: str,
    skills: list[str],
) -> None:
    """In injection order; `[]`, not a missing field, when the Skill layer is off. A Skill is
    named exactly when the system prompt holds it."""
    system, version = await system_prompt_and_version(
        monkeypatch, tmp_path, task_type, dialect, config
    )
    assert version["skills"] == skills
    every_skill = [path.parent.name for path in agent.SKILLS_DIR.glob("*/SKILL.md")]
    for name in every_skill:
        assert (f"name: {name}\n" in system) == (name in skills), name


async def test_version_event_skills_leave_out_the_verifiers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The verifiers' prompt is in a dbt run's system prompt but is not a Skill."""
    system, version = await system_prompt_and_version(
        monkeypatch, tmp_path, "dbt", "duckdb", "full"
    )
    assert agent.VERIFIERS_PROMPT in system
    assert version["skills"] == ["dbt-workflow", "dbt-write", "dbt-debugging", "duckdb-sql"]


async def test_answer_event_marks_the_final_answer_before_the_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The answer is the SDK's result text. The agent names no query its answer rests on (no
    prompt asks it to), so `sql_tool_use_id` is null rather than a guess."""
    final_text = AssistantMessage(content=[TextBlock(text="42")], model="m")
    _, events = await run_with(monkeypatch, tmp_path, scripted(final_text, result()))
    assert [e["type"] for e in events[-3:]] == ["text", "answer", "result"]
    assert (events[-2]["text"], events[-2]["sql_tool_use_id"]) == ("42", None)


async def test_a_run_without_a_final_answer_has_no_answer_event(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    final = result(
        subtype="error_max_turns", is_error=True, terminal_reason="max_turns", result=None
    )
    _, events = await run_with(monkeypatch, tmp_path, scripted(final))
    assert "answer" not in [e["type"] for e in events]


@pytest.mark.parametrize(
    "overrides",
    [
        {"is_error": False, "terminal_reason": "api_error"},
        {"is_error": False, "api_error_status": 529},
    ],
)
async def test_an_api_error_reported_as_success_is_not_an_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, overrides: dict[str, Any]
) -> None:
    """The run reads these as infrastructure errors whatever the subtype says."""
    final = result(result="API Error: Connection error.", **overrides)
    _, events = await run_with(monkeypatch, tmp_path, scripted(final))
    assert "answer" not in [e["type"] for e in events]


async def test_an_api_error_is_not_an_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    final = result(
        is_error=True, terminal_reason="api_error", result="API Error: Connection error."
    )
    _, events = await run_with(monkeypatch, tmp_path, scripted(final))
    assert "answer" not in [e["type"] for e in events]


def tool_call(call_id: str, name: str, tool_input: dict[str, Any]) -> AssistantMessage:
    return AssistantMessage(
        content=[ToolUseBlock(id=call_id, name=name, input=tool_input)], model="m"
    )


def tool_result(call_id: str, content: Any, is_error: bool) -> UserMessage:
    return UserMessage(
        content=[ToolResultBlock(tool_use_id=call_id, content=content, is_error=is_error)]
    )


@dataclasses.dataclass
class PreToolUse:
    """In a scripted stream: the CLI calls the PreToolUse hooks that match the tool."""

    call_id: str
    tool: str
    tool_input: dict[str, Any]


def guarded_script(*steps: Any) -> Callable[..., AsyncIterator[Any]]:
    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        for step in steps:
            if not isinstance(step, PreToolUse):
                yield step
                continue
            hook_input = {
                "hook_event_name": "PreToolUse",
                "session_id": "s",
                "tool_name": step.tool,
                "tool_input": step.tool_input,
                "tool_use_id": step.call_id,
            }
            for matcher in options.hooks.get("PreToolUse", []):
                if matcher.matcher is None or step.tool in matcher.matcher.split("|"):
                    for hook in matcher.hooks:
                        await hook(hook_input, step.call_id, {"signal": None})

    return fake_query


async def test_tool_end_says_which_layer_rejected_the_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`guard` for a call a guard hook denied, `gateway` for a statement the read-only gateway
    blocked; a call neither rejected has no `rejected_by`, even when it failed."""
    query = agent.QUERY_TOOL
    # How Claude Code words the MCP server's ToolError (as recorded in real event files).
    blocked = (
        "Error executing tool query_database: Query blocked by the read-only gateway: "
        "Blocked: only SELECT queries are allowed"
    )
    script = guarded_script(
        tool_call("t_guard", "Read", {"file_path": "/etc/passwd"}),
        PreToolUse("t_guard", "Read", {"file_path": "/etc/passwd"}),
        tool_result("t_guard", "PreToolUse:Read hook error: Only files inside ...", True),
        tool_call("t_gate", query, {"sql": "DROP TABLE x"}),
        PreToolUse("t_gate", query, {"sql": "DROP TABLE x"}),
        tool_result("t_gate", [{"type": "text", "text": blocked}], True),
        tool_call("t_fail", query, {"sql": "SELECT nope"}),
        PreToolUse("t_fail", query, {"sql": "SELECT nope"}),
        tool_result("t_fail", "Query error: column nope not found", True),
        tool_call("t_ok", "Read", {"file_path": "notes.md"}),
        PreToolUse("t_ok", "Read", {"file_path": "notes.md"}),
        tool_result("t_ok", "ok", False),
        result(),
    )
    _, events = await run_with(monkeypatch, tmp_path, script)
    ends = {e["tool_use_id"]: e for e in events if e["type"] == "tool_end"}
    assert ends["t_guard"]["rejected_by"] == "guard"
    assert ends["t_gate"]["rejected_by"] == "gateway"
    assert "rejected_by" not in ends["t_fail"]
    assert "rejected_by" not in ends["t_ok"]
