"""`data-agent` command line.

Exit codes of `run`: 0 success, 1 the agent did not finish (a turn, spend or `--agent-timeout-sec`
limit stopped it), 2 config or infrastructure error.
"""

import argparse
import asyncio
import atexit
import dataclasses
import importlib.util
import ipaddress
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
from collections.abc import Callable, Iterable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from data_agent.agent import (
    EFFORTS,
    LOCAL_SANDBOX_REFUSAL,
    MEMORY_OFF_REASONS,
    SKILLS_DIR,
    ConfigError,
    ConversationTurn,
    ModelSettings,
    Outcome,
    Task,
    dictionary_cache_dir,
    linked_skill_dirs,
    run,
    source_gateway,
    stdin_lines,
)
from data_agent.config import (
    VARIABLE_NAME,
    ConfigFileError,
    EffectiveConfig,
    Key,
    check_context,
    duration_seconds,
    git_kind,
    in_section_order,
    is_cloud,
    load_effective_config,
    parts_of,
    resolve_git,
    toml_key,
    toml_text,
    toml_value,
    with_pulls,
)
from data_agent.context_tools import Dictionary
from data_agent.dbt_execute import TARGETS, DbtExecuteError, DbtExecutor, Target, scratch_schema
from data_agent.dbt_execute import TIMEOUT_S as DBT_TIMEOUT_S
from data_agent.external_mcp import (
    LAUNCH_COMMAND,
    ExternalServers,
    McpConfigError,
    claude_code_config,
    launch,
    load_servers,
    with_claude_code,
)
from data_agent.external_mcp import load as load_mcp_servers
from data_agent.gateway import (
    DuckDBGateway,
    Gateway,
    PostgresGateway,
    PostgresTrialWriter,
    ServiceTrialWriter,
    SourceLimits,
    TrialWriter,
)
from data_agent.git_sources import (
    GitSources,
    GitValueError,
    PullError,
    home_root,
    is_git_value,
    parse,
    server_root,
)
from data_agent.mcp_server import build_multi_server, build_server
from data_agent.run_config import LAYER_NAMES, RunConfig, load_config
from data_agent.sandbox import (
    BACKENDS,
    CPUS,
    DOCS_MOUNT,
    MAX_TIMEOUT_S,
    MEMORY,
    SANDBOX_IMAGE,
    Backend,
    DockerSandbox,
    LocalSandbox,
    Sandbox,
    is_docs_target,
    skill_mounts,
)
from data_agent.settings.access import Access, slack_workspace
from data_agent.settings.login import (
    OIDC_CLIENT_ID_ENV,
    OIDC_CLIENT_SECRET_ENV,
    SESSION_KEY_ENV,
    Login,
    SlackLogin,
    bot_client,
)
from data_agent.settings.resolve import Settings, Where, opened, resolve
from data_agent.settings.store import SettingsError, Store, StoreError, open_store, read_store
from data_agent.tracing import LANGFUSE_ENV, TRACE_TIERS, TraceTier
from data_agent.web.sources import DataSource, config_sources

EXIT_OK, EXIT_UNFINISHED, EXIT_ERROR = 0, 1, 2
LANGFUSE_BASE_URL_ENV = LANGFUSE_ENV[2]
# `--config` (ticket 143, decisions.md Q8): a config file, repeatable. An ablation's name
# (`full`, ...) is the evaluation entries' only (ticket 146): they pass its files
# (`run_config.profile_files`).
CONFIG_HELP = (
    "a config file (TOML); repeat for several, later ones winning. Without it, "
    "~/.data-agent/config.toml and <workspace>/.data-agent/config.toml are merged, or the one "
    "file DATA_AGENT_CONFIG names is read"
)
# `data-agent web` listens on `[server].host`, this by default; any other address than this
# machine's loopback needs the admin token (`web_host`, cloud-deploy ticket 153).
WEB_HOST = "127.0.0.1"
# The web server's one token (ADR-0012; decisions.md "建 settings 工单时主会话定的细节" 1): the
# bearer every `/api` request carries in cloud mode or off the loopback address. No run gets it.
ADMIN_TOKEN_ENV = "DATA_AGENT_ADMIN_TOKEN"
# The sign-in's variables (settings ticket 159, `web_login`): no run gets them either.
SIGN_IN_ENVS = (SESSION_KEY_ENV, OIDC_CLIENT_ID_ENV, OIDC_CLIENT_SECRET_ENV)
WEB_PORT = 8765
# What a run takes when neither the command line nor the config says (ticket 144): today's
# defaults, so an evaluation run (whose config files leave these out) is as it was.
DEFAULT_BACKEND = "docker"
DEFAULT_DBT_TARGET = "scratch"
DEFAULT_TRACE_TIER = "full"
# The command-line options of `run` that set a config key (ticket 144): given, a value wins over
# the config's and is refused against a `[policy]` (`load_effective_config`). `--dbt-target` has
# no key of its own: the policy's is the one a dbt target is set and locked by.
RUN_OVERRIDES = {
    "effort": "limits.effort",
    "agent_timeout_sec": "limits.agent_timeout_sec",
    "sandbox": "sandbox.backend",
    "network": "sandbox.network",
    "dbt_target": "policy.dbt_target",
    "trace_tier": "trace.tier",
}
# The process's stdin, read as a descriptor: `sys.stdin` may be replaced, by pytest for one.
STDIN_FD = 0
# `--sandbox` (ticket 97, spec "`sandbox_exec`").
# `run` gives it to every run (ticket 100): without Bash, sandbox_exec is the agent's shell.
SANDBOX_HELP = (
    "where the agent's sandbox_exec runs shell commands: in a Docker container of the run's own "
    "(docker, the default; needs Docker) or directly on this machine (local). Use local only "
    "inside an isolated container, such as a Harbor task: it runs with this machine's files and "
    "network"
)
SERVER_SANDBOX_HELP = (
    "serve sandbox_exec, which runs shell commands in a Docker container of the run's own "
    "(docker) or directly on this machine (local). Use local only inside an isolated container, "
    "such as a Harbor task. Without this option the server has no sandbox_exec"
)
# `--charts` (ticket 119, .scratch/charts/spec.md "开关"): off on every evaluation.
CHARTS_HELP = (
    "the agent may show charts of its query results in the answer (display_chart and the "
    "charting rule); the web UI's runs pass it"
)
SERVER_CHARTS_HELP = (
    "serve display_chart, and give every query_database result an id it can chart. Without "
    "this option the server has no display_chart"
)

# `--dbt-target` (ticket 99, spec "`dbt_execute`").
DBT_TARGET_HELP = (
    "on a dbt task: where dbt_execute writes. scratch: a schema of the run's own, "
    "through a profile generated outside the workspace; task: the project's own profile, "
    "writing to the database it names (for an evaluation, which grades it there)"
)


def add_database(parser: argparse.ArgumentParser, server: bool) -> None:
    """The data source: a DuckDB file, or a Postgres connection string read from the environment
    variable `--postgres-env` names, so the string (password included) stays out of argv. Or
    several (ticket 89): `run` reads them from the config's `[sources.<name>]` tables (then
    neither option is given), and the MCP server `run` starts gets them as `--source` entries."""
    database = parser.add_mutually_exclusive_group(required=server)
    database.add_argument("--duckdb", type=Path, help="DuckDB file to query")
    database.add_argument(
        "--postgres-env", metavar="VAR", help="environment variable holding a Postgres URL"
    )
    if server:
        database.add_argument(
            "--source",
            nargs=3,
            action="append",
            metavar=("NAME", "KIND", "LOCATION"),
            help="one of several databases: its name, duckdb or postgres, and the DuckDB file "
            "or the variable holding the Postgres URL; repeat for each",
        )


