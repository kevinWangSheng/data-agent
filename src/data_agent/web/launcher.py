"""Starting and cancelling runs from the web backend (spec "后端接口", Q39-Q40).

One run at a time. Each run gets `<runs_dir>/<id>/` for its event file and
`<runs_dir>/<id>/workspace/` as its working directory: empty for a query run, a copy of the data
source's dbt project for a dbt run. The copy leaves out `target/` and `logs/`, and what holds the
database or its connection (ticket 99, spec "凭据与只读"): the DuckDB file goes to
`<runs_dir>/<id>/db/` instead, and the project's `profiles.yml` and its credential files (`.env*`,
keys, or links to them; ticket 100) stay behind. The run's dbt reaches
the database through dbt_execute, whose `scratch` profile the run writes to
`<runs_dir>/<id>/profiles/` (`data_agent.dbt_execute.DbtRun`); the sandbox mounts only the
workspace, so it sees neither. A query run reads the DuckDB file in place through the read-only
gateway.

Cancelling signals only the process this server started, by its recorded pid (and its own process
group when it leads one). When a run's process exits, whatever it left running in its group is
stopped too, and a run without a `result` event gets status "cancelled" (when this server stopped
it) or "failure" in its `web-run.json` record (data_agent.web.runs), which the run list and the
event stream read.
"""

import argparse
import contextlib
import json
import logging
import os
import queue
import secrets
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, NoReturn, cast

from data_agent.config import (
    STORE_SOURCES,
    EffectiveConfig,
    Key,
    default_config,
    parts_of,
    table_depth,
    toml_text,
    with_pulls,
)
from data_agent.sandbox import Backend
from data_agent.settings import memory
from data_agent.settings.access import Identity
from data_agent.settings.resolve import Pinned, Where, opened, resolve
from data_agent.settings.store import SettingsError, Store
from data_agent.web.runs import RunsDir, web_thread
from data_agent.web.sources import DataSource, check_layout, overlap, source_leaves
from data_agent.workspace_guard import (
    is_credential,
    is_duckdb_name,
    is_profile_name,
    named_or_linked,
)

TASK_TYPES = ("query", "dbt")
# What every product run is (spec "产品默认与入口"): the server's config, every layer on unless
# the config turns one off. The only config name `Launcher.submit` takes.
PRODUCT_CONFIG = "full"
# The only sandbox backend the web backend gives a run: `local` would run the agent's commands on
# this machine (ADR-0010).
SANDBOX: Backend = "docker"
# How long a run being stopped has to exit after SIGTERM before it gets SIGKILL.
STOP_GRACE_SECONDS = 10.0
WORKSPACE = "workspace"
# Where a run's config files go, in the run's directory (`Launcher.config_args`).
CONFIG_DIR = "config"
# The settings store's key, never in a run's config file (`Launcher.config_args`).
DB_PATH = ("server", "db_path")
# A dbt run's copy of the project leaves out the build output and logs of earlier runs, and
# every dbt profile in it, which holds the connection.
NOT_COPIED = ("target", "logs")
# Where a dbt run's DuckDB file goes, in the run's directory, outside its workspace.
DB_DIR = "db"
# The files DuckDB keeps next to a database file, copied with it.
DUCKDB_SIDE_SUFFIXES = (".wal",)
# Memory (ticket 177, .scratch/memory/spec.md "读取"): a conversation turn's snapshot is
# `<run_dir>/memory-<random>/MEMORY.md`, in the run's directory and outside every workspace, its
# directory named by the server, never after a source (M19).
MEMORY_DIR_PREFIX = "memory-"
MEMORY_FILE = "MEMORY.md"
MEMORY_DIR_FLAG = "--memory-dir"
# The chat platforms whose turns read Memory (decisions.md C6); a web turn (no platform) does too.
MEMORY_PLATFORMS = ("slack",)

log = logging.getLogger(__name__)

