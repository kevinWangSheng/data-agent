"""One `data-agent run`: one prompt on a Claude Agent SDK `ClaudeSDKClient` (ADR-0001 and its
Update 2026-11-17), recorded as an event file. A run is a single task, or a turn of a conversation
(`ConversationTurn`) that resumes the previous turn's session and takes the messages sent while it
runs (stdin steering, `query`).

The model is whatever `DATA_AGENT_*` names; those values go only to the SDK's subprocess, mapped to
the `ANTHROPIC_*` variables it reads, so the user's own Claude Code setup is untouched.
"""

import asyncio
import dataclasses
import fnmatch
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import AsyncGenerator, Container, Iterable, Iterator, Mapping, Sequence
from contextlib import ExitStack, aclosing, contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, NamedTuple, cast, get_args

import claude_agent_sdk
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookCallback,
    HookContext,
    HookInput,
    HookJSONOutput,
    HookMatcher,
    ModelUsage,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

# Not re-exported by the SDK; the pinned SDK version fixes where they live.
from claude_agent_sdk._cli_version import __cli_version__
from claude_agent_sdk.types import (
    EffortLevel,
    HookEvent,
    McpStdioServerConfig,
    SdkPluginConfig,
    SystemPromptFile,
)

from data_agent import sandbox as sandboxes
from data_agent import tracing, verifier_v2
from data_agent.config import (
    BASE_URL_ENV,
    BUILTIN_PLUGIN,
    DEFAULT_MODELS,
    DEFAULT_SOURCE,
    MODEL_ENV,
    PRICE_KEYS,
    ConfigFileError,
    EffectiveConfig,
    Key,
    default_config,
    load_effective_config,
)
from data_agent.context_tools import (
    Dictionary,
    DictionaryBuild,
    build_interruptible,
    dictionary_timeout,
    other_runs,
)
from data_agent.db_facts import HiddenSchemas, load_catalog
from data_agent.dbt_execute import DbtExecuteError, DbtRun, Target, check_outside
from data_agent.events import EventLog, known_secrets, mask, url_names, url_secrets
from data_agent.external_mcp import ExternalServers
from data_agent.gateway import (
    BLOCKED_PREFIX,
    TIMEOUT_SECONDS,
    DuckDBGateway,
    Gateway,
    PostgresGateway,
    QueryFailed,
    SourceLimits,
)
from data_agent.run_config import REPO_ROOT, RunConfig, skills_path
from data_agent.sandbox import (
    SKILLS_MOUNT,
    WORKDIR,
    Backend,
    SandboxRun,
    docker_lifecycle,
    docs_mounts,
    reaches_local_commands,
)
from data_agent.tool_annotations import CHAT_ENV
from data_agent.tool_spend import LEDGER_ENV, Ledger, RunState
from data_agent.tracing import (
    CliTrace,
    Emitter,
    LangfuseSettings,
    RunExport,
    RunFacts,
    TraceTier,
    langfuse_keys,
)
from data_agent.verifier_tools import SNAPSHOT_ENV
from data_agent.verifiers import (
    AGENT_TOOL,
    VERIFIER_NAMES,
    VERIFIERS_PROMPT,
    Emit,
    verifier_agents,
    verifier_hooks,
)
from data_agent.web.sources import DataSource
from data_agent.workspace_guard import (
    FILE_TOOLS,
    credential_files,
    is_credential,
    is_duckdb_name,
    named_or_linked,
    workspace_guard,
)

DEFAULT_BASE_URL = "https://api.deepseek.com/anthropic"
DEFAULT_MODEL = "deepseek-flash"

# The current Skills; a run config may name another version (RunConfig.skills_dir).
SKILLS_DIR = skills_path("skills")
# The Skills a run with the Skill tool off preloads (an evaluation's configs name them too).
QUERY_SKILLS = ("sql-workflow", "duckdb-sql")
# dbt-workflow first (plan §3); with the Skill tool off its Step 2 Skills are preloaded with it.
DBT_SKILLS = ("dbt-workflow", "dbt-write", "dbt-debugging", "duckdb-sql")
# With the Skill tool on (the product default, ticket 147) only the task type's workflow Skill is
# preloaded; the model loads the others through the Skill tool.
WORKFLOW_SKILLS = {"query": "sql-workflow", "dbt": "dbt-workflow"}
SKILL_TOOL = "Skill"
# The built-in Skill directory is the local plugin of this name (`skills/.claude-plugin/`).
PLUGIN_NAME = BUILTIN_PLUGIN
PLUGIN_MANIFEST_DIR = ".claude-plugin"
PLUGIN_MANIFEST = f"{PLUGIN_MANIFEST_DIR}/plugin.json"
# The lists above name DuckDB's dialect Skill; a run on another database swaps in its own.
DIALECT_SKILLS = {"duckdb": "duckdb-sql", "postgres": "postgres-sql"}
DATABASE_NAMES = {"duckdb": "DuckDB", "postgres": "PostgreSQL"}
# Written into a wheel at build time (hatch_build.py); absent in a source checkout.
BUILD_COMMIT = Path(__file__).resolve().parent / "BUILD_COMMIT"

# The MCP server's name in the SDK session; its tools appear as mcp__data__<tool>.
MCP_SERVER = "data"
QUERY_TOOL = f"mcp__{MCP_SERVER}__query_database"
# Served only to a conversation turn (spec decision 8); calling it ends the turn
# (`clarification_hooks`).
CLARIFICATION_TOOL = f"mcp__{MCP_SERVER}__clarification"
# Memory's proposal tool (ticket 178), served with Memory on only.
REMEMBER_TOOL = f"mcp__{MCP_SERVER}__remember"
# Every run's built-in tools (ADR-0010): the file tools, kept in the workspace and off credential
# files by the workspace guard. Shell commands and code go to the MCP server's sandbox_exec, and
# dbt reaches the database only through its dbt_execute.
BUILTIN_TOOLS: list[str] = list(FILE_TOOLS)
# Never loaded, and denied outright: the shell runs in the sandbox, not on the agent's machine.
DENIED_TOOLS: list[str] = ["Bash"]
# Loaded only with the run-level `network` switch (`data-agent run --network`, ticket 98), which the
# product's entries pass and no evaluation does. Without it they are denied outright as well as left
# out of the tools: benchmark solutions are public, and the official data-eng-bench configs turn web
# lookup off the same way (`disallowed_tools: WebSearch,WebFetch`).
WEB_TOOLS: list[str] = ["WebSearch", "WebFetch"]
# The run-level reasoning effort (`--effort`, ticket 104): a value of the main model's `efforts`
# (`ModelSettings.effort_error`; any value for a model without them). These are the default
# models' (`config.DEEPSEEK_EFFORTS`), the values DeepSeek's Anthropic format takes as
# `output_config.effort`. Unset, the options pass none and the Claude Code CLI sends its own: the
# `effortLevel` of the user settings the session loads, else `high` (CLI 2.1.301).
Effort = Literal["low", "high", "max"]
EFFORTS: tuple[Effort, ...] = get_args(Effort)
# The CLI's effort variable, which wins over `--effort` (CLI 2.1.301): a run given an effort sets it
# to the same value, so one the shell exported cannot change what is sent while the record says
# otherwise. A run without an effort leaves it as inherited.
EFFORT_ENV = "CLAUDE_CODE_EFFORT_LEVEL"

# Memory's one switch (.scratch/memory/spec.md "开关与生效条件", ADR-0013). The CLI's own auto
# memory is off for every run (`sdk_env`, decisions.md C2) unless the run is given its snapshot
# directory (`build_options`' `memory_dir`); the CLI reads the variable as off only when it is a
# true value (spike 2026-12-07 §3.3), so a run with Memory on sets it blank. The data server's
# switch for the `remember` tool is set either way, as `CHAT_ENV` is.
AUTO_MEMORY_OFF_ENV = "CLAUDE_CODE_DISABLE_AUTO_MEMORY"
MEMORY_ENV = "DATA_AGENT_MEMORY"
AUTO_MEMORY_DIRECTORY = "autoMemoryDirectory"
# Why a run's Memory is off, recorded in its `version` event (`memory_record`; ticket 174's
# contract 5): no snapshot given (a single run, every evaluation), or the server's reason
# (`data-agent run --memory-off`): the deployment's `memory.enabled` is off, rendering the
# snapshot failed, the run-start location check failed, or a platform without Memory.
NO_SNAPSHOT = "no_snapshot"
MemoryOffReason = Literal["disabled", "snapshot_failed", "unsafe_location", "platform"]
MEMORY_OFF_REASONS: tuple[MemoryOffReason, ...] = get_args(MemoryOffReason)


def memory_record(
    memory_dir: Path | None,
    off_reason: MemoryOffReason | None = None,
    dropped: Sequence[str] = (),
) -> dict[str, Any]:
    """The `version` event's `memory`: whether the run has Memory on, and why not when off
    (`NO_SNAPSHOT` unless the server gave a reason); `dropped` names the sources the server left
    out of the snapshot."""
    on = memory_dir is not None
    return {
        "enabled": on,
        "reason": None if on else (off_reason or NO_SNAPSHOT),
        "dropped": list(dropped) if on else [],
    }


SYSTEM_PROMPT = """\
You are a data agent. You answer questions about a user's data by exploring the database and \
running SQL, then reply with the answer.

All database access goes through the `{server}` MCP tools, which are read-only. Work only from \
what the tools show you; do not guess table names, column names or values.
"""

# Added only when the run has several data sources (ticket 89), after nao's
# `ConfiguredDatabasesBlock` (two databases or more): their names and kinds, never where they are.
DATABASES_HEADING = "## Databases"
DATABASES_PROMPT = (
    """
"""
    + DATABASES_HEADING
    + """

This run has several databases. Every `{server}` tool that reads data takes a `database` argument, \
which must be one of these names:
{databases}
Pick the database from these names and what the tools show you of each. One query runs on one \
database: SQL cannot join tables of two databases. When a question needs data from more than one, \
query each database on its own and combine the results.
"""
)

# Appended only when the run config turns the Skill layer on.
SKILLS_PROMPT = """
Follow these skills.

{skills}
"""

# Appended to a conversation turn's system prompt only (spec decision 8, after nao's system prompt,
# `apps/backend/src/components/ai/system-prompt.tsx`): single runs and evaluations have no
# clarification tool, and their prompts stay as they were (decision 19).
CLARIFICATION_PROMPT = """
This is a conversation with the user, and you may ask them a question. When the question can be \
read in ways that give different results (which rows count, how a measure is defined, which \
period) and neither the conversation nor the data settles which one is meant, call \
`clarification` with one short question and 2 to 5 options instead of answering. That ends your \
turn; the option the user picks comes as the next message. Look at the data first when it can \
tell you whether the readings differ. Ask only then: when every reading gives the same result, or \
the conversation already says which one is meant, answer and state the reading you chose among \
your assumptions. Never ask a question in plain text.
"""

# The charting rule (ticket 119, .scratch/charts/spec.md "画图规则", after the "Chart Rules" of
# nao's system prompt, apps/backend/src/components/ai/system-prompt.tsx), in a `--charts` run
# only: no evaluation passes the switch.
CHARTS_PROMPT = """
You can show charts in your answer with `display_chart`. It draws the rows of one query_database \
result by the id at the end of that result (`query_id`); only the ids of this run's queries are \
valid (in a conversation, this turn's), so query again rather than cite an earlier turn's id. \
Chart only to compare categories, show a trend over time, or show how a whole splits into parts \
or how values are spread, and only when the result has enough points to show it. Do not chart a \
single number or a result of two or three rows. Show at most one or two charts in an answer. \
The text answer must be complete without the charts: they only add to it, so never write "see \
the chart" in place of a result.
"""

# Appended only with Memory on (ticket 178, decisions.md M4 and M20): when to propose a memory and
# how to use the ones read. The same rules are the `remember` tool's description; not in a Skill.
MEMORY_PROMPT = f"""
## Memory

This deployment keeps a shared memory of facts and definitions about its data sources, approved \
by an admin. Each of its lines reads `- [<kind> #<id>] <text>`: the number after `#` is that \
memory's id. The memory you were given is a reference, not ground truth. When the data disproves \
a fact, say so and propose a correction with `{REMEMBER_TOOL}`, setting `replaces` to the id of \
the memory it corrects. When a definition does not match how the fields are implemented, explain \
the mismatch or ask the user which they mean.

Each user message comes after a line `[message id: <id>]`; each query_database result ends with \
its id (`query_N`). When the user plainly states in this turn how a measure or term of a data \
source is defined ("For us, X is …", "X means …", "we define X as …"), propose it with \
`{REMEMBER_TOOL}` as a `definition` citing their message id, even when they did not ask you to \
remember it and even when this question uses it: the definition is not this question's answer. \
Propose a shared usage convention the user states plainly the same way, as a `preference`. One \
proposal per stated definition or convention, and none for one the memory you were given already \
holds; your own reading of a term the user did not define is not one. Facts are different, and \
their bar is high: propose a fact about a table or a pitfall in the data only when a query of this \
turn showed it and it will help later conversations on that data source (cite the `query_N`; name \
the table, the condition and when it was checked). An earlier turn's ids are not accepted. Most \
runs without a stated definition propose nothing; never propose this question's answer, a personal \
preference, or something you are unsure of. \
Propose before your final answer, and still give the complete final answer afterwards.
"""

# The product's final-answer rule of query tasks (ticket 148, decisions.md Q8), the end of the
# query prompt unless `[prompts].answer_rule` gives another. The evaluations' config files give
# theirs (`evals/profiles/*.toml`): the rule of ticket 68, written for DAB's grader (no tables, no
# alternatives; ADR-0005 Update 2026-11-14), which a user reading an answer does not need.
PRODUCT_ANSWER_RULE = """\
End with a final message that gives the answer first. Write names and values exactly as they \
appear in the data. Show several rows or values as a table when that is easier to read. After the \
answer, state the assumptions you made, such as how you read the question, which rows you \
counted, or which period you used.
"""

# The query prompts' line on code (ticket 100), shared with the DAB runner's task prompt.
SANDBOX_RULE = """\
When query results need computing, combining or plotting, do it in `sandbox_exec` and pass it the \
results with `data_files`.
"""

# After the workspace line of a run whose sandbox_exec is the docker backend (ticket 100): the
# container has the workspace at WORKDIR, the other tools see it on the host. The local backend
# runs commands on the host, at the same path.
DOCKER_PATHS_RULE = (
    f"In `sandbox_exec` the workspace is at `{WORKDIR}`: write paths in sandbox commands under "
    f"`{WORKDIR}` or relative to it, and the workspace path above with Read, Glob, Grep, Write "
    "and Edit.\n"
)


# What a query run with `--charts` says in place of SANDBOX_RULE (ticket 119): a chart is
# display_chart's, not a plot made in the sandbox. SANDBOX_RULE stays as it is for every other
# run, the DAB prompt included.
CHARTS_SANDBOX_RULE = """\
When query results need computing or combining, do it in `sandbox_exec` and pass it the results \
with `data_files`. Show a chart with `display_chart`, not by plotting in `sandbox_exec`.
"""


def docker_paths_note(sandbox: Backend | None) -> str:
    return DOCKER_PATHS_RULE if sandbox == "docker" else ""


QUERY_PROMPT = (
    """\
Task type: query
Database: {database}, reachable only through the `{server}` MCP tools.
Workspace (your working directory): {workspace}
{docker_paths_note}{turn_limit}
"""
    + SANDBOX_RULE
    + """
<task>
{task}
</task>

{answer_rule}"""
)
# The query prompt of a run with `--charts`.
CHARTS_QUERY_PROMPT = QUERY_PROMPT.replace(SANDBOX_RULE, CHARTS_SANDBOX_RULE)

# The query prompts' turn line (ticket 69); TurnBudget reminds the agent as the turns run out.
TURN_LIMIT = (
    "Turn limit: {max_turns}. Each response of yours that calls a tool uses one turn; once all "
    "{max_turns} are used, the run ends with no answer. A response with no tool calls is your "
    "final answer."
)

DBT_SYSTEM_PROMPT = """\
You are a data agent. You build and fix the models of a user's dbt project, materialize them with \
`dbt run`, and check the results.

All database access goes through the `{server}` MCP tools, which are read-only. The only way to \
change data is to edit the dbt project and run dbt with the `dbt_execute` tool. Work only from \
what the tools and the project files show you; do not guess table names, column names or values.
"""

DBT_PROMPT = """\
Task type: dbt
Database: {database}. dbt writes to it only through the `dbt_execute` tool; you read it only \
through the `{server}` MCP tools.
Workspace (your working directory; the dbt project is this directory or one inside it): {workspace}
{docker_paths_note}\
Run dbt against the database with `dbt_execute`, which finds the project in the workspace (name \
it with `project_dir` when the workspace holds several). Run \
every other command (Python, scripts, `dbt parse`, `dbt ls`, `dbt deps`) with `sandbox_exec`, \
which starts in the workspace. Do not edit an existing `profiles.yml`; create one when the task \
asks for it. {dbt_rule}List, read and search files with the Glob, Read and Grep tools, and change \
them with Write and Edit, not with shell commands.

<task>
{task}
</task>
{task_file_note}
End with a final message that lists the models you created or changed, how the last dbt run went, \
then the assumptions you made.
"""


# Added to DBT_PROMPT on every product dbt run (ticket 148); an evaluation's config file
# (`[prompts].task_file_note = "with_verifiers"`) adds it only when the verifier layer is on, as
# before (ticket 32), so its runs without the layer stay comparable with earlier ones.
TASK_FILE_NOTE = """
The task above is also saved, read-only, at {path}. Open it with the Read tool (Glob cannot \
reach it), and re-read it there whenever you need its exact wording, for example after \
your context is compacted.
"""

# The system prompt's sections for the business context a config gives (ticket 148), each only
# when there is some: the data sources' `description` and `docs` (spec "分节" `[sources.<名字>]`),
# then the text of the `[instructions].files`. The user's text is added as it is, never through
# `str.format`.
SOURCES_HEADING = "## Data sources"
SOURCES_INTRO = (
    "What the user says about the data sources. A docs directory is read-only: read it with the "
    "Read, Glob and Grep tools at the path given."
)
# Ticket 169: a source's docs directory in full, after its `Docs:` line, when the config turns it
# on (`docs_in_prompt`) and its files hold no more than the limit (`docs_in_prompt_max_bytes`);
# both are `[sources.<name>]` keys, these their defaults.
DOCS_IN_PROMPT_MAX_BYTES = 102_400
DOCS_FILES_NOTE = "  Its files follow in full ({count} {files}, {size} bytes)."
DOCS_SKIPPED_NOTE = "  Not in this prompt, not UTF-8 text: {names}."
DOCS_OVER_NOTE = (
    "  The directory holds {size} bytes, more than the {limit} bytes of "
    "`docs_in_prompt_max_bytes`, so its files are not in this prompt."
)
DOCS_FILE_HEADING = "### `{source}` docs: `{path}`"
# Where a run writes its system prompt when the docs are in it (`prompt_option`): a directory of
# the events directory's, named after the event file (as `DbtRun`'s `profiles/`).
PROMPTS_DIR = "prompts"
INSTRUCTIONS_HEADING = "## Instructions"
INSTRUCTIONS_INTRO = "The user's instructions for this work. Follow them."


@contextmanager
def run_directory(workspace: Path, prefix: str) -> Iterator[Path]:
    """A directory of this run's own outside the workspace (whose contents the grader reads),
    removed when the run ends. Raises ConfigError when the temp dir is the workspace or inside
    it (`--workspace /tmp`)."""
    base = Path(tempfile.gettempdir()).resolve()
    root = workspace.resolve()
    if base == root or root in base.parents:
        raise ConfigError(
            f"the temp dir {base} is inside the workspace {root}, so the run's files would be "
            "too; set TMPDIR to a directory outside the workspace"
        )
    directory = Path(tempfile.mkdtemp(prefix=prefix, dir=base))
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)


