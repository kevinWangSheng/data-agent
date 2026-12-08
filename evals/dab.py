"""`dab`: run our agent on DataAgentBench queries (ADR-0005) and write DAB's submission format.

DAB has no license, so nothing of it lives here: its scaffold is imported from a local clone given
by `--dab-root`, and its tools are served to the agent by `evals.dab_server`. The task text is
the query's `query.json` question plus the official description files (`db_description.txt`, with
`db_description_withhint.txt` appended unless `--no-hints`). Each run is one agent session in its
own directory:

    OUT/<dataset>/query<id>/run<k>/events.jsonl        the trace (our event file)
    OUT/<dataset>/query<id>/run<k>/dab_tool_calls.jsonl DAB's own tool log
    OUT/<dataset>/query<id>/run<k>/workspace/          the agent's and sandbox_exec's directory
    OUT/submission.json                                [{dataset, query, run, answer}, ...]

DAB's tools need extra packages, and `sandbox_exec` (ticket 100) needs the docker CLI with DAB's
image (built from DAB's Dockerfile: `docker build -t python-data:3.12 ../DataAgentBench`). Run it
as

    uv run --with-requirements evals/dab-requirements.txt python -m evals dab \
        --dab-root ../DataAgentBench --dataset stockindex --query 1 --config no-context \
        --out runs/dab

DAB's tool server has no context tools, so configs with the context layer on are refused. Exit 0
when every run ended; 1 when `--budget` stopped the batch; 2 on a config error or when a run broke
on infrastructure (left out of the submission, to be redone).
"""

import argparse
import asyncio
import hashlib
import importlib
import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import aclosing, nullcontext
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

import claude_agent_sdk
from claude_agent_sdk import ResultMessage, SystemMessage
from claude_agent_sdk._cli_version import __cli_version__
from claude_agent_sdk.types import McpStdioServerConfig

from data_agent import sandbox
from data_agent.agent import (
    DOCKER_PATHS_RULE,
    EFFORTS,
    MCP_SERVER,
    SANDBOX_RULE,
    SKILLS_PROMPT,
    SYSTEM_PROMPT,
    TURN_LIMIT,
    ConfigError,
    Effort,
    ModelSettings,
    Spend,
    Task,
    TurnBudget,
    answer_rule,
    build_options,
    capped,
    config_event,
    ended_by_sdk,
    git_commit,
    load_skills,
    memory_record,
    query,
    record_message,
    skill_version,
    spend_cap,
    tool_ledger,
    unknown_cost,
    with_dialects,
)
from data_agent.config import load_effective_config
from data_agent.events import REDACTED, EventLog, known_secrets
from data_agent.events import mask as mask_event_text
from data_agent.run_config import LAYER_NAMES, REPO_ROOT, RunConfig, load_config, profile_files
from data_agent.sandbox import SKILLS_MOUNT, SandboxRun, docker_lifecycle
from data_agent.tracing import LangfuseSettings, RunExport, RunFacts, langfuse_keys
from evals import spend
from evals.walk import walk_files

RUNS_PER_QUERY = 5  # DAB README: 5 runs per query
# A query on a large database gets the run config's `large` turn limit instead of `query`
# (spec "运行配置", SignalPilot's 75 for its known-large databases). SignalPilot keeps a list
# measured from timeouts; with no measurements yet, "large" is the data's size on disk: DAB's
# smaller datasets stay under 40 MB, its larger ones start at about 300 MB.
LARGE_DB_BYTES = 250 * 1024**2
# Connection settings DAB's tools read (its common_scaffold/config.py), masked like our secrets.
# Values set only in DAB's own .env file are not seen here: set them in the environment.
DAB_SECRET_ENV = ("PG_HOST", "PG_PASSWORD", "MONGO_URI", "MYSQL_HOST", "MYSQL_PASSWORD")
LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})
EXEC_IMAGE = "python-data:3.12"  # sandbox_exec runs code in DAB's image, as its ExecTool did
SQL_WORKFLOW = "sql-workflow"
# The tool server's stderr, next to DAB's tool log in the trial directory (ticket 107): the SDK
# keeps a stdio server's stderr to itself, so a server that failed to start left no trace.
SERVER_STDERR = "dab_server_stderr.log"
STDERR_TAIL_LINES = 20
DIALECT_SKILLS = {"duckdb": "duckdb-sql", "sqlite": "sqlite-sql", "postgres": "postgres-sql"}

