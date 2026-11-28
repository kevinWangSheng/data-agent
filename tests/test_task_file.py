"""The task text saved outside the workspace for runs with the verifier layer (ticket 32): the main
agent and both verifiers are told where it is, and the guard lets them only Read it."""

import json
import shutil
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import duckdb
import pytest
from claude_agent_sdk import ResultMessage
from run_configs import load_config

from data_agent import agent
from data_agent.agent import Task
from data_agent.run_config import profile_config

# Quotes, a trailing space and no final newline: the file must keep the text byte for byte.
TASK_TEXT = 'Build `fct_orders`:\n  - "net" = gross - refunds \nKeep cancelled orders. ünïcode'

# DBT_PROMPT without the verifier layer's task-file note (ticket 32), kept here so runs without
# the layer can be compared to it. Its dbt-command sentence follows ticket 49 (`cd`, no
# profiles.yml edit), ticket 55 (a lone `echo $DB_TYPE`, file tools instead of `ls`/`cat`) and
# ticket 66 (an existing profiles.yml stays; one may be created when the task asks). Ticket 100
# moved dbt to dbt_execute and every other command to sandbox_exec (ADR-0010), and names
# dbt_execute's `project_dir` (its return round 1).
DBT_PROMPT_BEFORE = """\
Task type: dbt
Database: {database}. dbt writes to it only through the `dbt_execute` tool; you read it only \
through the `{server}` MCP tools.
Workspace (your working directory; the dbt project is this directory or one inside it): {workspace}
Run dbt against the database with `dbt_execute`, which finds the project in the workspace (name \
it with `project_dir` when the workspace holds several). Run \
every other command (Python, scripts, `dbt parse`, `dbt ls`, `dbt deps`) with `sandbox_exec`, \
which starts in the workspace. Do not edit an existing `profiles.yml`; create one when the task \
asks for it. When the task asks you to print `DB_TYPE`, run `echo $DB_TYPE` as a sandbox_exec \
call of its own. List, read and search files with the Glob, Read and Grep tools, and change them \
with Write and Edit, not with shell commands.

<task>
{task}
</task>

End with a final message that lists the models you created or changed, how the last dbt run went, \
then the assumptions you made.
"""

# Its last paragraph is the final-answer rule of ticket 68.
# Ticket 69 added the turn-limit line (both configs here run with the query limit of 50), ticket
# 100 the line on sandbox_exec.
QUERY_PROMPT_BEFORE = """\
Task type: query
Database: {database}, reachable only through the `{server}` MCP tools.
Workspace (your working directory): {workspace}
Turn limit: 50. Each response of yours that calls a tool uses one turn; once all 50 are used, the \
run ends with no answer. A response with no tool calls is your final answer.
When query results need computing, combining or plotting, do it in `sandbox_exec` and pass it the \
results with `data_files`.

<task>
{task}
</task>

End with a final message that gives the answer first. The answer holds only what the task asks \
for: no rows, columns or entities it did not ask about. Put each value right after its name, with \
no other column between them. Write names and text exactly as they appear in the data; do not \
shorten them or add an ellipsis. After the answer, state your assumptions in short sentences: no \
tables, no alternative answers or alternative methods.
"""

RESULT = ResultMessage(
    subtype="success",
    duration_ms=1,
    duration_api_ms=1,
    is_error=False,
    num_turns=1,
    session_id="s",
    usage={},
    total_cost_usd=0.0,
    result="done",
)


async def run_capturing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    task_type: str,
    config: str,
    benchmark: str | None = None,
) -> dict[str, Any]:
    """Run against a scripted SDK and keep what it was given, and the task file as seen mid-run.
    `config` is an ablation's layer file, read alone (the product's prompts) or, with `benchmark`,
    after that evaluation's base config (`run_config.profile_config`: its prompts, ticket 148)."""
    seen: dict[str, Any] = {}

    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        seen["prompt"], seen["options"] = prompt, options
        paths = [p for p in prompt.split() if p.rstrip(".").endswith("task.md")]
        seen["task_file"] = Path(paths[0].rstrip(".")) if paths else None
        if seen["task_file"] is not None:
            seen["content"] = seen["task_file"].read_bytes()
        seen["temp_files"] = sorted(p.name for p in temp.rglob("*"))
        yield RESULT

    # Temporary files land here, so a run that writes a task file shows it.
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setattr(agent, "query", fake_query)
    monkeypatch.setattr(shutil, "which", lambda *_, **__: "/usr/bin/dbt")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    db = workspace / "x.duckdb"
    duckdb.connect(str(db)).close()
    task = Task(text=TASK_TEXT, type=task_type, workspace=workspace, duckdb=db)  # pyright: ignore[reportArgumentType]
    outcome = await agent.run(
        task,
        load_config(config if benchmark is None else profile_config(benchmark, config)),
        tmp_path / "events",
        {"DATA_AGENT_API_KEY": "k"},
    )
    seen["events"] = [json.loads(line) for line in outcome.events_path.read_text().splitlines()]
    seen["workspace"] = workspace
    return seen


@pytest.mark.parametrize("config", ["full", "no-skill", "no-context"])
async def test_verifier_runs_save_the_task_text_outside_the_workspace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config: str
) -> None:
    seen = await run_capturing(monkeypatch, tmp_path, "dbt", config)
    task_file: Path = seen["task_file"]
    assert task_file is not None, seen["prompt"]
    assert task_file.is_absolute() and task_file.name == "task.md"
    assert seen["content"] == TASK_TEXT.encode()
    assert seen["workspace"].resolve() not in task_file.resolve().parents
    agents = seen["options"].agents
    assert set(agents) == {"verifier"}
    for definition in agents.values():
        assert str(task_file) in definition.prompt
    # Nothing is left behind once the run ends.
    assert not task_file.parent.exists()