@contextmanager
def saved_task(text: str, workspace: Path) -> Iterator[Path]:
    """The task text, byte for byte, in a read-only file of its own outside the workspace. The
    verifiers judge the models against it."""
    with run_directory(workspace, "data-agent-task-") as directory:
        path = directory / "task.md"
        path.write_bytes(text.encode())
        path.chmod(0o444)
        yield path


@contextmanager
def taken_snapshot(workspace: Path) -> Iterator[Path]:
    """The dbt projects' logic files as they are before the agent starts (ticket 45, spec
    "快照"), kept outside the workspace for the MCP tools; the agent's Read cannot reach it.
    `take_snapshot` is looked up on the package so a test can replace it."""
    with run_directory(workspace, "data-agent-snapshot-") as directory:
        yield verifier_v2.take_snapshot(workspace, directory / "snapshot")


@contextmanager
def prebuilt_dictionary(
    gateway: Gateway,
    workspace: Path,
    emit: Emit,
    database: str | None = None,
    hidden: HiddenSchemas | None = None,
    cache: Path | None = None,
    source: str | None = None,
    origin: str | None = None,
) -> Iterator[Path]:
    """The value dictionary (ticket 42), built before the agent starts and written as JSON
    outside the workspace for the MCP server to read; its coverage is recorded as the
    `dictionary` event, which names the `database` of a run with several. The build counts
    toward the run's time, not the agent's first tool call; a signal during it cancels the
    build and ends the run. `hidden` is the data source's schema choice (`other_runs` when
    None). With `cache` (a product run's, ticket 144; never an evaluation's) a dictionary built
    before on the same catalog of the same data source (`source`, its name, and `origin`, the
    database the config names for it) is reused (`cached_dictionary`), and the event says
    `cached`."""
    with run_directory(workspace, "data-agent-dictionary-") as directory:
        hidden = other_runs(None) if hidden is None else hidden
        cached = (
            None if cache is None else cached_dictionary(gateway, hidden, cache, source, origin)
        )
        dictionary = None if cached is None else cached.load()
        if dictionary is None:
            dictionary = build_interruptible(
                DictionaryBuild(
                    gateway, statement_timeout=dictionary_timeout(gateway), hidden=hidden
                )
            )
            if cached is not None:
                cached.save(dictionary)
        coverage = dictionary.coverage
        emit(
            "dictionary",
            **({"database": database} if database is not None else {}),
            **{k: v for k, v in asdict(coverage).items() if k != "not_profiled"},
            tables_not_profiled=len(coverage.not_profiled),
            **({} if cached is None else {"cached": cached.hit}),
        )
        path = directory / "dictionary.json"
        dictionary.save(path)
        yield path


@contextmanager
def prebuilt_dictionaries(
    sources: Sequence[DataSource],
    workspace: Path,
    env: Mapping[str, str],
    emit: Emit,
    limits: Mapping[str, SourceLimits] | None = None,
    cache: Path | None = None,
    origins: Mapping[str, str] | None = None,
) -> Iterator[dict[str, Path]]:
    """`prebuilt_dictionary` for each of several data sources, in order: the files by name."""
    with ExitStack() as stack:
        yield {
            source.name: stack.enter_context(
                prebuilt_dictionary(
                    source_gateway(source, env, source_limit(limits, source.name)),
                    workspace,
                    emit,
                    source.name,
                    schema_choice(source_limit(limits, source.name)),
                    cache,
                    source.name,
                    (origins or {}).get(source.name),
                )
            )
            for source in sources
        }


def source_limit(limits: Mapping[str, SourceLimits] | None, name: str | None) -> SourceLimits:
    """A data source's limits by name; the code's when it has none."""
    return (limits or {}).get(name or "", SourceLimits())


def schema_choice(limits: SourceLimits) -> HiddenSchemas:
    """What the dictionary built before the run leaves out: every scratch schema (the run has
    written none yet) and the data source's schema choice."""
    return other_runs(None, limits.include_schemas, limits.exclude_schemas)


# Bumped when a cached dictionary of an earlier version would no longer do.
DICTIONARY_CACHE_VERSION = 1


@dataclass
class CachedDictionary:
    """A dictionary file in the cache directory, named by its catalog's hash (spec "产品默认与
    入口": by data source, keyed by the catalog's hash). `hit` once it was read."""

    path: Path
    hit: bool = False

    def load(self) -> Dictionary | None:
        try:
            dictionary = Dictionary.load(self.path)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        self.hit = True
        return dictionary

    def save(self, dictionary: Dictionary) -> None:
        """Kept only when the build read every table it meant to: a failed or cut-off build, or
        one that left a table out (its statement failed or timed out), is built again next time.
        Written whole or not at all. It holds sampled values, so the directory is the user's alone
        (0700) and the file too (0600), whatever the umask."""
        coverage = dictionary.coverage
        if coverage.error is not None or coverage.timed_out or coverage.not_profiled:
            return
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.path.parent.chmod(0o700)
            partial = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}")
            os.close(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            dictionary.save(partial)
            partial.chmod(0o600)
            partial.replace(self.path)
        except OSError:
            return


def cached_dictionary(
    gateway: Gateway,
    hidden: HiddenSchemas,
    cache: Path,
    source: str | None = None,
    origin: str | None = None,
) -> CachedDictionary | None:
    """The cache entry of the data source's catalog as the agent sees it (its schema choice
    applied): the data source, its database, the schema choice and every table and column. None
    when the catalog cannot be read; the build then goes on without the cache. The data source
    is its name (spec: by data source) and its database: `origin`, the database the config names
    for it (a DuckDB source's file, so a web dbt run's per-run copy reuses the source's
    dictionary, and two configs' sources of one name at other files keep their own), else the
    gateway's own identity (the file, the URL's hash)."""
    identity = getattr(gateway, "identity", None)
    if identity is None:
        return None
    try:
        catalog = load_catalog(gateway.query, hidden)
    except QueryFailed:
        return None
    key = {
        "version": DICTIONARY_CACHE_VERSION,
        "source": source,
        "database": identity() if origin is None else origin,
        "shown": hidden.shown("schema"),
        "catalog": [
            [table.schema, table.name, table.kind, [list(column) for column in table.columns]]
            for table in catalog
        ],
    }
    digest = hashlib.sha256(json.dumps(key, default=str).encode()).hexdigest()
    return CachedDictionary(cache / f"{digest}.json")


def dictionary_cache_dir(env: Mapping[str, str]) -> Path | None:
    """Where product runs keep their value dictionaries: `$XDG_CACHE_HOME/data-agent/
    dictionaries`, else `~/.cache/...` under `env["HOME"]`; None without either."""
    base = env.get("XDG_CACHE_HOME") or (
        str(Path(env["HOME"]) / ".cache") if env.get("HOME") else ""
    )
    return Path(base) / "data-agent" / "dictionaries" if base else None


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    cached_input: float
    output: float


def price_of(entry: Mapping[str, Any]) -> Price | None:
    """A `[models.<name>]` table's price; None without one (`ModelSettings.from_config` refuses a
    table with only some of the three)."""
    if not all(entry.get(key) is not None for key in PRICE_KEYS):
        return None
    return Price(*(float(entry[key]) for key in PRICE_KEYS))


# The code defaults' prices (`config.DEFAULT_MODELS`, where their sources are noted), by model.
PRICES: dict[str, Price] = {
    name: price for name, entry in DEFAULT_MODELS.items() if (price := price_of(entry)) is not None
}

# What the bundled CLI charges a model it has no price for: its fallback table ($5 input, $25
# output, $6.25 5-minute cache write, $0.50 cache read per 1M, in the CLI's own source; ticket 09
# measured SDK ~$1 for ~$0.035 at PRICES). Uncached input takes the cache-write rate, the higher
# of the two rates it covers.
SDK_UNKNOWN_MODEL_PRICE = Price(input=6.25, cached_input=0.5, output=25)
# The CLI's 5-minute cache-write rate over a model's input rate ($6.25 / $5 in the table above):
# a model the CLI has its own price for is charged this much more for input written to the cache.
SDK_CACHE_WRITE_FACTOR = 1.25


def priced_usd(price: Price, uncached: int, cached: int, output: int) -> float:
    return (uncached * price.input + cached * price.cached_input + output * price.output) / 1e6


def backstop_usd(budget: float, price: Price) -> float | None:
    """The cap handed to the SDK for a run capped by `Spend` at `price`: a backstop, scaled by the
    largest ratio of the SDK's rate to ours, so the SDK's figure cannot reach it while ours is
    under `budget`. The SDK's rate is taken as the larger of its fallback and ours (input: ours
    times SDK_CACHE_WRITE_FACTOR, since our input rate also covers cache writes): a model the
    bundled CLI has its own price for (a Claude model, priced above the fallback) is charged at
    that price, which a `[models.*]` table priced at it matches. No factor bounds the SDK's charge
    for tokens free at `price`: with any rate 0 there is no backstop (None), and `Spend` is the
    only cap."""
    sdk = SDK_UNKNOWN_MODEL_PRICE
    rates = list(
        zip(
            (sdk.input, sdk.cached_input, sdk.output),
            (price.input, price.cached_input, price.output),
            strict=True,
        )
    )
    if any(rate <= 0 for _, rate in rates):
        return None
    own = (price.input * SDK_CACHE_WRITE_FACTOR, price.cached_input, price.output)
    return budget * max(
        max(sdk_rate, charged) / rate for (sdk_rate, rate), charged in zip(rates, own, strict=True)
    )


class Tokens(NamedTuple):
    """Tokens of one model call, or of several summed."""

    uncached: int  # input, including tokens written to the cache (billed as fresh input)
    cached: int
    output: int


def usage_tokens(usage: Mapping[str, Any]) -> Tokens:
    """Uncached input counts the tokens written to the cache too, billed as fresh input."""
    return Tokens(
        int(usage.get("input_tokens") or 0) + int(usage.get("cache_creation_input_tokens") or 0),
        int(usage.get("cache_read_input_tokens") or 0),
        int(usage.get("output_tokens") or 0),
    )


class TranscriptError(Exception):
    """A subagent transcript is missing or not in the line format `transcript_usage` reads."""


class TranscriptUnfinished(TranscriptError):
    """The transcript's last call has no final usage yet: the CLI is still writing it."""


# How long the SubagentStop hook waits for the CLI to finish writing the transcript; the final
# usage line of the subagent's last call is written after the hook is called (ticket 15 run).
TRANSCRIPT_WAIT_S = 5.0


def transcript_usage(path: Path) -> dict[str, Tokens]:
    """The model calls in a subagent's transcript (the CLI's `subagents/agent-<id>.jsonl`), by
    message id.

    The format is the CLI's own and undocumented (a real sample is
    tests/fixtures/subagent_transcript.jsonl, written by CLI 2.1.301): one JSON object per line; a
    model call is one `"type": "assistant"` line per content block, each with `message.id` and
    `message.usage`, the last with the call's final usage and its `message.stop_reason`. Up to
    2.1.306 the earlier lines had no output yet and a null stop_reason; from 2.1.307 every line
    carries the final usage and stop reason (docs/research/2026-11-23-sdk-upgrade-0.2.187.md §2.3).
    Taking each call's last line reads both the same.
    """
    try:
        lines = path.read_text().splitlines()
    except OSError as exc:
        raise TranscriptError(f"cannot read the subagent transcript {path}: {exc}") from exc
    calls: dict[str, Tokens] = {}
    finished: dict[str, bool] = {}
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            if entry.get("type") != "assistant":
                continue
            message = entry["message"]
            usage = message["usage"]
            if not {"input_tokens", "output_tokens"} <= usage.keys():
                raise KeyError("input_tokens/output_tokens")
            calls[str(message["id"])] = usage_tokens(usage)
            finished[str(message["id"])] = message.get("stop_reason") is not None
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise TranscriptError(f"subagent transcript {path} line {number}: {exc!r}") from exc
    if not calls:
        raise TranscriptError(f"no model calls in the subagent transcript {path}")
    if not all(finished.values()):
        raise TranscriptUnfinished(f"the subagent transcript {path} has an unfinished call")
    return calls


async def finished_transcript_usage(path: Path) -> dict[str, Tokens]:
    """`transcript_usage` once the CLI has finished writing the transcript."""
    deadline = time.monotonic() + TRANSCRIPT_WAIT_S
    while True:
        try:
            return transcript_usage(path)
        except TranscriptUnfinished:
            if time.monotonic() >= deadline:
                raise
        await asyncio.sleep(0.05)


@dataclass
class Spend:
    """A run's spend at PRICES while it runs, capped at the run config's `max_budget_usd`.

    Main-thread calls are priced from the SDK's partial messages (`include_partial_messages`):
    message_start, then message_delta with the call's final usage. The per-block
    AssistantMessages carry the usage from the start of the response, with no output.

    The verifiers stream no partial messages and only some of their calls, so each is priced
    when it stops, from the transcript the CLI wrote (`hooks`). The CLI's own subagents
    (activity summaries, compaction) are not counted here: a run the SDK ends prices them from
    `model_usage`, and its result says what this cap missed (`unmetered`). A transcript that
    cannot be read is recorded as an error event. With an SDK backstop (`backstop`) it turns this
    cap off: what is left to count would understate the spend, so the run ends through the SDK,
    under the SDK's cap, and its result prices the SDK's `model_usage` (`result_fields`), as
    every run the SDK ends does. Without one (a free rate) no cap is left that counts that
    verifier, so the run stops at its next message (`unread`, ticket 165): a priced run never
    goes on without a cap.

    The cap is checked only between two main-thread calls, after a call that used tools or hit
    its output limit, and not while a subagent runs: a run may pass it by its last main call and
    the subagents it started (human decision 2026-10-16), and a final answer that passes it is
    kept.

    With a `ledger` (`tool_ledger`), the model calls the tool servers make (classify_text) count
    too: this cap publishes its own spend there for the tools to keep to the budget, and adds the
    tools' tokens to its spend and to every result event (`tool_fields`). A tool call that is
    still running when the run ends is counted as far as it got.
    """

    price: Price
    budget: float
    main: dict[str, Tokens] = field(default_factory=dict)
    subagents: dict[str, Tokens] = field(default_factory=dict)  # from transcripts
    transcript_failed: bool = False
    # The verifier whose transcript could not be read when there is no SDK backstop: the run stops.
    unread: str | None = None
    running: set[str] = field(default_factory=set)  # subagents started and not yet stopped
    # After a main call that used tools or hit its output limit, until the next starts: the cap
    # may be checked then.
    between_calls: bool = False
    stopped: bool = False
    ledger: Ledger | None = None
    # The main call in progress: its id, its usage at message_start, whether it used tools.
    _call: str | None = None
    _call_start: dict[str, Any] = field(default_factory=dict)
    _call_uses_tools: bool = False

    def observe(self, message: Any) -> None:
        if isinstance(message, StreamEvent) and message.parent_tool_use_id is None:
            event = message.event
            if event.get("type") == "message_start":
                self._call = str(event["message"]["id"])
                self._call_start = dict(event["message"].get("usage") or {})
                self._call_uses_tools = False
                self.between_calls = False
                self.running.clear()  # the main thread waits for its subagents
                self.main[self._call] = usage_tokens(self._call_start)
                self.publish()
            elif event.get("type") == "message_delta" and self._call is not None:
                final = {k: v for k, v in (event.get("usage") or {}).items() if v is not None}
                self.main[self._call] = usage_tokens(self._call_start | final)
                # A response cut at its output limit is no final answer: the CLI calls again.
                cut = (event.get("delta") or {}).get("stop_reason") == "max_tokens"
                self.between_calls = self._call_uses_tools or cut
                self.publish()
        elif isinstance(message, AssistantMessage) and message.parent_tool_use_id is None:
            if any(isinstance(block, ToolUseBlock) for block in message.content):
                self._call_uses_tools = True

    def hooks(self, emit: Emit) -> dict[HookEvent, list[HookMatcher]]:
        """Hooks that follow the verifiers and price each one from its transcript when it
        stops."""

        async def start(
            hook_input: HookInput, tool_use_id: str | None, context: HookContext
        ) -> HookJSONOutput:
            fields = dict(hook_input)
            if fields.get("agent_type") in VERIFIER_NAMES:
                self.running.add(str(fields.get("agent_id")))
            return {}

        async def stop(
            hook_input: HookInput, tool_use_id: str | None, context: HookContext
        ) -> HookJSONOutput:
            fields = dict(hook_input)
            if fields.get("agent_type") not in VERIFIER_NAMES:
                return {}
            path = fields.get("agent_transcript_path")
            try:
                if not isinstance(path, str) or not path:
                    raise TranscriptError("SubagentStop gave no agent_transcript_path")
                self.subagents |= await finished_transcript_usage(Path(path))
                self.publish()
            except TranscriptError as exc:
                self.transcript_failed = True
                if self.backstop() is None:
                    self.unread = f"{fields.get('agent_type')} {fields.get('agent_id')}"
                    error = f"{exc}; {self.unread_text()}, so the run stops"
                else:
                    error = (
                        f"{exc}; the price-table cap is off for the rest of the run, which ends "
                        "through the SDK (its cap still on) and is priced from its model_usage"
                    )
                emit("error", source="spend", error=error)
            finally:
                self.running.discard(str(fields.get("agent_id")))
            return {}

        return {
            "SubagentStart": [HookMatcher(hooks=[start])],
            "SubagentStop": [HookMatcher(hooks=[stop])],
        }

    def tokens(self) -> Tokens:
        calls = (self.subagents | self.main).values()
        return Tokens(
            sum(c.uncached for c in calls),
            sum(c.cached for c in calls),
            sum(c.output for c in calls),
        )

    def tool_tokens(self) -> Tokens:
        if self.ledger is None:
            return Tokens(0, 0, 0)
        return Tokens(*self.ledger.tool_tokens())

    def model_cost_usd(self) -> float:
        """The run's own model calls (main thread and verifiers), the tools' not included."""
        return priced_usd(self.price, *self.tokens())

    def cost_usd(self) -> float:
        return self.model_cost_usd() + priced_usd(self.price, *self.tool_tokens())

    def publish(self) -> None:
        """Write the budget, the price and the run's own spend to the ledger for the tools."""
        if self.ledger is None:
            return
        self.ledger.publish(
            RunState(
                budget_usd=self.budget,
                spent_usd=self.model_cost_usd(),
                input_price=self.price.input,
                cached_input_price=self.price.cached_input,
                output_price=self.price.output,
            )
        )

    def tool_fields(self) -> dict[str, Any]:
        """The tools' tokens and cost for a result event; nothing when no tool called a model."""
        tokens = self.tool_tokens()
        if not any(tokens):
            return {}
        return {
            "tool_uncached_input_tokens": tokens.uncached,
            "tool_cached_input_tokens": tokens.cached,
            "tool_output_tokens": tokens.output,
            "tool_cost_usd": priced_usd(self.price, *tokens),
        }

    def with_tools(self, fields: dict[str, Any]) -> dict[str, Any]:
        """A result event of a run the SDK ended (its cost is the SDK's tokens only), with the
        tools' spend added to `cost_usd`."""
        tools = self.tool_fields()
        if not tools:
            return fields
        return fields | tools | {"cost_usd": fields["cost_usd"] + tools["tool_cost_usd"]}

    def backstop(self) -> float | None:
        """The cap handed to the SDK (`backstop_usd`), None for none."""
        return backstop_usd(self.budget, self.price)

    def unread_text(self) -> str:
        """Why a run without an SDK backstop stops after a verifier's transcript failed."""
        return (
            f"the spend of {self.unread} cannot be read and this run has no other cap (no SDK "
            "cap: the model has a free rate)"
        )

    def passed(self) -> bool:
        """Whether spend is over the budget, the cap being on: it is off once a transcript
        failed (with an SDK backstop the run ends under the SDK's cap; without one it stops,
        `unread`)."""
        return not self.transcript_failed and self.cost_usd() > self.budget

    def check(self) -> bool:
        """Whether the run is to stop now: a verifier's spend went uncounted with no SDK cap
        (at once), or the cap may be checked and spend is over it."""
        if self.unread is not None:
            self.stopped = True
            return True
        if self.running or not self.between_calls:
            return False
        self.stopped = self.passed()
        return self.stopped

    def unmetered(self, result: dict[str, Any]) -> dict[str, Any]:
        """For a run the SDK ended: `unmetered_cost_usd`, the spend in the result (the SDK's
        `model_usage`, every subagent included) that this cap did not count, if there is any.
        After a failed transcript the gap is expected and already an error event."""
        if self.transcript_failed or result["cost_basis"] != "price_table":
            return {}
        counted = self.tokens()
        reported = Tokens(
            result["uncached_input_tokens"], result["cached_input_tokens"], result["output_tokens"]
        )
        if reported == counted:
            return {}
        gap = (r - c for r, c in zip(reported, counted, strict=True))
        return {"unmetered_cost_usd": priced_usd(self.price, *gap)}

    def result_fields(self) -> dict[str, Any]:
        """The result event of a run this cap stopped; the SDK never sent its own."""
        if self.unread is not None:
            return self.stopped_fields(
                "error_during_execution",
                "verifier_spend_unread",
                f"{self.unread_text()}: the run was stopped",
            )
        cost = self.cost_usd()
        return self.stopped_fields(
            "error_max_budget_usd",
            "budget_exhausted",
            f"spend ${cost:.4f} at the price table passed the ${self.budget} budget",
        )

    def stopped_fields(self, subtype: str, terminal_reason: str, error: str) -> dict[str, Any]:
        """The result event of a run the harness stopped itself, priced from what this cap
        counted."""
        uncached, cached, output = self.tokens()
        return {
            "subtype": subtype,
            "is_error": True,
            "num_turns": len(self.main),
            "terminal_reason": terminal_reason,
            "uncached_input_tokens": uncached,
            "cached_input_tokens": cached,
            "output_tokens": output,
            "cost_usd": self.cost_usd(),
            "sdk_cost_usd": None,
            "cost_basis": "price_table",
            "errors": [error],
            **self.tool_fields(),
        }


@contextmanager
def tool_ledger(spend: Spend | None, workspace: Path) -> Iterator[None]:
    """The run's spend ledger (`tool_spend`), in a directory of its own outside the workspace,
    for the tool servers' model calls. None without a price-table cap: a tool could not keep to
    a budget it has no price for, so it refuses to call a model."""
    if spend is None:
        yield
        return
    with run_directory(workspace, "data-agent-spend-") as directory:
        spend.ledger = Ledger(directory)
        spend.publish()
        yield


def spend_cap(model: "str | ModelSettings", budget: float) -> Spend | None:
    """The price-table cap: a run's `ModelSettings` at its price (`ModelSettings.price`), a model
    by name (the evaluation entries) at the code defaults' (`PRICES`). None without a price: the
    run has no cap at all (decisions.md Q8)."""
    price = PRICES.get(model) if isinstance(model, str) else model.price()
    return None if price is None else Spend(price, budget)


async def query(
    *,
    prompt: str,
    options: ClaudeAgentOptions,
    steering: AsyncGenerator[str] | None = None,
    emit: Emit | None = None,
    spend: Spend | None = None,
    prompt_id: str | None = None,
    message_ids: bool = False,
) -> AsyncGenerator[Any]:
    """One turn on a `ClaudeSDKClient` (spec decision 15, ADR-0001 Update 2026-11-17): connect,
    send `prompt`, and yield the session's messages up to and including the turn's
    ResultMessage. With background tasks off (`sdk_env`) a prompt gets exactly one result.
    Closing the stream, or its end, disconnects the client, which ends the CLI subprocess before
    `aclose` returns (the SDK's own `query` left that to the event loop's async-generator
    finalizer, later).

    `steering`, the stdin lines of a `--chat` run, is sent into the running turn
    (`SteeredTurn`, to `emit`) from when `prompt` is sent until the turn ends; a line still
    unsent then is never sent. `spend` is the run's price-table cap, which the caller applies
    (`capped`) and a step's end keeps to too. `prompt_id` is the id the server gave the prompt's
    message (a new one when None), its uuid in the session; with `message_ids` (Memory on) each
    steering message reaches the model after its id line (`message_id_line`)."""
    if steering is not None:
        # The CLI echoes each user message, with its uuid, when the model takes it in.
        options = dataclasses.replace(
            options, extra_args={**options.extra_args, "replay-user-messages": None}
        )
    client = ClaudeSDKClient(options)
    steered: SteeredTurn | None = None
    steering_task: asyncio.Task[None] | None = None
    try:
        await client.connect()
        if steering is None:
            await client.query(prompt)
            async with aclosing(cast(AsyncGenerator[Any], client.receive_response())) as messages:
                async for message in messages:
                    yield message
                    if isinstance(message, ResultMessage):
                        return
            return
        assert emit is not None, "steering writes its events through emit"
        steered = SteeredTurn(client, emit, options.max_turns, spend, prompt_id, message_ids)
        await client.query(user_message(prompt, steered.prompt_id))
        steering_task = asyncio.create_task(steered.steer(steering))
        ended = over_limit = False
        async with aclosing(cast(AsyncGenerator[Any], client.receive_messages())) as messages:
            async for message in messages:
                if isinstance(message, ResultMessage):
                    if ended := steered.end_step(message):
                        break
                    continue
                if not steered.absorb(message):
                    yield message
                if over_limit := steered.count_turns(message):
                    break
        await stop_steering(steering_task)
        if over_limit:
            raise TurnLimitPassed(steered.max_turns or 0)
        if ended:
            yield steered_result(steered.results)
        elif steered.results:
            # The CLI ended (exit 0) inside a step it took a steering message in for: the earlier
            # step's result is not this turn's.
            raise RuntimeError("the session ended before the step reading a steering message did")
    finally:
        try:
            # Re-raises a cancellation of this run (its deadline), which must not skip the
            # disconnect.
            await stop_steering(steering_task)
        finally:
            if steered is not None:
                steered.close()
            await client.disconnect()


def message_id_line(message_id: str) -> str:
    """The line before each user message with Memory on (ticket 174's contract 8): the id the
    model cites as a `remember` call's evidence."""
    return f"[message id: {message_id}]"


async def user_message(text: str, id_: str) -> AsyncGenerator[dict[str, Any]]:
    """`text` as the stream-json user message the CLI echoes with `id_` as its uuid
    (SignalPilot's `_steering_prompt`, claude_agent.py:357-370)."""
    yield {
        "type": "user",
        "uuid": id_,
        "message": {"role": "user", "content": text},
        "parent_tool_use_id": None,
    }


class SteeredTurn:
    """A turn steered through stdin, reconciled by the CLI's echoes as SignalPilot does
    (claude_agent.py:355-408, claude_agent_events.py:157-163 and 326-339). Each steering message
    goes in as one more `query()` with its `id` as the uuid; the CLI echoes it, that uuid kept,
    when the model takes it in, and only then is `steer_delivered` emitted. A message the model
    has not taken in by the end of a step is not lost: the CLI takes it in as the next step, which
    ends with a result of its own (probes of 2026-11-17, ticket 92). So the turn ends at the
    first result with no message waiting for its echo; an error result, or one a hook stopped
    (a clarification), ends it anyway, and a message still waiting is then an `error` event, as
    it is when the run stops the turn itself.

    Each step gets the CLI's whole turn limit afresh, so the limit of the turn (`max_turns`,
    spec decision 13) is kept here over the steps after the first (`count_turns`). A step's end
    is a point between two model calls, where the price-table cap (`spend`) applies too."""

    def __init__(
        self,
        client: ClaudeSDKClient,
        emit: Emit,
        max_turns: int | None,
        spend: Spend | None,
        prompt_id: str | None = None,
        message_ids: bool = False,
    ) -> None:
        self.client = client
        self.emit = emit
        self.max_turns = max_turns
        self.spend = spend
        # The server's id of the prompt's message (ticket 178), else one of the run's own.
        self.prompt_id = prompt_id or str(uuid.uuid4())
        self.message_ids = message_ids
        self.waiting: dict[str, SteerMessage] = {}  # sent and not yet echoed, by id
        self.sent: set[str] = set()
        self.results: list[ResultMessage] = []  # of the steps ended so far
        self.started = False
        # The step running: its turns as the CLI counts them, its main thread's tool calls
        # still unanswered (tool_use id -> the response that made them), and the responses
        # counted.
        self.step_turns = 1
        self.open_calls: dict[str, str] = {}
        self.counted: set[str] = set()

    async def steer(self, lines: AsyncGenerator[str]) -> None:
        """Send each steering message among `lines` (`steer_message`). A line that is no
        message, or repeats the id of one already sent (the CLI drops a user message whose uuid
        it has seen), is an `error` event and is skipped; a blank line is ignored. stdin closing
        ends steering, not the turn. A message the session cannot take (its CLI gone) is an
        `error` event and ends steering; the turn's own stream reports the session's failure."""

        def skip(number: int, reason: str) -> None:
            self.emit("error", source="steer", error=f"stdin line {number} skipped: {reason}")

        number = 0
        async with aclosing(lines) as stdin:
            async for line in stdin:
                number += 1
                if not line.strip():
                    continue
                message = steer_message(line)
                if isinstance(message, str):
                    skip(number, message)
                    continue
                if message.id in self.sent:
                    skip(number, f"id {message.id!r} already sent")
                    continue
                # Counted before it is sent, so a result that comes meanwhile waits for it.
                self.sent.add(message.id)
                self.waiting[message.id] = message
                text = message.text
                if self.message_ids:
                    text = f"{message_id_line(message.id)}\n{text}"
                try:
                    await self.client.query(user_message(text, message.id))
                except Exception as exc:
                    del self.waiting[message.id]
                    self.emit("error", source="steer", error=f"stdin line {number} not sent: {exc}")
                    return

    def absorb(self, message: Any) -> bool:
        """Take in `message` if it belongs to the steering rather than to the turn, and say
        whether it did: an echo (of the prompt, or of a steering message, which emits
        `steer_delivered` with its `id` and `text`) or the init message of a step after the
        first, in the same session."""
        if isinstance(message, UserMessage) and message.parent_tool_use_id is None:
            if message.uuid == self.prompt_id:
                return True
            if message.uuid is not None and message.uuid in self.waiting:
                steer = self.waiting.pop(message.uuid)
                sender = {} if steer.sender is None else {"sender": steer.sender}
                self.emit("steer_delivered", id=message.uuid, text=steer.text, **sender)
                return True
        if isinstance(message, SystemMessage) and message.subtype == "init":
            seen, self.started = self.started, True
            return seen
        return False

    def turns_used(self) -> int:
        """The turns of the steps ended so far, as the CLI counted each."""
        return sum(result.num_turns for result in self.results)

    def end_step(self, result: ResultMessage) -> bool:
        """End the step `result` ends, and say whether the turn ends with it. It goes on while a
        message waits for its echo, unless the step failed, a hook stopped it (the agent asked
        the user, `clarification_hooks`: a step reading the message would answer past the
        question), or the turn has no turn or budget left for another step. Out of budget, the
        step's answer is kept, as `Spend` keeps a final answer that passes the cap."""
        self.results.append(result)
        self.step_turns, self.open_calls, self.counted = 1, {}, set()
        stopped = result.terminal_reason == "hook_stopped"
        if result.is_error or result.subtype != "success" or stopped or not self.waiting:
            return True
        if self.spend is not None and self.spend.passed():
            return True
        return self.max_turns is not None and self.turns_used() >= self.max_turns

    def count_turns(self, message: Any) -> bool:
        """Count the turn `message` may end, and say whether a step after the first has taken
        the turn past `max_turns` with it.
        The CLI counts a step's turns from 1, one more once a response's tool calls are all
        answered, and ends the step when that count would pass its limit (`TurnBudget`); the
        steps together are held to that here. A response counts once: the CLI may run its tools
        while it still streams, so a call's result can come before its next call."""
        if isinstance(message, AssistantMessage) and message.parent_tool_use_id is None:
            calls = [block.id for block in message.content if isinstance(block, ToolUseBlock)]
            for call in calls:
                self.open_calls[call] = message.message_id or calls[0]
        elif (
            isinstance(message, UserMessage)
            and message.parent_tool_use_id is None
            and isinstance(message.content, list)
        ):
            for block in message.content:
                if not isinstance(block, ToolResultBlock):
                    continue
                response = self.open_calls.pop(block.tool_use_id, None)
                if response is None or response in self.open_calls.values():
                    continue
                if response not in self.counted:
                    self.counted.add(response)
                    self.step_turns += 1
        over = self.max_turns is not None and self.turns_used() + self.step_turns > self.max_turns
        return bool(self.results) and over

    def close(self) -> None:
        """Emit an `error` event for each message sent and never taken in."""
        waiting, self.waiting = self.waiting, {}
        for id_ in waiting:
            self.emit(
                "error", source="steer", error=f"message {id_!r} was not read: the turn ended"
            )


class TurnLimitPassed(Exception):
    """A steered turn's steps together passed its turn limit (`SteeredTurn.count_turns`); the
    run stopped them."""

    def __init__(self, max_turns: int) -> None:
        super().__init__(f"the steps of the turn passed its limit of {max_turns} turns")
        self.max_turns = max_turns


# What a result of the CLI counts, per step of a steered turn (probes of 2026-11-17 against the
# bundled CLI 2.1.301): the step alone for these; the whole process so far for `total_cost_usd`,
# `model_usage` and `duration_api_ms`.
STEP_USAGE_TOKENS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)