TASK_PROMPT = (
    """\
Task type: query
Databases, reachable only through the `{server}` MCP tools (pass the name as `db_name`):
{databases}
Workspace (your working directory): {workspace}
"""
    # Always: DAB's sandbox_exec is the docker backend (`dab_server`, EXEC_IMAGE).
    + DOCKER_PATHS_RULE
    + """{turn_limit}
"""
    + SANDBOX_RULE
    + """
<task>
{question}
</task>

<database_description>
{description}
</database_description>

{answer_rule}"""
)


class BudgetReached(Exception):
    """Spend under the output directory reached the stop fraction of the budget (plan §7)."""


class ConditionsChanged(ValueError):
    """A finished run under the output directory was made under other conditions than this one."""


@dataclass(frozen=True)
class Scaffold:
    """The parts of DAB's `common_scaffold` the runner uses, imported from the clone."""

    query_tool: type[Any]
    list_tool: type[Any]
    load_db_clients: Any


@dataclass(frozen=True)
class DabQuery:
    dataset: str
    query_id: str
    question: str
    description: str
    hints: bool
    db_config: Path
    databases: dict[str, str]  # logical name -> DAB db_type
    data_bytes: int


def _import_from(root: Path, name: str) -> ModuleType:
    """Import a DAB module from `root`, dropping any copy imported earlier from another clone."""
    loaded = sys.modules.get(name)
    if loaded is not None and root not in Path(loaded.__file__ or "/").resolve().parents:
        for key in [k for k in sys.modules if k.split(".")[0] == "common_scaffold"]:
            del sys.modules[key]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    importlib.invalidate_caches()
    return importlib.import_module(name)


def scaffold(dab_root: Path) -> Scaffold:
    root = dab_root.resolve()
    tools = "common_scaffold.tools"
    return Scaffold(
        query_tool=_import_from(root, f"{tools}.QueryDBTool").QueryDBTool,
        list_tool=_import_from(root, f"{tools}.ListDBTool").ListDBTool,
        load_db_clients=_import_from(root, f"{tools}.db_utils.db_config").load_db_clients,
    )


def _size(path: Path) -> int:
    if path.is_dir():
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return path.stat().st_size if path.is_file() else 0


def load_query(dab_root: Path, dataset: str, query_id: str, hints: bool) -> DabQuery:
    dataset_dir = dab_root / f"query_{dataset}"
    query_dir = dataset_dir / f"query{query_id}"
    if not query_id.isdigit() or not (query_dir / "query.json").is_file():
        raise ValueError(f"no DAB query at {query_dir}")
    question = json.loads((query_dir / "query.json").read_text())
    if isinstance(question, dict):
        question = question.get("query")
    if not isinstance(question, str):
        raise ValueError(f"unrecognized question in {query_dir / 'query.json'}")
    description = (dataset_dir / "db_description.txt").read_text().strip()
    if hints:
        hint = (dataset_dir / "db_description_withhint.txt").read_text().strip()
        description += "\n\n" + hint
    db_config = dataset_dir / "db_config.yaml"
    clients = scaffold(dab_root).load_db_clients(str(db_config))
    data_bytes = sum(
        _size(Path(client[key]))
        for client in clients.values()
        for key in ("db_path", "dump_folder", "sql_file")
        if key in client
    )
    return DabQuery(
        dataset=dataset,
        query_id=query_id,
        question=question.strip(),
        description=description,
        hints=hints,
        db_config=db_config,
        databases={name: client["db_type"] for name, client in clients.items()},
        data_bytes=data_bytes,
    )


def is_large(dab_query: DabQuery) -> bool:
    return dab_query.data_bytes >= LARGE_DB_BYTES


def max_turns(dab_query: DabQuery, config: RunConfig) -> int:
    return config.max_turns["large" if is_large(dab_query) else "query"]


def run_dir(out: Path, dataset: str, query_id: str, run: int) -> Path:
    return out / dataset / f"query{query_id}" / f"run{run}"


def _query_tool(dab_root: Path, dab_query: DabQuery, log: Path, check_load: bool) -> Any:
    # Absolute, as for the tool server: DAB joins a dump's path onto the config's directory and
    # `psql -f` runs inside the database container, from that container's working directory.
    return scaffold(dab_root).query_tool(
        log_path=str(log),
        name="query_db",
        db_config_path=str(dab_query.db_config.resolve()),
        check_load=check_load,
    )


def load_databases(dab_root: Path, dab_query: DabQuery, log: Path, secrets: list[str]) -> float:
    """Load the query's Postgres and MongoDB dumps with DAB's query tool, as DAB's own agent does
    before a session; returns the seconds it took. Done here, not in the tool server: imdb's
    1.6 GB dump loads for longer than the SDK waits for the server to start, which then counts as
    failed (ticket 23). When a load fails, what did load is dropped again."""
    started = time.monotonic()
    try:
        _query_tool(dab_root, dab_query, log, check_load=True)
    except BaseException:
        drop_databases(dab_root, dab_query, log, secrets)
        raise
    return time.monotonic() - started