StartRun = Callable[[Sequence[str], Path], "subprocess.Popen[bytes]"]
"""Starts `data-agent run` with the given arguments (those after `data-agent run`) in the given
working directory and returns the process."""


# What a request asking for the network gets from a server started without it (ticket 140): by
# --no-network, by the config's `[sandbox].network = false`, or by cloud mode, where it is off
# unless a config file turns it on (cloud-deploy ticket 153).
NETWORK_OFF = (
    "this server's runs have no network (no WebSearch or WebFetch, no network in the sandbox): "
    "it was started with --no-network or its config turns the network off ([sandbox].network; "
    "off in cloud mode unless a config file sets it true); send the request without it"
)
STORED_NETWORK_OFF = (
    "the settings turn the network off here (sandbox.network = false): runs have no network; "
    "send the request without it"
)


class Refused(Exception):
    """A submit or cancel the server will not do; `status` is the HTTP status to answer with."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class StdinWriter:
    """A run's stdin, written from a thread of its own. A conversation's turn reads its stdin only
    once its session has started, so steers sent before then wait in the pipe; a write that has
    to wait for room never holds up the caller, who holds the launcher's lock. Lines after a
    failed write (the run has exited) are dropped."""

    def __init__(self, stdin: IO[bytes]) -> None:
        self.stdin = stdin
        self.lines: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
        threading.Thread(target=self.write, name="run-stdin", daemon=True).start()

    def send(self, line: bytes) -> None:
        self.lines.put(line)

    def close(self) -> None:
        """Closes the stdin once the lines sent before are written (or dropped)."""
        self.lines.put(None)

    def write(self) -> None:
        broken = False
        while (line := self.lines.get()) is not None:
            if broken:
                continue
            try:
                self.stdin.write(line)
                self.stdin.flush()
            except OSError:
                broken = True
        with contextlib.suppress(OSError):
            self.stdin.close()


@dataclass(frozen=True)
class MemoryRun:
    """What a turn with Memory on needs for its candidates to be stored once it has ended well
    (ticket 178, M8): the data sources it was open to and who started it (M14)."""

    sources: list[str]
    started_by: str


@dataclass
class Running:
    run_id: str
    process: "subprocess.Popen[bytes]"
    # Whether the run leads its own process group, which is then signalled as a whole.
    group: bool
    record: dict[str, Any]
    # Its stdin, through which a conversation's turn is steered; None when it has no pipe.
    stdin: StdinWriter | None = None
    # The conversation the run is a turn of (data_agent.web.conversations); None for a form run.
    conversation: str | None = None
    cancelling: bool = False
    # Whether the run has the network, as `network_for` decided when it started (a
    # conversation's turn, whose steers are checked against it; ticket 158).
    network: bool | None = None
    # Set once the server has seen the run exit and cleaned up after it (`finish`).
    done: bool = False
    # A conversation turn with Memory on (ticket 178); None for every other run.
    memory: MemoryRun | None = None


Prepare = Callable[[Path], tuple[list[str], Path]]
"""Fills a new run's directory (given) and returns the run's arguments and working directory."""


class Launcher:
    def __init__(
        self,
        runs: RunsDir,
        sources: Sequence[DataSource],
        start_run: StartRun,
        config: EffectiveConfig | None = None,
        network: bool = True,
        store: Store | None = None,
    ) -> None:
        check_layout(runs.path, sources)
        self.runs = runs
        # The server's network switch (`data-agent web --no-network`, ticket 140), for the run
        # form's runs and every conversation's turns alike.
        self.network = network
        # The server's config, which every run gets a file of (`config_args`).
        self.config = default_config() if config is None else config
        # The settings store (ticket 158), read again when each run starts.
        self.store = store
        self.sources = {source.name: source for source in sources}
        self.start_run = start_run
        self.current: Running | None = None
        # Held while a run is started, stopped or looked at, by conversations too
        # (data_agent.web.conversations): one run at a time across the run form and every
        # conversation.
        self.lock = threading.Lock()

    def settings(
        self,
        where: Where | None = None,
        overrides: Mapping[str, Any] | None = None,
        pinned: Pinned | None = None,
    ) -> EffectiveConfig:
        """The effective settings of a run starting now at `where` (None: the organisation's):
        the server's config under the store's layers (data_agent.settings.resolve), a thread's
        `overrides` and what it `pinned` when it started (an IM thread's, ticket 161) over them,
        only what its `chat.sources` and `chat.mcp` open. Refused (400) naming the key when a
        stored value or an override is outside the policy."""
        try:
            # The store holds git values as written (seeded from the files); the run gets the
            # server's latest pull of each (ticket 154).
            return opened(
                with_pulls(
                    resolve(self.config, self.store, where, overrides, pinned).config, self.config
                )
            )
        except SettingsError as exc:
            raise Refused(400, f"the settings of this run: {exc}") from exc

    def open_sources(self, settings: EffectiveConfig) -> list[str]:
        """The server's sources (`create_app`'s, which may be given without a config) that
        `settings`' `chat.sources` opens, in their order; unset, all."""
        chosen = settings.value("chat.sources")
        return [name for name in self.sources if chosen is None or name in chosen]

    def config_args(
        self,
        run_dir: Path,
        network: bool,
        settings: EffectiveConfig | None = None,
        source: str | None = None,
    ) -> list[str]:
        """`--config <file>`: the server's config written into the run's directory (ticket 141
        contract item 4), an explicit file, so the run merges no user-level file in again. Its
        `[sources.*]` are the server's sources, in their order, never a connection string; its
        `[im.*]` are left out (the run has none of their tokens); every `${VAR}` reference is as
        written, never expanded. Named after the server's config (`<name>.toml`), so the run's
        `version.config` is the server's. Its `sandbox.network` is `network`, what `network_for`
        decided for this run (ticket 144: the run reads its network from the config). The one
        place every web run's config is made: the run form's, a conversation's and the IM
        bot's. A file's value the environment overrides (`roles.main` under `DATA_AGENT_MODEL`)
        is written as the file has it: the run inherits the server's environment, so it applies
        the override again and warns of it (ticket 145). The code defaults are left out: the run
        has the same ones, and a value in the file is one the user wrote (ticket 165,
        `ModelSettings.from_config`); a store layer's value is written too.

        The config is the run's `settings` (`Launcher.settings`, ticket 158; None: the
        organisation's, resolved now), resolved once when the run starts, so a change to the
        store reaches the next run. Only the sources and MCP servers they open are in it; a run
        of the data source `source` that they close is refused (400). It has no
        `[server].db_path`: the run reads no store over what was resolved here."""
        config = self.settings() if settings is None else settings
        open_sources = self.open_sources(config)
        if source is not None and source not in open_sources:
            raise Refused(400, f"data source {source!r} is not open to this run (chat.sources)")
        raw = config.written()
        raw |= {key: value for key, (value, _) in config.overridden.items()}
        leaves = {
            key: value
            for key, value in raw.items()
            if not key.startswith(("sources.", "im.")) and parts_of(key) != DB_PATH
        }
        for name, entry in self.sources.items():
            if name not in open_sources:
                continue
            table = Key(("sources", name))
            leaves |= {
                key: value
                for key, value in raw.items()
                if table_depth(parts_of(key), table) is not None
            }
            leaves |= source_leaves([entry])
        leaves[Key(("sandbox", "network"))] = network
        return config_file(run_dir / CONFIG_DIR / f"{self.config.name()}.toml", leaves)

    def memory_args(
        self, run_dir: Path, settings: EffectiveConfig, platform: str | None
    ) -> list[str]:
        """What a conversation turn starting now in `run_dir` is told of Memory (contract 4 of
        ticket 174): `--memory-dir` with the snapshot of the active memories of the sources its
        `settings` open (`open_sources`, in the config's order; M15), and a `--memory-dropped`
        for each source the snapshot left out (M17); else `--memory-off` with the reason. Off
        with `memory.enabled` false (`disabled`), on a chat platform other than Slack
        (`platform`, C6; None is the web), when the store or the runs directory, where the
        snapshot would go, is where the agent reads (`unsafe_location`, C10: `data-agent web`'s
        start check, made again with this turn's settings), and when the snapshot cannot be made
        (`snapshot_failed`, M16), which never fails the turn. The run records the reason and the
        dropped sources in its own events (M7): the server writes none."""
        if not settings.value("memory.enabled"):
            return memory_off("disabled")
        if platform is not None and platform not in MEMORY_PLATFORMS:
            return memory_off("platform")
        problem = location_problem(settings, self.runs.path)
        if problem is not None:
            log.warning("Memory is off for this run: %s", problem)
            return memory_off("unsafe_location")
        if self.store is None:
            log.warning("Memory is off for this run: the server has no settings store")
            return memory_off("snapshot_failed")
        try:
            snapshot = memory.render(self.store, self.open_sources(settings))
            directory = write_snapshot(run_dir, snapshot.text)
        # Any failure (a damaged store, a full disk): the turn runs without Memory (M16).
        except Exception:
            log.exception("Memory is off for this run: its snapshot could not be made")
            return memory_off("snapshot_failed")
        dropped = [arg for name in snapshot.dropped for arg in dropped_arg(name)]
        return [MEMORY_DIR_FLAG, str(directory), *dropped]

    def network_for(self, asked: bool | None, settings: EffectiveConfig | None = None) -> bool:
        """Whether a run gets the network: as the request asks, else as the server's switch is.
        Refused (409) when the request asks for it and the switch is off: never turned off
        quietly. A `sandbox.network` a store layer gives the run's `settings` (ticket 158) takes
        the place of the config file's: the store holds no value against the command line's
        `--no-network` or a `[policy]` (`resolve` keeps those), so a stored value is only ever
        over a file's."""
        stored = None
        if settings is not None and settings.source("sandbox.network") in STORE_SOURCES:
            stored = bool(settings.value("sandbox.network"))
        switch = self.network if stored is None else stored
        if asked and not switch:
            raise Refused(409, NETWORK_OFF if stored is None else STORED_NETWORK_OFF)
        return switch if asked is None else asked

    def submit(
        self,
        task: str,
        task_type: str,
        source_name: str,
        config: str = PRODUCT_CONFIG,
        network: bool | None = None,
        where: Where | None = None,
        owner: Identity | None = None,
    ) -> str:
        """Checks the request, prepares the run's directories and starts it; returns its id. With
        `owner` (the person who asks on the web), the run is theirs in the session index
        (`launch`). The run has the web tools and a sandbox with the network (`data-agent run
        --network`, tickets 98 and 100) as `network_for` decides. Its layers, limits and effort
        are the server config's (ticket 144): the form picks no ablation. `config` stays for
        callers that still name one: `PRODUCT_CONFIG` only, any other name refused (400), never
        run as asked."""
        if config != PRODUCT_CONFIG:
            raise Refused(
                400,
                f"config {config!r}: a web run gets the server's config; only evaluations "
                "run an ablation",
            )
        # Read under the lock, as a conversation's turn is: a git refresh (`refresh_git`) swaps
        # the server's config and sources and prunes the pulls they no longer name, so the run
        # reads its paths and starts before the next one can (ticket 154).
        with self.lock:
            # Resolved once for the run: its network and its config file agree (ticket 158).
            settings = self.settings(where)
            network = self.network_for(network, settings)
            source = self.check(task, task_type, source_name)

            def prepare(run_dir: Path) -> tuple[list[str], Path]:
                workspace = run_dir / WORKSPACE
                database = prepare_workspace(workspace, source, task_type, self.runs.path)
                args = [
                    f"--task={task}",
                    "--type",
                    task_type,
                    *self.config_args(run_dir, network, settings, source.name),
                    "--events-dir",
                    str(run_dir),
                    "--workspace",
                    str(workspace),
                    *database,
                    "--data-source-name",
                    source.name,
                    # The web backend runs only in a container (spec "`sandbox_exec`"), and its dbt
                    # writes only to a schema of the run's own.
                    *("--sandbox", SANDBOX),
                    *(("--dbt-target", "scratch") if task_type == "dbt" else ()),
                    *(("--network",) if network else ()),
                    # Every run from the form may chart its answer (charts spec "开关"), dbt too.
                    "--charts",
                ]
                return args, workspace

            return self.launch(task, task_type, prepare, owner=owner).run_id

    def active(self) -> Running | None:
        """The run whose process is still going; a run seen to have exited is finished first.
        Called with the lock held."""
        current = self.current
        if current is None or current.done:
            return None
        if current.process.poll() is None:
            return current
        self.finish(current)
        return None

    def launch(
        self,
        task: str,
        task_type: str,
        prepare: Prepare,
        conversation: str | None = None,
        owner: Identity | None = None,
    ) -> Running:
        """Starts a run, refused with 409 while another is going. Its directory is made first, so
        its events read as an empty list from the moment it is started; `prepare` fills it, then
        the run is recorded and its process started. Nothing is left of a run that fails to start
        (but its entry in the session index, which names no run then). With `owner` (a run from
        the web, settings details 5 and 15) and a store, the run goes into the session index
        before its process starts, owned by that person's user scope (None: the admin token,
        local mode), in the thread of its conversation or of its own (`web_thread`). A chat
        platform's turn passes none: its adapter records it (ticket 161). Called with the lock
        held."""
        current = self.active()
        if current is not None:
            raise Refused(409, f"run {current.run_id} is still going; one run at a time")
        started_at = datetime.now(UTC)
        run_id = new_run_id(started_at)
        run_dir = self.runs.path / run_id
        run_dir.mkdir()
        record: dict[str, Any] = {
            "id": run_id,
            "task": task,
            "task_type": task_type,
            # The server config's name, as the run's `version.config` (`config_args`).
            "config": self.config.name(),
            "status": "running",
            "started_at": started_at.isoformat(),
            "duration_ms": None,
            "cost_usd": None,
        }
        try:
            args, cwd = prepare(run_dir)
            self.runs.write_record(run_id, record)
            if owner is not None and self.store is not None:
                self.store.record_run(
                    run_id,
                    thread=web_thread(conversation or run_id),
                    channel=None,
                    owner=owner.personal_scope(),
                    workspace=owner.workspace,
                )
            process = self.start_run(args, cwd)
        except Exception:
            shutil.rmtree(run_dir, ignore_errors=True)
            raise
        stdin = StdinWriter(process.stdin) if process.stdin is not None else None
        running = Running(
            run_id, process, leads_its_group(process), record, stdin, conversation=conversation
        )
        self.current = running
        threading.Thread(target=self.watch, args=(running,), daemon=True).start()
        return running

    def check(self, task: str, task_type: str, source_name: str) -> DataSource:
        self.check_configured()
        source = self.sources.get(source_name)
        if source is None:
            raise Refused(
                400,
                f"unknown data source {source_name!r}; choose from {', '.join(self.sources)}",
            )
        if task_type not in TASK_TYPES:
            raise Refused(
                400, f"unknown task type {task_type!r}; choose from {', '.join(TASK_TYPES)}"
            )
        if not task.strip():
            raise Refused(400, "the task is empty")
        if task_type == "dbt" and source.dbt_project is None:
            raise Refused(400, f"data source {source.name!r} has no dbt_project for a dbt task")
        check_source(source)
        return source

    def check_configured(self) -> None:
        if not self.sources:
            raise Refused(
                400,
                "no data source is configured; give the server's config a [sources.<name>] table",
            )

    def cancel(self, run_id: str) -> dict[str, Any]:
        """Stops the run if it is the one this server started and it is still going; returns its
        row as it ended (a run that wrote its `result` just before the signal keeps that)."""
        with self.lock:
            return self.cancel_locked(run_id)

    def cancel_locked(self, run_id: str) -> dict[str, Any]:
        """`cancel`, called with the lock held."""
        current = self.current
        if current is None or current.run_id != run_id or current.process.poll() is not None:
            raise Refused(409, f"run {run_id} is not a run this server is running")
        current.cancelling = True
        self.stop(current)
        self.finish(current)
        summary = self.runs.summary(run_id)
        assert summary is not None, "the run's record is written at submit"
        return summary

    def shutdown(self) -> None:
        """Stops the run if it is still going, and whatever it left running, so the server leaves
        no process behind."""
        with self.lock:
            current = self.current
            if current is None or current.done:
                return
            if current.process.poll() is None:
                current.cancelling = True
                self.stop(current)
            self.finish(current)

    def watch(self, running: Running) -> None:
        """Waits for the run to exit on its own, then finishes it."""
        running.process.wait()
        with self.lock:
            self.finish(running)

    def finish(self, running: Running) -> None:
        """After the run's process exits: stops what it left running in its group, records
        how it ended when it wrote no `result` event, and stores a Memory turn's candidates when
        it ended well (`store_proposals`). Runs once per run."""
        if running.done:
            return
        if running.group and group_alive(running.process.pid):
            self.stop(running)
        if not self.runs.has_result(running.run_id):
            status = "cancelled" if running.cancelling else "failure"
            self.runs.write_record(running.run_id, {**running.record, "status": status})
        if running.stdin is not None:
            running.stdin.close()
        running.done = True
        self.store_proposals(running)

    def store_proposals(self, running: Running) -> None:
        """The `memory_proposal` candidates of a Memory turn that ended well (decisions.md C3: a
        successful `result` and an `answer` event), checked and stored in the settings store as
        proposals (`memory.ingest`, M8). A run that failed, was cancelled or ran out of time
        has its candidates dropped (M9). The event file is only read, never written (M9). A
        failure is logged: it never keeps the server from going on."""
        if running.memory is None or self.store is None:
            return
        try:
            path = self.runs.event_file(running.run_id)
            events = [] if path is None else read_events(path)
            if not ended_well(events):
                return
            memory.ingest(
                self.store,
                running.run_id,
                events,
                sources=running.memory.sources,
                started_by=running.memory.started_by,
            )
        except Exception:
            log.exception("run %s: its Memory candidates could not be stored", running.run_id)

    def stop(self, running: Running) -> None:
        """SIGTERM, then SIGKILL for whatever is left after the grace period. A run that leads its
        own process group (`data-agent web` starts runs in a new session) is signalled as that
        group, and is stopped only once every process in it has exited, so the tools it started
        (the model CLI, the MCP server, dbt) stop with it."""
        process, group = running.process, running.group
        deadline = time.monotonic() + STOP_GRACE_SECONDS
        signal_run(process, group, signal.SIGTERM)
        if not wait_stopped(process, group, deadline):
            signal_run(process, group, signal.SIGKILL)
            wait_stopped(process, group, time.monotonic() + STOP_GRACE_SECONDS)


def config_file(path: Path, leaves: dict[str, Any]) -> list[str]:
    """`--config <path>`, the file written with `leaves` (dotted keys)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(toml_text(leaves), encoding="utf-8")
    return ["--config", str(path)]


def read_events(path: Path) -> list[dict[str, Any]]:
    """An event file's events, in order; a line cut short (a killed run's last) is left out."""
    events: list[dict[str, Any]] = []
    with path.open("rb") as file:
        for line in file:
            if not line.endswith(b"\n") or not line.strip():
                continue
            event = json.loads(line)
            if isinstance(event, dict):
                events.append(cast(dict[str, Any], event))
    return events


def ended_well(events: Sequence[Mapping[str, Any]]) -> bool:
    """Decisions.md C3: the run's last event is a successful `result`, and it wrote an `answer`."""
    if not events:
        return False
    last = events[-1]
    succeeded = (
        last.get("type") == "result"
        and last.get("subtype") == "success"
        and not last.get("is_error")
    )
    return succeeded and any(event.get("type") == "answer" for event in events)