def steered_result(results: Sequence[ResultMessage]) -> ResultMessage:
    """The result of a turn whose steps each ended with one of `results`: the last, with the
    counts each step makes alone (`num_turns`, `duration_ms`, `usage` tokens) summed."""
    last = results[-1]
    if len(results) == 1:
        return last
    usage = dict(last.usage or {})
    for key in STEP_USAGE_TOKENS:
        usage[key] = sum(int((result.usage or {}).get(key) or 0) for result in results)
    return dataclasses.replace(
        last,
        num_turns=sum(result.num_turns for result in results),
        duration_ms=sum(result.duration_ms for result in results),
        usage=usage,
    )


async def stop_steering(task: asyncio.Task[None] | None) -> None:
    """Cancel steering and wait for it to end."""
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        # Re-raised only when this task is being cancelled too, not for steering's own end.
        current = asyncio.current_task()
        if current is not None and current.cancelling():
            raise


async def stdin_lines(fd: int) -> AsyncGenerator[str]:
    """The lines read from file descriptor `fd` (a `--chat` run's stdin), each with its newline,
    and the unterminated rest once `fd` closes. Nothing is read before the first line is asked
    for. A daemon thread reads the descriptor itself (`os.read`, not `sys.stdin`, whose buffer
    lock a thread blocked in a read keeps at interpreter shutdown), so a run whose stdin stays
    open still ends; bytes that are not UTF-8 are replaced."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    def put(line: str | None) -> bool:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, line)
        except RuntimeError:  # the event loop is closed: the run has ended
            return False
        return True

    def read() -> None:
        pending = b""
        try:
            while chunk := os.read(fd, 65536):
                pending += chunk
                while (end := pending.find(b"\n")) >= 0:
                    if not put(pending[: end + 1].decode(errors="replace")):
                        return
                    pending = pending[end + 1 :]
        except OSError:
            pass
        if pending:
            put(pending.decode(errors="replace"))
        put(None)

    threading.Thread(target=read, name="steering-stdin", daemon=True).start()
    while (line := await queue.get()) is not None:
        yield line


@dataclass(frozen=True)
class SteerMessage:
    """A message sent while a turn runs: `id` is the chat backend's message id, `text` its text,
    `sender` who sent it (ticket 174's contract 8; None when the line names no one)."""

    id: str
    text: str
    sender: str | None = None


def steer_message(line: str) -> SteerMessage | str:
    """The steering message one stdin line holds (`{"id": str, "text": str}`, contract item 6 of
    tests/acceptance/test_chat_api.py, and a `sender` string since ticket 178), else why the line
    is none. Other keys are ignored."""
    try:
        value = json.loads(line)
    except ValueError:
        return "not JSON"
    if not isinstance(value, dict):
        return "not a JSON object"
    fields = cast(dict[str, Any], value)
    id_, text = fields.get("id"), fields.get("text")
    if not isinstance(id_, str) or not id_:
        return 'no "id" string'
    if not isinstance(text, str) or not text.strip():
        return 'no "text" string'
    sender = fields.get("sender")
    return SteerMessage(id_, text, sender if isinstance(sender, str) and sender else None)


async def capped(messages: AsyncGenerator[Any], spend: Spend | None) -> AsyncGenerator[Any]:
    """The SDK's messages, ending early (`spend.stopped`) once `spend` passes its cap. Each check
    comes after the caller has handled the message. Closing the SDK's stream ends its
    subprocess, so nothing more is spent."""
    async with aclosing(messages) as stream:
        async for message in stream:
            if spend is not None:
                spend.observe(message)
            yield message
            if spend is not None and not isinstance(message, ResultMessage) and spend.check():
                return


class ConfigError(Exception):
    """The run cannot start: a missing setting or input. Nothing has been recorded."""


def source_kind(source: DataSource) -> Literal["duckdb", "postgres"]:
    return "postgres" if source.postgres_env else "duckdb"


def source_location(source: DataSource) -> str:
    """The DuckDB file's absolute path, or the Postgres variable's name."""
    if source.postgres_env:
        return source.postgres_env
    assert source.duckdb is not None, "a data source names a DuckDB file or a Postgres variable"
    return str(source.duckdb.resolve())


def source_gateway(
    source: DataSource, env: Mapping[str, str], limits: SourceLimits | None = None
) -> Gateway:
    """A gateway to `source`; a Postgres source's URL is read from `env` under its variable.
    `limits` (`[sources.<name>]`, ticket 144) set its statement timeout and DuckDB limits."""
    limits = SourceLimits() if limits is None else limits
    if source.postgres_env:
        return PostgresGateway(env[source.postgres_env], limits.query_timeout_seconds)
    assert source.duckdb is not None, "a data source names a DuckDB file or a Postgres variable"
    return DuckDBGateway(
        source.duckdb,
        limits.query_timeout_seconds,
        limits.memory_limit,
        limits.max_temp_directory_size,
    )


@dataclass(frozen=True)
class Task:
    """The database is a DuckDB file, or a Postgres URL held in the variable `postgres_env`
    names: the run passes the name on, so the URL reaches no argv or MCP config. `data_source` is
    the name the `task` event gives the data source, when the caller has one of its own.

    A query run may instead have `sources`, two or more data sources by name (ticket 89): the
    agent sees them all and each query names the one it runs on."""

    text: str
    type: Literal["dbt", "query"]
    workspace: Path
    duckdb: Path | None = None
    postgres_env: str | None = None
    data_source: str | None = None
    sources: tuple[DataSource, ...] = ()

    def __post_init__(self) -> None:
        if self.sources and (len(self.sources) < 2 or self.duckdb or self.postgres_env):
            raise ValueError("`sources` holds two or more data sources, in place of the one")

    @property
    def several(self) -> bool:
        """Whether the run has several data sources, so each tool call names one."""
        return bool(self.sources)

    @property
    def databases(self) -> tuple[DataSource, ...]:
        """Every data source of the run, by name; a run with one has it alone."""
        if self.sources:
            return self.sources
        only = DataSource(self.data_source_name, duckdb=self.duckdb, postgres_env=self.postgres_env)
        return (only,)

    @property
    def dialects(self) -> tuple[Literal["duckdb", "postgres"], ...]:
        """The data sources' dialects, each once, in the order of the sources."""
        return tuple(dict.fromkeys(source_kind(source) for source in self.databases))

    @property
    def postgres_envs(self) -> tuple[str, ...]:
        """The variables holding the run's Postgres URLs."""
        return tuple(s.postgres_env for s in self.databases if s.postgres_env)

    @property
    def data_source_name(self) -> str:
        """The name given, else the Postgres variable's name or the DuckDB file's: never the
        connection string or the file's path."""
        if self.data_source:
            return self.data_source
        if self.postgres_env:
            return self.postgres_env
        assert self.duckdb is not None, "a task names a DuckDB file or a Postgres variable"
        return self.duckdb.name

    def database_args(self) -> tuple[str, ...]:
        """The MCP server's arguments naming the data sources: names, kinds, the DuckDB files and
        the Postgres variables, never a URL."""
        if self.sources:
            return tuple(
                arg
                for source in self.sources
                for arg in ("--source", source.name, source_kind(source), source_location(source))
            )
        if self.postgres_env:
            return ("--postgres-env", self.postgres_env)
        assert self.duckdb is not None, "a task names a DuckDB file or a Postgres variable"
        return ("--duckdb", str(self.duckdb.resolve()))

    def gateway(self, env: Mapping[str, str]) -> Gateway:
        """The harness's own gateway to the data source (the dictionary build); the MCP server
        opens its own."""
        [only] = self.databases
        return source_gateway(only, env)


@dataclass(frozen=True)
class ConversationTurn:
    """A turn of a conversation (`data-agent run --chat`, .scratch/chat-ui/spec.md decisions
    14-18). `directory` is the conversation's directory, named by its id; the SDK keeps the
    session's record in its `claude-config/`, the conversation's own `CLAUDE_CONFIG_DIR`, never the
    user's `~/.claude`. `number` counts from 1. `resume` is the session id of the latest earlier
    turn that has one; the first turn has none and starts a new session."""

    directory: Path
    number: int
    resume: str | None = None

    @property
    def conversation(self) -> str:
        return self.directory.name

    @property
    def config_dir(self) -> Path:
        return (self.directory / "claude-config").resolve()


@dataclass(frozen=True)
class Outcome:
    """`finished` is false when the agent stopped early; `infra_error` when the run itself broke."""

    answer: str
    finished: bool
    infra_error: bool
    errors: list[str]
    events_path: Path


def model_table(config: EffectiveConfig, name: str) -> dict[str, Any]:
    """`[models.<name>]`'s keys, empty for a model without a table."""
    table = config.value(Key(("models", name)))
    return table if isinstance(table, dict) else {}


# What a model without `context_window` or `compact_window` gets (spec Q2; `sdk_env`).
CONTEXT_WINDOW = 1_000_000
COMPACT_WINDOW = 400_000


@dataclass(frozen=True)
class ModelSettings:
    """The run's models (`[models.<name>]`, `[roles]`; spec Q2): the main model's endpoint, key
    and name, and what the other roles and the main model's table add. `from_config` reads them
    from the effective config, `from_env` from the code defaults and the environment alone (the
    evaluation entries, which read no config file)."""

    base_url: str
    api_key: str
    model: str
    # The `small` and `verifier` roles' models, "" for the main one. The Claude Code CLI sends
    # every call to one endpoint with one key: theirs are only model names sent there.
    small: str = ""
    verifier: str = ""
    # The `classify` role's own endpoint, key and model (`tool_env`), None for the main model's.
    classify: "ModelSettings | None" = None
    context_window: int = CONTEXT_WINDOW
    compact_window: int = COMPACT_WINDOW
    # The main model's `efforts`; None takes any effort.
    efforts: tuple[str, ...] | None = None
    # Each role's model's price, None for a model without one; None for the whole: `PRICES`.
    prices: Mapping[str, Price | None] | None = None
    # `[roles].main` as a file wrote it, and the file, when `DATA_AGENT_MODEL` overrides it
    # (`EffectiveConfig.overridden`): the run warns.
    main_overridden: tuple[str, str] | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str], require_key: bool = True) -> "ModelSettings":
        """The code defaults' models, `DATA_AGENT_MODEL` and `DATA_AGENT_BASE_URL` over them; the
        key is `DATA_AGENT_API_KEY`."""
        given = {name: env[name] for name in (MODEL_ENV, BASE_URL_ENV) if env.get(name)}
        try:
            config = load_effective_config((), given, {})
        except ConfigFileError as exc:
            raise ConfigError(str(exc)) from exc
        return cls.from_config(config, env, require_key)

    @classmethod
    def from_config(
        cls, config: EffectiveConfig, env: Mapping[str, str], require_key: bool = True
    ) -> "ModelSettings":
        """The models `[roles]` names, each from its `[models.<name>]` table (`DATA_AGENT_MODEL`
        and `DATA_AGENT_BASE_URL` already over them, `config.load_effective_config`). A model
        without a table, or a table without `base_url` or `api_key`, gets the default endpoint
        and `DATA_AGENT_API_KEY`. ConfigError for a table with only some of the three prices, and
        for a role with no key (`check_key`; with `require_key` False, left to the run)."""
        main = str(config.value("roles.main"))
        roles = {
            role: str(config.value(f"roles.{role}") or main)
            for role in ("small", "verifier", "classify")
        }
        tables = {name: model_table(config, name) for name in (main, *roles.values())}
        prices: dict[str, Price | None] = {}
        for name, table in tables.items():
            given = [key for key in PRICE_KEYS if table.get(key) is not None]
            if given and len(given) < len(PRICE_KEYS):
                missing = [key for key in PRICE_KEYS if key not in given]
                raise ConfigError(
                    f"[models.{name}] gives {', '.join(given)} but not {', '.join(missing)}: "
                    "give all three prices, or none (the spend is then unknown)"
                )
            for key in given:
                value = float(table[key])
                if not math.isfinite(value) or value < 0:
                    raise ConfigError(
                        f"[models.{name}].{key} is {table[key]!r}: a price is a finite number "
                        "of dollars per million tokens, 0 or more"
                    )
            prices[name] = price_of(table)

        def endpoint(name: str) -> tuple[str, str]:
            table = tables[name]
            api_key = str(table.get("api_key") or env.get("DATA_AGENT_API_KEY") or "")
            return str(table.get("base_url") or DEFAULT_BASE_URL), api_key

        # The CLI sends every call to one endpoint with one key: a `small` or `verifier` model
        # whose table gives another would be sent to main's, so it is refused, not ignored. Only
        # what the user wrote counts, by its source: a code default (the default models'
        # `base_url`) does not, the same value written out does (ticket 165; the file a web run
        # gets leaves the code defaults out, `Launcher.config_args`).
        base_url, api_key = endpoint(main)
        mains = {"base_url": base_url, "api_key": api_key}
        for role in ("small", "verifier"):
            name = roles[role]
            other = [
                key
                for key in ("base_url", "api_key")
                if config.source(Key(("models", name, key))) not in (None, DEFAULT_SOURCE)
                and tables[name].get(key) != mains[key]
            ]
            if name != main and other:
                raise ConfigError(
                    f"[roles].{role} = {name!r}: "
                    + ", ".join(f"[models.{name}].{key}" for key in other)
                    + f" is not the main model's ({main}); the Claude Code CLI sends every "
                    "call to the main model's endpoint with its key, so give it the same ones "
                    "or leave them out"
                )
        table = tables[main]
        efforts = table.get("efforts")
        classify = roles["classify"]
        was = config.overridden.get("roles.main")
        settings = cls(
            base_url,
            api_key,
            main,
            small="" if roles["small"] == main else roles["small"],
            verifier="" if roles["verifier"] == main else roles["verifier"],
            classify=None if classify == main else cls(*endpoint(classify), classify),
            context_window=int(table.get("context_window") or CONTEXT_WINDOW),
            compact_window=int(table.get("compact_window") or COMPACT_WINDOW),
            efforts=None if efforts is None else tuple(efforts),
            prices=prices,
            main_overridden=None if was is None else (str(was[0]), was[1]),
        )
        if require_key:
            settings.check_key()
        return settings

    def check_key(self) -> None:
        """ConfigError when the main or the `classify` model has no key."""
        for model in (self, self.classify):
            if model is not None and not model.api_key:
                raise ConfigError(
                    f"DATA_AGENT_API_KEY is not set (nor [models.{model.model}].api_key, the key "
                    "of the model the run uses)"
                )

    def models(self) -> list[str]:
        """The models the run calls: main, small, verifier, classify; each once."""
        names = [self.model, self.small, self.verifier]
        names.append(self.model if self.classify is None else self.classify.model)
        return list(dict.fromkeys(name for name in names if name))

    def model_prices(self) -> Mapping[str, Price | None]:
        """Each model's price: `prices`, or `PRICES` for settings built without them."""
        return PRICES if self.prices is None else self.prices

    def unpriced(self) -> list[str]:
        """The run's models without a price."""
        prices = self.model_prices()
        return [name for name in self.models() if prices.get(name) is None]

    def price(self) -> Price | None:
        """The price the run's spend is counted at (`Spend`, `result_fields`, the tools' ledger):
        with one model its price; with several each rate at its highest among them, so the spend
        is never understated. None when any of them has no price: the spend is unknown."""
        if self.unpriced():
            return None
        table = self.model_prices()
        prices = [price for name in self.models() if (price := table.get(name)) is not None]
        return Price(
            input=max(p.input for p in prices),
            cached_input=max(p.cached_input for p in prices),
            output=max(p.output for p in prices),
        )

    def effort_error(self, effort: str) -> str | None:
        """Why the main model does not take `effort` (its `efforts`), None when it does."""
        if self.efforts is None or effort in self.efforts:
            return None
        return (
            f"{effort!r} is not one of the efforts of the model {self.model} "
            f"({', '.join(self.efforts)}; [models.{self.model}].efforts)"
        )

    def secrets(self) -> list[str]:
        """The keys, and the endpoints with their hosts (`events.known_secrets`) but the code
        default's public one: masked out of the event file whatever variable or table they came
        from."""
        secrets: list[str] = []
        for model in (self, self.classify):
            if model is None:
                continue
            if model.api_key:
                secrets.append(model.api_key)
            if model.base_url != DEFAULT_BASE_URL:
                secrets += known_secrets({BASE_URL_ENV: model.base_url})
        return list(dict.fromkeys(secrets))

    def tool_env(self) -> dict[str, str]:
        """The model settings for the tool servers' own model calls (classify_text): the
        `classify` role's."""
        model = self.classify or self
        return {
            "DATA_AGENT_BASE_URL": model.base_url,
            "DATA_AGENT_API_KEY": model.api_key,
            "DATA_AGENT_MODEL": model.model,
        }

    def sdk_env(self) -> dict[str, str]:
        """Variables for the SDK subprocess only; they override what it inherits."""
        return {
            "ANTHROPIC_BASE_URL": self.base_url,
            "ANTHROPIC_AUTH_TOKEN": self.api_key,
            # Blank, so an inherited Anthropic key or login is never sent to another endpoint.
            "ANTHROPIC_API_KEY": "",
            "CLAUDE_CODE_OAUTH_TOKEN": "",
            # Every model slot, so background calls do not ask the endpoint for a Claude model.
            "ANTHROPIC_MODEL": self.model,
            "ANTHROPIC_SMALL_FAST_MODEL": self.small or self.model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": self.small or self.model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": self.model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": self.model,
            # Subagents with no model of their own. The verifiers name theirs (`build_options`):
            # the CLI does not let this variable override a definition's model (2.1.330).
            "CLAUDE_CODE_SUBAGENT_MODEL": self.verifier or self.model,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            # Subagents (the verifiers) run in the foreground. Launched in the background, they
            # end the main turn before their reports are in and split the run into several results.
            "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
            # Ticket 110: the CLI does not know the model; 2.1.301 assumed a 200,000-token
            # window and stopped the session at 177,000, and from 2.1.323 an unknown model's
            # default is 1M. The main model's `context_window` (DeepSeek documents 1M, the
            # default) is set either way. Compaction runs at `compact_window` less 33,000
            # (367,000 by default). Digits work on every version (2.1.301 refused `400k`; 2.1.304
            # and later also take the suffix).
            "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(self.context_window),
            "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(self.compact_window),
            # Blank, so an exported one never turns compaction off: the CLI reads both as true
            # only for "1", "true", "yes" or "on". `build_options` turns it on (`settings`).
            "DISABLE_AUTO_COMPACT": "",
            "DISABLE_COMPACT": "",
            # Off by default (decisions.md C2): no evaluation, no single run and no tool server's
            # own session reads the CLI's auto memory. Only `build_options` given a run's
            # snapshot directory turns it on.
            AUTO_MEMORY_OFF_ENV: "1",
        }