async def test_the_runs_guard_lets_the_task_file_be_read_but_not_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen = await run_capturing(monkeypatch, tmp_path, "dbt", "full")
    task_file: Path = seen["task_file"]
    matchers = seen["options"].hooks["PreToolUse"]
    guard = next(m.hooks[0] for m in matchers if m.matcher and "Read" in m.matcher.split("|"))

    async def decision(tool: str, tool_input: dict[str, Any]) -> str:
        hook_input: Any = {
            "hook_event_name": "PreToolUse",
            "tool_name": tool,
            "tool_input": tool_input,
        }
        output: Any = await guard(hook_input, "u", {"signal": None})
        return output.get("hookSpecificOutput", {}).get("permissionDecision", "none")

    assert await decision("Read", {"file_path": str(task_file)}) == "none"
    assert await decision("Write", {"file_path": str(task_file), "content": "x"}) == "deny"


@pytest.mark.parametrize(
    ("task_type", "config"),
    [("dbt", "baseline"), ("dbt", "no-verifiers"), ("query", "full"), ("query", "baseline")],
)
async def test_runs_without_the_verifier_layer_keep_the_prompt_and_write_no_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, task_type: str, config: str
) -> None:
    """An evaluation's runs (their base config's `[prompts]`, ticket 148)."""
    benchmark = "data-eng-bench" if task_type == "dbt" else "dab"
    seen = await run_capturing(monkeypatch, tmp_path, task_type, config, benchmark)
    # The dictionary file of a context run (ticket 42) is the only other file a run writes there.
    assert [name for name in seen["temp_files"] if "task" in name] == []
    before = DBT_PROMPT_BEFORE if task_type == "dbt" else QUERY_PROMPT_BEFORE
    expected = before.format(
        server=agent.MCP_SERVER,
        database="DuckDB",
        workspace=seen["workspace"].resolve(),
        task=TASK_TEXT,
    )
    assert seen["prompt"] == expected
    assert "task.md" not in str(seen["options"].system_prompt)


@pytest.mark.parametrize("temp_in_workspace", [".", "tmp"])
def test_a_temp_dir_inside_the_workspace_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, temp_in_workspace: str
) -> None:
    # Codex P2 on PR #31: with `--workspace /tmp`, or TMPDIR inside the workspace, mkdtemp would put
    # task.md where the grader reads; the run must stop instead.
    workspace = tmp_path / "ws"
    temp = workspace / temp_in_workspace
    temp.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    with (
        pytest.raises(agent.ConfigError, match="inside the workspace"),
        agent.saved_task(TASK_TEXT, workspace),
    ):
        pass
    # Nothing but the temp dir itself is in the workspace.
    assert {p.resolve() for p in workspace.rglob("*")} <= {temp.resolve()}


def test_a_workspace_inside_the_temp_dir_still_gets_a_task_file_outside_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with agent.saved_task(TASK_TEXT, workspace) as path:
        assert path.read_bytes() == TASK_TEXT.encode()
        assert workspace.resolve() not in path.parents


# Ticket 55: in t47-screen every trial began with denials: `echo $DB_TYPE` joined to other
# commands, `ls`/`cat` for files, and Glob or `cat` on the task file, which only Read may open.
# Ticket 100: the shell is sandbox_exec and dbt runs through dbt_execute. Ticket 148: the
# `DB_TYPE` sentence is data-eng-bench's (its base config's `[prompts].dbt_rule`), not the
# product's.
def test_the_dbt_prompt_teaches_a_lone_echo_and_the_file_tools() -> None:
    text = " ".join(agent.DBT_PROMPT.split())
    assert "DB_TYPE" not in text
    assert "with the Glob, Read and Grep tools, and change them with Write and Edit" in text
    assert "Run dbt against the database with `dbt_execute`" in text
    assert "Bash" not in text
    rule = agent.dbt_rule(load_config(profile_config("data-eng-bench", "full")))
    assert "`echo $DB_TYPE` as a sandbox_exec call of its own" in rule


@pytest.mark.parametrize("config", ["baseline", "no-verifiers", "full"])
async def test_a_product_dbt_run_always_saves_and_names_the_task_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config: str
) -> None:
    """Ticket 148: a product run (no evaluation's `[prompts].task_file_note`) has the task file
    note whatever its layers, the file holds the task, and the prompt has no `DB_TYPE` sentence."""
    seen = await run_capturing(monkeypatch, tmp_path, "dbt", config)
    task_file: Path = seen["task_file"]
    assert task_file is not None, seen["prompt"]
    assert seen["content"] == TASK_TEXT.encode()
    assert agent.TASK_FILE_NOTE.format(path=task_file) in seen["prompt"]
    assert "DB_TYPE" not in seen["prompt"]
    assert not task_file.exists(), "the task file outlived the run"


async def test_a_product_query_run_ends_with_the_product_answer_rule(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen = await run_capturing(monkeypatch, tmp_path, "query", "full")
    assert seen["prompt"].endswith("</task>\n\n" + agent.PRODUCT_ANSWER_RULE)
    assert [name for name in seen["temp_files"] if "task" in name] == []


def test_the_task_file_note_says_to_open_it_with_read() -> None:
    note = " ".join(agent.TASK_FILE_NOTE.format(path="/tmp/t/task.md").split())
    assert "with the Read tool" in note