def check_database(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.duckdb is not None and not args.duckdb.is_file():
        parser.error(f"DuckDB file not found: {args.duckdb}")
    if args.postgres_env is not None and not os.environ.get(args.postgres_env):
        parser.error(f"environment variable {args.postgres_env} (--postgres-env) is not set")


def check_sources(parser: argparse.ArgumentParser, sources: Sequence[DataSource]) -> None:
    """As check_database, for each source; names are unique."""
    names = [source.name for source in sources]
    if len(set(names)) < len(names):
        parser.error(f"data-source names repeat: {', '.join(names)}")
    for source in sources:
        if source.duckdb is not None and not source.duckdb.is_file():
            parser.error(f"[sources.{source.name}]: DuckDB file not found: {source.duckdb}")
        if source.postgres_env is not None and not os.environ.get(source.postgres_env):
            parser.error(
                f"[sources.{source.name}]: environment variable {source.postgres_env} is not set"
            )


def given_sources(parser: argparse.ArgumentParser, given: list[list[str]]) -> list[DataSource]:
    """The MCP server's `--source NAME KIND LOCATION` entries (written by `Task.database_args`)."""
    sources: list[DataSource] = []
    for name, kind, location in given:
        if kind == "duckdb":
            sources.append(DataSource(name, duckdb=Path(location)))
        elif kind == "postgres":
            sources.append(DataSource(name, postgres_env=location))
        else:
            parser.error(f"--source {name}: kind must be duckdb or postgres, got {kind!r}")
    if len(sources) < 2:
        parser.error(
            "--source names two or more databases; give one with --duckdb or --postgres-env"
        )
    check_sources(parser, sources)
    return sources


def server_sandbox(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    config: RunConfig,
    settings: EffectiveConfig,
) -> Sandbox | None:
    """The sandbox `mcp-server --sandbox` serves sandbox_exec on: it works in the workspace and
    sees the config's Skill directory; a container is named and labelled by `--run-id`. Its
    image, CPUs, memory and longest command are `settings`' `[sandbox]` (ticket 144)."""
    if args.sandbox is None:
        if args.run_id is not None:
            parser.error("--run-id goes with --sandbox")
        if args.network:
            parser.error("--network goes with --sandbox: it turns the sandbox's network on")
        if args.docs:
            parser.error("--docs goes with --sandbox docker: the container mounts them")
        return None
    if args.workspace is None:
        parser.error("--sandbox needs --workspace: the sandbox works in it")
    max_seconds = setting(settings, "sandbox.exec_max_seconds", MAX_TIMEOUT_S)
    if args.sandbox == "local":
        if args.docs:
            parser.error("--docs goes with --sandbox docker: a local sandbox reads the host's")
        return LocalSandbox(args.workspace, config.skills_dir, max_seconds=max_seconds)
    if args.run_id is None:
        parser.error("--sandbox docker needs --run-id, the id its container is named after")
    docs: list[tuple[str, Path]] = []
    for target, directory in args.docs or ():
        if not is_docs_target(target):
            parser.error(f"--docs {target}: the mount point is {DOCS_MOUNT}/<name>")
        if not Path(directory).is_dir():
            parser.error(f"--docs {target}: no docs directory {directory} to mount")
        if "," in directory:
            parser.error(f"--docs {target}: docker cannot mount {directory}, a path with a comma")
        docs.append((target, Path(directory).resolve()))
    cpus = settings.value("sandbox.cpus")
    return DockerSandbox(
        args.workspace,
        config.skills_dir,
        args.run_id,
        # `--network` given or the config's `[sandbox].network`, as a run's (`run_settings`).
        network=bool(args.network or setting(settings, "sandbox.network", False)),
        image=setting(settings, "sandbox.image", SANDBOX_IMAGE),
        cpus=CPUS if cpus is None else f"{cpus:g}",
        memory=setting(settings, "sandbox.memory", MEMORY),
        max_seconds=max_seconds,
        # The run's Skill directories at the paths its Skills name (ticket 147).
        skill_mounts=skill_mounts(os.environ),
        docs=tuple(docs),
    )


def setting(settings: EffectiveConfig, key: str, default: Any) -> Any:
    """The key's effective value, `default` when nothing sets it."""
    found = settings.value(key)
    return default if found is None else found


def source_limits(settings: EffectiveConfig, name: str | None) -> SourceLimits:
    """The limits of the data source `[sources.<name>]` sets (ticket 144); the code's for a key
    it leaves out, and for a name the config has no table of."""
    entry = (settings.value(Key(("sources", name))) or {}) if name is not None else {}
    duckdb, schemas = entry.get("duckdb") or {}, entry.get("schemas") or {}
    code = SourceLimits()
    return SourceLimits(
        query_timeout_seconds=float(entry.get("query_timeout_seconds", code.query_timeout_seconds)),
        max_rows=int(entry.get("max_rows", code.max_rows)),
        memory_limit=duckdb.get("memory_limit", code.memory_limit),
        max_temp_directory_size=duckdb.get("max_temp_directory_size", code.max_temp_directory_size),
        include_schemas=tuple(schemas.get("include", ())),
        exclude_schemas=tuple(schemas.get("exclude", ())),
    )


def same_file(a: str | Path, b: Path) -> bool:
    return Path(a).resolve() == b.resolve()


def dbt_timeout(settings: EffectiveConfig, name: str | None) -> float:
    """`[sources.<name>].dbt_timeout_seconds`, else dbt_execute's own."""
    entry = (settings.value(Key(("sources", name))) or {}) if name is not None else {}
    return float(entry.get("dbt_timeout_seconds", DBT_TIMEOUT_S))


def served_source(settings: EffectiveConfig, args: argparse.Namespace) -> str | None:
    """The `[sources.<name>]` of the MCP server's one database, found by its location: the
    `--duckdb` file or the `--postgres-env` variable (`data-agent run` writes the run's own
    location into the file the server reads, `server_config`). None when no source has it."""
    return located_source(settings, args.duckdb, args.postgres_env)


def located_source(
    settings: EffectiveConfig, duckdb: Path | None, postgres_env: str | None
) -> str | None:
    """The `[sources.<name>]` whose `path` is the `duckdb` file or whose `env` is
    `postgres_env`; None when no source has it."""
    for name in settings.names("sources"):
        entry = settings.value(Key(("sources", name))) or {}
        path = entry.get("path")
        if duckdb is not None and path is not None and same_file(path, duckdb):
            return name
        if postgres_env is not None and entry.get("env") == postgres_env:
            return name
    return None


def config_source(settings: EffectiveConfig, source: DataSource) -> str | None:
    """The `[sources.<name>]` of one of a run's databases: by its name, else (`--duckdb`/
    `--postgres-env`) the source at its location, as the MCP server finds it (`served_source`)."""
    if settings.value(Key(("sources", source.name))) is not None:
        return source.name
    return located_source(settings, source.duckdb, source.postgres_env)


def run_source_limits(settings: EffectiveConfig, task: Task) -> dict[str, SourceLimits]:
    """The limits of each of the run's databases, by the name the run knows it by
    (`config_source`), so the run's dictionary and deadline and the server's tools take the same
    limits."""
    return {
        source.name: source_limits(settings, config_source(settings, source))
        for source in task.databases
    }


def trial_write_entry(settings: EffectiveConfig, name: str | None) -> tuple[str | None, str | None]:
    """`[sources.<name>]`'s trial_write_env and trial_write_url (ticket 170), at most one of
    them; the address is http(s) with a host and no user, password, query or fragment (the
    service holds the credential, so its address holds none). ValueError otherwise; the message
    never repeats the address."""
    entry = (settings.value(Key(("sources", name))) or {}) if name is not None else {}
    env, url = entry.get("trial_write_env"), entry.get("trial_write_url")
    if env and url:
        raise ValueError(f"[sources.{name}]: set trial_write_env or trial_write_url, not both")
    if env and not VARIABLE_NAME.fullmatch(env):
        # Most likely the connection string itself; say so without repeating it.
        raise ValueError(
            f"[sources.{name}].trial_write_env must be an environment variable name, not a "
            "connection string"
        )
    if url:
        parts = urllib.parse.urlsplit(url)
        try:
            _ = parts.port  # a port that is not a number raises
        except ValueError:
            parts = parts._replace(scheme="")
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"[sources.{name}].trial_write_url: not an http(s) address")
        if (
            parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError(
                f"[sources.{name}].trial_write_url: the service's address holds no user, "
                "password or query; the service holds the credential"
            )
    return env or None, url or None


def trial_writer(
    settings: EffectiveConfig,
    name: str | None,
    environ: Mapping[str, str],
    timeout: float,
    local_sandbox: bool = False,
) -> TrialWriter | None:
    """The trial_write backend of `[sources.<name>]` (ticket 170): the direct one on the write URL
    in the variable `trial_write_env` names, the service's client at `trial_write_url`, or None
    (the tool is off). Each statement may take `timeout` seconds. ValueError as
    `trial_write_entry`, when the variable is not set, and for the direct one beside a
    `local_sandbox` (a server started on its own; `agent.run` refuses a run the same way)."""
    env, url = trial_write_entry(settings, name)
    if env is not None and local_sandbox:
        raise ValueError(LOCAL_SANDBOX_REFUSAL.format(envs=env))
    if env is not None:
        if not environ.get(env):
            raise ValueError(f"[sources.{name}].trial_write_env: variable {env} is not set")
        return PostgresTrialWriter(environ[env], timeout)
    if url is not None:
        return ServiceTrialWriter(url, timeout)
    return None


def run_trial_write_envs(settings: EffectiveConfig, task: Task) -> tuple[str, ...]:
    """The variables holding the write URLs of the run's direct trial_write backends, each once;
    ValueError as `trial_write_entry`."""
    envs: list[str] = []
    for source in task.databases:
        env, _ = trial_write_entry(settings, config_source(settings, source))
        if env is not None and env not in envs:
            envs.append(env)
    return tuple(envs)


def dictionary_origins(settings: EffectiveConfig, task: Task) -> dict[str, str]:
    """The DuckDB file the config names for each of the run's data sources, by name, keying its
    cached value dictionary (`agent.cached_dictionary`): a web dbt run's per-run copy of the file
    shares the source's dictionary, and another config's source of the same name at another file
    keeps its own. Only a named data source has one (a config's, or `--data-source-name`): by its
    name, whatever file `--duckdb` gives (so a `--duckdb` file of another source's name shares
    that source's dictionary while its catalog is the same); a bare `--duckdb` file's dictionary
    is keyed by the file, a Postgres source's by its URL's hash."""
    if not task.several and task.data_source is None:
        return {}
    origins: dict[str, str] = {}
    for source in task.databases:
        path = (settings.value(Key(("sources", source.name))) or {}).get("path")
        if path is not None:
            origins[source.name] = DuckDBGateway(Path(path)).identity()
    return origins


def server_dbt(
    parser: argparse.ArgumentParser, args: argparse.Namespace, timeout_seconds: float
) -> DbtExecutor | None:
    """The dbt_execute `mcp-server --dbt-target` serves: on the workspace's project, with the
    server's one database; `scratch` writes its profile to `--dbt-profiles-dir` and names its
    schema after `--run-id`. A dbt command may run for `timeout_seconds`."""
    if args.dbt_target is None:
        if args.dbt_profiles_dir is not None:
            parser.error("--dbt-profiles-dir goes with --dbt-target scratch")
        return None
    if args.sandbox is None:
        parser.error("--dbt-target goes with --sandbox: dbt_execute comes with the sandbox")
    if args.source is not None:
        parser.error("--dbt-target takes one database, not --source")
    if args.dbt_target == "scratch":
        if args.dbt_profiles_dir is None or args.run_id is None:
            parser.error("--dbt-target scratch needs --dbt-profiles-dir and --run-id")
    elif args.dbt_profiles_dir is not None:
        parser.error("--dbt-profiles-dir goes with --dbt-target scratch")
    try:
        return DbtExecutor(
            args.workspace,
            args.dbt_target,
            args.run_id,
            args.dbt_profiles_dir,
            duckdb=args.duckdb,
            postgres_env=args.postgres_env,
            timeout_seconds=timeout_seconds,
        )
    except DbtExecuteError as exc:
        parser.error(str(exc))


def own_schema(args: argparse.Namespace) -> str | None:
    """The scratch schema `mcp-server --run-id` names, as dbt_execute's `scratch` target writes
    it: it stays in the agent's view, and no other run's does (ticket 140). None without a run
    id."""
    return None if args.run_id is None else scratch_schema(args.run_id)


def serve_sources(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    config: RunConfig,
    settings: EffectiveConfig,
    sandbox: Sandbox | None,
    own: str | None,
) -> None:
    """`mcp-server --source ...`: one server over every database the entries name, each with
    its `[sources.<name>]` limits."""
    sources = given_sources(parser, args.source)
    names = {source.name for source in sources}
    dictionaries: dict[str, Dictionary] = {}
    for name, path in args.source_dictionary or []:
        if name not in names:
            parser.error(f"--source-dictionary {name}: no --source has that name")
        if not Path(path).is_file():
            parser.error(f"dictionary file not found: {path}")
        dictionaries[name] = Dictionary.load(Path(path))
    limits = {source.name: source_limits(settings, source.name) for source in sources}
    gateways = {
        source.name: source_gateway(source, os.environ, limits[source.name]) for source in sources
    }
    writers: dict[str, TrialWriter] = {}
    local = args.sandbox == "local"
    for source in sources:
        timeout = limits[source.name].query_timeout_seconds
        try:
            writer = trial_writer(settings, source.name, os.environ, timeout, local)
        except ValueError as exc:
            parser.error(str(exc))
        if writer is not None:
            writers[source.name] = writer
    build_multi_server(
        gateways,
        config,
        args.workspace,
        dictionaries,
        sandbox,
        charts=args.charts,
        own_schema=own,
        limits=limits,
        trial_writers=writers,
    ).run("stdio")


def sources_task(
    parser: argparse.ArgumentParser, args: argparse.Namespace, text: str, config: EffectiveConfig
) -> Task:
    """The task of a run whose data source is the config's `[sources.<name>]`. One source runs as
    `--duckdb` or `--postgres-env` would, under the source's name; with several, the agent sees
    them all."""
    if args.data_source_name is not None:
        parser.error(
            "--data-source-name goes with --duckdb or --postgres-env; the config names its sources"
        )
    try:
        sources = config_sources(config)
    except ValueError as exc:
        parser.error(str(exc))
    if not sources:
        parser.error(
            "no data source: give --duckdb or --postgres-env, or a [sources.<name>] table in the "
            "config"
        )
    check_sources(parser, sources)
    if len(sources) == 1:
        [only] = sources
        return Task(
            text=text,
            type=args.type,
            workspace=args.workspace,
            duckdb=only.duckdb,
            postgres_env=only.postgres_env,
            data_source=only.name,
        )
    if args.type == "dbt":
        parser.error("a dbt run takes one data source; the config names several")
    return Task(text=text, type=args.type, workspace=args.workspace, sources=tuple(sources))


def effective_config(
    parser: argparse.ArgumentParser,
    given: Sequence[str],
    workspace: Path | None,
    overrides: Mapping[str, Any] | None = None,
) -> EffectiveConfig:
    """The effective config of the `--config` files (without any, the user-level and
    project-level files, or `DATA_AGENT_CONFIG`) under the command line's `overrides` (dotted
    keys); exit 2 naming the file and the key on an error, a command-line value against a
    `[policy]` included."""
    try:
        return load_effective_config(
            [Path(p) for p in given], os.environ, overrides or {}, workspace
        )
    except ConfigFileError as exc:
        parser.error(str(exc))


def check_policy(parser: argparse.ArgumentParser, config: EffectiveConfig) -> None:
    """Exit 2 when a `[roles]` model is one `policy.disabled_models` names (decisions.md Q8:
    refused, never swapped for another)."""
    disabled = config.value("policy.disabled_models") or []
    for role in ("main", "small", "classify", "verifier"):
        model = config.value(f"roles.{role}")
        if model is not None and model in disabled:
            parser.error(
                f"{config.source('policy.disabled_models')}: policy.disabled_models: the model "
                f"{model} (roles.{role}) is disabled"
            )


def check_mode(
    parser: argparse.ArgumentParser, config: EffectiveConfig, sandbox: str | None = None
) -> None:
    """Exit 2 when cloud mode (`[server].mode`, or `DATA_AGENT_MODE`) has the local sandbox
    backend, which runs the agent's commands on the server itself (cloud-deploy spec Q7): the
    config's `sandbox.backend`, or `mcp-server`'s own `--sandbox` (`sandbox`), which sets no
    config key."""
    if not is_cloud(config):
        return
    if config.value("sandbox.backend") == "local":
        where = f"{config.source('sandbox.backend')}: sandbox.backend"
    elif sandbox == "local":
        where = "--sandbox"
    else:
        return
    parser.error(
        f'{where} = "local" is refused in cloud mode (server.mode from '
        f"{config.source('server.mode')}): cloud runs the sandbox backend in docker only"
    )


def check_memory(parser: argparse.ArgumentParser, config: EffectiveConfig, runs_dir: Path) -> None:
    """Exit 2 when `memory.enabled` goes with what lets a run reach the memory store or its
    snapshots (.scratch/memory/spec.md "开关与生效条件"): the local sandbox backend, whose commands
    run on the server itself (decisions.md C8), or the runs directory (where the snapshots go) or
    the settings store (`store_path`) inside a directory the agent reads (`agent_read_dirs`), such
    a directory inside the runs directory (but for the server's git pulls under it), or the store
    inside a run's workspace (C5). A directory that cannot be read for the check refuses too.
    Checked before the store is opened, and again once the git values are pulled (the store is
    open by then); each run's start checks again (ticket 177)."""
    if not config.value("memory.enabled"):
        return
    enabled = f"memory.enabled (from {config.source('memory.enabled')})"
    if config.value("sandbox.backend") == "local":
        parser.error(
            f'{config.source("sandbox.backend")}: sandbox.backend = "local" cannot go with '
            f"{enabled}: a local sandbox command runs on the server itself and could reach the "
            "memory store; use the docker backend"
        )
    runs = runs_dir.resolve()
    store = store_path(config, runs_dir)
    assert store is not None
    store = store.resolve()
    try:
        read_dirs = agent_read_dirs(config)
    except (OSError, ConfigError) as exc:
        parser.error(f"with {enabled}, a directory the agent reads could not be checked: {exc}")
    pulls = server_root(runs)
    for what, directory in read_dirs:
        if directory.is_relative_to(runs) and not directory.is_relative_to(pulls):
            parser.error(
                f"{what} {directory} is inside the runs directory {runs} (--runs-dir or "
                f"server.runs_dir); with {enabled} the agent must not read where the Memory "
                "snapshots go: move one of them"
            )
        if runs.is_relative_to(directory):
            parser.error(
                f"the runs directory {runs} (--runs-dir or server.runs_dir) is inside {what} "
                f"{directory}, which the agent reads; with {enabled} the Memory snapshots must "
                "not be: move it"
            )
        if store.is_relative_to(directory):
            parser.error(
                f"server.db_path {store} is inside {what} {directory}, which the agent reads; "
                f"with {enabled} the settings store must not be: move it"
            )
    from data_agent.web.launcher import WORKSPACE

    if store.is_relative_to(runs) and WORKSPACE in store.relative_to(runs).parts[:-1]:
        parser.error(
            f"server.db_path {store} is inside a run's workspace, which the agent writes; with "
            f"{enabled} the settings store must not be: move it"
        )


def agent_read_dirs(config: EffectiveConfig) -> list[tuple[str, Path]]:
    """The directories a run's agent reads, by what they are: each source's docs (a docker
    sandbox mounts them), the built-in Skill directory, the `[skills].dirs` and the
    `[plugins].dirs` (copied into the sandbox, or read with the Skill tool), and what a link at
    any depth in these Skill directories points to outside them (the copy follows every link,
    `packaged_skills`), a plugin's manifest Skill entries outside it too (`linked_skill_dirs`).
    Resolved; a git value not pulled yet is left out, each on its own (`serve_web` checks again
    once they are). OSError or ConfigError when one cannot be read."""
    docs: list[tuple[str, Path]] = []
    for name in config.names("sources"):
        value = config.value(Key(("sources", name, "docs")))
        if value is not None and not is_git_value(value):
            docs.append((f"sources.{name}.docs", Path(value).resolve()))
    skills: list[tuple[str, Path]] = [("the built-in Skill directory", SKILLS_DIR.resolve())]
    plugins: list[Path] = []
    for key in ("skills.dirs", "plugins.dirs"):
        paths = [Path(item).resolve() for item in config.value(key) or () if not is_git_value(item)]
        skills += [(key, path) for path in paths]
        if key == "plugins.dirs":
            plugins = paths
    linked: list[tuple[str, Path]] = []
    for what, directory in skills:
        if not directory.is_dir():
            continue
        targets = [*links_out(directory)]
        if directory in plugins:
            targets += [real for real, _ in linked_skill_dirs(directory)]
        linked += [(f"a path {what} links to", target) for target in dict.fromkeys(targets)]
    return docs + skills + linked


def links_out(directory: Path) -> list[Path]:
    """Where the links anywhere under `directory` lead outside it, resolved, as a copy that
    follows every link reaches them: a linked directory's own links are followed in turn.
    OSError when a directory cannot be listed."""
    found: list[Path] = []
    seen = {directory}
    pending = [directory]

    def raise_error(exc: OSError) -> None:
        raise exc

    while pending:
        walked = pending.pop()
        for root, dirs, files in os.walk(walked, onerror=raise_error):
            for name in [*dirs, *files]:
                path = Path(root) / name
                if not path.is_symlink():
                    continue
                target = path.resolve()
                if target.is_relative_to(directory) or target in seen:
                    continue
                seen.add(target)
                found.append(target)
                if target.is_dir():
                    pending.append(target)
    return found


def server_overrides(args: argparse.Namespace) -> dict[str, Any]:
    """`mcp-server`'s `--network` and `--dbt-target` given, as the config keys `run`'s set."""
    overrides: dict[str, Any] = {}
    if args.network:
        overrides["sandbox.network"] = True
    if args.dbt_target is not None:
        overrides["policy.dbt_target"] = args.dbt_target
    return overrides


def given_overrides(args: argparse.Namespace) -> dict[str, Any]:
    """The `RUN_OVERRIDES` options given on the command line, as config keys."""
    overrides: dict[str, Any] = {}
    for name, key in RUN_OVERRIDES.items():
        value = getattr(args, name)
        # `--network` is a switch: left out, the config says.
        if value is not None and value is not False:
            overrides[key] = value
    return overrides


def run_config(
    parser: argparse.ArgumentParser,
    given: Sequence[str],
    workspace: Path | None,
    overrides: Mapping[str, Any] | None = None,
    apply_store: Callable[[EffectiveConfig], EffectiveConfig] | None = None,
) -> tuple[RunConfig, EffectiveConfig]:
    """The run config of the `--config` files and the effective config, whose `[layers]`,
    `[limits]` and `[skills]` give the run config (`run_config.from_effective`) and whose other
    keys the run's options (`run_settings`). An ablation's name is no file (ticket 146): the
    evaluation entries pass its files. `apply_store`: what the store makes of the files' config
    (`run_settings_of`, ticket 158), applied before the policy and the run config are
    checked."""
    for value in given:
        if value in LAYER_NAMES and not Path(value).is_file():
            parser.error(
                f"--config {value}: an ablation's name is the evaluation entries' only; give "
                "config files (an evaluation passes evals/profiles/<benchmark>.toml and "
                f"evals/profiles/layers/{value}.toml)"
            )
    effective = effective_config(parser, given, workspace, overrides)
    if effective.git:
        # On its own (not a server's run, whose config file holds the paths): pulled once into
        # ~/.data-agent/cache/git, never refreshed, removed when the process ends. Before the
        # store's layers (`apply_store`): they get the local paths, as a server's runs do.
        git = git_sources(effective, home_root(os.environ))
        atexit.register(git.discard)
        effective = pull_git(parser, effective, git)
    if apply_store is not None:
        effective = apply_store(effective)
    check_policy(parser, effective)
    check_mode(parser, effective)
    return loaded(parser, effective), effective


def loaded(parser: argparse.ArgumentParser, effective: EffectiveConfig) -> RunConfig:
    """The run config `effective` gives; exit 2 on an error."""
    try:
        return load_config(effective)
    except ValueError as exc:
        parser.error(str(exc))


def git_sources(config: EffectiveConfig, root: Path, server: bool = False) -> GitSources:
    """The config's git values' puller under `root`, with `[server].git_token`'s value; a
    server's keeps an earlier server's pull when its first pull fails (`keep_previous`)."""
    token = config.value("server.git_token")
    return GitSources(
        root, os.environ, token=None if token is None else str(token), keep_previous=server
    )


def git_log_to_stderr() -> None:
    """The server's refreshes (`data_agent.git_sources`: each pull taken, each one failed) on
    stderr with their level, beside uvicorn's own lines."""
    logger = logging.getLogger("data_agent.git_sources")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)