def skill_version(skills_dir: Path) -> str:
    """Hash of everything under a Skill directory but its plugin manifest (decisions.md Q8): any
    Skill edit changes it, packaging it as a plugin does not."""
    digest = hashlib.sha256()
    files = (
        p
        for p in skills_dir.rglob("*")
        if p.is_file() and p.relative_to(skills_dir).parts[0] != PLUGIN_MANIFEST_DIR
    )
    for path in sorted(files):
        digest.update(path.relative_to(skills_dir).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


# What the `config` event's file hashes leave out (Harbor's `Packager.DEFAULT_IGNORES` and the
# caches a Skill directory can hold), each matched against every part of a file's path.
HASH_IGNORES = (
    "__pycache__",
    ".ruff_cache",
    ".pytest_cache",
    "*.py[cod]",
    ".DS_Store",
    "*.swp",
    "*.swo",
    "*~",
)


def content_hashes(path: Path) -> dict[str, str]:
    """`{file: sha256 hex}` for `path` (a file) or every file under it (a directory) but those
    `HASH_IGNORES` leaves out, as harbor's `lock.json` records them; nothing for a missing path."""
    if path.is_file():
        files = [path]
    elif path.is_dir():
        files = sorted(
            file
            for file in path.rglob("*")
            if file.is_file()
            and not any(
                fnmatch.fnmatch(part, pattern)
                for part in file.relative_to(path).parts
                for pattern in HASH_IGNORES
            )
        )
    else:
        files = []
    return {str(file): hashlib.sha256(file.read_bytes()).hexdigest() for file in files}


def config_event(
    config: RunConfig, secrets: Sequence[str] = (), names: Sequence[str] = ()
) -> dict[str, Any]:
    """The `config` event (spec "生效配置的记录", decisions.md Q6): the effective config's text
    (`${VAR}` references as written, never their values), its sha256, the files merged in merge
    order, and the hash of every file under the run's Skill directories (the one it loads, and
    `[skills].dirs`), its `[instructions].files` and its `[plugins].dirs`. Not where each key
    came from (`config show` says that). A run config built in code records the code defaults.
    The text is masked as the event log masks it (`secrets`, `names`: the run's, which name the
    model endpoint's host too, so a `base_url` on that host reads `[REDACTED]`), and `sha256` is
    the hash of the text as recorded."""
    effective: EffectiveConfig = config.effective or default_config()
    paths: list[Path] = [config.skills_dir]
    for key in ("skills.dirs", "instructions.files", "plugins.dirs"):
        paths += [Path(item) for item in effective.value(key) or ()]
    hashes: dict[str, str] = {}
    for path in dict.fromkeys(path.resolve() for path in paths):
        hashes.update(content_hashes(path))
    text = mask(effective.text, secrets, names)
    return {
        "config": text,
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "files": [str(path) for path in effective.files],
        "file_hashes": hashes,
    }


def git_commit() -> str:
    """The agent's own commit, with `-dirty` when the checkout had uncommitted changes. A wheel
    carries the commit it was built from; a source checkout asks git."""
    if BUILD_COMMIT.is_file():
        return BUILD_COMMIT.read_text().strip() or "unknown"
    try:
        proc = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "describe", "--always", "--dirty", "--abbrev=40"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except OSError:
        return "unknown"
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "unknown"


def load_skills(names: tuple[str, ...], skills_dir: Path, root: str | None = None) -> str:
    """Skills go into the system prompt, so the workflow is loaded before the first turn instead
    of depending on the model choosing to call a Skill tool. `${CLAUDE_SKILL_DIR}` becomes the
    Skill's own directory, as the Skill tool would set it: under `root` when sandbox commands see
    the Skill directory there (the docker backend's mount), else its real path."""
    return "\n\n".join(
        (skills_dir / name / "SKILL.md")
        .read_text()
        .replace("${CLAUDE_SKILL_DIR}", f"{root}/{name}" if root else str(skills_dir / name))
        for name in names
    )


def skill_names(task_type: str, dialects: Sequence[str]) -> tuple[str, ...]:
    """The task type's Skills, DuckDB's dialect Skill swapped for those of `dialects`."""
    names = DBT_SKILLS if task_type == "dbt" else QUERY_SKILLS
    return tuple(
        skill
        for name in names
        for skill in ([DIALECT_SKILLS[d] for d in dialects] if name == "duckdb-sql" else [name])
    )


def injected_skills(task_type: str, config: RunConfig, dialects: Sequence[str]) -> tuple[str, ...]:
    """The Skills the main agent's system prompt holds, in order; none when the layer is off.
    `[skills].preload` names them when set (an evaluation's config), its dialect Skill swapped for
    those of `dialects`; unset, the task type's (`skill_names`). ConfigError when the swapped
    preload names a Skill `[skills].disabled` names (`disabled_skill`): the config check
    (`config.check_skill_keys`) sees the names only as written, before the run's databases."""
    if not config.skill:
        return ()
    disabled = setting_list(config, "skills.disabled")
    if config.preload is None and skill_tool(config):
        workflow = WORKFLOW_SKILLS[task_type]
        off = disabled_skill(f"{PLUGIN_NAME}:{workflow}", disabled)
        return () if off else (workflow,)
    if config.preload is None:
        return skill_names(task_type, dialects)
    names = with_dialects(
        config.preload, [DIALECT_SKILLS[d] for d in dialects], DIALECT_SKILLS.values()
    )
    off = [name for name in names if disabled_skill(f"{PLUGIN_NAME}:{name}", disabled)]
    if off:
        raise ConfigError(
            f"skills.preload: {', '.join(off)} (with its dialect Skills swapped for those of "
            f"the run's databases: {', '.join(dialects)}) is also in skills.disabled; take it "
            "out of one of them"
        )
    return names


def with_dialects(
    names: Sequence[str], dialect_skills: Sequence[str], known: Iterable[str]
) -> tuple[str, ...]:
    """`names` with its dialect Skills (those in `known`, a dialect table's Skills) swapped for
    `dialect_skills`, in place of the first of them: a preload list says where the run's dialect
    Skills go, not which database the run is on. Any other name stays (a user's `acme-sql`)."""
    dialect = set(known)
    out: list[str] = []
    swapped = False
    for name in names:
        if name in dialect:
            if not swapped:
                out += [skill for skill in dialect_skills if skill not in out]
                swapped = True
        elif name not in out:
            out.append(name)
    return tuple(out)


# --- Skills as plugins, through the Skill tool (ticket 147) --------------------------------


def setting_list(config: RunConfig, key: str) -> list[Any]:
    """A list key of the run's effective config (the code defaults for one built in code)."""
    effective: EffectiveConfig = config.effective or default_config()
    return list(effective.value(key) or ())


def skill_tool(config: RunConfig) -> bool:
    """Whether the run has the Skill tool: the Skill layer on and `[skills].tool` not turned off
    (every evaluation's configs turn it off, decisions.md Q8)."""
    effective: EffectiveConfig = config.effective or default_config()
    return config.skill and effective.value("skills.tool") is not False


@dataclass(frozen=True)
class RunPlugins:
    """What the SDK is given for the run's plugins: whether the run has the Skill tool
    (`skill_tool`), the local plugins' paths, the Skills the Skill tool may load
    (`<plugin>:<Skill>`, none without it), and the Skill directories the docker sandbox mounts
    where the Skills name them (`(real directory, path given)`, none without it)."""

    skill_tool: bool
    paths: tuple[Path, ...]
    skills: tuple[str, ...]
    mounts: tuple[tuple[str, str], ...]

    def sdk_plugins(self) -> list[SdkPluginConfig]:
        return [{"type": "local", "path": str(path)} for path in self.paths]


def plugin_skills(root: Path) -> list[str]:
    """The Skills of the plugin at `root` by directory name, as the CLI names them (measured on
    CLI 2.1.330, ticket 147: the directory, not the frontmatter `name`): `skills/<name>/SKILL.md`
    and each directory its manifest's `skills` names."""
    return list(dict.fromkeys(directory.name for directory in plugin_skill_dirs(root)))


def plugin_skill_dirs(root: Path) -> list[Path]:
    """The Skill directories of the plugin at `root` (`plugin_skills`), by the paths the CLI
    finds them at (a link not followed)."""
    scanned = [root / "skills"]
    manifest = plugin_manifest(root)
    extra = manifest.get("skills")
    listed: list[Any] = [extra] if isinstance(extra, str) else []
    if isinstance(extra, list):
        listed = cast(list[Any], extra)
    scanned += [root / item for item in listed if isinstance(item, str)]
    found: list[Path] = []
    for directory in scanned:
        if (directory / "SKILL.md").is_file():
            found.append(directory)
        elif directory.is_dir():
            found += sorted(p.parent for p in directory.glob("*/SKILL.md"))
    return found


def linked_skill_dirs(root: Path) -> list[tuple[Path, Path]]:
    """The plugin's Skills that lie outside it (a Skill directory that links out, or a manifest
    `skills` entry outside the plugin), as `(real directory, where the sandbox looks)`: mounting
    the plugin alone at its given path does not reach them (ticket 147). The sandbox follows a
    link from the given path, so a link's target is taken from there as written, not resolved
    (a relative link under `~/plugins`, itself a link, points under `~/plugins`)."""
    real_root = root.resolve()
    found: dict[Path, Path] = {}
    for directory in plugin_skill_dirs(root):
        real = directory.resolve()
        if real.is_relative_to(real_root):
            continue
        seen = directory.parent / os.readlink(directory) if directory.is_symlink() else directory
        found.setdefault(real, Path(os.path.normpath(seen)))
    return list(found.items())


def loaded_plugin_dirs(config: RunConfig) -> list[Path]:
    """The `[plugins].dirs` directories the run loads: those `[plugins].enabled` names, every
    one when it names none."""
    enabled = setting_list(config, "plugins.enabled")
    dirs = [Path(item) for item in setting_list(config, "plugins.dirs")]
    return [path for path in dirs if not enabled or plugin_name(path) in enabled]


def plugin_manifest(root: Path) -> dict[str, Any]:
    """The plugin's `.claude-plugin/plugin.json`, `{}` without one. ConfigError when unreadable."""
    path = root / PLUGIN_MANIFEST
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"{path}: not a readable plugin manifest: {exc}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: a plugin manifest is a JSON object")
    return cast(dict[str, Any], data)