def memory_off(reason: str) -> list[str]:
    return ["--memory-off", reason]


def dropped_arg(name: str) -> list[str]:
    """`--memory-dropped NAME`; attached (`--memory-dropped=NAME`) for a source name starting
    with `-`, which the run's parser would otherwise take for an option."""
    return [f"--memory-dropped={name}"] if name.startswith("-") else ["--memory-dropped", name]


class UnsafeLocation(Exception):
    pass


class LocationCheck(argparse.ArgumentParser):
    """`data-agent web`'s Memory location check (`cli.check_memory`) at a run's start: its
    refusal raised rather than exiting."""

    def error(self, message: str) -> NoReturn:
        raise UnsafeLocation(message)


def location_problem(settings: EffectiveConfig, runs_dir: Path) -> str | None:
    """Why `settings` put the settings store or the runs directory (every Memory snapshot's) where
    a run's agent reads (C5, C10); None when they do not. A check that cannot be made counts as
    a failed one."""
    # Imported here: the command line imports this module.
    from data_agent.cli import check_memory

    try:
        check_memory(LocationCheck(), settings, runs_dir)
    except UnsafeLocation as exc:
        return str(exc)
    # Fails closed: Memory stays off rather than the turn failing (C10).
    except Exception as exc:
        return f"the location check could not be made: {exc!r}"
    return None


