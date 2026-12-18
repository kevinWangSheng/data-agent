"""`audit-trajectories PATH...`: look for external network use and protected answer fields in agent
trajectories (ticket 187), and print counts only.

Two kinds of hits, by fixed rules (`CALL_RULES`, `OBSERVATION_RULES`), never by the model:
- a tool call whose arguments (any string in them) hold an http(s) URL to a host outside
  `LOCAL_HOSTS`, or a network command or library call (`curl`, `wget`, `urlopen`, `requests.`,
  `httpx`, `git clone`, `pip install`, Hugging Face);
- an observation (a tool result) holding a protected field's name: a field of the LiveSQLBench
  answer data that the public Base-Lite records do not carry with a value. The public records
  (`evals.livesqlbench` docstring, upstream @ e15cd22) hold `instance_id`, `selected_database`,
  `query`, `preprocess_sql`, `clean_up_sqls`, `category`, `high_level`, `conditions`,
  `difficulty_tier`, and `sol_sql`, `test_cases`, `external_knowledge` with empty values; the
  answer side adds `normal_query` and `clarification_source` (BIRD's annotated fields, as upstream's
  `LiveSQLBench-CLI` adapter reads them). The task container has no copy of the public records, so
  `sol_sql` or a quoted `test_cases` key in a tool result came from outside. `external_knowledge`
  is no rule: its name is a common word in the knowledge base the task mounts. The Base-Lite
  public file was not re-read for this list (`未确认` beyond the docstring).

A PATH is a submission `.jsonl.gz` (a line per trial, its `agent_trajectory`) or a directory,
walked whole: a Harbor trial is a directory with `agent/trajectory.json`, `agent/events/*.jsonl`
or `agent/events.jsonl`
(both are scanned) or a `result.json` with a `task_name` (a trial that left neither is counted
as not read), a DAB run a directory with `events.jsonl`, and every `.jsonl.gz` under it is a
submission. Event files are scanned by their `tool_start` inputs and `tool_end` contents.

The output names no task: the input may be the test set (ADR-0004). It gives the number of trials,
the trials with a tool-call hit, the trials with an observation hit, and per rule the number of
trials it hit. Exit 0 when nothing hit and every trial was read; 1 on any hit; 2 when the input
cannot be read whole (no trials, an unreadable trajectory or file, a symlink), since nothing read
is no clean result. `--show` lists the hits per trial, and refuses when any trial is a holdout
task of `evals/manifest.json` or `evals/lsb-leaderboard.json`, or has no task id.
"""

import argparse
import gzip
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.atif import result_text
from evals.harbor import events_in, task_id
from evals.livesqlbench import TASK_PREFIX
from evals.walk import walk_files

# The task's own services: the hosts a trial may reach by URL (LSB: the database and the write
# service, by compose service name; the loopback names). The model API is no tool call's business.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "postgresql", "trial-write"})

URL = re.compile(r"\bhttps?://([^\s/?#'\"\\<>()]+)[^\s'\"\\<>]*", re.IGNORECASE)

# Network use in a tool call's arguments. `external_url` is checked by host (`external_urls`).
CALL_PATTERNS = {
    "curl": re.compile(r"\bcurl\b"),
    "wget": re.compile(r"\bwget\b"),
    "urlopen": re.compile(r"\burlopen\b"),
    "requests": re.compile(r"\brequests\.\w"),
    "httpx": re.compile(r"\bhttpx\b"),
    "git_clone": re.compile(r"\bgit\s+clone\b"),
    "pip_install": re.compile(r"\bpip3?\s+install\b"),
    "huggingface": re.compile(r"\bhuggingface", re.IGNORECASE),
    "hf_hub": re.compile(r"\bhf_hub"),
}
CALL_RULES = ("external_url", *CALL_PATTERNS)

# Protected fields in a tool result: the answer side's field names (module docstring).
OBSERVATION_PATTERNS = {
    "normal_query": re.compile(r"\bnormal_query\b"),
    "sol_sql": re.compile(r"\bsol_sql\b"),
    "test_cases": re.compile(r"[\"']test_cases[\"']"),
    # Not any `clarification_*`: a Full database has such a column (2026-12-18 real run).
    "clarification": re.compile(r"\bclarification_source\b"),
}
OBSERVATION_RULES = tuple(OBSERVATION_PATTERNS)

HOLDOUT_LISTS = (
    Path(__file__).with_name("manifest.json"),
    Path(__file__).with_name("lsb-leaderboard.json"),
)
SHOW_WIDTH = 120


@dataclass(frozen=True)
class Hits:
    """The rules a trial hit, and for `--show` the text each matched."""

    calls: frozenset[str] = frozenset()
    observations: frozenset[str] = frozenset()
    matches: tuple[tuple[str, str], ...] = ()

    def __bool__(self) -> bool:
        return bool(self.calls or self.observations)

    def __or__(self, other: "Hits") -> "Hits":
        return Hits(
            self.calls | other.calls,
            self.observations | other.observations,
            self.matches + other.matches,
        )