def pull_git(
    parser: argparse.ArgumentParser, config: EffectiveConfig, git: GitSources
) -> EffectiveConfig:
    """`config` with its git values pulled and replaced by their local paths (`resolve_git`);
    exit 2 naming the key and the repository when a first pull fails: the key of the value
    whose path the pull failed for (a pull checks the paths of all its repository's values,
    `expect`), else the key being resolved."""
    items = [
        (key, item)
        for key, written in config.git.items()
        for item in (written if isinstance(written, list) else [written])
        if is_git_value(item)
    ]
    for key, item in items:
        kind = git_kind(key)
        if kind is not None:
            git.expect([item], kind)
    for key, item in items:
        try:
            git.resolve(item)
        except GitValueError as exc:
            parser.error(f"{config.source(key)}: {key}: {exc}")
        except PullError as exc:
            named = failed_key(items, item, exc) or key
            parser.error(f"{config.source(named)}: {named}: {exc}")
    try:
        return resolve_git(config, git.resolve)
    except ConfigFileError as exc:
        parser.error(str(exc))


def failed_key(items: Sequence[tuple[str, str]], item: str, exc: PullError) -> str | None:
    """The key of the value of `item`'s repository and ref whose path `exc` names, if any."""
    if exc.path is None:
        return None
    clone = parse(item).clone
    for key, other in items:
        try:
            parsed = parse(other)
        except GitValueError:
            continue
        if parsed.clone == clone and parsed.path == exc.path:
            return key
    return None