def drop_databases(dab_root: Path, dab_query: DabQuery, log: Path, secrets: list[str]) -> None:
    """Drop the query's loaded databases (DAB's clean-up), so one dataset at a time takes the
    database containers' disk and memory. A failed drop is reported (masked: a driver error may
    quote the connection settings), never a failed run: DAB's load drops an earlier copy of a
    dataset before loading it again."""
    try:
        _query_tool(dab_root, dab_query, log, check_load=False).clean_up()
    except Exception as exc:
        error = mask(str(exc), secrets)
        print(f"dab: could not drop the {dab_query.dataset} databases: {error}", file=sys.stderr)


def server_args(
    dab_root: Path,
    db_config: Path,
    log: Path,
    workspace: Path,
    run_id: str,
    skills_dir: Path,
    *,
    stderr_log: Path | None = None,
) -> list[str]:
    """The tool server's arguments: its sandbox container is named after `run_id`, mounts
    `skills_dir` and has no network (`evals.dab_server`); its stderr goes to `stderr_log`, if
    given."""
    return [
        *("-m", "evals.dab_server"),
        *("--dab-root", str(dab_root.resolve())),
        *("--db-config", str(db_config.resolve())),
        *("--log", str(log.resolve())),
        *("--workspace", str(workspace.resolve())),
        *("--run-id", run_id),
        *("--skills-dir", str(skills_dir.resolve())),
        *("--image", EXEC_IMAGE),
        *(() if stderr_log is None else ("--stderr-log", str(stderr_log.resolve()))),
    ]


def server_env() -> dict[str, str]:
    """The server starts in the agent's workspace; `evals` is found from the repo checkout."""
    return {"PYTHONPATH": str(REPO_ROOT)}


def skill_names(dab_query: DabQuery, config: RunConfig) -> list[str]:
    """sql-workflow plus the dialect Skill of each SQL database, as for any query task. Dialects
    without a Skill in this Skill version are left out; the version header lists what loaded."""
    dialects = sorted(
        {DIALECT_SKILLS[t] for t in dab_query.databases.values() if t in DIALECT_SKILLS}
    )
    # `[skills].preload` (dab.toml, ticket 146) says where the dialect Skills go.
    names = (
        [SQL_WORKFLOW, *dialects]
        if config.preload is None
        else list(with_dialects(config.preload, dialects, DIALECT_SKILLS.values()))
    )
    return [name for name in names if (config.skills_dir / name / "SKILL.md").is_file()]


def system_prompt(dab_query: DabQuery, config: RunConfig) -> str:
    prompt = SYSTEM_PROMPT.format(server=MCP_SERVER)
    if config.skill:
        names = tuple(skill_names(dab_query, config))
        skills = load_skills(names, config.skills_dir, SKILLS_MOUNT)
        prompt += SKILLS_PROMPT.format(skills=skills)
    return prompt


def task_prompt(dab_query: DabQuery, workspace: Path, max_turns: int, rule: str) -> str:
    """The task prompt, ending with `rule`: the answer rule of the run's config
    (`evals/profiles/dab.toml`'s `[prompts].answer_rule`, `agent.answer_rule`)."""
    databases = "\n".join(f"- {name} ({kind})" for name, kind in dab_query.databases.items())
    return TASK_PROMPT.format(
        answer_rule=rule,
        server=MCP_SERVER,
        turn_limit=TURN_LIMIT.format(max_turns=max_turns),
        databases=databases,
        workspace=workspace.resolve(),
        question=dab_query.question,
        description=dab_query.description,
    )