def write_snapshot(run_dir: Path, text: str) -> Path:
    """Writes `text` as the `MEMORY.md` of a new directory of the server's naming in `run_dir`,
    through a temporary file renamed into place; returns the directory (absolute: the run's
    working directory is elsewhere). Nothing is left of it when the write fails."""
    directory = (run_dir / f"{MEMORY_DIR_PREFIX}{secrets.token_hex(4)}").resolve()
    directory.mkdir()
    try:
        temporary = directory / f".{MEMORY_FILE}.tmp"
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, directory / MEMORY_FILE)
    except OSError:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return directory


def check_source(source: DataSource) -> None:
    """Refused when a run on this server could not reach the source: its DuckDB file is missing,
    or its Postgres variable is not set."""
    if source.duckdb is not None and not source.duckdb.is_file():
        raise Refused(400, f"data source {source.name!r}: DuckDB file not found")
    if source.postgres_env is not None and not os.environ.get(source.postgres_env):
        raise Refused(
            400,
            f"data source {source.name!r}: environment variable {source.postgres_env} "
            "is not set on the server",
        )


def leads_its_group(process: "subprocess.Popen[bytes]") -> bool:
    try:
        return os.getpgid(process.pid) == process.pid
    except ProcessLookupError:
        return False


def signal_run(process: "subprocess.Popen[bytes]", group: bool, sig: signal.Signals) -> None:
    """The signal goes to the recorded pid, or to the group that pid leads; never further. EPERM
    for a group (some member cannot be signalled, see `group_alive`) still reaches the others."""
    try:
        if group:
            os.killpg(process.pid, sig)
        else:
            process.send_signal(sig)
    except (ProcessLookupError, PermissionError):
        pass


