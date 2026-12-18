"""`lsb-submission --job DIR --out DIR`: LiveSQLBench's official submission from a Harbor job
(ticket 172): one gzipped JSONL per attempt, `attempt-<i>.jsonl.gz`, a line per task with
`instance_id`, `pred_sqls`, `agent_trajectory` and `cost` (USD, listed: the provider's API prices,
as the official submission guide asks; ticket 187).

Attempt i is a fixed set of trials: each task's i-th valid trial by `started_at` (infrastructure
errors are no trials, `evals.report.is_infra_error`). A task with other than 3 valid trials fails
the export; nothing picks a trial per task. Each row's `cost` must equal its trajectory's
`final_metrics.total_cost_usd` within `COST_TOLERANCE`, and a trial without that total fails
too. Before any file is written the trajectories are audited (`evals.audit`); any hit (external
network use, a protected answer field) fails the export. The files are scrubbed (`evals.scrub`),
the scrubbed `pred_sqls` and `instance_id` must equal the source's, and the write credential must
not occur in them; any failure leaves no output. Only counts, byte sizes and aggregate scores are
printed: the job may be the test set (ADR-0004).
"""

import argparse
import contextlib
import gzip
import io
import json
import os
import shutil
import statistics
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from evals import audit, scrub
from evals.harbor import Trial, event_files, load_trials
from evals.livesqlbench import MANAGEMENT, QUERY, TASK_PREFIX
from evals.livesqlbench_verifier import read_prediction
from evals.metrics import is_success
from evals.report import TRIALS_PER_TASK, is_infra_error, no_gold_answer, trial_category
from evals.spend import SpendUnknown, file_spend

CREDENTIAL_ENV = "LSB_PG_WRITE_PASSWORD"
FILE_STEM = "attempt"
SKIPPED_CREDENTIAL = "口令检查已跳过"
NOT_SCORED = "未判分"
COST_TOLERANCE = 1e-6


class ExportError(Exception):
    """A failed export; the message holds counts only."""


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    parser = commands.add_parser(
        "lsb-submission", help="LiveSQLBench submission JSONL (gzip), one per attempt (ticket 172)"
    )
    parser.add_argument("--job", type=Path, required=True, help="the Harbor job directory")
    parser.add_argument("--out", type=Path, required=True, help="a new directory for the files")
    parser.add_argument(
        "--no-credential-check",
        action="store_true",
        help=f"go on without ${CREDENTIAL_ENV} (a machine without the credential)",
    )
    parser.add_argument(
        "--hostname", action="append", default=[], help="extra hostname to scrub (repeatable)"
    )
    parser.add_argument(
        "--home", action="append", default=[], help="home dir of the machine that ran the job"
    )
    parser.add_argument(
        "--user", action="append", default=[], help="user name of the machine that ran the job"
    )
    parser.set_defaults(run=run)


def started_at(trial: Trial) -> datetime | None:
    """The trial's `started_at` (result.json) as a time with a zone; None when there is none."""
    try:
        value = json.loads((trial.dir / "result.json").read_text()).get("started_at")
        started = datetime.fromisoformat(value) if isinstance(value, str) else None
    except (OSError, ValueError, AttributeError):
        return None
    return started if started is not None and started.utcoffset() is not None else None


def attempts(trials: list[Trial]) -> tuple[list[list[Trial]], int]:
    """The trials of attempt 1, 2, 3 (each sorted by task) and how many infrastructure-error
    trials were left out. Raises ExportError (counts only) unless every task has exactly 3 valid
    trials, each with a start time."""
    valid = [t for t in trials if not is_infra_error(t)]
    infra = len(trials) - len(valid)
    starts = {t.dir: started_at(t) for t in valid}
    if unknown := sum(1 for s in starts.values() if s is None):
        raise ExportError(
            f"{unknown} valid trial(s) have no started_at with a time zone in result.json"
        )
    tasks: dict[str, list[Trial]] = defaultdict(list)
    for trial in valid:
        tasks[trial.task].append(trial)
    fewer = sum(1 for ts in tasks.values() if len(ts) < TRIALS_PER_TASK)
    more = sum(1 for ts in tasks.values() if len(ts) > TRIALS_PER_TASK)
    if fewer or more:
        raise ExportError(
            f"{fewer} task(s) have fewer and {more} more than {TRIALS_PER_TASK} valid trials "
            f"({infra} infrastructure-error trial(s) left out); rerun them first"
        )
    if foreign := sum(1 for task in tasks if not task.startswith(TASK_PREFIX)):
        raise ExportError(f"{foreign} task(s) are no LiveSQLBench task ({TASK_PREFIX}<id>)")
    ordered = {
        task: sorted(ts, key=lambda t: (starts[t.dir], t.name)) for task, ts in tasks.items()
    }
    return [[ordered[task][i] for task in sorted(ordered)] for i in range(TRIALS_PER_TASK)], infra


def cost(trial: Trial) -> Decimal:
    """The trial's listed cost: `listed` of each of its event files (evals.spend), summed."""
    return sum((file_spend(path).listed for path in event_files(trial)), Decimal(0))