def plugin_name(root: Path) -> str:
    """The plugin's name, as the CLI gives it: its manifest's `name`, else its directory's."""
    name = plugin_manifest(root).get("name")
    return name if isinstance(name, str) and name else root.name


def skills_plugin_name(directory: Path, taken: Container[str]) -> str:
    """The plugin name a `[skills].dirs` directory is packaged under: its name in lower case,
    letters, digits and `-` only, numbered when another plugin of the run has it."""
    base = re.sub(r"[^a-z0-9]+", "-", directory.name.lower()).strip("-") or "skills"
    name, number = base, 1
    while name in taken:
        number += 1
        name = f"{base}-{number}"
    return name


def packaged_skills(directory: Path, root: Path, name: str) -> Path:
    """`directory` (a directory of `<Skill>/SKILL.md`) copied into a local plugin `name` under
    `root`: a manifest naming it, and each Skill under `skills/`. Copied, not linked: the plugin
    is a snapshot of the Skills when the run starts. ConfigError when it holds no Skill."""
    skills = sorted(p.parent for p in directory.glob("*/SKILL.md"))
    if not skills:
        raise ConfigError(f"skills.dirs: no Skill (<name>/SKILL.md) in {directory}")
    plugin = root / name
    (plugin / PLUGIN_MANIFEST_DIR).mkdir(parents=True)
    (plugin / PLUGIN_MANIFEST).write_text(json.dumps({"name": name}), encoding="utf-8")
    for skill in skills:
        shutil.copytree(skill, plugin / "skills" / skill.name, symlinks=False)
    return plugin


def disabled_skill(skill: str, disabled: Container[str]) -> bool:
    """Whether `[skills].disabled` names the Skill `<plugin>:<name>`: as it is, or by its name
    alone (which names the Skill of that name in every plugin)."""
    return skill in disabled or skill.split(":", 1)[-1] in disabled


def plugin_servers(directory: Path) -> Path | None:
    """The file that declares MCP servers of the plugin at `directory`: its `.mcp.json`, or its
    manifest when that has `mcpServers`; None when it declares none."""
    if (directory / ".mcp.json").exists():
        return directory / ".mcp.json"
    return directory / PLUGIN_MANIFEST if "mcpServers" in plugin_manifest(directory) else None


def check_plugin_servers(config: RunConfig) -> None:
    """ConfigError naming the plugin and the file when a plugin the run loads (`run_plugins`:
    each `[plugins].dirs` directory `[plugins].enabled` keeps, whatever the Skill tool) declares
    MCP servers (`plugin_servers`). Not supported yet (decisions.md 主会话定 10): the CLI could
    start such a stdio server with its whole environment, and its tools are in no allow list."""
    for directory in loaded_plugin_dirs(config):
        declared = plugin_servers(directory)
        if declared is not None:
            raise ConfigError(
                f"plugins.dirs: the plugin {plugin_name(directory)!r} declares MCP servers "
                f"({declared}), which a run does not support yet; remove them from the plugin, "
                "or leave it out (plugins.enabled), and add the servers under [mcp]"
            )


def run_plugins(config: RunConfig, root: Path | None) -> RunPlugins | None:
    """The run's plugins. Each `[plugins].dirs` directory as it is (only those
    `[plugins].enabled` names, when it names any), whatever the Skill tool. With the Skill tool
    on (`skill_tool`) also the built-in Skill directory as the plugin `data-agent` (first) and
    each `[skills].dirs` directory packaged as a plugin under `root` (`packaged_skills`; the run's
    own directory); the SDK's `skills` are then every Skill found but those `[skills].disabled`
    names (`disabled_skill`). None when the run has no plugin (the Skill tool off and no
    `[plugins].dirs`: every evaluation). ConfigError on a plugin `enabled` names that is not
    there, two plugins of one name, or one that declares MCP servers (`check_plugin_servers`)."""
    check_plugin_servers(config)
    tool = skill_tool(config)
    paths: list[Path] = [config.skills_dir] if tool else []
    skills = [f"{PLUGIN_NAME}:{name}" for name in plugin_skills(config.skills_dir)] if tool else []
    mounts = [(str(config.skills_dir.resolve()), str(config.skills_dir))] if tool else []
    taken = {PLUGIN_NAME}
    plugin_dirs = [Path(item) for item in setting_list(config, "plugins.dirs")]
    named: dict[str, Path] = {}
    for directory in plugin_dirs:
        name = plugin_name(directory)
        if name in named or name == PLUGIN_NAME:
            raise ConfigError(
                f"plugins.dirs: {named.get(name, config.skills_dir)} and {directory} are both "
                f"plugins named {name!r}"
            )
        named[name] = directory
    enabled = setting_list(config, "plugins.enabled")
    missing = [name for name in enabled if name not in named]
    if missing:
        raise ConfigError(
            f"plugins.enabled: no plugin {', '.join(missing)} in plugins.dirs "
            f"(found: {', '.join(named) or 'none'})"
        )
    for name, directory in named.items():
        if enabled and name not in enabled:
            continue
        taken.add(name)
        paths.append(directory)
        if tool:
            skills += [f"{name}:{skill}" for skill in plugin_skills(directory)]
            mounts.append((str(directory.resolve()), str(directory)))
            mounts += [(str(real), str(seen)) for real, seen in linked_skill_dirs(directory)]
    if not tool:
        return RunPlugins(False, tuple(paths), (), ()) if paths else None
    skill_dirs = [Path(item) for item in setting_list(config, "skills.dirs")]
    if skill_dirs and root is None:
        raise ConfigError("skills.dirs: the run has no directory to package them in")
    for directory in skill_dirs:
        assert root is not None
        name = skills_plugin_name(directory, taken)
        taken.add(name)
        plugin = packaged_skills(directory, root, name)
        paths.append(plugin)
        for skill in plugin_skills(plugin):
            skills.append(f"{name}:{skill}")
            mounts.append((str((directory / skill).resolve()), str(plugin / "skills" / skill)))
    disabled = set(setting_list(config, "skills.disabled"))
    kept = tuple(skill for skill in skills if not disabled_skill(skill, disabled))
    return RunPlugins(True, tuple(paths), kept, tuple(mounts))


@contextmanager
def plugin_directory(
    config: RunConfig, workspace: Path, turn: ConversationTurn | None
) -> Iterator[Path | None]:
    """Where the run packages its `[skills].dirs` (`run_plugins`); None when it has none to.
    A single run's is a directory of its own, removed when the run ends (`run_directory`). A
    conversation's is `<conversation>/plugins/`, made afresh each turn and kept after it: an
    earlier turn's Skill text, still in the resumed session, names its paths."""
    if not skill_tool(config) or not setting_list(config, "skills.dirs"):
        yield None
        return
    if turn is None:
        with run_directory(workspace, "data-agent-plugins-") as directory:
            yield directory
        return
    directory = (turn.directory / "plugins").resolve()
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)
    yield directory


def database_list(task: Task) -> str:
    """The data sources by name and kind, one `- name (Kind)` line each."""
    return "".join(
        f"- {source.name} ({DATABASE_NAMES[source_kind(source)]})\n" for source in task.databases
    )


def database_line(task: Task) -> str:
    """The task prompt's `Database:` value: the database's kind, or each source with its own."""
    kinds = [DATABASE_NAMES[source_kind(source)] for source in task.databases]
    if not task.several:
        return kinds[0]
    named = (f"{source.name} ({kind})" for source, kind in zip(task.databases, kinds, strict=True))
    return f"one of {', '.join(named)}"


def answer_rule(config: RunConfig) -> str:
    """`[prompts].answer_rule`, else the product's; ending in one newline, as the prompt's last
    line."""
    given = config_value(config, "prompts.answer_rule")
    return (PRODUCT_ANSWER_RULE if given is None else given).strip() + "\n"


def dbt_rule(config: RunConfig) -> str:
    """`[prompts].dbt_rule` as a sentence of the dbt prompt's command paragraph (the space after
    it the code's), empty when unset."""
    given = config_value(config, "prompts.dbt_rule")
    return f"{given.strip()} " if given and given.strip() else ""


def saves_task_file(task_type: str, config: RunConfig) -> bool:
    """Whether the run saves its task to a file of its own and names it in the task prompt: a dbt
    run, always, unless `[prompts].task_file_note = "with_verifiers"` (the evaluations') and the
    verifier layer is off."""
    if task_type != "dbt":
        return False
    if config_value(config, "prompts.task_file_note") == "with_verifiers":
        return uses_verifiers(task_type, config)
    return True


def config_value(config: RunConfig, key: str) -> Any:
    """A key of the run's effective config (the code defaults for a run config built in code)."""
    return (config.effective or default_config()).value(key)


class SourceContext(NamedTuple):
    """What the config says about one of the run's data sources (`[sources.<name>]`)."""

    name: str
    description: str | None
    docs: Path | None
    # Where sandbox_exec sees `docs` in a docker sandbox (`sandbox.docs_mounts`).
    mount: str | None = None
    # `docs_in_prompt` and `docs_in_prompt_max_bytes` (ticket 169, `docs_in_prompt`).
    in_prompt: bool = False
    max_bytes: int = DOCS_IN_PROMPT_MAX_BYTES


class DocsFiles(NamedTuple):
    """A docs directory's files as the system prompt takes them (`docs_files`): `size` counts
    every file's bytes, `fits` when it is within the limit; `texts` (relative path, text) and
    `skipped` (not UTF-8) are by relative path, both empty when it does not fit, since nothing is
    read then."""

    size: int
    fits: bool
    texts: list[tuple[str, str]]
    skipped: list[str]


def source_contexts(task: Task, config: RunConfig) -> list[SourceContext]:
    """The run's data sources that have a `description` or `docs`, in the task's order; looked
    up by name in the effective config (a source given only as `--duckdb` has none)."""
    effective = config.effective or default_config()
    found: list[SourceContext] = []
    for source in task.databases:
        entry = effective.value(Key(("sources", source.name))) or {}
        description = entry.get("description") or None
        docs = entry.get("docs")
        if description or docs:
            resolved = None if docs is None else Path(docs).resolve()
            found.append(
                SourceContext(
                    source.name,
                    description,
                    resolved,
                    in_prompt=entry.get("docs_in_prompt") is True,
                    max_bytes=entry.get("docs_in_prompt_max_bytes", DOCS_IN_PROMPT_MAX_BYTES),
                )
            )
    mounts = docs_mounts({c.name: c.docs for c in found if c.docs is not None})
    return [c._replace(mount=mounts.get(c.name)) for c in found]


def docs_files(docs: Path, max_bytes: int) -> DocsFiles:
    """The files below `docs` (resolved), symlinked directories not followed and links that lead
    out of it skipped: none of a credential file (the workspace guard's names, `is_credential`,
    on any part of its path or its target's) is read or counted. Read only when their bytes come
    to `max_bytes` or less."""
    found: list[tuple[str, Path, int]] = []
    for root, _, names in os.walk(docs):
        for name in names:
            path = Path(root) / name
            relative = path.relative_to(docs)
            target = path.resolve()
            if not target.is_relative_to(docs) or not target.is_file():
                continue
            parts = (*relative.parts, *target.relative_to(docs).parts)
            if any(is_credential(part) for part in parts):
                continue
            found.append((relative.as_posix(), path, target.stat().st_size))
    size = sum(bytes_ for _, _, bytes_ in found)
    if size > max_bytes:
        return DocsFiles(size, False, [], [])
    texts: list[tuple[str, str]] = []
    skipped: list[str] = []
    for relative, path, _ in sorted(found):
        try:
            texts.append((relative, path.read_bytes().decode("utf-8")))
        except UnicodeDecodeError:
            skipped.append(relative)
    return DocsFiles(size, True, texts, skipped)


def prompt_docs(task: Task, config: RunConfig) -> dict[str, DocsFiles]:
    """What the system prompt holds of each source's docs directory beside its path, by source
    name (ticket 169): only the sources whose config turns it on and that have docs. Read once
    per prompt, so the text and how it is passed (`prompt_option`) agree."""
    return {
        context.name: docs_files(context.docs, context.max_bytes)
        for context in source_contexts(task, config)
        if context.docs is not None and context.in_prompt
    }


def docs_lines(context: SourceContext, files: DocsFiles) -> list[str]:
    """The lines after a source's `Docs:` line: its files in full, or why they are not."""
    if not files.fits:
        return [DOCS_OVER_NOTE.format(size=files.size, limit=context.max_bytes)]
    count = len(files.texts)
    noun = "file" if count == 1 else "files"
    lines = [DOCS_FILES_NOTE.format(count=count, files=noun, size=files.size)] if count else []
    if files.skipped:
        lines.append(DOCS_SKIPPED_NOTE.format(names=", ".join(f"`{n}`" for n in files.skipped)))
    for relative, text in files.texts:
        # As `## Instructions` adds the user's text: as it is, never through `str.format`.
        heading = DOCS_FILE_HEADING.format(source=context.name, path=relative)
        lines += ["", heading, "", text.rstrip("\n")]
    return lines


def instruction_texts(config: RunConfig) -> list[str]:
    """The text of each `[instructions].files` entry, in order (`config.check_context` has
    checked that each is a file), then `[instructions].text`, a scope's own (ticket 158)."""
    files = config_value(config, "instructions.files") or []
    texts = [Path(path).read_text(encoding="utf-8").strip() for path in files]
    text = config_value(config, "instructions.text")
    return [*texts, str(text).strip()] if text else texts


def context_prompt(
    task: Task, config: RunConfig, docker: bool, docs: Mapping[str, DocsFiles] | None = None
) -> str:
    """The system prompt's data source and instructions sections; empty without either.
    `docker`: sandbox_exec runs in a container, which sees each docs directory at its mount.
    `docs`: the docs files to write (`prompt_docs`), read here when not given."""
    sections: list[str] = []
    contexts = source_contexts(task, config)
    docs = prompt_docs(task, config) if docs is None else docs
    if contexts:
        lines = [f"\n{SOURCES_HEADING}\n", SOURCES_INTRO, ""]
        inlined = False
        for context in contexts:
            if inlined:
                # After a source's files, a blank line before the next source's.
                lines.append("")
            lines.append(
                f"- `{context.name}`" + (f": {context.description}" if context.description else "")
            )
            if context.docs is not None:
                where = f"  Docs: {context.docs}"
                if docker and context.mount:
                    where += f" (in `sandbox_exec`: {context.mount})"
                lines.append(where)
            files = docs.get(context.name)
            if files is not None:
                lines += docs_lines(context, files)
            inlined = files is not None and bool(files.texts)
        sections.append("\n".join(lines) + "\n")
    texts = [text for text in instruction_texts(config) if text]
    if texts:
        sections.append(
            f"\n{INSTRUCTIONS_HEADING}\n\n{INSTRUCTIONS_INTRO}\n\n" + "\n\n".join(texts) + "\n"
        )
    return "".join(sections)


def system_prompt(
    task: Task,
    config: RunConfig,
    chat: bool = False,
    skills_root: str | None = None,
    charts: bool = False,
    docker: bool = False,
    docs: Mapping[str, DocsFiles] | None = None,
    memory: bool = False,
) -> str:
    """`chat`: a conversation turn, which may ask the user (`CLARIFICATION_PROMPT`).
    `skills_root`: where sandbox commands see the Skill directory (`load_skills`). `charts`: a
    run with display_chart (`CHARTS_PROMPT`). `docker`: sandbox_exec runs in a container
    (`context_prompt`). `docs`: the docs files to write (`prompt_docs`; read when not given).
    `memory`: a run with Memory on (`build_options`' `memory_dir`), whose section of the prompt
    ticket 178 adds; off, as on every evaluation, the prompt is what it was."""
    base = DBT_SYSTEM_PROMPT if task.type == "dbt" else SYSTEM_PROMPT
    names = injected_skills(task.type, config, task.dialects)
    prompt = base.format(server=MCP_SERVER)
    if task.several:
        prompt += DATABASES_PROMPT.format(server=MCP_SERVER, databases=database_list(task))
    prompt += context_prompt(task, config, docker, docs)
    if names:
        prompt += SKILLS_PROMPT.format(skills=load_skills(names, config.skills_dir, skills_root))
    if uses_verifiers(task.type, config):
        prompt += VERIFIERS_PROMPT
    if chat:
        prompt += CLARIFICATION_PROMPT
    if charts:
        prompt += CHARTS_PROMPT
    if memory:
        prompt += MEMORY_PROMPT
    return prompt


def uses_verifiers(task_type: str, config: RunConfig) -> bool:
    """The verifier subagents check dbt work only; query runs use sql-workflow's own checks."""
    return task_type == "dbt" and config.verifiers


# Ticket 69: a query agent is reminded once at each of these counts of turns left.
REMINDER_POINTS = (10, 3)
# The agent reads it after a response's tool results, so the count names the next response as the
# first of those left and says the response whose tools ran has used its turn.
REMINDER_TEXT = (
    "Turn budget: {left} {turns} left, your next response included: you can send {left} more "
    "tool-calling {responses}, and after the last of them the run ends with no answer. The "
    "response whose tool results you are reading has already used its turn. Give your final "
    "answer, a response with no tool calls, before then."
)