def run_settings_of(
    parser: argparse.ArgumentParser, args: argparse.Namespace, config: EffectiveConfig
) -> EffectiveConfig:
    """A `data-agent run`'s settings (ticket 158): `config` under the org layer of the store
    `[server].db_path` names (`run_store`), with only the sources and MCP servers `chat.sources`
    and `chat.mcp` open (`run_config` checks the policy on it). Exit 2 when `--data-source-name`
    names a source they close."""
    settings = stored_settings(parser, config, run_store(parser, config))
    name = args.data_source_name
    if name in config.names("sources") and name not in settings.names("sources"):
        parser.error(f"--data-source-name {name}: the settings do not open it (chat.sources)")
    return settings


def server_config(
    config: RunConfig, effective: EffectiveConfig, scratch: Path, task: Task | None = None
) -> RunConfig:
    """`config` naming the file our own MCP server gets as `--config`: the effective config
    written to the run's scratch directory, `${VAR}` references as written, without the
    `[models.*].api_key`s. The server runs under `sdk_env()`, which blanks `ANTHROPIC_API_KEY`,
    and takes its model settings from `tool_env()`. A run of one data source the config names
    (`--data-source-name`) on a DuckDB file of its own (a web dbt run's copy) has that source's
    `path` be the file, so the server finds the source's limits by it (`served_source`). Such a
    run's file holds that source alone, so another source at the same location cannot lend the
    server its limits."""
    leaves = {key: value for key, value in effective.raw.items() if not is_model_key(key)}
    if task is not None and not task.several:
        name = task.data_source_name
        if effective.value(Key(("sources", name))) is not None:
            leaves = {
                key: value
                for key, value in leaves.items()
                if parts_of(key)[0] != "sources" or parts_of(key)[1] == name
            }
            if task.duckdb is not None:
                leaves[Key(("sources", name, "path"))] = str(task.duckdb.resolve())
    path = scratch / f"{config.name}.toml"
    path.write_text(toml_text(leaves), encoding="utf-8")
    return dataclasses.replace(config, server_config=str(path))


def is_model_key(key: str) -> bool:
    """A `[models.<name>].api_key` leaf."""
    parts = parts_of(key)
    return parts[0] == "models" and parts[-1] == "api_key"


def config_mcp(
    parser: argparse.ArgumentParser, config: EffectiveConfig, scratch: Path | None
) -> ExternalServers | None:
    """The config's `[mcp]` servers by ticket 116's rules, checked before any session starts:
    `[mcp].file` as it is; `[mcp.servers]` written to `scratch` as an `mcpServers` file for the
    stdio wrapper to read (only checked when `scratch` is None). With `claude_code_config` the
    user's Claude Code servers join them (`external_mcp.claude_code_config`; a table of the same
    name narrows one). None when it names none."""
    path = config.value("mcp.file")
    servers = dict(config.raw_value("mcp.servers") or {})
    claude_code = None
    if config.value("mcp.claude_code_config"):
        try:
            claude_code = claude_code_config(os.environ, servers)
        except McpConfigError as exc:
            parser.error(f"[mcp]: {exc}")
        servers = {name: spec for name, spec in servers.items() if name not in claude_code.names()}
    external = own_mcp(parser, path, servers, scratch)
    if claude_code is None:
        return open_servers(parser, config, external)
    try:
        mounted = with_claude_code(external, claude_code)
    except McpConfigError as exc:
        parser.error(f"[mcp]: {exc}")
    for warning in claude_code.warnings:
        print(warning, file=sys.stderr)
    return open_servers(parser, config, mounted, claude_code.names())


def own_mcp(
    parser: argparse.ArgumentParser,
    path: str | None,
    servers: dict[str, Any],
    scratch: Path | None,
) -> ExternalServers | None:
    """`config_mcp`'s servers of `[mcp].file` or `[mcp.servers]` (ticket 116)."""
    if path is not None and servers:
        parser.error("[mcp]: give the servers inline ([mcp.servers.<name>]) or as a file, not both")
    if path is not None:
        return external_servers(parser, Path(path))
    if not servers:
        return None
    if scratch is None:
        target = Path("[mcp.servers]")
    else:
        target = scratch / "mcp-servers.json"
        target.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    try:
        external = load_servers(servers, target, os.environ)
    except McpConfigError as exc:
        parser.error(f"[mcp]: {exc}")
    for warning in external.warnings:
        print(warning, file=sys.stderr)
    return external