def trajectory_cost(agent_trajectory: Any) -> float | None:
    """The trajectory's `final_metrics.total_cost_usd`; None when there is no such number."""
    metrics = agent_trajectory.get("final_metrics") if isinstance(agent_trajectory, dict) else None
    total = metrics.get("total_cost_usd") if isinstance(metrics, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return float(total) if isinstance(total, int | float) and not isinstance(total, bool) else None  # pyright: ignore[reportUnknownArgumentType]


def trajectory(trial: Trial) -> Any:
    """The trial's ATIF trajectory (`agent/trajectory.json`) as a JSON value; None when it is
    missing or not JSON."""
    try:
        return json.loads((trial.dir / "agent" / "trajectory.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def row(trial: Trial, counts: Counter[str]) -> dict[str, Any]:
    state, sqls = read_prediction(trial.dir / "agent" / "pred.json")
    if state != "ok":
        counts[f"pred_{state}"] += 1
    agent_trajectory = trajectory(trial)
    if agent_trajectory is None:
        counts["no_trajectory"] += 1
    try:
        usd = cost(trial)
    except (SpendUnknown, OSError, ValueError):  # ValueError: an undecodable file
        counts["cost_unknown"] += 1
        usd = Decimal(0)
    total = trajectory_cost(agent_trajectory)
    # `not <=`: a NaN total compares false either way and must fail.
    if total is None or not abs(float(usd) - total) <= COST_TOLERANCE:
        counts["cost_mismatch"] += 1
    return {
        "instance_id": trial.task.removeprefix(TASK_PREFIX),
        "pred_sqls": sqls,
        "agent_trajectory": agent_trajectory,
        "cost": float(usd),
    }


def check_scrubbed(path: Path, expected: list[dict[str, Any]]) -> int:
    """How many lines of the scrubbed file differ from the source in `instance_id` or
    `pred_sqls` (a line that no longer parses counts too)."""
    # Only "\n" ends a JSONL line; splitlines() would also split at U+2028 inside a string.
    lines = [line for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]
    differ = abs(len(lines) - len(expected))
    for line, want in zip(lines, expected, strict=False):
        try:
            got = json.loads(line)
        except ValueError:
            differ += 1
            continue
        keys = ("instance_id", "pred_sqls")
        if not isinstance(got, dict) or any(got.get(k) != want[k] for k in keys):  # pyright: ignore[reportUnknownMemberType]
            differ += 1
    return differ


def run_scrub(stage: Path, args: argparse.Namespace) -> None:
    """`evals scrub` on the staging dir; its output names files and lines, so only its counts line
    is printed, and on failure the number of problems."""
    out, err = io.StringIO(), io.StringIO()
    scrub_args = argparse.Namespace(
        dir=stage, hostname=args.hostname, home=args.home, user=args.user
    )
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = scrub.run(scrub_args)
    for line in out.getvalue().splitlines():
        if line.startswith("scrub: changed"):
            # The counts only: "scrub: changed N file(s) of M; redactions: key=… …".
            print(line)
    if code != 0:
        problems = sum(1 for line in err.getvalue().splitlines() if line.startswith("  "))
        raise ExportError(f"scrub found {problems} problem(s) it cannot clean")


def credential_count(paths: list[Path]) -> int:
    """How often the write credential occurs in the files (as livesqlbench_server
    `count_credential`, without its exit when the variable is not set)."""
    needle = os.environ.get(CREDENTIAL_ENV, "").encode()
    return sum(p.read_bytes().count(needle) for p in paths) if needle else 0


def gzip_file(src: Path, dst: Path) -> None:
    # No name and mtime 0 in the header: the same export gives the same bytes.
    with (
        src.open("rb") as f_in,
        dst.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as f_out,
    ):
        shutil.copyfileobj(f_in, f_out)


def check_audit(trajectories: list[Any]) -> None:
    """`evals.audit` on the rows' trajectories, before anything is written: any hit (external
    network use, a protected answer field) fails the export. Counts only."""
    summary = audit.summarize(trajectories)
    line = (
        f"trajectory audit: {summary.hit_trials} of {summary.trials} trial(s) hit "
        f"(tool call {summary.call_trials}, observation {summary.observation_trials}); "
        f"by rule: {summary.rules()}"
    )
    if summary.hit_trials:
        raise ExportError(line)
    if summary.unreadable:
        # A trajectory not scanned is no clean one.
        raise ExportError(f"trajectory audit: {summary.unreadable} trial(s) cannot be scanned")
    print(line)


def write_attempts(
    groups: list[list[Trial]], stage: Path, args: argparse.Namespace, counts: Counter[str]
) -> None:
    """Write, scrub, check and compress every attempt's file in `stage`; only the `.jsonl.gz`
    files are left there."""
    rows = [[row(t, counts) for t in group] for group in groups]
    if counts["cost_unknown"]:
        raise ExportError(f"{counts['cost_unknown']} trial(s) have an unreadable event file")
    if counts["cost_mismatch"]:
        raise ExportError(
            f"{counts['cost_mismatch']} trial(s) have a cost unequal to their trajectory's "
            f"total_cost_usd (or none), tolerance {COST_TOLERANCE:g}"
        )
    check_audit([r["agent_trajectory"] for group in rows for r in group])
    expected: dict[Path, list[dict[str, Any]]] = {}
    for i, group_rows in enumerate(rows, start=1):
        path = stage / f"{FILE_STEM}-{i}.jsonl"
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in group_rows)
        path.write_text(text, encoding="utf-8")
        expected[path] = group_rows
    run_scrub(stage, args)
    for path, rows in expected.items():
        if differ := check_scrubbed(path, rows):
            raise ExportError(
                f"{path.name}: scrub changed pred_sqls or instance_id in {differ} line(s); "
                "the submission would not be the agent's"
            )
    if os.environ.get(CREDENTIAL_ENV):
        if found := credential_count(list(expected)):
            raise ExportError(f"the write credential occurs {found} time(s) in the export")
    else:
        print(SKIPPED_CREDENTIAL)
    for path in expected:
        packed = path.with_name(path.name + ".gz")
        gzip_file(path, packed)
        size, packed_size = path.stat().st_size, packed.stat().st_size
        path.unlink()
        print(f"{packed.name}: {len(expected[path])} line(s), {size} bytes, gzip {packed_size}")


def accuracy(trials: list[Trial]) -> float | None:
    return 100 * sum(1 for t in trials if is_success(t.reward)) / len(trials) if trials else None


def scores(groups: list[list[Trial]]) -> list[str]:
    """Each attempt's query, management and total accuracy, then their mean and spread; `未判分`
    with a count when any trial has no gold answer (its 0 is no score, so nothing is compared)."""
    flat = [t for group in groups for t in group]
    if no_gold := sum(1 for t in flat if no_gold_answer(t)):
        return [f"scores: {NOT_SCORED} {no_gold} of {len(flat)} trial(s) (no gold answer)"]
    categories = [(t, *trial_category(t)) for t in flat]
    from_id = sum(1 for _, _, said in categories if not said)
    category = {t.dir: c for t, c, _ in categories}
    parts = (("query", QUERY), ("management", MANAGEMENT), ("total", None))
    table: dict[str, list[float | None]] = {label: [] for label, _ in parts}
    lines = [f"categories: {from_id} trial(s) by the task id's _M_ (no diagnostics category)"]
    for i, group in enumerate(groups, start=1):
        cells: list[str] = []
        for label, wanted in parts:
            part = [t for t in group if wanted is None or category[t.dir] == wanted]
            value = accuracy(part)
            table[label].append(value)
            shown = "n/a" if value is None else f"{value:.1f}%"
            cells.append(f"{label} {shown} ({len(part)})")
        lines.append(f"attempt {i}: " + ", ".join(cells))
    cells = []
    for label, _ in parts:
        values = [v for v in table[label] if v is not None]
        if len(values) == len(groups):
            sd = statistics.stdev(values) if len(values) > 1 else 0.0
            cells.append(
                f"{label} {statistics.mean(values):.1f}% sd {sd:.1f} "
                f"(min {min(values):.1f}, max {max(values):.1f})"
            )
        else:
            cells.append(f"{label} n/a")
    lines.append("mean of attempts: " + ", ".join(cells))
    return lines


def run(args: argparse.Namespace) -> int:
    job: Path = args.job
    out: Path = args.out
    if not os.environ.get(CREDENTIAL_ENV) and not args.no_credential_check:
        print(
            f"lsb-submission: ${CREDENTIAL_ENV} is not set; load livesqlbench.env, or give "
            "--no-credential-check on a machine without it",
            file=sys.stderr,
        )
        return 2
    if out.exists():
        print("lsb-submission: --out exists; give a new directory", file=sys.stderr)
        return 2
    try:
        trials = load_trials(job)
    except (OSError, ValueError, KeyError, TypeError):
        print("lsb-submission: cannot read the job's trial results", file=sys.stderr)
        return 2
    counts: Counter[str] = Counter()
    try:
        groups, infra = attempts(trials)
    except ExportError as e:
        print(f"lsb-submission: {e}", file=sys.stderr)
        return 1
    n_tasks = len(groups[0])
    print(
        f"lsb-submission: {n_tasks} task(s) x {TRIALS_PER_TASK} attempt(s); "
        f"{infra} infrastructure-error trial(s) left out"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{out.name}.partial-", dir=out.parent))
    try:
        write_attempts(groups, stage, args, counts)
        stage.rename(out)
    except ExportError as e:
        print(f"lsb-submission: {e}; nothing written", file=sys.stderr)
        return 1
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    print(
        "pred.json: "
        f"missing {counts['pred_missing']}, repaired {counts['pred_repaired']}, "
        f"unparsable {counts['pred_unparsable']} (pred_sqls []); "
        f"no trajectory {counts['no_trajectory']} (agent_trajectory null)"
    )
    for line in scores(groups):
        print(line)
    print(f"lsb-submission: -> {out}")
    return 0