class TurnBudget:
    """What is left of a query run's turn limit, told to the agent (ticket 69).

    The bundled CLI counts a turn per main-thread response whose tool calls ran: the count starts
    at 1 and goes up after each such response's tools; once it would pass `max_turns` the run ends
    with `error_max_turns` (`num_turns` then reports limit + 1). So after the tools of response k,
    `max_turns - k` responses are left, counting the next. The budget counts the same responses:
    each main-thread `message_id` whose blocks hold a tool call, in order of arrival (`observe`,
    fed every SDK message). The PostToolUse hooks put a reminder after the first tool result of the
    response at which a point in REMINDER_POINTS is reached or passed (a point is passed when its
    hook ran before the response was observed); the next response reads it. A point the run can
    never reach (above `max_turns - 1`) is dropped: the prompt already states the limit.

    A wrong count is worse than none, so the budget goes quiet when it cannot follow the CLI: a
    tool call it has not seen gets no reminder, and a response without an id, or a main-thread
    response without tool calls that another response follows, stops the reminders. The CLI
    counts that response when a Stop hook blocked the end of the run and not when it retried
    the response (a thinking-only or truncated one); the stream does not say which."""

    def __init__(self, max_turns: int) -> None:
        self.max_turns = max_turns
        self._responses: dict[str, int] = {}
        self._calls: dict[str, int] = {}
        self._reminded = {point for point in REMINDER_POINTS if point > max_turns - 1}
        self._last: str | None = None
        self._last_called = False
        self._lost = False

    def observe(self, message: Any) -> None:
        if not isinstance(message, AssistantMessage) or message.parent_tool_use_id is not None:
            return
        calls = [block.id for block in message.content if isinstance(block, ToolUseBlock)]
        response = message.message_id
        if response is None:
            self._lost = self._lost or bool(calls)
            return
        if response != self._last:
            if self._last is not None and not self._last_called:
                self._lost = True
            self._last, self._last_called = response, False
        if not calls:
            return
        self._last_called = True
        turn = self._responses.setdefault(response, len(self._responses) + 1)
        self._calls |= dict.fromkeys(calls, turn)

    def take_reminder(self, tool_use_id: str) -> tuple[int, int, str] | None:
        """The turn of this call, the turns left after it and the reminder, when one is due; the
        points it covers are used up."""
        turn = self._calls.get(tool_use_id)
        if turn is None or self._lost:
            return None
        left = self.max_turns - turn
        due = {point for point in REMINDER_POINTS if left <= point} - self._reminded
        if left < 1 or not due:
            return None
        self._reminded |= due
        singular = left == 1
        text = REMINDER_TEXT.format(
            left=left,
            turns="turn" if singular else "turns",
            responses="response" if singular else "responses",
        )
        return turn, left, text

    def hooks(self, emit: Emit) -> dict[HookEvent, list[HookMatcher]]:
        """PostToolUse and PostToolUseFailure on every tool; subagents' calls are left alone."""

        async def remind(
            hook_input: HookInput, tool_use_id: str | None, context: HookContext
        ) -> HookJSONOutput:
            fields: dict[str, Any] = dict(hook_input)
            if fields.get("agent_id"):
                return {}
            call = str(fields.get("tool_use_id", tool_use_id))
            due = self.take_reminder(call)
            if due is None:
                return {}
            turn, left, text = due
            emit(
                "turn_budget",
                turn=turn,
                turns_left=left,
                max_turns=self.max_turns,
                tool_use_id=call,
                session_id=fields.get("session_id"),
                text=text,
            )
            event = fields.get("hook_event_name")
            return cast(
                HookJSONOutput,
                {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}},
            )

        return {
            "PostToolUse": [HookMatcher(hooks=[remind])],
            "PostToolUseFailure": [HookMatcher(hooks=[remind])],
        }


def clarification_hooks(emit: Emit) -> dict[HookEvent, list[HookMatcher]]:
    """PostToolUse on the clarification tool (a conversation turn's only): a call that went
    through, the tool having checked its question and options, is recorded as the
    `clarification` event and ends the turn, as nao's `hasToolCall('clarification')` stop
    condition does (`apps/backend/src/agents/stop-conditions.ts`). `continue: false` makes the
    CLI call the model no more and end the turn with a `success` result, `terminal_reason:
    "hook_stopped"` and an empty `result`, so the turn has no answer (probed, CLI 2.1.301). A
    call the tool refused goes to PostToolUseFailure instead: the agent reads the error and goes
    on (probed too). A turn asks once: when one response holds several calls, which the CLI may
    run together (the tool is read-only), only the first to finish is recorded."""
    asked = False

    async def ask(
        hook_input: HookInput, tool_use_id: str | None, context: HookContext
    ) -> HookJSONOutput:
        nonlocal asked
        stop: HookJSONOutput = {"continue_": False, "stopReason": "the agent asked the user"}
        if asked:
            return stop
        asked = True
        fields: dict[str, Any] = dict(hook_input)
        arguments: dict[str, Any] = fields.get("tool_input") or {}
        call = str(fields.get("tool_use_id", tool_use_id))
        emit(
            "clarification",
            tool_use_id=call,
            question=arguments.get("question"),
            options=arguments.get("options"),
        )
        return stop

    return {"PostToolUse": [HookMatcher(matcher=CLARIFICATION_TOOL, hooks=[ask])]}


def guard_recorder(guard: HookCallback, guarded: set[str] | None) -> HookCallback:
    """`guard` as is, adding the id of each call it denies to `guarded` (when given), so the
    call's `tool_end` can say a guard rejected it. What the guard returns is unchanged."""
    if guarded is None:
        return guard

    async def recorded(
        hook_input: HookInput, tool_use_id: str | None, context: HookContext
    ) -> HookJSONOutput:
        output = await guard(hook_input, tool_use_id, context)
        decision = cast(dict[str, Any], output).get("hookSpecificOutput") or {}
        call = cast(dict[str, Any], hook_input).get("tool_use_id") or tool_use_id
        if decision.get("permissionDecision") == "deny" and call:
            guarded.add(str(call))
        return output

    return recorded


def prompt_option(
    prompt: str, docs: Mapping[str, DocsFiles], prompt_file: Path | None
) -> str | SystemPromptFile:
    """The system prompt as the SDK takes it: written to `prompt_file` and passed as that file
    (`--system-prompt-file`) when a docs directory's text is in it (ticket 169; spec "主会话已定"
    20: the CLI's `--system-prompt <text>` is one argument, at most 131072 bytes on Linux);
    otherwise, or without a `prompt_file`, the text, as before. `docs` are the ones `prompt`
    was written with."""
    if prompt_file is None or not any(files.texts for files in docs.values()):
        return prompt
    # Absolute: the CLI runs in the workspace, not where the run started (`cwd` below).
    path = prompt_file.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(prompt.encode())
    return SystemPromptFile(type="file", path=str(path))


def build_options(
    task: Task,
    config: RunConfig,
    settings: ModelSettings,
    stderr: list[str],
    emit: Emit,
    spend: Spend | None = None,
    database_env: Mapping[str, str] | None = None,
    task_file: Path | None = None,
    dictionary: Path | None = None,
    dictionaries: Mapping[str, Path] | None = None,
    snapshot: Path | None = None,
    deadline: float | None = None,
    turn_budget: TurnBudget | None = None,
    guarded: set[str] | None = None,
    turn: ConversationTurn | None = None,
    sandbox: SandboxRun | None = None,
    network: bool = False,
    dbt: DbtRun | None = None,
    effort: str | None = None,
    trace: CliTrace | None = None,
    external_mcp: ExternalServers | None = None,
    charts: bool = False,
    plugins: RunPlugins | None = None,
    prompt_file: Path | None = None,
    memory_dir: Path | None = None,
) -> ClaudeAgentOptions:
    """`emit` records events from hooks (the verifiers' start and end). `guarded` collects the
    ids of the calls the workspace guard denies (`guard_recorder`). With `spend` (the
    price-table cap, which the caller enforces with `capped`), the SDK streams what it needs and
    its own cap becomes the backstop (`backstop_usd`). `database_env` holds the Postgres
    variable: it reaches the MCP server through the SDK subprocess's environment. `task_file`
    (`saved_task`, verifier runs only) is named in the verifiers' prompts and may be Read.
    `dictionary` (`prebuilt_dictionary`, context runs only) is the value dictionary file the
    MCP server serves dictionary_search from; a run with several data sources gives them as
    `dictionaries`, by source name. `snapshot` (`taken_snapshot`, verifier runs only)
    is the directory the v2 tools compare the workspace against; it reaches the MCP server the
    way the Postgres URL does, through the SDK subprocess's environment. `deadline` (monotonic
    seconds, ticket 54) is when the trial ends: the v2 hooks stop dispatching verifiers once too
    little of it is left. A query run always gets the turn-budget hooks (ticket 69), whatever its
    layers; `turn_budget` holds the run's limit and is the one the caller feeds every SDK message
    (`TurnBudget.observe`), so a caller that streams the session passes its own. Without one the
    limit is the run config's, and nothing feeds the budget, so it reminds no one. A conversation
    `turn` resumes its previous session (`ConversationTurn.resume`) and keeps the session's record
    in the conversation's `CLAUDE_CONFIG_DIR`; without one (a single run, every evaluation) the
    options set neither. With `sandbox` the MCP server also serves sandbox_exec (ticket 97) on
    that backend, for that run id; without it the server's tools are what they were before. `dbt`
    (a dbt run with a sandbox, ticket 99) has the server serve dbt_execute on that target.
    `network` (ticket 98) loads WebSearch and WebFetch; without it, as on every evaluation, they
    are denied. Bash is denied on every run (ADR-0010). With the docker backend the Skills name
    their scripts as the container sees them (`SKILLS_MOUNT`). `effort` (ticket 104) is the
    session's reasoning effort; None leaves it to the CLI (`EFFORTS`), as before. With `trace`
    (ticket 112) the CLI exports its spans to the run's relay, at that tier's content; without
    it the options set no export variable at all.
    `external_mcp` (ticket 116, `data-agent run --mcp-servers`) adds the user's servers and the
    tools their allow lists name; without it, as on every evaluation, the session has only ours.
    `charts` (ticket 119) has the server serve display_chart, which `mcp__data` allows, and adds
    the charting rule to the system prompt. With the Skill tool on (`skill_tool`, ticket 147)
    the session gets the Skill tool, the run's local plugins and the Skills it may load
    (`plugins`, `run_plugins`; worked out here for a caller that gives none), the preloaded
    Skills name their directories by host path, and the docker sandbox mounts them there
    (`sandboxes.SKILL_MOUNTS_ENV`); with it off, as on every evaluation, none of it.
    `strict_mcp_config` is off only when the run mounts every one of the user's Claude Code MCP
    servers (`ExternalServers.mounts_every_claude_code_server`): the CLI then reads that config
    itself too, which adds none. When `chat.mcp` or a narrowing table leaves one out it is on,
    or the CLI would start that one too.
    With `prompt_file` (`run` gives one in the events directory, ticket 169) the system prompt
    goes to the SDK as that file when a docs directory's files are in it (`prompt_option`).
    With `memory_dir` (the snapshot directory the server wrote for a conversation turn,
    `data-agent run --memory-dir`) Memory is on: the CLI reads that directory as its auto memory
    (`autoMemoryDirectory`), the data server's `remember` switch is on and the prompt has
    Memory's section. Without it, as on every evaluation and single run, all three are off and
    the CLI's own auto memory too (`sdk_env`).
    """
    if plugins is None:
        plugins = run_plugins(config, None)
    if task.type == "dbt":
        max_turns, budget = config.max_turns["dbt"], None
    else:
        budget = turn_budget or TurnBudget(config.max_turns[task.type])
        max_turns = budget.max_turns
    docker = sandbox is not None and sandbox.backend == "docker"
    contexts = source_contexts(task, config)
    server: McpStdioServerConfig = {
        "type": "stdio",
        "command": sys.executable,
        "args": [
            *("-m", "data_agent", "mcp-server"),
            *config.server_args(),
            *task.database_args(),
            # A run without the verifier subagents gets no verifier tools either (the ablation).
            *(() if uses_verifiers(task.type, config) else ("--no-verifier-tools",)),
            *("--workspace", str(task.workspace.resolve())),
            *(("--dictionary", str(dictionary)) if dictionary else ()),
            *(
                arg
                for name, path in (dictionaries or {}).items()
                for arg in ("--source-dictionary", name, str(path))
            ),
            *(sandbox.server_args() if sandbox else ()),
            *(dbt.server_args() if dbt else ()),
            *(("--charts",) if charts else ()),
            # The docs directories a docker sandbox mounts read-only (ticket 148).
            *(
                arg
                for context in (contexts if docker else ())
                if context.docs is not None and context.mount is not None
                for arg in ("--docs", context.mount, str(context.docs))
            ),
        ],
    }
    tool = plugins is not None and plugins.skill_tool
    tools = [*BUILTIN_TOOLS, *((SKILL_TOOL,) if tool else ())]
    guard = guard_recorder(
        workspace_guard(
            task.workspace,
            readable=(task_file,) if task_file else (),
            # The docs (ticket 148), and with the Skill tool the Skill directories, both where
            # the Skills name them and where they really are: a Skill reads its own files by
            # `${CLAUDE_SKILL_DIR}` (ticket 147).
            read_dirs=[
                *(context.docs for context in contexts if context.docs is not None),
                *(Path(path) for mount in (plugins.mounts if plugins else ()) for path in mount),
            ],
        ),
        guarded,
    )
    hooks = [HookMatcher(matcher="|".join(FILE_TOOLS), hooks=[guard])]
    all_hooks: dict[HookEvent, list[HookMatcher]] = {"PreToolUse": hooks}
    agents = None
    if uses_verifiers(task.type, config):
        tools = [*tools, AGENT_TOOL]
        # The verifier role's model in each definition: the CLI lets no variable override a
        # definition's model (`CLAUDE_CODE_SUBAGENT_MODEL` did not, 2.1.330; ticket 145).
        agents = verifier_agents(MCP_SERVER, task_file, settings.verifier or settings.model)
        all_hooks |= verifier_hooks(emit)
        # The v2 hooks need the run's snapshot and task file (`run` passes both); a caller
        # building options without them gets the verifiers but not the dispatch rewrite, the
        # Stop block or the `verifier_end` event.
        if snapshot is not None and task_file is not None:
            v2_hooks = verifier_v2.run_hooks(
                config,
                workspace=task.workspace,
                snapshot=snapshot,
                task_file=task_file,
                emit=emit,
                deadline=deadline,
            )
            for event, matchers in v2_hooks.items():
                all_hooks.setdefault(event, []).extend(matchers)
    # The run-level switch (ticket 98): the web tools are loaded, or denied outright.
    web, denied = (WEB_TOOLS, DENIED_TOOLS) if network else ([], [*DENIED_TOOLS, *WEB_TOOLS])
    tools = [*tools, *web]
    for event, matchers in tool_timing_hooks(emit).items():
        all_hooks.setdefault(event, []).extend(matchers)
    if budget is not None:
        for event, matchers in budget.hooks(emit).items():
            all_hooks.setdefault(event, []).extend(matchers)
    if spend is not None:
        for event, matchers in spend.hooks(emit).items():
            all_hooks.setdefault(event, []).extend(matchers)
    if turn is not None:
        for event, matchers in clarification_hooks(emit).items():
            all_hooks.setdefault(event, []).extend(matchers)
    # The clarification tool's switch, set either way: a value the shell exported never reaches
    # a single run or an evaluation.
    server_env = dict(database_env or {}) | {CHAT_ENV: "" if turn is None else "1"}
    # Memory's `remember` switch, likewise set either way.
    memory = memory_dir is not None
    server_env[MEMORY_ENV] = "1" if memory else ""
    if snapshot is not None:
        server_env[SNAPSHOT_ENV] = str(snapshot)
    if plugins is not None and tool and sandbox is not None and sandbox.backend == "docker":
        server_env[sandboxes.SKILL_MOUNTS_ENV] = json.dumps([list(m) for m in plugins.mounts])
    # Like the Postgres URL, through the SDK subprocess's environment: never argv or the MCP
    # config. The key is the `classify` role's (the one `sdk_env` gives the CLI, by default).
    # Without a ledger (a model without a price) the tools' calls are not counted (classify).
    server_env |= settings.tool_env()
    if spend is not None and spend.ledger is not None:
        server_env |= {LEDGER_ENV: str(spend.ledger.directory)}
    session_env = {} if turn is None else {"CLAUDE_CONFIG_DIR": str(turn.config_dir)}
    effort_env = {} if effort is None else {EFFORT_ENV: effort}
    # The variables the stdio wrapper reads (`external_mcp.launch`); first, so none can override
    # a setting below.
    external_env = {} if external_mcp is None else external_mcp.env()
    external_servers = {} if external_mcp is None else external_mcp.sdk_servers()
    external_tools = [] if external_mcp is None else external_mcp.allowed_tools()
    # Last, so no variable above can redirect the CLI's export (`tracing.cli_env`).
    trace_env = tracing.cli_env(trace, os.environ)
    docs = prompt_docs(task, config)
    prompt = system_prompt(
        task,
        config,
        chat=turn is not None,
        skills_root=SKILLS_MOUNT if docker and not tool else None,
        charts=charts,
        docker=docker,
        docs=docs,
        memory=memory,
    )
    # Blank with Memory on, so neither `sdk_env`'s default nor an exported value turns it off.
    memory_env = {AUTO_MEMORY_OFF_ENV: ""} if memory else {}
    cli_settings: dict[str, Any] = {"autoCompactEnabled": True}
    if memory_dir is not None:
        cli_settings[AUTO_MEMORY_DIRECTORY] = str(memory_dir.resolve())
    return ClaudeAgentOptions(
        model=settings.model,
        # A value of the main model's `efforts` (checked before the run), which the SDK passes to
        # the CLI as given; its type names only the values Claude models take.
        effort=cast(EffortLevel, effort),
        env=(
            external_env
            | settings.sdk_env()
            | server_env
            | memory_env
            | session_env
            | effort_env
            | trace_env
        ),
        resume=None if turn is None else turn.resume,
        system_prompt=prompt_option(prompt, docs, prompt_file),
        cwd=str(task.workspace.resolve()),
        tools=tools,
        allowed_tools=[*tools, f"mcp__{MCP_SERVER}", *external_tools],
        disallowed_tools=denied,
        # Anything not allowed above is denied rather than prompted for.
        permission_mode="dontAsk",
        hooks=all_hooks,
        agents=agents,
        mcp_servers={MCP_SERVER: server, **external_servers},
        # Measured on CLI 2.1.330 (tickets 147, 158): off, the CLI also loads the user's
        # `~/.claude.json` servers, all of them (never the workspace's `.mcp.json` with the
        # settings below); on, only `mcp_servers`.
        strict_mcp_config=(
            external_mcp is None or not external_mcp.mounts_every_claude_code_server()
        ),
        # ADR-0001: user settings only, never this repo's .claude/; the Skills come from the
        # prompt and the run's plugins.
        setting_sources=["user"],
        # Ticket 110: auto-compaction on, whatever the machine's user settings say (the eval
        # server's turn it off). `--settings` is the CLI's flagSettings, which it reads before
        # userSettings and ~/.claude.json; only managed policy settings come first.
        # With Memory on, also the snapshot directory as the CLI's auto memory (spike 2026-12-07
        # §4: `--settings` takes it, and the CLI then reads only that directory).
        settings=json.dumps(cli_settings),
        skills=[] if plugins is None else list(plugins.skills),
        plugins=[] if plugins is None else plugins.sdk_plugins(),
        max_turns=max_turns,
        # Without a price there is no cap at all (decisions.md Q8): the SDK's own would price
        # the model at its fallback rates and stop the run at about 1/30 of the budget.
        max_budget_usd=None if spend is None else spend.backstop(),
        include_partial_messages=spend is not None,
        stderr=stderr.append,
    )


# The fixed start of the gateway's error for a statement cut off at its timeout
# (`gateway.QueryTimedOut`; a test pins the two together). Only this run's MCP tools reach the
# gateway, so only their errors or responses are read for it: a shell grep, a Read of gateway.py or
# an Agent report quoting the error is no timeout of its own.
TIMEOUT_TEXT = "Query timed out after"
GATEWAY_TOOLS = f"mcp__{MCP_SERVER}__"


def tool_timing_hooks(emit: Emit) -> dict[HookEvent, list[HookMatcher]]:
    """PostToolUse and PostToolUseFailure on every tool: one `tool_timing` event per call with
    the SDK's `duration_ms` (execution time alone, per call, where `tool_end - tool_start` is a
    whole parallel batch's), and `agent_id` when the call ran inside a subagent."""

    async def record(
        hook_input: HookInput, tool_use_id: str | None, context: HookContext
    ) -> HookJSONOutput:
        fields: dict[str, Any] = dict(hook_input)
        failed = fields.get("hook_event_name") == "PostToolUseFailure"
        tool = str(fields.get("tool_name"))
        outcome = fields.get("error") if failed else fields.get("tool_response")
        text = outcome if isinstance(outcome, str) else json.dumps(outcome, default=str)
        emit(
            "tool_timing",
            tool=tool,
            tool_use_id=fields.get("tool_use_id", tool_use_id),
            agent_id=fields.get("agent_id"),
            duration_ms=fields.get("duration_ms"),
            failed=failed,
            timed_out=tool.startswith(GATEWAY_TOOLS) and TIMEOUT_TEXT in text,
        )
        return {}

    return {
        "PostToolUse": [HookMatcher(hooks=[record])],
        "PostToolUseFailure": [HookMatcher(hooks=[record])],
    }