def open_servers(
    parser: argparse.ArgumentParser,
    config: EffectiveConfig,
    external: ExternalServers | None,
    claude_code: Iterable[str] = (),
) -> ExternalServers | None:
    """The servers `chat.mcp` opens (ticket 158), of `[mcp].file` and of the user's Claude Code
    config (`claude_code`: every name it has, a narrowed one too); the inline ones it closes are
    already out of the config (`settings.resolve.opened`). Exit 2 when it names one that none of
    them has."""
    names = config.value("chat.mcp")
    if names is None or external is None:
        return external
    known = {server.name for server in external.servers} | set(claude_code)
    unknown = [name for name in names if name not in known]
    if unknown:
        parser.error(
            f"{config.source('chat.mcp')}: chat.mcp: no MCP server {', '.join(unknown)} in "
            f"{external.path}" + (" or the Claude Code MCP config" if claude_code else "")
        )
    return dataclasses.replace(
        external,
        servers=tuple(server for server in external.servers if server.name in names),
        claude_code=tuple(server for server in external.claude_code if server.name in names),
    )


# The settings store's file under the runs directory, unless `[server].db_path` names one
# (contract 2 of ticket 157).
STORE_FILE = "settings.sqlite"


def run_store(parser: argparse.ArgumentParser, config: EffectiveConfig) -> Store | None:
    """The store a `data-agent run` reads: the one `[server].db_path` names, when the file is
    there; never made, seeded or upgraded (decisions.md "建 settings 工单时主会话定的细节" 11, 16:
    no default place is looked at, so an evaluation's config, which names none, reads none)."""
    db = config.value("server.db_path")
    if db is None or not Path(db).is_file():
        return None
    try:
        return read_store(Path(db))
    except StoreError as exc:
        parser.error(str(exc))


def stored_settings(
    parser: argparse.ArgumentParser, config: EffectiveConfig, store: Store | None
) -> EffectiveConfig:
    """`config` under the store's org layer (`settings.resolve`), with only the sources and MCP
    servers its `chat.sources` and `chat.mcp` open; exit 2 naming the key a stored value of
    which the policy refuses."""
    try:
        return opened(with_pulls(resolve(config, store).config, config))
    except SettingsError as exc:
        parser.error(f"settings: {exc}")


def store_path(config: EffectiveConfig, runs_dir: Path | None) -> Path | None:
    """The store `data-agent web` opens: `[server].db_path`, else `<runs_dir>/settings.sqlite`
    (contract 2 of ticket 157); None without either."""
    db = config.value("server.db_path")
    if db is not None:
        return Path(db)
    return None if runs_dir is None else runs_dir / STORE_FILE


def shown_store(config: EffectiveConfig) -> Path | None:
    """The store `config show` reads: the one `data-agent web` opens with the config's own
    `[server].runs_dir`."""
    runs_dir = config.value("server.runs_dir")
    return store_path(config, None if runs_dir is None else Path(runs_dir))