def _git(dab_root: Path, *args: str) -> str | None:
    """git's output, None when it failed or timed out (with git-lfs's filter active, `git diff`
    re-cleans every LFS file; `da-remote benchmarks` turns that filter off in its DAB clone)."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(dab_root), *args], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def dab_commit(dab_root: Path) -> str:
    """DAB's HEAD, with `-dirty` when tracked files have uncommitted changes (as `git describe
    --dirty`; untracked output such as DAB's own results does not count).

    DAB's databases are Git LFS files. Without git-lfs, the data DAB's download.sh puts in place
    differs from the committed pointer stubs, so a changed LFS file counts as clean when it matches
    its size and sha256 in DAB's `dataset_manifest.tsv` (what download.sh checks it against).
    """
    head = _git(dab_root, "rev-parse", "HEAD")
    if not head:
        return "unknown"
    changed = _git(dab_root, "diff", "--name-only", "-z", "HEAD")
    if changed is None:
        return f"{head}-dirty"  # changes that cannot be listed count as changes
    paths = [p for p in changed.split("\0") if p]
    if paths:
        attrs = _git(dab_root, "check-attr", "-z", "filter", "--", *paths)
        # `check-attr -z` prints <path> NUL <attribute> NUL <value> NUL per path.
        fields = (attrs or "").split("\0")
        lfs = {
            path for path, value in zip(fields[::3], fields[2::3], strict=False) if value == "lfs"
        }
        if attrs is None or set(paths) - lfs:
            return f"{head}-dirty"
        manifest = dataset_manifest(dab_root)
        if not all(path in manifest and _matches(dab_root / path, *manifest[path]) for path in lfs):
            return f"{head}-dirty"
    return head


def dataset_manifest(dab_root: Path) -> dict[str, tuple[str, int]]:
    """DAB's `dataset_manifest.tsv`: path <TAB> sha256 <TAB> size per data file; empty if absent."""
    manifest: dict[str, tuple[str, int]] = {}
    try:
        lines = (dab_root / "dataset_manifest.tsv").read_text().splitlines()
    except OSError:
        return manifest
    for line in lines:
        fields = line.split("\t")
        if len(fields) == 3 and fields[2].isdigit():
            manifest[fields[0]] = (fields[1].lower(), int(fields[2]))
    return manifest


_HASHED: dict[tuple[Path, int, int], str] = {}  # (path, size, mtime_ns) -> sha256, per process


def _matches(path: Path, sha256: str, size: int) -> bool:
    """The file has the manifest's size and sha256 (hashed once per process while unchanged)."""
    try:
        stat = path.stat()
    except OSError:
        return False
    if stat.st_size != size:
        return False
    key = (path, stat.st_size, stat.st_mtime_ns)
    if key not in _HASHED:
        digest = hashlib.sha256()
        with path.open("rb") as f:
            while chunk := f.read(1 << 20):
                digest.update(chunk)
        _HASHED[key] = digest.hexdigest()
    return _HASHED[key] == sha256


async def run_once(
    dab_root: Path,
    dab_query: DabQuery,
    config: RunConfig,
    out: Path,
    run: int,
    env: dict[str, str],
    effort: Effort | None = None,
    trace: bool = False,
) -> tuple[str, str]:
    """One agent session on the query. Returns its answer and how it ended.

    Mirrors `data_agent.agent.run` (same options, version header and events) with DAB's task
    prompt and DAB's tools in place of the DuckDB server. With `trace` and the three Langfuse
    variables in `env`, the session is exported as `data-agent run` exports one, on the dev tier:
    DAB has no held-out split, and its trajectories may be read (ADR-0005).
    """
    settings = run_models(config, env)
    langfuse = LangfuseSettings.from_env(env) if trace else None
    secrets = secrets_of(env, settings)
    directory = run_dir(out, dab_query.dataset, dab_query.query_id, run)
    directory.mkdir(parents=True)  # FileExistsError: a finished run's trace is never overwritten
    workspace = directory / "workspace"
    workspace.mkdir()
    turns = max_turns(dab_query, config)
    # The session's limit and the budget that reminds the agent of it (ticket 69).
    budget = TurnBudget(turns)
    tool_log = directory / "dab_tool_calls.jsonl"
    # The docker backend, as the product's (the server never turns its network on).
    sandbox = SandboxRun.of_run("docker", directory)
    server: McpStdioServerConfig = {
        "type": "stdio",
        "command": sys.executable,
        "args": server_args(
            dab_root,
            dab_query.db_config,
            tool_log,
            workspace,
            sandbox.run_id,
            config.skills_dir,
            stderr_log=directory / SERVER_STDERR,
        ),
        "env": server_env(),
    }
    stderr: list[str] = []
    # build_options keeps the safety settings (tools, permissions, workspace guard, user-only
    # settings) identical to `data-agent run`; the task's DuckDB file is unused, DAB's server
    # replaces the DuckDB one.
    task = Task(text="", type="query", workspace=workspace, duckdb=dab_query.db_config)
    final: ResultMessage | None = None
    # The same price-table cap as `data-agent run`; the session's turns follow `budget`.
    cap = spend_cap(settings, config.max_budget_usd)
    exporting = nullcontext() if langfuse is None else RunExport(langfuse, "full", secrets)
    commit = git_commit()
    skills = skill_version(config.skills_dir) if config.skill else "none"
    with (
        # Removes the containers of killed runs first, and this run's at its end: the SDK kills
        # the tool server when the session ends, before it could.
        docker_lifecycle(sandbox.run_id),
        tool_ledger(cap, workspace),  # the spend of classify_text's model calls (ticket 70)
        EventLog(directory / "events.jsonl", secrets=secrets) as log,
        exporting as export,
    ):
        log.emit(
            "version",
            git_commit=commit,
            skill_version=skills,
            config=config.name,
            layers=config.layers(),
            model=settings.model,
            sdk_version=claude_agent_sdk.__version__,
            cli_version=__cli_version__,
            # As `data-agent run` (ticket 104): only when given.
            **({} if effort is None else {"effort": effort}),
            # As `data-agent run`'s (ticket 175): an evaluation never has Memory, so
            # `build_options` below gets no snapshot directory.
            memory=memory_record(None),
            dab={
                "commit": dab_commit(dab_root),
                "dataset": dab_query.dataset,
                "query": dab_query.query_id,
                "run": run,
                "hints": dab_query.hints,
                "large": is_large(dab_query),
                "max_turns": turns,
                "skills": skill_names(dab_query, config) if config.skill else [],
            },
        )
        # Second, as `data-agent run`'s (decisions.md Q8): dab.toml and the layer file.
        log.emit("config", **config_event(config, secrets))
        cli_trace = None
        if export is not None:
            # Every DAB run's event file is `events.jsonl`: the run's id names the query and run,
            # and a random part keeps two experiments' sessions apart.
            run_id = (
                f"dab-{dab_query.dataset}-query{dab_query.query_id}-run{run}-{uuid.uuid4().hex[:8]}"
            )
            facts = RunFacts(
                run_id=run_id,
                session=run_id,
                task_type=task.type,
                config=config.name,
                model=settings.model,
                skill_version=skills,
                git_commit=commit,
                task=dab_query.question,
            )
            cli_trace = await asyncio.to_thread(export.start, facts)
            if cli_trace is None:
                log.emit("error", source="trace", error=export.failure)
                export = None
        options = replace(
            build_options(
                task,
                config,
                settings,
                stderr,
                log.emit,
                cap,
                turn_budget=budget,
                effort=effort,
                trace=cli_trace,
            ),
            system_prompt=system_prompt(dab_query, config),
            mcp_servers={MCP_SERVER: server},
        )
        if export is not None:
            options = replace(options, env=options.env | export.context_env())
        try:
            seconds = load_databases(dab_root, dab_query, tool_log, secrets)
        except Exception as exc:
            # No session: without its databases the agent could only say the data is unreachable.
            log.emit("error", source="dab_load", error=f"loading DAB's databases failed: {exc}")
            log.emit("result", **sdk_result(None, settings.model, cap))
            return "", "infra_error"
        finally:  # also when the load is interrupted
            mask_dab_logs(directory, secrets)
        log.emit("dab_load", seconds=round(seconds, 1))
        tools: dict[str, str] = {}
        server_up = True
        # The dev tier's export also takes the session's events, as `agent.run`'s (ticket 134).
        recorder = log if export is None else export.observing(log)
        # The parent span is current while the SDK starts the CLI (`agent.run`).
        with nullcontext() if export is None else export.active():
            try:
                prompt = task_prompt(dab_query, workspace, turns, answer_rule(config))
                stream = query(prompt=prompt, options=options)
                async with aclosing(capped(stream, cap)) as messages:
                    async for message in messages:
                        if isinstance(message, ResultMessage):
                            final = message
                            continue
                        budget.observe(message)
                        record_message(recorder, message, tools)
                        if isinstance(message, SystemMessage) and message.subtype == "init":
                            # Without DAB's tools the agent can only say the data is unreachable;
                            # that is an outage, not an answer.
                            server_status = mcp_status(message.data.get("mcp_servers"))
                            if server_status != "connected":
                                server_up = False
                                log.emit(
                                    "error",
                                    source="mcp",
                                    error=f"DAB tool server {server_status}",
                                    # Relative to the trial directory, as this trace is.
                                    stderr_log=SERVER_STDERR,
                                    stderr_tail=stderr_tail(directory / SERVER_STDERR, secrets),
                                )
            except Exception as exc:
                if final is None:
                    log.emit("error", source="sdk", error=str(exc), stderr_tail=stderr[-20:])
            finally:  # also when the run is interrupted
                drop_databases(dab_root, dab_query, tool_log, secrets)
                mask_dab_logs(directory, secrets)
        stopped = cap.result_fields() if cap is not None and cap.stopped else None
        fields = stopped or sdk_result(final, settings.model, cap)
        # The run's end, before the export waits for the relay to drain (as in agent.py).
        ended_ts = datetime.now(UTC).isoformat()
        if export is not None:
            answer = (final.result or None) if final is not None and stopped is None else None
            for kind, values in await asyncio.to_thread(export.finish, fields, answer):
                log.emit(kind, **values)
        log.emit("result", **fields, ended_ts=ended_ts)
    if stopped is not None and server_up:
        return "", "unfinished"
    if (
        not server_up
        or final is None
        or final.api_error_status is not None
        or final.terminal_reason == "api_error"
    ):
        status = "infra_error"
    elif final.subtype == "success" and not final.is_error:
        status = "finished"
    else:
        status = "unfinished"
    return (final.result or "") if final else "", status


def run_models(config: RunConfig, env: dict[str, str], require_key: bool = True) -> ModelSettings:
    """The run's models: from the effective config, as `data-agent run`'s (dab.toml and the
    layer file, `DATA_AGENT_MODEL` over them; ticket 165); the code defaults' and the
    environment's for a run config built in code. `require_key` as `ModelSettings.from_config`."""
    if config.effective is None:
        return ModelSettings.from_env(env, require_key)
    return ModelSettings.from_config(config.effective, env, require_key)


def secrets_of(env: dict[str, str], models: ModelSettings) -> list[str]:
    """What the trace, the submission and DAB's logs mask: the agent's own secrets (the run's
    `models`' keys and endpoints among them) plus the database settings DAB's tools read from the
    environment (a driver error may quote them), longest first so a URL is masked whole before
    its host. Loopback names are no server address and stay readable."""
    values = [env.get(name, "") for name in DAB_SECRET_ENV]
    if host := urlsplit(env.get("MONGO_URI", "")).hostname:
        values.append(host)
    values = [v for v in values if v and v not in LOOPBACK]
    # The Langfuse keys too: a shell may hold them, traced or not (ticket 112).
    values += langfuse_keys(env)
    values += models.secrets()
    return sorted(set(known_secrets(env)) | set(values), key=len, reverse=True)


def mask(text: str, secrets: list[str]) -> str:
    """Mask each secret as written and as escaped inside a JSON string (quotes, backslashes,
    non-ASCII letters), the form it takes in a JSON log."""
    for secret in secrets:
        escaped = (json.dumps(secret)[1:-1], json.dumps(secret, ensure_ascii=False)[1:-1])
        for form in dict.fromkeys((*escaped, secret)):
            text = text.replace(form, REDACTED)
    return text


def mask_dab_logs(directory: Path, secrets: list[str]) -> None:
    """DAB's tools log arguments and results unmasked, and the tool server's stderr may quote a
    connection string; mask them once the session is over."""
    for path in directory.glob("*.jsonl"):
        if path.name != "events.jsonl":
            path.write_text(mask(path.read_text(), secrets))
    server_stderr = directory / SERVER_STDERR
    if server_stderr.is_file():
        server_stderr.write_text(mask_stderr(read_log(server_stderr), secrets))


def mask_stderr(text: str, secrets: list[str]) -> str:
    """The tool server's stderr is plain text, where a driver error may also quote the address
    libpq resolved the host to, which no setting names (`data_agent.events.mask`)."""
    return mask(mask_event_text(text, secrets), secrets)


def read_log(path: Path) -> str:
    """A log's text; bytes that are no UTF-8 (a subprocess may write any) are replaced."""
    return path.read_bytes().decode(errors="replace")


def stderr_tail(path: Path, secrets: list[str]) -> list[str]:
    """The last lines of the tool server's stderr, masked; none when it wrote no file."""
    if not path.is_file():
        return []
    return mask_stderr(read_log(path), secrets).splitlines()[-STDERR_TAIL_LINES:]


def mcp_status(servers: Any) -> str:
    """The DAB server's status in the SDK's init message (`connected` when it started)."""
    for server in servers or []:
        if isinstance(server, dict) and server.get("name") == MCP_SERVER:
            return str(server.get("status"))
    return "missing"


def conditions(header: dict[str, Any]) -> dict[str, Any]:
    """What a run's version header says about the experiment: runs that differ here must not share
    a submission file."""
    dab = header.get("dab") or {}
    return {
        "config": header.get("config"),
        "model": header.get("model"),
        # A header from before ticket 104, or of a run without --effort, has none: None both ways.
        "effort": header.get("effort"),
        "hints": dab.get("hints"),
        "DAB commit": dab.get("commit"),
        "git commit": header.get("git_commit"),
        "Skill version": header.get("skill_version"),
    }


def check_finished_run(directory: Path, expected: dict[str, Any]) -> None:
    """Raise ConditionsChanged unless the run's trace starts with a header for `expected`."""
    trace = directory / "events.jsonl"
    try:
        with trace.open() as f:
            header = json.loads(f.readline())
    except (OSError, ValueError) as exc:
        raise ConditionsChanged(f"cannot check the finished run's trace {trace}: {exc}") from exc
    if not isinstance(header, dict) or header.get("type") != "version":
        raise ConditionsChanged(f"the finished run's trace {trace} has no version header")
    found = conditions(header)
    changed = [f"{k} {found[k]!r} there, {v!r} now" for k, v in expected.items() if found[k] != v]
    if changed:
        raise ConditionsChanged(
            f"{directory} was run under other conditions ({'; '.join(changed)}); "
            "use another --out for these"
        )


def sdk_result(final: ResultMessage | None, model: str, cap: Spend | None) -> dict[str, Any]:
    """The result event of a run the SDK ended (`ended_by_sdk`); without a cap (a model of the
    run has no price) its cost is unknown, as `data-agent run` records it (decisions.md Q8)."""
    fields = ended_by_sdk(final, model, cap)
    return fields if cap is not None else unknown_cost(fields)


def spent(out: Path) -> Decimal:
    """What the runs under OUT were billed so far (evals.spend)."""
    files, unchecked = walk_files(out)
    if unchecked:
        raise ValueError(f"cannot see every event file under {out}: {unchecked[0]}")
    events = (p for p in files if p.name == "events.jsonl")
    return sum((spend.file_spend(p).billed for p in events), Decimal(0))


def write_submission(path: Path, entries: list[dict[str, str]]) -> None:
    """Merge entries into the submission file; an entry replaces the old one for its run."""
    merged = {}
    if path.exists():
        merged = {(e["dataset"], e["query"], e["run"]): e for e in json.loads(path.read_text())}
    merged |= {(e["dataset"], e["query"], e["run"]): e for e in entries}
    ordered = sorted(merged.values(), key=lambda e: (e["dataset"], int(e["query"]), int(e["run"])))
    # Written aside and swapped in, so an interrupted write never leaves a cut-off submission.
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_text(json.dumps(ordered, indent=2, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


async def run_query(
    dab_root: Path,
    dab_query: DabQuery,
    config: RunConfig,
    out: Path,
    runs: int,
    env: dict[str, str],
    budget: Decimal | None = None,
    effort: Effort | None = None,
    trace: bool = False,
) -> int:
    """`runs` sessions on one query, one after another (DAB loads its Postgres and MongoDB
    databases per session under fixed names, so sessions on a dataset cannot overlap).

    A session that broke on infrastructure is not an answer: it stays out of the submission (its
    trace stays for a look) and is counted in the return value, so the caller can fail and the
    run be redone after removing its directory. Runs already in the submission are skipped, so a
    rerun only redoes what is missing, and only under the conditions (config, model, effort,
    hints, DAB commit, our commit, Skill version) of every run already in the submission, from a
    clean DAB checkout; otherwise it raises ConditionsChanged before running anything.
    """
    if config.context:
        raise ValueError(
            f"run config {config.name!r} turns on the context layer, but DAB's tool server has no "
            "context tools; use a config with context = false (no-context, baseline, ...)"
        )
    out.mkdir(parents=True, exist_ok=True)
    submission = out / "submission.json"
    done = set()
    if submission.exists():
        done = {(e["dataset"], e["query"], e["run"]) for e in json.loads(submission.read_text())}
    # The key is checked by each run (`run_once`), after the budget.
    models = run_models(config, env, require_key=False)
    if done:  # every run in the submission, of any query: the file is one experiment
        commit = dab_commit(dab_root)
        if commit.endswith("-dirty"):
            raise ConditionsChanged(
                f"the DAB checkout {dab_root} has uncommitted changes, so its runs cannot be "
                "matched to the finished ones; commit or revert them, or use another --out"
            )
        ours = git_commit()
        if ours.endswith("-dirty"):
            raise ConditionsChanged(
                "this checkout has uncommitted changes, so its runs cannot be matched to the "
                "finished ones; commit them, or use another --out"
            )
        expected = {
            "config": config.name,
            "model": models.model,
            "effort": effort,
            "hints": dab_query.hints,
            "DAB commit": commit,
            "git commit": ours,
            "Skill version": skill_version(config.skills_dir) if config.skill else "none",
        }
        for dataset, query_id, run in sorted(done):
            check_finished_run(run_dir(out, dataset, query_id, int(run)), expected)
    secrets = secrets_of(env, models)
    infra_errors = 0
    for run in range(runs):
        if (dab_query.dataset, dab_query.query_id, str(run)) in done:
            continue
        if budget is not None and spent(out) >= budget * spend.STOP_FRACTION:
            raise BudgetReached(f"spend under {out} reached {spend.STOP_PERCENT} of ${budget}")
        # Only the first run of the query is exported (observability spec "覆盖范围").
        traced = trace and run == 0
        answer, status = await run_once(
            dab_root, dab_query, config, out, run, env, effort=effort, trace=traced
        )
        print(f"{dab_query.dataset} query{dab_query.query_id} run{run}: {status}")
        if status == "infra_error":
            infra_errors += 1
            write_submission(submission, [])  # no entry, but the file exists for the batch
            continue
        # Masked like the trace, so the answer in the submission matches the one in the trace.
        answer = mask(answer, secrets)
        entry = {
            "dataset": dab_query.dataset,
            "query": dab_query.query_id,
            "run": str(run),
            "answer": answer,
        }
        write_submission(submission, [entry])
    return infra_errors


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    parser = commands.add_parser("dab", help="run the agent on DAB queries, write a submission")
    parser.add_argument("--dab-root", type=Path, required=True, help="local DataAgentBench clone")
    parser.add_argument("--dataset", required=True, help="as in query_<dataset>/")
    parser.add_argument("--query", action="append", required=True, help="query id; repeatable")
    parser.add_argument("--runs", type=int, default=RUNS_PER_QUERY)
    # The ablation: evals/profiles/layers/<name>.toml over evals/profiles/dab.toml (ticket 146).
    parser.add_argument("--config", required=True, choices=LAYER_NAMES)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--no-hints", action="store_true", help="leave out the hint file")
    parser.add_argument(
        "--effort",
        choices=EFFORTS,
        help="the model's reasoning effort (default: the Claude Code CLI's); a run condition",
    )
    parser.add_argument(
        "--budget", help="stop once billed spend under --out reaches 80%% of this (USD)"
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="with DATA_AGENT_LANGFUSE_* set: export each query's first run to Langfuse "
        "(the full tier)",
    )
    parser.set_defaults(run=run_cli)


def _error(message: str) -> int:
    print(f"dab: {message}", file=sys.stderr)
    return 2


def check_sandbox() -> None:
    """Check Docker and the local image once, before launching any paid DAB session."""
    daemon = sandbox.run_docker(["info"])
    if daemon.timed_out or daemon.exit_code != 0:
        raise sandbox.SandboxError("the Docker daemon is unavailable; start Docker and try again")
    image = sandbox.run_docker(["image", "inspect", EXEC_IMAGE])
    if image.timed_out or image.exit_code != 0:
        raise sandbox.SandboxError(
            f"could not inspect the local Docker image {EXEC_IMAGE}; build it from the DAB clone"
        )


def run_cli(args: argparse.Namespace) -> int:
    budget = None
    if args.budget is not None:
        try:
            budget = Decimal(args.budget)
        except InvalidOperation:
            budget = None
        if budget is None or not budget.is_finite() or budget <= 0:
            return _error(f"budget must be a positive number, got {args.budget!r}")
    if not (args.dab_root / "common_scaffold").is_dir():
        return _error(f"not a DataAgentBench clone: {args.dab_root}")
    try:
        # The run's environment folds in as for `data-agent run` (`DATA_AGENT_MODEL`,
        # `DATA_AGENT_BASE_URL`), and `--effort`, so the `config` event records what ran; the
        # explicit files keep the user's own config out (spec Q1).
        effort = {} if args.effort is None else {"limits.effort": args.effort}
        files = list(profile_files("dab", args.config))
        effective = load_effective_config(files, os.environ, effort)
        config = load_config(effective)
        queries = [
            load_query(args.dab_root, args.dataset, q, not args.no_hints) for q in args.query
        ]
    except ImportError as exc:
        return _error(f"{exc}; run under `uv run --with-requirements evals/dab-requirements.txt`")
    except (ValueError, OSError) as exc:
        return _error(str(exc))
    try:
        check_sandbox()
    except (sandbox.SandboxError, OSError) as exc:
        return _error(f"sandbox infrastructure unavailable: {exc}")
    env = dict(os.environ)
    infra_errors = 0
    try:
        for dab_query in queries:
            infra_errors += asyncio.run(
                run_query(
                    args.dab_root,
                    dab_query,
                    config,
                    args.out,
                    args.runs,
                    env,
                    budget,
                    effort=args.effort,
                    trace=args.trace,
                )
            )
    except BudgetReached as exc:
        print(f"dab: {exc}; stop the batch and ask a human", file=sys.stderr)
        return 1
    except (ConfigError, FileExistsError, ValueError, spend.SpendUnknown) as exc:
        return _error(str(exc))
    if infra_errors:
        return _error(
            f"{infra_errors} run(s) broke on infrastructure; remove their run directories and rerun"
        )
    return 0