def events_file(events_dir: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return events_dir / f"run-{stamp}-{uuid.uuid4().hex[:8]}.jsonl"


# How Claude Code words the error of an MCP tool call (`Error executing tool <name>: <message>`,
# as real event files record it) whose server refused the statement at the gateway.
GATEWAY_BLOCKED = re.compile(rf"Error executing tool \S+: {re.escape(BLOCKED_PREFIX)}:")


def result_text(content: Any) -> str:
    """A tool result's text: the string itself, or its text blocks joined."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(block.get("text") or "")
            for block in cast(list[Any], content)
            if isinstance(block, dict) and cast(dict[str, Any], block).get("type") == "text"
        )
    return ""


def rejected_by(
    block: ToolResultBlock, tool: str | None, guarded: Container[str]
) -> Literal["guard", "gateway"] | None:
    """`guard` when a guard hook denied the call (`guarded` holds those calls' ids), `gateway`
    when the read-only gateway refused its statement, else None."""
    if block.tool_use_id in guarded:
        return "guard"
    if (
        block.is_error
        and (tool or "").startswith(GATEWAY_TOOLS)
        and GATEWAY_BLOCKED.match(result_text(block.content))
    ):
        return "gateway"
    return None


def record_message(
    log: Emitter,
    message: Any,
    tools: dict[str, str],
    guarded: Container[str] = (),
    sources: Sequence[str] = (),
) -> None:
    """Translate one SDK message into events. `tools` maps tool_use ids to tool names; `guarded`
    holds the ids of the calls a guard denied (`guard_recorder`). `sources` names the run's data
    sources, and a `sql` event names the one its query ran on: a run's only source, or with
    several the query's `database` argument when it is one of them (the server refuses any
    other). A caller that names no sources gets no `database` field."""
    if isinstance(message, SystemMessage) and message.subtype == "init":
        log.emit(
            "status",
            state="started",
            model=message.data.get("model"),
            tools=message.data.get("tools"),
            mcp_servers=message.data.get("mcp_servers"),
            # A conversation's next turn resumes this session (`ConversationTurn.resume`).
            session_id=message_session(message),
        )
    elif isinstance(message, AssistantMessage):
        if message.error:
            log.emit("error", source="model", error=message.error)
        for block in message.content:
            if isinstance(block, TextBlock):
                log.emit("text", text=block.text, parent=message.parent_tool_use_id)
            elif isinstance(block, ThinkingBlock):
                log.emit("thinking", text=block.thinking, parent=message.parent_tool_use_id)
            elif isinstance(block, ToolUseBlock):
                tools[block.id] = block.name
                log.emit(
                    "tool_start",
                    tool=block.name,
                    tool_use_id=block.id,
                    parent=message.parent_tool_use_id,
                    input=block.input,
                )
                if block.name == SKILL_TOOL:
                    log.emit(
                        "skill",
                        tool_use_id=block.id,
                        parent=message.parent_tool_use_id,
                        **skill_fields(block.input),
                    )
                if block.name == QUERY_TOOL:
                    queried = sources[0] if len(sources) == 1 else block.input.get("database")
                    log.emit(
                        "sql",
                        tool_use_id=block.id,
                        sql=block.input.get("sql"),
                        **({"database": queried} if queried in sources else {}),
                    )
    elif isinstance(message, UserMessage) and isinstance(message.content, list):
        for block in message.content:
            if isinstance(block, ToolResultBlock):
                tool = tools.get(block.tool_use_id)
                rejected = rejected_by(block, tool, guarded)
                log.emit(
                    "tool_end",
                    tool=tool,
                    tool_use_id=block.tool_use_id,
                    parent=message.parent_tool_use_id,
                    is_error=bool(block.is_error),
                    content=block.content,
                    **({"rejected_by": rejected} if rejected else {}),
                )
                candidate = None if block.is_error else proposed(tool, block.content)
                if candidate is not None:
                    # The run is the event file's one writer (M7): the MCP server writes none.
                    log.emit("memory_proposal", tool_use_id=block.tool_use_id, candidate=candidate)


def proposed(tool: str | None, content: Any) -> dict[str, Any] | None:
    """The candidate a successful `remember` call's result holds (ticket 174's contracts 6 and
    7); None for any other tool's, or a result that holds none."""
    if tool != REMEMBER_TOOL:
        return None
    if isinstance(content, list):
        texts = [
            block.get("text")
            for block in cast(list[Any], content)
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        ]
        content = "\n".join(cast(list[str], texts))
    if not isinstance(content, str):
        return None
    try:
        body = json.loads(content)
        # The CLI hands a string tool's result over as the server's structured output,
        # `{"result": <the tool's string>}` (real runs' `tool_end` contents); unwrap it.
        if isinstance(body, dict) and isinstance(body.get("result"), str):
            body = json.loads(cast(str, body["result"]))
    except ValueError:
        return None
    candidate = body.get("candidate") if isinstance(body, dict) else None
    return cast(dict[str, Any], candidate) if isinstance(candidate, dict) else None