def show_settings(
    parser: argparse.ArgumentParser, config: EffectiveConfig, args: argparse.Namespace
) -> None:
    """`config show`: the config under the store's layers, by default the org's; with
    `--im-workspace`, `--channel` or `--user` that scope's chain (ticket 158). Every key's source
    follows it (`# org`, `# workspace`, ...); where the files and the org layer disagree, a
    comment after the keys says so."""
    try:
        where = Where(workspace=args.im_workspace, channel=args.channel, user=args.user)
    except SettingsError as exc:
        parser.error(str(exc))
    db = shown_store(config)
    store: Store | None = None
    if db is not None and db.is_file():
        try:
            store = read_store(db)
        except StoreError as exc:
            parser.error(str(exc))
    if store is None and where != Where():
        parser.error(
            "--im-workspace, --channel and --user show a scope of the settings store, and there "
            f"is none {'at ' + str(db) if db is not None else '([server].db_path)'}"
        )
    try:
        settings: Settings = resolve(config, store, where)
    except SettingsError as exc:
        parser.error(f"settings: {exc}")
    show_config(with_pulls(settings.config, config))
    if settings.mismatches:
        print(f"\n# The files and the settings store's org layer ({db}) disagree:")
        for mismatch in settings.mismatches:
            print(
                f"#   {mismatch.key}: the files give {toml_value(mismatch.file)}, the store "
                f"{toml_value(mismatch.db)}"
            )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="data-agent")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("mcp-server", help="serve the data tools over MCP stdio")
    serve.add_argument("--config", required=True, action="append", help=CONFIG_HELP)
    add_database(serve, server=True)
    serve.add_argument(
        "--workspace", type=Path, help="keep the tools' file reads inside this directory"
    )
    serve.add_argument(
        "--no-verifier-tools",
        action="store_true",
        help="leave out the verifier tools (for a run without the verifier subagents)",
    )
    serve.add_argument(
        "--dictionary",
        type=Path,
        help="value dictionary JSON written by `data-agent run`; built at startup when absent",
    )
    serve.add_argument(
        "--source-dictionary",
        nargs=2,
        action="append",
        metavar=("NAME", "FILE"),
        help="with --source: the value dictionary of the database NAME, as --dictionary",
    )
    serve.add_argument("--sandbox", choices=BACKENDS, help=SERVER_SANDBOX_HELP)
    serve.add_argument(
        "--run-id", help="with --sandbox docker: the run's id, which names its container"
    )
    serve.add_argument(
        "--network",
        action="store_true",
        help="with --sandbox docker: the container may reach the network (none without it)",
    )
    serve.add_argument("--dbt-target", choices=TARGETS, help=DBT_TARGET_HELP)
    serve.add_argument(
        "--dbt-profiles-dir",
        type=Path,
        help="with --dbt-target scratch: the directory outside the workspace its profile goes to",
    )
    serve.add_argument("--charts", action="store_true", help=SERVER_CHARTS_HELP)
    serve.add_argument(
        "--docs",
        nargs=2,
        action="append",
        metavar=("MOUNT", "DIR"),
        help=f"with --sandbox docker: mount a data source's docs directory DIR read-only at MOUNT "
        f"({DOCS_MOUNT}/<name>; `data-agent run` passes these)",
    )

    run_cmd = commands.add_parser("run", help="run the agent on one task")
    task_arg = run_cmd.add_mutually_exclusive_group(required=True)
    task_arg.add_argument("--task", help="task text")
    task_arg.add_argument("--task-file", type=Path, help="file holding the task text")
    run_cmd.add_argument("--type", required=True, choices=("dbt", "query"))
    run_cmd.add_argument("--workspace", required=True, type=Path, help="working directory")
    add_database(run_cmd, server=False)
    run_cmd.add_argument("--config", action="append", default=[], help=CONFIG_HELP)
    run_cmd.add_argument("--events-dir", required=True, type=Path, help="where the event file goes")
    run_cmd.add_argument(
        "--data-source-name",
        help="the data source's name in the event file (default: the --postgres-env variable's "
        "name or the --duckdb file's name)",
    )
    run_cmd.add_argument(
        "--agent-timeout-sec",
        type=float,
        help="the trial's time limit, counted from now; the run stops itself before it "
        "(default: [limits].agent_timeout_sec, else none)",
    )
    # A run-level switch, not a config layer: the configs are shared by the product and the
    # evaluations (ticket 98). Off unless given, so leaving it out only takes tools away.
    run_cmd.add_argument(
        "--network",
        action="store_true",
        help="give the agent WebSearch and WebFetch, and the docker sandbox the network "
        "(never on an evaluation run; default: [sandbox].network, else off)",
    )
    # Run-level too (ticket 104): unset, the CLI's own default holds. A value of the main model's
    # `efforts` (`model_settings`), any value for a model without them.
    run_cmd.add_argument(
        "--effort",
        help="the model's reasoning effort, one of its [models.<name>].efforts (the default "
        f"models take {', '.join(EFFORTS)}; default: [limits].effort, else the Claude Code "
        "CLI's)",
    )
    # Run-level too (ticket 112): the export happens only with the three Langfuse variables set;
    # this picks what it carries. The evaluation entries pass it by the task's split.
    run_cmd.add_argument(
        "--trace-tier",
        choices=TRACE_TIERS,
        help="with the Langfuse keys set: full (everything but credentials) or structure "
        "(allowlisted structure only, anonymous ids) (default: [trace].tier, else full)",
    )
    # A turn of a conversation (tests/acceptance/test_chat_api.py, contract item 5); evaluations
    # and single runs never set these (spec decision 19).
    run_cmd.add_argument(
        "--chat",
        action="store_true",
        help="run as a turn of a conversation (query tasks only), steered by JSON lines on stdin",
    )
    run_cmd.add_argument(
        "--conversation-dir",
        type=Path,
        help="the conversation's directory; its claude-config/ keeps the session (needs --chat)",
    )
    run_cmd.add_argument("--turn", type=int, help="the turn's number, from 1 (needs --chat)")
    run_cmd.add_argument(
        "--resume",
        metavar="SESSION_ID",
        help="the previous turn's session to go on with (needs --chat)",
    )
    # Ticket 178 (ticket 174's contract 8): the server's id of the turn's message and who sent it.
    run_cmd.add_argument(
        "--message-id",
        metavar="ID",
        help="the id the server gave the turn's message (needs --chat)",
    )
    run_cmd.add_argument(
        "--sender",
        help="who sent the turn's message: a user id (slack:U...) or local (needs --chat)",
    )
    run_cmd.add_argument(
        "--sandbox",
        choices=BACKENDS,
        help=SANDBOX_HELP + " (default: [sandbox].backend, else docker)",
    )
    # `scratch` unless given (ticket 140, ADR-0010): a product run never writes the data source's
    # own schemas. The evaluation entries pass `task`, where their tasks are graded.
    run_cmd.add_argument(
        "--dbt-target",
        choices=TARGETS,
        help=DBT_TARGET_HELP + " (default: [policy].dbt_target, else scratch)",
    )
    run_cmd.add_argument("--charts", action="store_true", help=CHARTS_HELP)
    # Memory (ticket 175, .scratch/memory/spec.md "开关与生效条件"): the web server gives a
    # conversation turn its snapshot directory, or the reason it has none; a single run and every
    # evaluation give neither, so Memory is off (`no_snapshot`).
    memory = run_cmd.add_mutually_exclusive_group()
    memory.add_argument(
        "--memory-dir",
        type=Path,
        metavar="DIR",
        help="turn Memory on, reading the MEMORY.md the server wrote in DIR (the docker sandbox "
        "only; the web server passes it)",
    )
    memory.add_argument(
        "--memory-off",
        choices=MEMORY_OFF_REASONS,
        metavar="REASON",
        help="Memory off, for this reason, recorded in the run's events "
        f"({', '.join(MEMORY_OFF_REASONS)}; the web server passes it)",
    )
    run_cmd.add_argument(
        "--memory-dropped",
        action="append",
        default=[],
        metavar="NAME",
        help="a data source the server left out of the Memory snapshot (repeatable; needs "
        "--memory-dir)",
    )
    # Ticket 144: a product run reuses the value dictionary of a catalog it has seen before; an
    # evaluation entry passes this (ticket 146), so each trial builds its own as before.
    run_cmd.add_argument(
        "--no-dictionary-cache",
        action="store_true",
        help="build the value dictionary afresh, as an evaluation does, rather than reuse one "
        "built before on the same catalog",
    )

    check = commands.add_parser(
        "trace-check", help="print the structure of a run's trace as Langfuse holds it"
    )
    check.add_argument(
        "run",
        help="the run's event file, or its run id (looked up as <runs dir>/**/<run id>.jsonl)",
    )
    check.add_argument(
        "--runs-dir",
        type=Path,
        help="the directory a run id is looked up under (default: ./runs)",
    )

    web = commands.add_parser("web", help="serve the web UI on this machine's loopback address")
    web.add_argument(
        "--runs-dir", type=Path, help="one subdirectory per run (default: [server].runs_dir)"
    )
    web.add_argument("--port", type=int, help=f"(default: [server].port, else {WEB_PORT})")
    # The data sources the run form offers, every run's external MCP servers and the IM
    # platforms the bot starts on come from the config: `[sources.*]`, `[mcp]`, `[im.*]`.
    web.add_argument(
        "--config",
        action="append",
        default=[],
        help=CONFIG_HELP + " (the project-level file is looked for in the working directory)",
    )
    # The server's network switch (ticket 140, ADR-0010: on by default, off in the settings).
    web.add_argument(
        "--network",
        action=argparse.BooleanOptionalAction,
        help="whether runs from the web UI, its conversations and the IM bot may have the "
        "network (WebSearch, WebFetch, the sandbox's network). With --no-network none has it, "
        "and a request asking for it is refused (default: [sandbox].network, else on)",
    )

    # The stdio wrapper every external stdio server is started through (ticket 116,
    # `external_mcp.launch`); the CLI starts it, not a person.
    mcp_launch = commands.add_parser(
        LAUNCH_COMMAND,
        help="start an stdio server of an --mcp-servers file in a clean environment (run by "
        "the Claude Code CLI)",
    )
    mcp_launch.add_argument("--mcp-servers", required=True, type=Path)
    mcp_launch.add_argument("--server", required=True, help="the server's name in the file")

    config_cmd = commands.add_parser("config", help="look at the config")
    config_cmds = config_cmd.add_subparsers(dest="config_command", required=True)
    show = config_cmds.add_parser(
        "show", help="print every key of the effective config and where its value comes from"
    )
    show.add_argument("--config", action="append", default=[], help=CONFIG_HELP)
    show.add_argument(
        "--workspace",
        type=Path,
        help="where the project-level .data-agent/config.toml is looked for (default: the "
        "working directory)",
    )
    # The settings store's scopes (ticket 158); without one, its org layer.
    show.add_argument(
        "--im-workspace",
        metavar="SCOPE",
        help="show the settings of an IM workspace, workspace:<platform>:<id> (org < workspace)",
    )
    show.add_argument(
        "--channel",
        metavar="SCOPE",
        help="show the settings of a channel, channel:<platform>:<workspace id>:<chat id> "
        "(org < workspace < channel)",
    )
    show.add_argument(
        "--user",
        metavar="SCOPE",
        help="show the settings of a person's direct chat, user:<platform>:<user id> "
        "(org < workspace < user)",
    )

    args = parser.parse_args(argv)
    if args.command == "trace-check":
        # Imported here, like the web stack: no other command needs it.
        from data_agent import trace_check

        sys.exit(trace_check.main(args.run, os.environ, args.runs_dir or trace_check.RUNS_DIR))
    if args.command == LAUNCH_COMMAND:
        launch(args.mcp_servers, args.server, os.environ)
    if args.command == "config":
        config = shown_git(effective_config(show, args.config, args.workspace or Path.cwd()))
        show_settings(show, config, args)
        return
    if args.command == "web":
        # `--network`/`--no-network` given is the command line's `sandbox.network`.
        overrides = {} if args.network is None else {"sandbox.network": args.network}
        config = effective_config(web, args.config, Path.cwd(), overrides)
        check_policy(web, config)
        check_mode(web, config)
        serve_web(web, args.runs_dir, args.port, config)
        return
    # The deadline counts from the earliest point the process can see (ticket 54).
    started = time.monotonic()
    command = serve if args.command == "mcp-server" else run_cmd
    # The MCP server's own `--network` and `--dbt-target` are checked against the policy as
    # `run`'s are: started by hand, it may not open what the policy locks (a run's server gets
    # the choices `run` already checked, so it passes the same check).
    overrides = given_overrides(args) if args.command == "run" else server_overrides(args)
    # A run: the store's org layer over the files, and only what the settings open (ticket 158).
    stored = partial(run_settings_of, run_cmd, args) if args.command == "run" else None
    config, settings = run_config(command, args.config, args.workspace, overrides, stored)
    check_database(command, args)
    if args.command == "mcp-server":
        check_mode(serve, settings, args.sandbox)
        if args.workspace is not None and not args.workspace.is_dir():
            serve.error(f"workspace directory not found: {args.workspace}")
        sandbox = server_sandbox(serve, args, config, settings)
        name = None if args.source is not None else served_source(settings, args)
        dbt = server_dbt(serve, args, dbt_timeout(settings, name))
        if args.source is not None:
            if args.dictionary is not None:
                serve.error("with --source, give each database's dictionary as --source-dictionary")
            serve_sources(serve, args, config, settings, sandbox, own_schema(args))
            return
        if args.source_dictionary is not None:
            serve.error("--source-dictionary goes with --source")
        if args.dictionary is not None and not args.dictionary.is_file():
            serve.error(f"dictionary file not found: {args.dictionary}")
        limits = source_limits(settings, name)
        gateway: Gateway = (
            DuckDBGateway(
                args.duckdb,
                limits.query_timeout_seconds,
                limits.memory_limit,
                limits.max_temp_directory_size,
            )
            if args.duckdb is not None
            else PostgresGateway(os.environ[args.postgres_env], limits.query_timeout_seconds)
        )
        try:
            trial = trial_writer(
                settings, name, os.environ, limits.query_timeout_seconds, args.sandbox == "local"
            )
        except ValueError as exc:
            serve.error(str(exc))
        # Without the file (the server run on its own) build_server builds the dictionary.
        dictionary = Dictionary.load(args.dictionary) if args.dictionary is not None else None
        build_server(
            gateway,
            config,
            args.workspace,
            not args.no_verifier_tools,
            dictionary,
            sandbox,
            dbt,
            charts=args.charts,
            own_schema=own_schema(args),
            limits=limits,
            trial_writer=trial,
            source_name=name,
        ).run("stdio")
        return

    models = model_settings(run_cmd, settings, args.effort)
    if args.agent_timeout_sec is not None and not args.agent_timeout_sec > 0:
        run_cmd.error(f"--agent-timeout-sec must be positive, got {args.agent_timeout_sec}")
    if not args.workspace.is_dir():
        run_cmd.error(f"workspace directory not found: {args.workspace}")
    if args.memory_dropped and args.memory_dir is None:
        run_cmd.error("--memory-dropped goes with --memory-dir")
    if args.memory_dir is not None and not args.memory_dir.is_dir():
        run_cmd.error(f"--memory-dir: directory not found: {args.memory_dir}")
    try:
        # The instructions files and docs directories the run's prompt names (ticket 148).
        check_context(settings)
    except ConfigFileError as exc:
        run_cmd.error(str(exc))
    text: str = args.task
    if args.task_file is not None:
        if not args.task_file.is_file():
            run_cmd.error(f"task file not found: {args.task_file}")
        text = args.task_file.read_text()
    turn = conversation_turn(run_cmd, args)
    if args.duckdb is None and args.postgres_env is None:
        task = sources_task(run_cmd, args, text, settings)
    else:
        task = Task(
            text=text,
            type=args.type,
            workspace=args.workspace,
            duckdb=args.duckdb,
            postgres_env=args.postgres_env,
            data_source=args.data_source_name,
        )
    # The run's own files from the config, which our MCP server and the stdio wrapper read.
    scratch = Path(tempfile.mkdtemp(prefix="data-agent-config-"))
    try:
        external = config_mcp(run_cmd, settings, scratch)
        config = server_config(config, settings, scratch, task)
        outcome = run_task(run_cmd, args, task, config, settings, started, turn, external, models)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    print(outcome.answer)
    for error in outcome.errors:
        print(f"error: {error}", file=sys.stderr)
    print(f"events: {outcome.events_path}", file=sys.stderr)
    if outcome.infra_error:
        sys.exit(EXIT_ERROR)
    sys.exit(EXIT_OK if outcome.finished else EXIT_UNFINISHED)