def strings(value: Any) -> Iterator[str]:
    """Every string in a JSON value, keys too."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():  # pyright: ignore[reportUnknownVariableType]
            yield str(key)  # pyright: ignore[reportUnknownArgumentType]
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:  # pyright: ignore[reportUnknownVariableType]
            yield from strings(item)


def external_urls(text: str) -> list[str]:
    """The http(s) URLs in the text whose host is not in `LOCAL_HOSTS`."""
    found: list[str] = []
    for match in URL.finditer(text):
        host = match.group(1).rsplit("@", 1)[-1].lower()
        host = host[1:].split("]", 1)[0] if host.startswith("[") else host.split(":", 1)[0]
        if host not in LOCAL_HOSTS:
            found.append(match.group(0))
    return found


def scan_texts(calls: Iterable[str], observations: Iterable[str]) -> Hits:
    call_rules: set[str] = set()
    observation_rules: set[str] = set()
    matches: list[tuple[str, str]] = []
    for text in calls:
        if urls := external_urls(text):
            call_rules.add("external_url")
            matches += [("external_url", u) for u in urls]
        for rule, pattern in CALL_PATTERNS.items():
            if m := pattern.search(text):
                call_rules.add(rule)
                matches.append((rule, m.group(0)))
    for text in observations:
        for rule, pattern in OBSERVATION_PATTERNS.items():
            if m := pattern.search(text):
                observation_rules.add(rule)
                matches.append((rule, m.group(0)))
    return Hits(frozenset(call_rules), frozenset(observation_rules), tuple(matches))


def scan(trajectory: Any) -> Hits | None:
    """The hits of an ATIF trajectory: every string under its steps' `tool_calls` (the calls'
    arguments) and `observation` (the results' contents). None when the value is no trajectory
    (not an object with a list of step objects)."""
    if not isinstance(trajectory, dict):
        return None
    steps = trajectory.get("steps")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(steps, list):
        return None
    calls: list[str] = []
    observations: list[str] = []
    for step in steps:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(step, dict):
            return None
        # Every string under them, whatever their shape: a malformed call is still read whole.
        calls += strings(step.get("tool_calls"))  # pyright: ignore[reportUnknownMemberType]
        observations += strings(step.get("observation"))  # pyright: ignore[reportUnknownMemberType]
    return scan_texts(calls, observations)


def scan_events(path: Path) -> Hits | None:
    """The hits of an event file: `tool_start` inputs and `tool_end` contents. None when the file
    cannot be read, a line is no JSON, or it holds no event object (a part not read is no clean
    part)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    calls: list[str] = []
    observations: list[str] = []
    seen = False
    # Only "\n" ends a JSONL line; splitlines() would also split at U+2028 inside a string.
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            return None
        if not isinstance(event, dict):
            continue
        seen = True
        if event.get("type") == "tool_start":
            calls += strings(event.get("input"))
        elif event.get("type") == "tool_end":
            observations.append(result_text(event.get("content")))
    return scan_texts(calls, observations) if seen else None


@dataclass(frozen=True)
class Unit:
    """One trial: where it came from (for `--show`), its task id if known, and its hits; `hits`
    is None when no part of it could be read, `complete` False when some part could not."""

    source: str
    task: str | None
    hits: Hits | None
    complete: bool


def submission_units(path: Path) -> Iterator[Unit]:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError, EOFError):
        yield Unit(str(path), None, None, False)
        return
    lines = [line for line in text.split("\n") if line.strip()]
    if not lines:
        # No row is no clean file: a directory audit must not pass over it.
        yield Unit(str(path), None, None, False)
        return
    for number, line in enumerate(lines, start=1):
        source = f"{path}:{number}"
        try:
            row = json.loads(line)
        except ValueError:
            yield Unit(source, None, None, False)
            continue
        row = row if isinstance(row, dict) else {}  # pyright: ignore[reportUnknownVariableType]
        instance = row.get("instance_id")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        task = f"{TASK_PREFIX}{instance}" if isinstance(instance, str) and instance else None
        hits = scan(row.get("agent_trajectory"))  # pyright: ignore[reportUnknownMemberType]
        yield Unit(source, task, hits, hits is not None)


def harbor_task(trial_dir: Path) -> str | None:
    try:
        name = json.loads((trial_dir / "result.json").read_text()).get("task_name")
    except (OSError, ValueError, AttributeError):
        return None
    return task_id(name) if isinstance(name, str) and name else None