def skill_fields(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """A `skill` event's fields for a Skill tool call (spec "Skill 工具每次调用写一条事件"): the
    Skill's name as called (`<plugin>:<Skill>`), the plugin it comes from (None for a name with
    no plugin, a Skill of the CLI's own or the user's `~/.claude`), and its `args` when given.
    Whether it loaded is the call's `tool_end` (`is_error` when the allowlist refused it)."""
    name = arguments.get("skill")
    skill = name if isinstance(name, str) else None
    plugin = skill.split(":", 1)[0] if skill and ":" in skill else None
    args = arguments.get("args")
    return {"skill": skill, "plugin": plugin, **({"args": args} if args is not None else {})}


def message_session(message: Any) -> str | None:
    """The SDK session's id, as the init message and the result give it."""
    if isinstance(message, SystemMessage) and message.subtype == "init":
        return message.data.get("session_id")
    if isinstance(message, ResultMessage):
        return message.session_id
    return None


def result_fields(
    message: ResultMessage | None, model: str, price: Price | None = None
) -> dict[str, Any]:
    """Token counts and cost from the SDK's ResultMessage. Uncached input counts the tokens
    written to the cache too, since those are billed as fresh input.

    The SDK's own `total_cost_usd` (kept as `sdk_cost_usd`) is priced at Claude rates even for a
    non-Claude model, so `cost_usd` prices the tokens at `price` (the run's, `Spend.price`), or
    without one at the model's in PRICES, instead. A model with neither (Claude among them, which
    the SDK prices correctly) falls back to the SDK figure, and `cost_basis` says which one was
    used; a run of `run` without a price records its cost as unknown instead (`unknown_cost`).
    `max_budget_usd` caps `cost_usd` (`Spend`).
    """
    if message is None:
        return {
            "subtype": None,
            "is_error": True,
            "num_turns": 0,
            "terminal_reason": None,
            "api_error_status": None,
            "api_error": None,
            "uncached_input_tokens": 0,
            "cached_input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "sdk_cost_usd": 0.0,
            "cost_basis": "sdk",
            "errors": [],
        }
    if message.model_usage:
        # Per model, for the whole session: subagents (the verifiers) included, unlike `usage`.
        models = message.model_usage.values()
        uncached = sum(m["inputTokens"] + m["cacheCreationInputTokens"] for m in models)
        cached = sum(m["cacheReadInputTokens"] for m in models)
        output = sum(m["outputTokens"] for m in models)
    else:
        usage = message.usage or {}
        uncached = int(usage.get("input_tokens") or 0) + int(
            usage.get("cache_creation_input_tokens") or 0
        )
        cached = int(usage.get("cache_read_input_tokens") or 0)
        output = int(usage.get("output_tokens") or 0)
    sdk_cost = message.total_cost_usd or 0.0
    price = price or PRICES.get(model)
    if price is None:
        cost, basis = sdk_cost, "sdk"
    else:
        cost, basis = priced_usd(price, uncached, cached, output), "price_table"
    return {
        "subtype": message.subtype,
        "is_error": message.is_error,
        "num_turns": message.num_turns,
        "terminal_reason": message.terminal_reason,
        # HTTP status of a failed model call; the Harbor adapter retries by it (evals.harbor_agent).
        "api_error_status": message.api_error_status,
        # The CLI's message for a failed model call ("API Error: Request timed out", ...): without
        # an HTTP status it is what tells a timeout from a dropped connection.
        "api_error": message.result if message.terminal_reason == "api_error" else None,
        "uncached_input_tokens": uncached,
        "cached_input_tokens": cached,
        "output_tokens": output,
        "cost_usd": cost,
        "sdk_cost_usd": sdk_cost,
        "cost_basis": basis,
        "errors": message.errors or [],
    }


def final_answer(message: ResultMessage | None) -> str | None:
    """The text of a run the SDK ended with a final answer: its `result`, the agent's final
    message. None when the run failed or ended without one, an API error among them (whose
    `result` is the error's text, as `run` reads an infrastructure error)."""
    if message is None or message.subtype != "success" or message.is_error:
        return None
    if message.api_error_status is not None or message.terminal_reason == "api_error":
        return None
    return message.result or None


# The token counts of a model's entry in the SDK's `model_usage` and in the CLI's cost state.
MODEL_USAGE_TOKENS = (
    "inputTokens",
    "cacheCreationInputTokens",
    "cacheReadInputTokens",
    "outputTokens",
)


@dataclass(frozen=True)
class SessionCost:
    """A session's spend as the CLI restores it when it resumes the session: `total_cost_usd` and
    the token counts per model (MODEL_USAGE_TOKENS)."""

    total_cost_usd: float
    model_usage: dict[str, dict[str, int]]


def restored_cost(config_dir: Path, session_id: str) -> SessionCost | None:
    """The cost state the CLI restores on resuming `session_id`: the last `cost-state` entry for
    that session in its record (`<config_dir>/projects/<cwd name>/<session_id>.jsonl`); None when
    there is none, and the CLI then restores nothing. Read from the CLI's bundle (2.1.301): the
    entry is `{"type": "cost-state", "sessionId", "totalCostUSD", "modelUsage": {model: {...}}}`,
    the last one wins, one that does not parse is skipped; on resume the CLI's cost tracker starts
    from it, so the session's next result (`total_cost_usd`, `model_usage`) holds the earlier
    turns' spend too. Its own `--max-budget-usd` check subtracts it."""
    found: SessionCost | None = None
    for path in sorted((config_dir / "projects").glob(f"*/{session_id}.jsonl")):
        for line in path.read_text(errors="replace").splitlines():
            if '"cost-state"' not in line:
                continue
            try:
                entry = json.loads(line)
                if entry.get("type") != "cost-state" or entry.get("sessionId") != session_id:
                    continue
                found = SessionCost(
                    total_cost_usd=float(entry["totalCostUSD"]),
                    model_usage={
                        str(model): {key: int(fields.get(key) or 0) for key in MODEL_USAGE_TOKENS}
                        for model, fields in entry["modelUsage"].items()
                    },
                )
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return found


def minus_restored(message: ResultMessage, restored: SessionCost) -> ResultMessage | None:
    """The result of a resumed turn with the spend it restored (`restored_cost`) taken out of its
    totals, so its result event counts this turn alone (spec decisions 13, 18). None when the
    result holds less than the restored state: then the CLI did not restore it, and the result
    is this turn's as given."""
    cost = (message.total_cost_usd or 0.0) - restored.total_cost_usd
    short = cost < 0
    model_usage: dict[str, ModelUsage] = {}
    for model, fields in (message.model_usage or {}).items():
        before = restored.model_usage.get(model, {})
        own = {key: int(fields.get(key) or 0) - before.get(key, 0) for key in MODEL_USAGE_TOKENS}
        short = short or any(count < 0 for count in own.values())
        model_usage[model] = cast(ModelUsage, {**fields, **own})
    if short:
        return None
    if not message.model_usage:
        return dataclasses.replace(message, total_cost_usd=cost)
    return dataclasses.replace(message, model_usage=model_usage, total_cost_usd=cost)


def ended_by_sdk(message: ResultMessage | None, model: str, spend: Spend | None) -> dict[str, Any]:
    """The result event of a run the SDK ended: `result_fields`, and what `spend` missed."""
    fields = result_fields(message, model, None if spend is None else spend.price)
    return fields if spend is None else spend.with_tools(fields | spend.unmetered(fields))


def unknown_cost(fields: Mapping[str, Any]) -> dict[str, Any]:
    """The result event of a run whose models have no price (decisions.md Q8): the cost is
    unknown, whatever figure the SDK gave (still in `sdk_cost_usd`)."""
    return {**fields, "cost_usd": None, "cost_basis": "unknown"}


# How long before the trial deadline the run stops itself (ticket 54): the gateway's statement
# timeout, so a query started just before still ends before Harbor's own timeout.
DEADLINE_MARGIN_S = float(TIMEOUT_SECONDS)


def track_open_calls(message: Any, open_calls: dict[str, str]) -> None:
    """Keep `open_calls` (tool_use id -> tool name) to the tool calls started and not answered."""
    if isinstance(message, AssistantMessage):
        for block in message.content:
            if isinstance(block, ToolUseBlock):
                open_calls[block.id] = block.name
    elif isinstance(message, UserMessage) and isinstance(message.content, list):
        for block in message.content:
            if isinstance(block, ToolResultBlock):
                open_calls.pop(block.tool_use_id, None)


def deadline_fields(spend: Spend | None, open_calls: Mapping[str, str]) -> dict[str, Any]:
    """The result event of a run stopped at its deadline; the SDK never sent its own. Spend is
    the price-table cap's count (`Spend`): the main calls so far and the verifiers that stopped;
    a verifier still running is not counted. Without a priced model nothing was counted."""
    open_tool_calls = [{"tool_use_id": i, "tool": name} for i, name in open_calls.items()]
    error = "the run stopped itself at the trial deadline"
    return stopped_by_harness(spend, "error_deadline", "deadline", error) | {
        "open_tool_calls": open_tool_calls
    }


def turn_limit_fields(spend: Spend | None, passed: TurnLimitPassed) -> dict[str, Any]:
    """The result event of a steered turn stopped at its turn limit (`TurnLimitPassed`), its
    `num_turns` as the CLI reports a limit passed (limit + 1)."""
    fields = stopped_by_harness(spend, "error_max_turns", "max_turns", str(passed))
    return fields | {"num_turns": passed.max_turns + 1}


def stopped_by_harness(
    spend: Spend | None, subtype: str, terminal_reason: str, error: str
) -> dict[str, Any]:
    """The result event of a run the harness stopped itself; the SDK never sent its own. Spend
    is the price-table cap's count (`Spend.stopped_fields`); without a priced model nothing was
    counted, and the cost is unknown."""
    if spend is None:
        return unknown_cost(
            {
                **result_fields(None, ""),
                "subtype": subtype,
                "terminal_reason": terminal_reason,
                "sdk_cost_usd": None,
                "errors": [f"{error}; the model has no price, so its spend was not counted"],
            }
        )
    return spend.stopped_fields(subtype, terminal_reason, error)


def workspace_database(task: Task) -> Path | None:
    """The first database or WAL inside the workspace, including declared paths with any suffix."""
    root = task.workspace.resolve()
    for source in task.databases:
        if source.duckdb is None:
            continue
        given = Path(os.path.abspath(source.duckdb))
        if given.is_relative_to(root) or source.duckdb.resolve().is_relative_to(root):
            return source.duckdb
    for directory, _, names in root.walk():
        for name in names:
            entry = directory / name
            if named_or_linked(entry, is_duckdb_name):
                return entry
    return None


def check_databases_outside(task: Task) -> None:
    """The docker sandbox mounts the workspace writable, so keep database files outside it."""
    if (path := workspace_database(task)) is not None:
        raise ConfigError(
            f"the DuckDB file {path} is inside the workspace, which the docker sandbox mounts "
            "writable; keep it outside the workspace (--sandbox local is only for a run inside "
            "an isolated container)"
        )


def check_no_credentials(task: Task) -> None:
    """ConfigError when the workspace holds a credential file (`credential_files`): the docker
    sandbox mounts the whole workspace, and a shell in sandbox_exec is past the workspace guard.
    (A web run's workspace is a copy without them, `prepare_workspace`.)"""
    found = credential_files(task.workspace)
    if found:
        shown = ", ".join(str(path) for path in found[:5]) + (", ..." if len(found) > 5 else "")
        raise ConfigError(
            f"the workspace holds credential files ({shown}), which the docker sandbox would "
            "mount; move them out of the workspace, and have a profiles.yml read its secrets with "
            "env_var() (--sandbox local is only for a run inside an isolated container)"
        )


def check_docs_outside(task: Task, contexts: Sequence[SourceContext]) -> None:
    """ConfigError when a data source's docs directory and the workspace contain one another
    (ticket 148): docs inside the workspace could be changed there, by the file tools and the
    sandbox, though the agent is told they are read-only."""
    workspace = task.workspace.resolve()
    for context in contexts:
        if context.docs is not None and (
            context.docs.is_relative_to(workspace) or workspace.is_relative_to(context.docs)
        ):
            raise ConfigError(
                f"[sources.{context.name}].docs {context.docs} and the workspace {workspace} "
                "contain one another; the docs stay read-only only outside the workspace, so "
                "move them out of it"
            )


def check_docs(task: Task, contexts: Sequence[SourceContext]) -> None:
    """ConfigError when a data source's docs directory, which the docker sandbox mounts
    read-only (ticket 148), holds a credential file, a DuckDB file by name or one of the run's
    own DuckDB files under any name (the sandbox holds no credentials and no database,
    ADR-0010), or has a comma in its path (docker's `--mount` would split it)."""
    for context in contexts:
        if context.docs is not None:
            where = f"[sources.{context.name}].docs {context.docs}"
            check_mounted(task, context.docs, where, "the docs directory")


def check_skill_mounts(task: Task, config: RunConfig) -> None:
    """`check_docs` for the Skill directories the docker sandbox mounts read-only: the run's
    Skill directory at /skills (the built-in one, or with the Skill tool off the `[skills].dirs`
    directory that replaces it), and with the Skill tool on each `[plugins].dirs` directory and
    each Skill of a `[skills].dirs` directory, at the paths the Skills name them by (ticket 147).
    Before the run starts, from the config alone: `run_plugins` mounts no other directory."""
    check_mounted(task, config.skills_dir, f"the Skills {config.skills_dir}", "the Skill directory")
    if not skill_tool(config):
        return
    for item in loaded_plugin_dirs(config):
        check_mounted(task, item, f"plugins.dirs {item}", "the plugin directory")
        for linked, _ in linked_skill_dirs(item):
            check_mounted(task, linked, f"plugins.dirs {item}: {linked}", "the Skill directory")
    for item in setting_list(config, "skills.dirs"):
        for skill in sorted(path.parent for path in Path(item).glob("*/SKILL.md")):
            check_mounted(task, skill, f"skills.dirs {skill}", "the Skill directory")


def check_mounted(task: Task, directory: Path, where: str, what: str) -> None:
    """ConfigError when `directory`, which the docker sandbox mounts read-only, holds a
    credential file, a DuckDB file by name or one of the run's own DuckDB files under any name,
    or has a comma in its path. `where` names it (its key and path), `what` says what it is."""
    directory = directory.resolve()
    declared = [source.duckdb.resolve() for source in task.databases if source.duckdb]
    held = [path for path in declared if path.is_relative_to(directory)]
    if held:
        raise ConfigError(
            f"{where} holds the run's DuckDB file {held[0]}, which the docker sandbox would "
            f"mount; keep database files out of {what}"
        )
    if "," in str(directory):
        raise ConfigError(f"{where}: the docker sandbox cannot mount a path with a comma")
    found = credential_files(directory)
    if found:
        shown = ", ".join(str(path) for path in found[:5]) + (", ..." if len(found) > 5 else "")
        raise ConfigError(
            f"{where} holds credential files ({shown}), which the docker sandbox would mount; "
            f"move them out of {what}"
        )
    for parent, _, names in directory.walk():
        for name in names:
            if named_or_linked(parent / name, is_duckdb_name):
                raise ConfigError(
                    f"{where} holds the DuckDB file {parent / name}, which the docker "
                    f"sandbox would mount; keep database files out of {what}"
                )


# Ticket 170: a direct trial_write backend's write URL beside a local sandbox (`run`, and the
# MCP server started on its own, `cli.trial_writer`).
LOCAL_SANDBOX_REFUSAL = (
    "trial_write_env ({envs}) cannot go with --sandbox local: a local sandbox command runs as the "
    "same user as the MCP server and could read the write URL from /proc; use the docker "
    "sandbox, or a trial-write service (trial_write_url)"
)
MEMORY_LOCAL_REFUSAL = (
    "--memory-dir (Memory on) cannot go with --sandbox local: a local sandbox command runs on "
    "the server itself and could read or change the memory store; use the docker sandbox"
)


async def run(
    task: Task,
    config: RunConfig,
    events_dir: Path,
    env: Mapping[str, str],
    deadline: float | None = None,
    turn: ConversationTurn | None = None,
    steering: AsyncGenerator[str] | None = None,
    sandbox: Backend | None = None,
    network: bool = False,
    dbt_target: Target = "task",
    effort: str | None = None,
    trace_tier: TraceTier = "full",
    external_mcp: ExternalServers | None = None,
    charts: bool = False,
    models: ModelSettings | None = None,
    deadline_margin: float = DEADLINE_MARGIN_S,
    source_limits: Mapping[str, SourceLimits] | None = None,
    dictionary_cache: Path | None = None,
    dictionary_origins: Mapping[str, str] | None = None,
    trial_write_envs: Sequence[str] = (),
    memory_dir: Path | None = None,
    memory_off: MemoryOffReason | None = None,
    memory_dropped: Sequence[str] = (),
    message_id: str | None = None,
    sender: str | None = None,
) -> Outcome:
    """`deadline` is the trial's end in `time.monotonic()` seconds (ticket 54), None for none: the
    run stops itself `deadline_margin` (DEADLINE_MARGIN_S unless given) before it, closing the SDK
    session, and records a `result` with `terminal_reason: "deadline"`; the outcome is an unfinished
    agent. `turn` makes the run a turn of a conversation (`ConversationTurn`): its `task` event
    names the conversation and the turn. `steering`, a `--chat` run's stdin lines, is sent into the
    running turn (`query`). `sandbox` gives the agent sandbox_exec on that backend
    (`SandboxRun.of_run` gives the run its id); `docker` needs the docker CLI. With `docker` the run
    removes its container when it ends, and the containers of killed runs before it starts
    (`docker_lifecycle`). `network` gives the agent the web tools (`build_options`) and the docker
    sandbox the network. A dbt run with `sandbox` also gets dbt_execute, writing to `dbt_target`
    (`DbtRun.of_run`: `scratch` keeps its profile in `<events_dir>/profiles/`, which must be outside
    the workspace). `effort` (ticket 104) is the session's reasoning effort, recorded in the
    `version` event when given. With all three Langfuse variables in `env`
    (`tracing.LangfuseSettings`, ticket 112) the run is exported at `trace_tier`: a relay the CLI
    exports to, the parent span `data-agent.run` around the session, and a `trace` event (with a
    `trace_export_error` per dropped batch) just before `result`; without them none of it is built.
    `external_mcp` (ticket 116) mounts the user's MCP servers (`build_options`); the `version`
    event names them and their allow lists, and the event log masks the values they expand.
    `charts` (ticket 119) gives the agent display_chart and the charting rule (`build_options`)
    and, in a query run, `CHARTS_SANDBOX_RULE` in place of SANDBOX_RULE. `models` (ticket 145)
    are the run's models, from the effective config (`ModelSettings.from_config`); None, the
    code defaults' and the environment's (`ModelSettings.from_env`). A run whose models have no
    price warns at its start (stderr and a `warning` event), passes the SDK no cap and records
    its cost as unknown.
    `source_limits` (ticket 144) are the data sources' limits by name (`Task.data_source_name`
    for one), for the value dictionary built before the run; `dictionary_cache` is the
    directory a product run reuses value dictionaries from (`prebuilt_dictionary`), None (every
    evaluation) to build each afresh; `dictionary_origins` are the databases the config names for
    the data sources, by name, which key their cached dictionaries (`cached_dictionary`).
    `trial_write_envs` (ticket 170) are the variables holding the write URLs of the data
    sources' direct trial_write backends (`trial_write_env`): checked and passed to the MCP
    server as the Postgres URLs are, masked in the event file, and refused with a local sandbox,
    whose commands could read them from the server's `/proc/<pid>/environ`.
    `memory_dir` (the snapshot directory the server wrote for a conversation turn) turns Memory
    on (`build_options`), refused with a local sandbox (decisions.md C8), whose commands reach the
    server's files; without it Memory is off, for `memory_off` (one of `MEMORY_OFF_REASONS`, the
    server's) or else `NO_SNAPSHOT`. The `version` event records which (`memory_record`), and
    `memory_dropped`, the sources the server left out of the snapshot.
    `message_id` and `sender` (ticket 178, a conversation turn's) are the id the server gave the
    task's message and who sent it, recorded in the `task` event; the message keeps that id in the
    session, and with Memory on the model reads it before the message (`message_id_line`)."""
    if trial_write_envs and sandbox == "local":
        raise ConfigError(LOCAL_SANDBOX_REFUSAL.format(envs=", ".join(trial_write_envs)))
    if memory_dir is not None and sandbox == "local":
        raise ConfigError(MEMORY_LOCAL_REFUSAL)
    if task.type == "dbt" and shutil.which("dbt", path=env.get("PATH")) is None:
        raise ConfigError("dbt is not on PATH; dbt tasks run the dbt the environment provides")
    settings = ModelSettings.from_env(env) if models is None else models
    settings.check_key()
    langfuse = LangfuseSettings.from_env(env)
    contexts = source_contexts(task, config)
    check_docs_outside(task, contexts)
    # Before the events, as the checks below: each raises what the run would only meet later.
    injected_skills(task.type, config, task.dialects)
    check_plugin_servers(config)
    if sandbox == "docker":
        # Looked up on the module, so a test can stand in for the docker CLI (fake_docker.py).
        if not sandboxes.docker_on_path():
            raise ConfigError(
                "docker is not on PATH; the docker sandbox (the default --sandbox) needs Docker"
            )
        check_databases_outside(task)
        check_no_credentials(task)
        check_docs(task, contexts)
        check_skill_mounts(task, config)
    database_env: dict[str, str] = {}
    for variable in (*task.postgres_envs, *trial_write_envs):
        # The URL variable goes into the SDK env on top of `sdk_env()`: a name a local sandbox
        # command keeps would let `echo $VAR` show the URL to the model; a name the SDK env sets,
        # or any BASH_/CLAUDE_ one, would override the CLI settings the harness relies on.
        if (
            reaches_local_commands(variable)
            or variable in settings.sdk_env()
            or variable in (*settings.tool_env(), LEDGER_ENV, CHAT_ENV, MEMORY_ENV)
            or variable.startswith(("BASH_", "CLAUDE_"))
        ):
            raise ConfigError(
                f"{variable} cannot hold the Postgres URL: the agent may print it, or "
                "it configures the Claude Code CLI; use another variable name"
            )
        if not env.get(variable):
            raise ConfigError(f"{variable} (a Postgres URL) is not set")
        # Only these variables: the server would otherwise read the parent's, or none.
        database_env[variable] = env[variable]
    if turn is not None:
        turn.config_dir.mkdir(exist_ok=True)
    # Read before the CLI resumes the session and appends to its record.
    restored = (
        None if turn is None or turn.resume is None else restored_cost(turn.config_dir, turn.resume)
    )
    events_dir.mkdir(parents=True, exist_ok=True)
    path = events_file(events_dir)
    stderr: list[str] = []
    final: ResultMessage | None = None
    spend = spend_cap(settings, config.max_budget_usd)
    secrets = known_secrets(env) + settings.secrets()
    names: list[str] = []
    for variable in (*task.postgres_envs, *trial_write_envs):
        secrets += url_secrets(env[variable])
        names += url_names(env[variable])
    # Masked whether or not the export is on: a shell may hold them without the address.
    secrets += langfuse_keys(env)
    if external_mcp is not None:
        secrets += external_mcp.secrets()
        names += external_mcp.names()
    verified = uses_verifiers(task.type, config)
    sandbox_run = None if sandbox is None else SandboxRun.of_run(sandbox, events_dir, network)
    dbt_run = (
        DbtRun.of_run(dbt_target, events_dir)
        if sandbox_run is not None and task.type == "dbt"
        else None
    )
    if dbt_run is not None and dbt_run.profiles_dir is not None:
        # Before the session: a server that refused its arguments would leave a run without tools.
        try:
            check_outside(dbt_run.profiles_dir, task.workspace)
        except DbtExecuteError as exc:
            raise ConfigError(f"--dbt-target scratch: {exc}") from exc
    containers = (
        docker_lifecycle(sandbox_run.run_id)
        if sandbox_run is not None and sandbox_run.backend == "docker"
        else nullcontext()
    )
    saving = (
        saved_task(task.text, task.workspace)
        if saves_task_file(task.type, config)
        else nullcontext()
    )
    snapshotting = taken_snapshot(task.workspace) if verified else nullcontext()
    exporting = (
        nullcontext() if langfuse is None else RunExport(langfuse, trace_tier, secrets, names)
    )
    commit = git_commit()
    skills = skill_version(config.skills_dir) if config.skill else "none"
    with (
        plugin_directory(config, task.workspace, turn) as plugin_root,
        containers,
        saving as task_file,
        snapshotting as snapshot,
        tool_ledger(spend, task.workspace),
        EventLog(path, secrets=secrets, names=names) as log,
        exporting as export,
    ):
        plugins = run_plugins(config, plugin_root)
        log.emit(
            "version",
            git_commit=commit,
            skill_version=skills,
            skills=list(injected_skills(task.type, config, task.dialects)),
            config=config.name,
            layers=config.layers(),
            model=settings.model,
            sdk_version=claude_agent_sdk.__version__,
            cli_version=__cli_version__,
            # Only when given: a run without it records what it did before ticket 104.
            **({} if effort is None else {"effort": effort}),
            # Likewise only with --mcp-servers (ticket 116): names and allow lists, no values.
            **({} if external_mcp is None else {"external_mcp_servers": external_mcp.summary()}),
            # Only with plugins (ticket 147): their paths, and the Skills the Skill tool may load
            # when the run has it.
            **({} if plugins is None else {"plugins": [str(path) for path in plugins.paths]}),
            **(
                {"skill_tool_skills": list(plugins.skills)}
                if plugins is not None and plugins.skill_tool
                else {}
            ),
            # Every run (ticket 175): Memory on or off, and why off.
            memory=memory_record(memory_dir, memory_off, memory_dropped),
        )
        # Second, after `version` (decisions.md Q8).
        log.emit("config", **config_event(config, secrets, names))
        conversation = (
            {} if turn is None else {"conversation": turn.conversation, "turn": turn.number}
        )
        # With several sources the run has no one data source; each `sql` event names its own.
        data_source = None if task.several else task.data_source_name
        log.emit(
            "task",
            task=task.text,
            task_type=task.type,
            data_source=data_source,
            **conversation,
            # Only when given (a conversation turn of the server's, ticket 178).
            **({} if message_id is None else {"message_id": message_id}),
            **({} if sender is None else {"sender": sender}),
        )

        def warn(warning: str, **fields: Any) -> None:
            """A warning at the run's start: a stderr line and a `warning` event."""
            print(f"warning: {warning}", file=sys.stderr)
            log.emit("warning", **fields, warning=warning)

        for model in settings.unpriced():
            warn(
                f"the model {model} has no price ([models.{model}] input_price, "
                "cache_read_price, output_price): the run's spend is unknown and has no cap",
                model=model,
            )
        if settings.main_overridden is not None:
            written, file = settings.main_overridden
            warn(
                f"{MODEL_ENV}={settings.model} overrides [roles].main = {written!r} in {file}: "
                f"the run's main model is {settings.model}",
                variable=MODEL_ENV,
                model=settings.model,
                overridden=written,
                file=file,
            )
        cli_trace = None
        if export is not None:
            facts = RunFacts(
                run_id=path.stem,
                session=path.stem if turn is None else turn.conversation,
                task_type=task.type,
                config=config.name,
                model=settings.model,
                skill_version=skills,
                git_commit=commit,
                task=task.text,
                conversation=None if turn is None else turn.conversation,
                turn=None if turn is None else turn.number,
            )
            # Off the event loop: it waits for Langfuse's project id.
            cli_trace = await asyncio.to_thread(export.start, facts)
            if cli_trace is None:
                log.emit("error", source="trace", error=export.failure)
                export = None
        source_names = tuple(source.name for source in task.databases)
        budget = None if task.type == "dbt" else TurnBudget(config.max_turns[task.type])
        query_prompt = CHARTS_QUERY_PROMPT if charts else QUERY_PROMPT
        prompt = (DBT_PROMPT if task.type == "dbt" else query_prompt).format(
            server=MCP_SERVER,
            turn_limit=TURN_LIMIT.format(max_turns=budget.max_turns) if budget else "",
            database=database_line(task),
            workspace=task.workspace.resolve(),
            docker_paths_note=docker_paths_note(sandbox),
            task=(
                task.text
                if memory_dir is None or message_id is None
                else f"{message_id_line(message_id)}\n{task.text}"
            ),
            task_file_note=TASK_FILE_NOTE.format(path=task_file) if task_file else "",
            answer_rule=answer_rule(config),
            dbt_rule=dbt_rule(config),
        )
        tools: dict[str, str] = {}
        guarded: set[str] = set()
        # The one database's (`Task.databases`); a run of several builds each one's below.
        own = task.databases[0]
        own_limits = source_limit(source_limits, own.name)
        building = (
            prebuilt_dictionary(
                source_gateway(own, env, own_limits),
                task.workspace,
                log.emit,
                hidden=schema_choice(own_limits),
                cache=dictionary_cache,
                # Only a name given (a config's source): a bare `--duckdb` file's name is no data
                # source, so its dictionary is keyed by the file.
                source=task.data_source,
                origin=(dictionary_origins or {}).get(own.name),
            )
            if config.context and not task.several
            else nullcontext()
        )
        building_each = (
            prebuilt_dictionaries(
                task.sources,
                task.workspace,
                env,
                log.emit,
                source_limits,
                dictionary_cache,
                dictionary_origins,
            )
            if config.context and task.several
            else nullcontext()
        )
        with building as dictionary, building_each as dictionaries:
            options = build_options(
                task,
                config,
                settings,
                stderr,
                log.emit,
                spend,
                database_env=database_env,
                task_file=task_file,
                dictionary=dictionary,
                dictionaries=dictionaries,
                snapshot=snapshot,
                deadline=deadline,
                turn_budget=budget,
                guarded=guarded,
                turn=turn,
                sandbox=sandbox_run,
                network=network,
                dbt=dbt_run,
                effort=effort,
                trace=cli_trace,
                external_mcp=external_mcp,
                charts=charts,
                plugins=plugins,
                prompt_file=path.parent / PROMPTS_DIR / f"{path.stem}.md",
                memory_dir=memory_dir,
            )
            if export is not None:
                options = dataclasses.replace(options, env=options.env | export.context_env())
            # The dev tier's export also takes the session's events (ticket 121).
            recorder = log if export is None else export.observing(log)
            open_calls: dict[str, str] = {}
            session_id: str | None = None
            over_limit: TurnLimitPassed | None = None
            # Cancels the stream at the deadline less its margin; closing the cancelled stream
            # (`aclosing`) ends the SDK session and its CLI subprocess.
            timer = asyncio.timeout(
                None
                if deadline is None
                else max(0.0, deadline - deadline_margin - time.monotonic())
            )
            # The parent span is current while the SDK starts the CLI, which it hands the span to.
            current = nullcontext() if export is None else export.active()
            with current:
                try:
                    async with timer:
                        try:
                            stream = (
                                query(prompt=prompt, options=options)
                                if steering is None
                                else query(
                                    prompt=prompt,
                                    options=options,
                                    steering=steering,
                                    emit=log.emit,
                                    spend=spend,
                                    prompt_id=message_id,
                                    message_ids=memory_dir is not None,
                                )
                            )
                            async with aclosing(capped(stream, spend)) as messages:
                                async for message in messages:
                                    session_id = message_session(message) or session_id
                                    if isinstance(message, ResultMessage):
                                        final = message
                                    else:
                                        if budget is not None:
                                            budget.observe(message)
                                        record_message(
                                            recorder, message, tools, guarded, source_names
                                        )
                                        track_open_calls(message, open_calls)
                        except TurnLimitPassed as exc:
                            over_limit = exc
                        except Exception as exc:
                            # A failed run ends with a ResultMessage and then a ResultError, whose
                            # details the result event already holds. Anything else (the SDK also
                            # raises plain Exceptions, e.g. an `initialize` timeout) means the run
                            # itself broke.
                            if final is None:
                                log.emit(
                                    "error", source="sdk", error=str(exc), stderr_tail=stderr[-20:]
                                )
                except TimeoutError:
                    if not timer.expired():
                        raise
        if spend is not None and spend.stopped:
            stopped = spend.result_fields()
        elif timer.expired() and final is None:
            stopped = deadline_fields(spend, open_calls)
        elif over_limit is not None:
            stopped = turn_limit_fields(spend, over_limit)
        else:
            stopped = None
        answer = final_answer(final) if stopped is None else None
        if answer is not None:
            # The agent's final message, the run's answer. The agent names no query it rests on
            # (no prompt asks it to), so the query is left empty rather than guessed.
            log.emit("answer", text=answer, sql_tool_use_id=None)
        turn_result = final
        if final is not None and restored is not None:
            turn_result = minus_restored(final, restored)
            if turn_result is None:
                log.emit(
                    "error",
                    source="spend",
                    error="the resumed session's result holds less than the cost state it "
                    f"restores ({restored.total_cost_usd} USD): the CLI did not restore it, so "
                    "the result is kept as given",
                )
                turn_result, restored = final, None
        fields = stopped or ended_by_sdk(turn_result, settings.model, spend)
        if spend is None:
            fields = unknown_cost(fields)
        # The run's end, before the export below waits for the relay to drain: readers time the
        # run by it, not by `result`'s own `ts` (web/runs.py, the run view's wall time).
        ended_ts = datetime.now(UTC).isoformat()
        if export is not None:
            # Before `result`, which readers take as the event file's end (web/runs.py). The CLI
            # has exited, so the relay has all it will get.
            for kind, values in await asyncio.to_thread(export.finish, fields, answer):
                log.emit(kind, **values)
        log.emit(
            "result",
            **fields,
            session_id=session_id,
            # The earlier turns' spend the CLI restored on resuming the session (`restored_cost`);
            # the counts above leave it out.
            **({} if restored is None else {"restored_sdk_cost_usd": restored.total_cost_usd}),
            ended_ts=ended_ts,
        )
    if stopped is not None:
        return Outcome(
            answer="", finished=False, infra_error=False, errors=stopped["errors"], events_path=path
        )
    # Connection failures and timeouts end with an api_error that has no HTTP status.
    infra_error = (
        final is None or final.api_error_status is not None or final.terminal_reason == "api_error"
    )
    finished = final is not None and final.subtype == "success" and not final.is_error
    return Outcome(
        answer=(final.result or "") if final else "",
        finished=finished and not infra_error,
        infra_error=infra_error,
        errors=(final.errors or []) if final else ["the agent SDK failed before the run ended"],
        events_path=path,
    )