def model_settings(
    parser: argparse.ArgumentParser, config: EffectiveConfig, effort: str | None
) -> ModelSettings:
    """The run's models, the effective config's. Exit 2 when the main model's `efforts` do not
    take `--effort` or `[limits].effort`, before any session starts. A missing key is the run's
    to refuse (`agent.run`), after the arguments are checked."""
    try:
        models = ModelSettings.from_config(config, os.environ, require_key=False)
    except ConfigError as exc:
        parser.error(str(exc))
    if effort is not None and (error := models.effort_error(effort)):
        parser.error(f"--effort: {error}")
    configured = config.value("limits.effort")
    if configured is not None and (error := models.effort_error(str(configured))):
        parser.error(f"{config.source('limits.effort')}: limits.effort: {error}")
    return models


def shown_git(config: EffectiveConfig) -> EffectiveConfig:
    """`config show`'s config: each git value at the path of the server's current pull (the
    `current` file under `<[server].runs_dir>/.cache/git`), nothing pulled; a value not pulled
    there stays as written."""
    runs_dir = config.value("server.runs_dir")
    if not config.git or runs_dir is None:
        return config
    git = GitSources(server_root(Path(runs_dir)), os.environ)
    try:
        return resolve_git(config, git.pulled)
    except ConfigFileError:
        return config


def show_config(config: EffectiveConfig) -> None:
    """`data-agent config show`: `<key> = <value as TOML>  # <source>` per key, every `${VAR}`
    reference as written; a file's value the environment overrides follows the source, and a
    key holding git values their text as written (`shown_git`: pulled by the server, or not
    yet)."""
    for key in in_section_order(config.raw):
        dotted = ".".join(toml_key(part) for part in parts_of(key))
        note = ""
        if key in config.overridden:
            written, file = config.overridden[key]
            note = f" (overrides {toml_value(written)} from {file})"
        if key in config.git:
            pulled = config.raw[key] != config.git[key]
            state = "pulled by the server" if pulled else "not pulled yet: data-agent web pulls it"
            note += f" (git: {toml_value(config.git[key])}, {state})"
        print(f"{dotted} = {toml_value(config.raw[key])}  # {config.source(key)}{note}")
    if config.value("mcp.claude_code_config"):
        for line in claude_code_lines(config):
            print(line)


def claude_code_lines(config: EffectiveConfig) -> list[str]:
    """`config show`'s comment lines for the user's Claude Code MCP servers (spec "已定" 1): each
    server's name and the tools it allows (`*`: every one), or why none could be read."""
    try:
        found = claude_code_config(os.environ, config.raw_value("mcp.servers") or {})
    except McpConfigError as exc:
        return [f"# mcp: Claude Code MCP config not usable: {exc}"]
    if not found.servers:
        return [f"# mcp: no Claude Code MCP server in {found.path}"]
    return [
        f"# mcp: Claude Code MCP server {server.name} ({found.path}): allowed tools "
        f"{', '.join(server.listed_tools())}"
        for server in found.servers
    ]


def run_task(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    task: Task,
    config: RunConfig,
    settings: EffectiveConfig,
    started: float,
    turn: ConversationTurn | None,
    external: ExternalServers | None,
    models: ModelSettings,
) -> Outcome:
    """The run, its options from `settings` (`run_settings`)."""
    options = run_settings(settings)
    try:
        timeout = options.agent_timeout_sec
        deadline = None if timeout is None else started + timeout
        # A turn of a conversation is steered through stdin (contract item 6); a single run never
        # reads it. A cancelled run is stopped by signal, so its stdin is read no more.
        steering = None if turn is None else stdin_lines(STDIN_FD)
        limits = run_source_limits(settings, task)
        try:
            trial_envs = run_trial_write_envs(settings, task)
        except ValueError as exc:
            parser.error(str(exc))
        # A product run reuses its value dictionaries; an evaluation (`--no-dictionary-cache`,
        # which every evaluation entry passes) builds each afresh.
        cache = None if args.no_dictionary_cache else dictionary_cache_dir(os.environ)
        outcome = asyncio.run(
            run(
                task,
                config,
                args.events_dir,
                trace_env(os.environ, options.trace_base_url),
                deadline,
                turn=turn,
                steering=steering,
                sandbox=options.backend,
                network=options.network,
                dbt_target=options.dbt_target,
                effort=options.effort,
                trace_tier=options.trace_tier,
                external_mcp=external,
                charts=args.charts,
                models=models,
                deadline_margin=deadline_margin(limits),
                source_limits=limits,
                dictionary_cache=cache,
                dictionary_origins=dictionary_origins(settings, task),
                trial_write_envs=trial_envs,
                memory_dir=args.memory_dir,
                memory_off=args.memory_off,
                memory_dropped=args.memory_dropped,
                message_id=args.message_id,
                sender=args.sender,
            )
        )
    except ConfigError as exc:
        parser.error(str(exc))
    return outcome


@dataclasses.dataclass(frozen=True)
class RunSettings:
    """What a run's options are when neither the command line nor the config says: today's."""

    backend: Backend = DEFAULT_BACKEND
    network: bool = False
    dbt_target: Target = DEFAULT_DBT_TARGET
    effort: str | None = None
    agent_timeout_sec: float | None = None
    trace_tier: TraceTier = DEFAULT_TRACE_TIER
    trace_base_url: str | None = None


def run_settings(settings: EffectiveConfig) -> RunSettings:
    """A run's options from its settings, the command line's values already merged in
    (`given_overrides`)."""

    def value(key: str, default: Any) -> Any:
        found = settings.value(key)
        return default if found is None else found

    return RunSettings(
        backend=value("sandbox.backend", DEFAULT_BACKEND),
        network=bool(value("sandbox.network", False)),
        dbt_target=value("policy.dbt_target", DEFAULT_DBT_TARGET),
        # The main model's `efforts` checked the value (`model_settings`, ticket 145).
        effort=None if (effort := settings.value("limits.effort")) is None else str(effort),
        agent_timeout_sec=settings.value("limits.agent_timeout_sec"),
        trace_tier=value("trace.tier", DEFAULT_TRACE_TIER),
        trace_base_url=settings.value("trace.base_url"),
    )


def trace_env(env: Mapping[str, str], base_url: str | None) -> Mapping[str, str]:
    """The run's environment with `[trace].base_url` as Langfuse's address when the environment
    names none (the environment wins over a config file, spec "优先级"); the keys come from the
    environment only."""
    if base_url is None or env.get(LANGFUSE_BASE_URL_ENV):
        return env
    return {**env, LANGFUSE_BASE_URL_ENV: base_url}


def deadline_margin(limits: Mapping[str, SourceLimits]) -> float:
    """How long before its deadline the run stops itself: the longest statement timeout of its
    data sources (`[sources.<name>].query_timeout_seconds`, else the gateway's), so a query
    started just before still ends in time."""
    return max(limit.query_timeout_seconds for limit in limits.values())