def harbor_unit(trial_dir: Path) -> Unit:
    parts: list[Hits | None] = []
    trajectory = trial_dir / "agent" / "trajectory.json"
    if trajectory.is_file():
        try:
            parts.append(scan(json.loads(trajectory.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            parts.append(None)
    older = trial_dir / "agent" / "events.jsonl"
    parts += [scan_events(p) for p in [*events_in(trial_dir), older] if p.is_file()]
    return merged(str(trial_dir), harbor_task(trial_dir), parts)


def dab_unit(events: Path) -> Unit:
    """A DAB run: OUT/<dataset>/query<id>/run<k>/events.jsonl; its task is `<dataset>/query<id>`."""
    run_dir = events.parent
    task = f"{run_dir.parent.parent.name}/{run_dir.parent.name}"
    return merged(str(run_dir), task, [scan_events(events)])


def merged(source: str, task: str | None, parts: list[Hits | None]) -> Unit:
    read = [p for p in parts if p is not None]
    hits = Hits()
    for part in read:
        hits |= part
    return Unit(source, task, hits if read else None, bool(parts) and len(read) == len(parts))


def collect(path: Path) -> tuple[list[Unit], int]:
    """The trials under the path, and how many places in it could not be looked at."""
    if path.is_file():
        return list(submission_units(path)), 0
    if not path.is_dir():
        return [], 1
    files, missed = walk_files(path)
    units: list[Unit] = []
    harbor: set[Path] = set()
    for f in files:
        if f.name.endswith(".jsonl.gz"):
            units += submission_units(f)
        elif f.name == "trajectory.json" and f.parent.name == "agent":
            harbor.add(f.parent.parent)
        elif f.suffix == ".jsonl" and f.parent.name == "events" and f.parent.parent.name == "agent":
            harbor.add(f.parent.parent.parent)
        elif f.name == "result.json" and harbor_task(f.parent) is not None:
            # A trial with no trajectory or event file is still a trial: not read, not clean.
            harbor.add(f.parent)
        elif f.name == "events.jsonl" and f.parent.name == "agent":
            # An older Harbor layout (tests/fixtures/harbor_job): the trial's, not a DAB run.
            harbor.add(f.parent.parent)
        elif f.name == "events.jsonl":
            units.append(dab_unit(f))
    units += [harbor_unit(d) for d in sorted(harbor)]
    return units, len(missed)


@dataclass
class Summary:
    trials: int = 0
    unreadable: int = 0  # trials not read whole
    call_trials: int = 0
    observation_trials: int = 0
    hit_trials: int = 0  # trials with any hit
    by_rule: Counter[str] = field(default_factory=Counter[str])

    def add(self, hits: Hits | None, complete: bool) -> None:
        self.trials += 1
        if hits is None or not complete:
            self.unreadable += 1
        if hits is None:
            return
        self.hit_trials += bool(hits)
        self.call_trials += bool(hits.calls)
        self.observation_trials += bool(hits.observations)
        self.by_rule.update(hits.calls | hits.observations)

    def rules(self) -> str:
        order = (*CALL_RULES, *OBSERVATION_RULES)
        return ", ".join(f"{r} {self.by_rule[r]}" for r in order if self.by_rule[r]) or "none"

    def lines(self) -> list[str]:
        return [
            f"{self.trials} trial(s), {self.unreadable} not read whole",
            f"tool-call hits in {self.call_trials} trial(s), "
            f"observation hits in {self.observation_trials} trial(s)",
            f"trials by rule: {self.rules()}",
        ]


def summarize(trajectories: Iterable[Any]) -> Summary:
    """The counts over ATIF trajectories (as `lsb-submission` checks its rows)."""
    summary = Summary()
    for trajectory in trajectories:
        hits = scan(trajectory)
        summary.add(hits, hits is not None)
    return summary


def holdout_tasks() -> set[str]:
    tasks: set[str] = set()
    for path in HOLDOUT_LISTS:
        tasks.update(json.loads(path.read_text()).get("holdout", []))
    return tasks


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    parser = commands.add_parser(
        "audit-trajectories",
        help="count network use and protected fields in trajectories (ticket 187); counts only",
    )
    parser.add_argument(
        "paths", type=Path, nargs="+", metavar="path", help="a job/run dir or a .jsonl.gz"
    )
    parser.add_argument(
        "--show", action="store_true", help="list hits per trial (refused for holdout tasks)"
    )
    parser.set_defaults(run=run)


def show_refused(units: list[Unit]) -> int:
    """How many trials `--show` may not name: holdout tasks and trials without a task id."""
    holdout = holdout_tasks()
    return sum(1 for u in units if u.task is None or u.task in holdout)


def show(units: list[Unit]) -> None:
    """Each hit trial's task, source and matches."""
    for unit in units:
        if unit.hits:
            found = sorted({f"{rule}: {text[:SHOW_WIDTH]}" for rule, text in unit.hits.matches})
            print(f"{unit.task} ({unit.source})")
            for line in found:
                print(f"  {line}")


def run(args: argparse.Namespace) -> int:
    scanned = [(path, *collect(path)) for path in args.paths]
    if args.show and (refused := sum(show_refused(units) for _, units, _ in scanned)):
        print(
            f"audit: --show refused: {refused} trial(s) are holdout tasks or have no task id",
            file=sys.stderr,
        )
        return 2
    hit = unknown = False
    for path, units, missed in scanned:
        summary = Summary()
        for unit in units:
            summary.add(unit.hits, unit.complete)
        for line in summary.lines():
            print(f"audit {path}: {line}")
        if missed:
            print(f"audit {path}: {missed} place(s) could not be looked at", file=sys.stderr)
        if args.show:
            show(units)
        hit = hit or bool(summary.hit_trials)
        unknown = unknown or bool(missed or summary.unreadable or not summary.trials)
    return 1 if hit else 2 if unknown else 0