def wait_stopped(process: "subprocess.Popen[bytes]", group: bool, deadline: float) -> bool:
    """Whether the run (and its group) exited before the deadline."""
    try:
        process.wait(timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return False
    while group and group_alive(process.pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def group_alive(pgid: int) -> bool:
    """Whether any process is left in the group. macOS answers EPERM when some member cannot be
    signalled (seen with an exited member not yet reaped) even while others still run, so only
    ESRCH counts as gone."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def new_run_id(started_at: datetime) -> str:
    """Start time and a short random string (spec "运行目录")."""
    return f"{started_at.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"


def prepare_workspace(
    workspace: Path, source: DataSource, task_type: str, runs_dir: Path
) -> list[str]:
    """Creates the run's working directory; returns the database arguments for `data-agent run`.
    A dbt run's DuckDB file is copied to `db/` beside the workspace, not into it, and the
    project's other DuckDB files, `profiles.yml` and the source's docs directory stay behind
    (ticket 148: the agent reads the docs where they are). The copy follows links and
    skips dangling ones.
    Refused when the dbt project holds a directory link reaching the runs directory, which the
    copy would copy into itself."""
    if source.postgres_env is not None:
        database = ["--postgres-env", source.postgres_env]
    else:
        assert source.duckdb is not None
        database = ["--duckdb", str(source.duckdb)]
    if task_type == "query" or source.dbt_project is None:
        workspace.mkdir()
        return database
    project = source.dbt_project
    runs = runs_dir.resolve()
    # The DuckDB file and the files beside it, known by identity: a linked directory in the
    # project is another path to the same file.
    database_files = (
        []
        if source.duckdb is None
        else [path for path in (source.duckdb, *side_files(source.duckdb)) if path.is_file()]
    )

    def is_database(entry: Path) -> bool:
        return entry.is_file() and any(os.path.samefile(entry, f) for f in database_files)

    # The source's docs stay where they are, read-only outside the workspace (ticket 148).
    docs = None if source.docs is None else source.docs.resolve()

    if docs is not None and project.resolve().is_relative_to(docs):
        raise Refused(
            400,
            f"data source {source.name!r}: dbt_project is inside its docs directory, which a dbt "
            "run's copy of the project would copy into the workspace; keep the docs apart",
        )

    def is_docs(entry: Path) -> bool:
        # The directory itself (or a link to it): copytree then goes into none of it.
        return docs is not None and entry.is_dir() and entry.resolve() == docs

    def ignore(directory: str, names: list[str]) -> list[str]:
        skipped: list[str] = list(NOT_COPIED) if Path(directory) == project else []
        # A profile and a credential file by name, or a link to one under any name (the copy
        # follows links): sandbox_exec reads any file in the workspace (ADR-0010).
        skipped += [
            name
            for name in names
            if name not in skipped
            and (
                named_or_linked(Path(directory) / name, is_profile_name)
                or named_or_linked(Path(directory) / name, is_duckdb_name)
                or is_database(Path(directory) / name)
                or named_or_linked(Path(directory) / name, is_credential)
                or is_docs(Path(directory) / name)
            )
        ]
        for name in set(names) - set(skipped):
            entry = Path(directory) / name
            if not entry.is_symlink():
                continue
            if not entry.exists():
                # Dangling. `Path.exists` resolves a relative link from the directory holding
                # it; `copytree`'s own `ignore_dangling_symlinks` resolves it from the cwd.
                skipped.append(name)
            elif entry.is_dir() and overlap(entry.resolve(), runs):
                raise Refused(
                    400,
                    f"data source {source.name!r}: {entry.relative_to(project)} in dbt_project "
                    "links to the runs directory, which a dbt run's copy of the project "
                    "would copy into itself",
                )
        return skipped

    # Link targets are copied, so no write in the workspace reaches the original project.
    shutil.copytree(project, workspace, ignore=ignore)
    if source.duckdb is None:
        return database
    # Outside the workspace, so neither the agent's file tools nor the sandbox reach it.
    db_dir = workspace.parent / DB_DIR
    db_dir.mkdir()
    copy = db_dir / source.duckdb.name
    shutil.copy2(source.duckdb, copy)
    for side in side_files(source.duckdb):
        if side.is_file():
            shutil.copy2(side, db_dir / side.name)
    return ["--duckdb", str(copy)]


def side_files(duckdb: Path) -> list[Path]:
    """The files DuckDB keeps next to a database file."""
    return [duckdb.with_name(duckdb.name + suffix) for suffix in DUCKDB_SIDE_SUFFIXES]