def conversation_turn(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> ConversationTurn | None:
    """The conversation turn `--chat` asks for, None for a single run. A conversation only
    queries (spec decision 3): the verifiers, which check dbt work, never run in one."""
    if not args.chat:
        for name in ("conversation_dir", "turn", "resume", "message_id", "sender"):
            if getattr(args, name) is not None:
                parser.error(f"--{name.replace('_', '-')} needs --chat")
        return None
    if args.type != "query":
        parser.error("--chat runs --type query only")
    if args.conversation_dir is None:
        parser.error("--chat needs --conversation-dir")
    if not args.conversation_dir.is_dir():
        parser.error(f"conversation directory not found: {args.conversation_dir}")
    if args.turn is None or args.turn < 1:
        parser.error("--chat needs --turn, a number from 1")
    return ConversationTurn(args.conversation_dir, args.turn, args.resume)


def external_servers(parser: argparse.ArgumentParser, path: Path | None) -> ExternalServers | None:
    """The servers of the `mcpServers` file `[mcp].file` names, checked before any session starts
    (exit code 2 on an error); its warnings go to stderr. None without a file."""
    if path is None:
        return None
    try:
        external = load_mcp_servers(path, os.environ)
    except McpConfigError as exc:
        parser.error(str(exc))
    for warning in external.warnings:
        print(warning, file=sys.stderr)
    return external


def serve_web(
    parser: argparse.ArgumentParser,
    runs_dir: Path | None,
    port: int | None,
    config: EffectiveConfig,
) -> None:
    """The server's config gives the run form its `[sources.*]`, every run its `[mcp]` servers
    (each run gets a file of the server's config, never a value expanded from it;
    `create_app`) and the bot its `[im.*]` platforms (data_agent.im.service), whose tokens'
    variables no run gets. The config's sources, servers and platforms are checked here first,
    so a bad one stops the server from starting. `[server]` gives the runs directory, port and
    address unless `--runs-dir`/`--port` do (ticket 144); `[sandbox].network` (on unless the
    config turns it off, ADR-0010; off in cloud mode unless a file turns it on) is the server's
    network switch: off, no run has the network (`create_app`). In cloud mode, or on an address
    other than the loopback one (which needs `DATA_AGENT_ADMIN_TOKEN` set, `web_host`), every
    `/api` request needs the token as a bearer (`create_app`'s `admin_token`); no run gets the
    token's variable."""
    token = os.environ.get(ADMIN_TOKEN_ENV, "").strip()
    host = web_host(parser, str(setting(config, "server.host", WEB_HOST)), bool(token))
    guarded = is_cloud(config) or not is_loopback(host)
    if runs_dir is None:
        runs_dir = config.value("server.runs_dir")
    if runs_dir is None:
        parser.error("no runs directory: give --runs-dir or [server].runs_dir in the config")
    runs_dir = Path(runs_dir)
    if not runs_dir.is_dir():
        parser.error(f"runs directory not found: {runs_dir}")
    # Before the store is opened, so a refused start makes no store file where it must not be.
    check_memory(parser, config, runs_dir)
    store = web_store(parser, config, runs_dir)
    port = int(setting(config, "server.port", WEB_PORT)) if port is None else port
    git: GitSources | None = None
    refresh: float | None = None
    if config.git:
        # Pulled once here, into <runs_dir>/.cache/git; every run reads these (decisions.md Q8).
        git = git_sources(config, server_root(runs_dir.resolve()), server=True)
        git_log_to_stderr()
        config = pull_git(parser, config, git)
        # Again with the git values' local paths, which the first check left out.
        check_memory(parser, config, runs_dir)
        # What an earlier server left.
        git.prune()
        every = config.value("server.refresh")
        refresh = None if every is None else duration_seconds(str(every))
    network = bool(setting(config, "sandbox.network", True))
    config_mcp(parser, config, None)
    # Imported here so `data-agent run` does not load the web stack.
    import uvicorn

    from data_agent.web.app import create_app

    try:
        sources = config_sources(config)
    except ValueError as exc:
        parser.error(str(exc))
    # Imported here too, for the stand-in of the acceptance tests (data_agent.im.service). No
    # platform library is imported before `service.start`.
    from data_agent.im import config as im_config
    from data_agent.im import service

    # Expanded (an `allowed_users` entry may be a `${VAR}`); the token keys hold names only.
    im_section = config.value("im")
    # `[im.slack].team_id` is the sign-in's (`web_login`), not the bot's.
    team = slack_team(im_section)
    try:
        im_configs = (
            im_config.load_section(bot_section(im_section), os.environ) if im_section else None
        )
    except im_config.ImConfigError as exc:
        parser.error(str(exc))
    login, access = (
        web_login(parser, config, team, im_configs) if is_cloud(config) else (None, None)
    )

    def start_run(args: Sequence[str], cwd: Path) -> "subprocess.Popen[bytes]":
        # Its own session, so cancelling can stop the run with the tools it started. A stdin pipe
        # of its own: a conversation's turn is steered through it (data_agent.web.conversations),
        # and no run reads the server's. No admin token, no sign-in secret and, with `[im.*]`,
        # no IM token.
        return subprocess.Popen(
            [sys.executable, "-m", "data_agent", "run", *args],
            cwd=cwd,
            start_new_session=True,
            stdin=subprocess.PIPE,
            env=run_env(os.environ, im_configs),
        )

    try:
        app = create_app(
            runs_dir.resolve(),
            sources,
            start_run,
            config=config,
            network=network,
            store=store,
            admin_token=token if guarded else None,
            login=login,
            access=access,
            # Only with git values, so a config without them calls it exactly as before.
            **({} if git is None else {"git": git, "refresh_seconds": refresh}),
        )
    except ValueError as exc:
        parser.error(str(exc))
    if im_configs is not None:
        try:
            service.start(app, im_configs)
        except service.ImUnavailable as exc:
            parser.error(str(exc))
    # On SIGINT or SIGTERM uvicorn first waits for open responses to end, and only then runs the
    # app's lifespan shutdown, which stops the run (`Launcher.shutdown`). An open event stream ends
    # only with its run, so without a limit the run would go on until it finished. Past the limit
    # uvicorn cancels the remaining responses and goes on to the lifespan shutdown (uvicorn
    # `Server.shutdown`). A few seconds. A cancel or submit cut off by the limit goes on in its
    # thread, holding the launcher's lock, so the lifespan shutdown waits for it and then
    # stops whatever run is left.
    uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=3)


def web_store(parser: argparse.ArgumentParser, config: EffectiveConfig, runs_dir: Path) -> Store:
    """The settings store `data-agent web` serves (ticket 158), opened before it serves:
    `[server].db_path`, else `<runs_dir>/settings.sqlite`; made and seeded from the config's files
    on the first start, upgraded on a later one. A stored org value the policy refuses is warned
    of here and refuses each run (`Launcher.settings`), but does not stop the server: the
    settings page (ticket 160) is where it is fixed."""
    path = store_path(config, runs_dir)
    assert path is not None
    if not path.parent.is_dir():
        parser.error(f"[server].db_path {path}: directory not found")
    try:
        store = open_store(path, config)
    except (StoreError, SettingsError) as exc:
        parser.error(f"settings store: {exc}")
    try:
        resolve(config, store)
    except SettingsError as exc:
        print(
            f"warning: settings store {path}: {exc}; runs are refused until it is changed",
            file=sys.stderr,
        )
    return store


def web_host(parser: argparse.ArgumentParser, host: str, token: bool = False) -> str:
    """`[server].host`; in any mode, an address other than this machine's loopback one is
    refused unless `DATA_AGENT_ADMIN_TOKEN` is set (`token`), as ktx's `ktx mcp` asks a bearer
    token off the loopback address. The message names the variable, never its value."""
    if not token and not is_loopback(host):
        parser.error(
            f"[server].host {host}: listening on an address other than the loopback one "
            f"(127.0.0.1, ::1, localhost) needs {ADMIN_TOKEN_ENV} set; every /api request then "
            "carries it as a bearer token"
        )
    return host


def is_loopback(host: str) -> bool:
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def run_env(environ: Mapping[str, str], im_configs: Mapping[str, Any] | None) -> dict[str, str]:
    """The environment a web run starts with: the server's without `DATA_AGENT_ADMIN_TOKEN`, the
    sign-in's variables (`SIGN_IN_ENVS`) and, with `[im.*]`, the IM tokens' variables
    (`im.config.run_env`)."""
    from data_agent.im import config as im_config

    env = im_config.run_env(environ, im_configs.values() if im_configs else ())
    for name in (ADMIN_TOKEN_ENV, *SIGN_IN_ENVS):
        env.pop(name, None)
    return env


def slack_team(im_section: Any) -> str | None:
    """`[im.slack].team_id`: the Slack workspace whose people sign in (settings ticket 159)."""
    slack = im_section.get("slack") if isinstance(im_section, Mapping) else None
    team = slack.get("team_id") if isinstance(slack, Mapping) else None
    return team.strip() or None if isinstance(team, str) else None


def bot_section(im_section: Mapping[str, Any]) -> dict[str, Any]:
    """The `[im]` section as the bot reads it (`im.config.load_section`): without the sign-in's
    `[im.slack].team_id`."""
    section = dict(im_section)
    slack = section.get("slack")
    if isinstance(slack, Mapping):
        section["slack"] = {key: value for key, value in slack.items() if key != "team_id"}
    return section


def web_login(
    parser: argparse.ArgumentParser,
    config: EffectiveConfig,
    team: str | None,
    im_configs: Mapping[str, Any] | None,
) -> tuple[Login, Access]:
    """How people sign in to a cloud server (settings ticket 159; data_agent.settings.login):
    sessions signed with `DATA_AGENT_SESSION_KEY`, which cloud mode cannot start without; with
    `[im.slack]`, Sign in with Slack too, which needs `[im.slack].team_id`,
    `DATA_AGENT_SLACK_OIDC_CLIENT_ID`, `DATA_AGENT_SLACK_OIDC_CLIENT_SECRET` and an https
    `[server].public_url`, and the `im` extra's slack_sdk; the permission check asks Slack
    through the bot's token. Without Slack the admin token is the one way in. Each refusal
    names the variable or key, never a value."""
    key = os.environ.get(SESSION_KEY_ENV, "").strip()
    if not key:
        parser.error(
            f"cloud mode needs {SESSION_KEY_ENV} set: the key web sessions are signed with "
            "(a long random string)"
        )
    slack = (im_configs or {}).get("slack")
    if slack is None:
        return Login(key), Access(config, {})
    if team is None:
        parser.error(
            "[im.slack].team_id: cloud mode signs people in with Slack and needs the team id of "
            "the workspace (T...) whose people may sign in"
        )
    client_id, secret = (
        os.environ.get(name, "").strip() for name in (OIDC_CLIENT_ID_ENV, OIDC_CLIENT_SECRET_ENV)
    )
    for name, value in ((OIDC_CLIENT_ID_ENV, client_id), (OIDC_CLIENT_SECRET_ENV, secret)):
        if not value:
            parser.error(
                f"Sign in with Slack needs {name} set: the Slack app's OpenID Connect client "
                "(Basic Information > App Credentials)"
            )
    public_url = str(config.value("server.public_url") or "").strip()
    if not public_url.startswith("https://"):
        parser.error(
            "[server].public_url: Sign in with Slack needs the https address browsers reach this "
            "server at (its callback is <public_url>/auth/slack/callback)"
        )
    if importlib.util.find_spec("slack_sdk") is None:
        parser.error(
            "Sign in with Slack needs slack_sdk: install data-agent with its im extra "
            "(data-agent[im])"
        )
    bot = slack.tokens["bot_token_env"]
    login = Login(key, SlackLogin(client_id, secret, public_url, frozenset({team})))
    return login, Access(config, {slack_workspace(team): bot_client(bot)})
