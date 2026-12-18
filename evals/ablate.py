"""`ablate`: the ablation table in one command (ADR-0004, plan §7).

Each run config is one Harbor job on one split of the manifest, k trials per task: by default
the holdout, always whole; with `--split dev`, the dev set or the `--task`s chosen from it:

    OUT/jobs/<config>/        the Harbor job (resumed when it exists)
    OUT/dropped/<config>/     result.json and event files of trials a resume deleted, kept for the
                              spend guard and `evals accept`
    OUT/logs/<config>.log     Harbor's output; OUT/logs/guards.log the spend guard's and scrub's
    OUT/request.json          the model (dev: also the split and tasks; any --agent-kwarg) the
                              first invocation asked for; another request is refused
    OUT/records/<UTC time>.json  new on every invocation check_record lets through: start
                              time, benchmark commit, machine
    OUT/smoke/<UTC time>/<config>/  the preflight's smoke job, one dev task once
    OUT/readiness/<UTC time>.json   the preflight's readiness checks, warnings and resources
    OUT/reports/<UTC time>/   new on every invocation:
        <config>/report.json  `evals report` (holdout: aggregates only)
        ablation.json, ablation.md
        tasks.json            dev only: the tasks run, the manifest the reports read
        diverge/<config>/     dev only: `evals diverge` of the config against full

Before each job the spend guard (`evals spend` on OUT) stops the batch at 80% of --budget, counting
billed spend (evals.spend); a job runs to its end once started, so the overshoot is at most one
job. Before the first job that runs
comes the preflight (ADR-0008): the model account's balance must cover what is left of --budget
(evals.balance); readiness (evals.readiness) checks the trial limit against the agent's self-stop
margin, and Docker's memory and the free disk of its data root (when that is on this host; not
under Colima) against the trials run at once; the wheel cache
is filled for the platforms of the tasks' images (evals.wheels;
with a full cache no network); each config runs the manifest's first dev task once, which must
end with a reward, no error and versioned events, and scrub must check its files (--skip-smoke
leaves this out when resuming). Any failure stops the batch before a job. A passed smoke trial's
efficiency findings (a deadline stop, a tool timeout, a full verifier redispatch, input mostly
missing the prompt cache) are readiness warnings: they do not stop the batch, and the table
states them under "Readiness" next to the scores, which are the trials' own. While a job runs, its
new trials are watched: a usage limit or config error, or --fail-fast infrastructure errors in a
row, stop Harbor and the batch. A finished job is not rerun; an interrupted one, or one with
infrastructure errors, is resumed with `harbor job resume`, which deletes the errored trials and
the interrupted ones (no result.json) and runs what is missing (plan §7: infrastructure errors are
rerun, never scored; a LiveSQLBench trial whose verifier failed itself is one, deleted by ablate
itself since Harbor's `-f` filters by exception type alone); the event files of both are first
moved to OUT/dropped/, so their spend still counts, once. A logical failure (a wrong answer, the
agent out of time) is a result: its job is complete and is not rerun. An existing job is reused
only from a clean checkout at the commit and Skill version its trials recorded, on the clean
benchmark commit and the machine of OUT's last run record, and under the --model OUT was first run
with (the recorded model names need not match Harbor's -m, so the request itself is compared), and
the table needs one commit and one model across its configs. A config error (the model's key, name
or parameters) stops the batch for a human: Harbor does not retry it and a report would score it as
a real 0. So does a usage limit (the account ran out), but its trials are infrastructure errors,
rerun once the account is topped up.
Once every job is complete, `evals scrub` cleans this table's jobs in place, `evals report` writes
each config's report and `evals compare --manifest --split <split>` gives each layer's
contribution: the reference (`--reference`, default full) minus the config without the layer, in
accuracy points, with a paired bootstrap 95% interval. Per-task holdout results are never printed
or written (ADR-0004); the guards' and Harbor's own output, which name tasks, go to logs.

Run from the repo root with the DATA_AGENT_* variables set, as for `harbor run`:

    uv run python -m evals ablate --tasks-dir <data-eng-bench>/tasks \
        --manifest evals/manifest.json --out runs/ablation --budget 300 --n-concurrent 2

plan §7's cuts: `--trials 2`, or `--config` repeated to drop configs (the reference is always
needed).

`--benchmark livesqlbench` runs LiveSQLBench's tasks (evals.livesqlbench; `--tasks-dir` is the
generated tasks, `da-remote benchmarks` writes them) with its own job config: the split is the
manifest's tasks of that benchmark (`evals.report.benchmark_tasks`), the smoke task its first dev
task, and the reports and comparisons cover its tasks only. Its 2x2 (.scratch/livesqlbench/spec.md
"运行") takes `--reference no-verifiers`. A holdout run refuses tasks generated without the gold
answers (their 0 is no score), by count. Its tasks are no git clone, so the run record's
benchmark commit is a digest of the tasks directory's files.
On the dev set (ADR-0008: read the trajectories where configs differ), for example one task once:

    uv run python -m evals ablate --tasks-dir <data-eng-bench>/tasks \
        --manifest evals/manifest.json --out runs/dev-4 --budget 5 \
        --split dev --task dbt-fix-division-by-zero --trials 1 --config full

Exit 0 with the table; 1 when the spend guard stopped the batch; 2 on anything a human must look at
(a failed preflight, a config error or usage limit, a streak of infrastructure errors, a failed
Harbor run, infrastructure errors left, a scrub that could not check everything).
"""

import argparse
import functools
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from data_agent.agent import git_commit, skill_version
from data_agent.config import BASE_URL_ENV, MODEL_ENV, EffectiveConfig, load_effective_config
from data_agent.run_config import (
    LAYER_NAMES,
    PROFILES_DIR,
    REPO_ROOT,
    load_config,
    profile_config,
    profile_files,
)
from evals import balance, readiness, wheels
from evals.harbor import Trial, event_files, events_in, load_trials
from evals.livesqlbench import BENCHMARK as LSB_BENCHMARK
from evals.livesqlbench import has_gold_answer
from evals.process import timing_markdown
from evals.report import (
    BENCHMARKS,
    DEFAULT_BENCHMARK,
    TRIALS_PER_TASK,
    benchmark_tasks,
    check_complete,
    check_dev_list,
    is_infra_error,
    of_benchmark,
    split_trials,
    verifier_failed,
)
from evals.selection import selection_markdown, selection_row
from evals.spend import SpendUnknown, file_spend
from evals.walk import walk_files

# Run order: the reference first, and full-old-skill last, the first config plan §7 drops.
CONFIGS = ("full", "baseline", "no-skill", "no-verifiers", "no-context", "full-old-skill")
REFERENCE = "full"
# What the reference minus each config measures, per reference (`--reference`). full is
# data-eng-bench's; no-verifiers is LiveSQLBench's 2x2 of Skill and context tools
# (.scratch/livesqlbench/spec.md "运行", U1), where full acts as no-verifiers does on a query task.
LAYERS = {
    "baseline": "all layers",
    "no-skill": "Skill",
    "no-verifiers": "verifier subagents",
    "no-context": "context strategy",
    "full-old-skill": "failure-attribution loop (new vs old Skills)",
}
REFERENCE_LAYERS = {
    REFERENCE: LAYERS,
    "no-verifiers": {
        "baseline": "both layers (Skill and context tools)",
        "no-context": "context tools",
        "no-skill": "Skill",
    },
}
# Harbor does not retry these and a report scores them 0 like an agent failure (ticket 10's known
# limitation), though they mean the model settings are wrong: stop for a human instead.
CONFIG_ERRORS = frozenset(
    {"AgentAuthenticationError", "ModelNotFoundError", "UnsupportedModelParametersError"}
)
# A run of this many infrastructure errors in a row stops the batch (--fail-fast). Harbor already
# retried each one's transient API errors 3 times (the job config's retry), so each is a trial
# that failed 4 times; with 2-4 trials at a time, 5 in a row is more than one full round of
# concurrent trials failing: a broken setup (Docker, network, the API) rather than noise, caught
# after a few trials instead of hours.
FAIL_FAST = 5
POLL_SECONDS = 10.0
STOP_GRACE_SECONDS = 300.0
# The model account ran out (evals.report counts it as infrastructure, rerun and never scored):
# every later trial would fail the same way, so stop for a human too.
ACCOUNT_ERRORS = frozenset({"ApiUsageLimitError"})
JOB_CONFIG = REPO_ROOT / "evals" / "configs" / "data-eng-bench-duckdb.data-agent.yaml"
JOB_CONFIGS = {
    DEFAULT_BENCHMARK: JOB_CONFIG,
    LSB_BENCHMARK: REPO_ROOT / "evals" / "configs" / "livesqlbench.data-agent.yaml",
}
# data-eng-bench's network isolation (ticket 186): a run-level compose overlay, since the upstream
# tasks' network is public and Harbor's `--allow-agent-host` does not apply to them. Compose
# fills its variables from the `harbor` process's environment (`deb_egress_env`).
DEB_EGRESS_OVERLAY = REPO_ROOT / "evals" / "configs" / "data-eng-bench-egress.compose.yaml"
DEB_EGRESS_SIDECAR = "da-egress"
MODEL_HOST_ENV = "DA_MODEL_HOST"
SIDECAR_CONTEXT_ENV = "DA_EGRESS_SIDECAR_CONTEXT"
DEB_EGRESS_ENV = (MODEL_HOST_ENV, SIDECAR_CONTEXT_ENV)
DEFAULT_MODEL = "the job config's default"
# The machine's human-given label for the run record (`da-remote start` sets its host alias);
# never a hostname or address, which scrub would remove (plan §7).
MACHINE_ENV = "DATA_AGENT_MACHINE"
# The manifest a request leaves unnamed (ticket 167): OUTs from before stay reusable.
REPO_MANIFEST_PATH = "evals/manifest.json"


type StopWhen = Callable[[], str | None]


class Stop(Exception):
    """The batch stops here; `code` is the exit code."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def agent_kwarg(value: str) -> str:
    """A `--agent-kwarg` as given, once it is `KEY=VALUE` with a key other than run_config: each
    job's run config is its `--config`, which a kwarg must not override (ticket 54)."""
    key, sep, _ = value.partition("=")
    if not sep or not key.strip():
        raise argparse.ArgumentTypeError(f"expected KEY=VALUE, got {value!r}")
    if key.strip() == "run_config":
        raise argparse.ArgumentTypeError("--config sets run_config; an agent kwarg cannot")
    if key.strip() == "layers":
        raise argparse.ArgumentTypeError("--layer sets layers; an agent kwarg cannot")
    return value


def check_layers(values: list[Path], configs: list[str], benchmark: str) -> list[str]:
    """The `--layer` files as Harbor's `layers` kwarg names them: their paths from
    `PROFILES_DIR`, in the order given (ticket 167). Each is a `.toml` file under it whose name
    is no ablation's (`LAYER_NAMES`) and no other `--layer`'s: a layered run's `version` event is
    named after its last file. A `--layer` that sets `[skills].dirs` cannot go with a config
    whose layer file does (`full-old-skill`): the later directory would silently replace the
    other. ValueError naming the file otherwise."""
    profiles = PROFILES_DIR.resolve()
    found: list[str] = []
    stems: set[str] = set()
    for value in values:
        path = value.resolve()
        if not path.is_relative_to(profiles):
            raise ValueError(f"--layer {value}: not under {PROFILES_DIR}")
        if path.suffix != ".toml" or not path.is_file():
            raise ValueError(f"--layer {value}: no .toml file")
        if path.stem in LAYER_NAMES or path.stem in stems:
            raise ValueError(
                f"--layer {value}: its name {path.stem!r} is already a config's or another "
                "--layer's, and a layered run is named after its last file"
            )
        stems.add(path.stem)
        found.append(path.relative_to(profiles).as_posix())
    with_dirs = [item for item in found if sets_skill_dirs(PROFILES_DIR / item)]
    clashing = [c for c in configs if sets_skill_dirs(profile_files(benchmark, c)[1])]
    if with_dirs and clashing:
        raise ValueError(
            f"--layer {with_dirs[0]} sets [skills].dirs, as --config {clashing[0]}'s layer file "
            "does; run them in separate calls"
        )
    return found


def sets_skill_dirs(path: Path) -> bool:
    """Whether a config file sets a non-empty `[skills].dirs`. ValueError when the file is no
    TOML."""
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    return bool((data.get("skills") or {}).get("dirs"))


def layered_config(
    benchmark: str, config: str, layers: list[str] | tuple[str, ...]
) -> EffectiveConfig:
    """The effective config of the benchmark's base config, the config's layer file and the
    `layers` (paths from PROFILES_DIR) in that order, read as `run_config.profile_config` reads
    the first two."""
    if not layers:
        return profile_config(benchmark, config)
    files = [*profile_files(benchmark, config), *(PROFILES_DIR / item for item in layers)]
    return load_effective_config(files, {}, {})


def manifest_label(manifest: Path) -> str:
    """The manifest as a request and a run record name it: its path from the repo root (as
    `da-remote pull` finds it in the server checkout), else the absolute path."""
    path = manifest.resolve()
    return path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else str(path)


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    parser = commands.add_parser("ablate", help="run the configs on a split, write the table")
    parser.add_argument(
        "--tasks-dir",
        type=Path,
        required=True,
        help="data-eng-bench tasks/, or LiveSQLBench's generated tasks",
    )
    parser.add_argument(
        "--benchmark",
        choices=BENCHMARKS,
        default=DEFAULT_BENCHMARK,
        help="whose tasks of the split run, with its job config (default data-eng-bench)",
    )
    parser.add_argument(
        "--reference",
        choices=tuple(REFERENCE_LAYERS),
        default=REFERENCE,
        help=f"the config each other one is compared with; --config must include it "
        f"(default {REFERENCE})",
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--budget", required=True, help="stop before a job at 80%% of this (USD)")
    parser.add_argument(
        "--config", action="append", choices=CONFIGS, help="repeatable; default all six"
    )
    parser.add_argument(
        "--layer",
        action="append",
        default=[],
        type=Path,
        metavar="FILE",
        help="repeatable: a config file under evals/profiles/, merged after each --config's layer "
        "file, in the order given (e.g. evals/profiles/layers/lsb/sources.toml)",
    )
    parser.add_argument("--trials", type=int, default=TRIALS_PER_TASK, help="trials per task")
    parser.add_argument("--n-concurrent", type=int, help="Harbor's concurrent trials")
    parser.add_argument("--model", help="Harbor's model name (default: the job config's)")
    parser.add_argument("--split", choices=("holdout", "dev"), default="holdout")
    parser.add_argument(
        "--task", action="append", help="with --split dev, repeatable: run only these dev tasks"
    )
    parser.add_argument(
        "--fail-fast",
        type=int,
        default=FAIL_FAST,
        metavar="N",
        help=f"stop the batch after N infrastructure errors in a row (default {FAIL_FAST})",
    )
    parser.add_argument(
        "--agent-kwarg",
        action="append",
        default=[],
        type=agent_kwarg,
        metavar="KEY=VALUE",
        help="repeatable: passed to Harbor as `--ak KEY=VALUE` (e.g. agent_timeout_sec=1500); "
        "run_config comes from --config",
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="with DATA_AGENT_LANGFUSE_* set: export each task's first trial to Langfuse, at the "
        "tier of its split in evals/manifest.json (Harbor's `--ak trace=true`)",
    )
    parser.add_argument(
        "--skip-smoke",
        action="store_true",
        help="no preflight smoke run (resuming a batch whose smoke passed)",
    )
    parser.set_defaults(run=run)


def run_harbor(args: list[str], log: Path, stop_when: StopWhen) -> tuple[int, str | None]:
    """Harbor from this environment, its output appended to `log`; the repo root on the import
    path, where Harbor finds the agent (evals.harbor_agent). Stopped early when `stop_when`
    gives a reason (run_watched)."""
    path = os.environ.get("PYTHONPATH")
    env = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, [str(REPO_ROOT), path]))}
    harbor = Path(sys.executable).with_name("harbor")
    return run_watched([str(harbor), *args], log, env, stop_when)


def run_watched(
    command: list[str],
    log: Path,
    env: dict[str, str],
    stop_when: StopWhen,
    interval: float = POLL_SECONDS,
    grace: float = STOP_GRACE_SECONDS,
) -> tuple[int, str | None]:
    """Run `command`, its output appended to `log`, asking `stop_when` every `interval` seconds;
    on a reason, stop it and return its exit code with that reason. Harbor's own stop is SIGTERM,
    which it turns into KeyboardInterrupt to cancel its trials and clean up their containers; only
    a process that ignores it for `grace` seconds is killed. Both go to the child started here."""
    with log.open("a") as f:
        proc = subprocess.Popen(command, stdout=f, stderr=subprocess.STDOUT, env=env)
        while True:
            try:
                return proc.wait(timeout=interval), None
            except subprocess.TimeoutExpired:
                pass
            if reason := stop_when():
                proc.terminate()
                try:
                    return proc.wait(timeout=grace), reason
                except subprocess.TimeoutExpired:
                    proc.kill()
                    return proc.wait(), reason


def evals_cli(argv: list[str]) -> tuple[int, str, str]:
    """An `evals` command in this process: its exit code, stdout and stderr."""
    from evals.__main__ import main  # __main__ imports this module

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = main(argv)
        except SystemExit as exc:  # argparse
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


def _log(path: Path, *texts: str) -> None:
    with path.open("a") as f:
        f.write("".join(texts))


def problem(trials: list[Trial], tasks: list[str], split: str, trials_per_task: int) -> str | None:
    """Why the job is not ready to score, in counts only; None when it is."""
    try:
        check_complete(split_trials(trials, {split: tasks}, split, "this"), split, trials_per_task)
    except ValueError as exc:
        return str(exc)
    return None


def check_config_errors(config: str, job: Path, trials: list[Trial]) -> None:
    found = sorted({t.exception_type for t in trials if t.exception_type in CONFIG_ERRORS})
    if found:
        count = sum(1 for t in trials if t.exception_type in CONFIG_ERRORS)
        raise Stop(
            f"{count} trial(s) of the {config} job failed with {', '.join(found)}: the model "
            "settings are wrong, not the agent. Stop and ask a human; once the settings are fixed, "
            f"remove {job} and rerun"
        )


def check_account_errors(config: str, trials: list[Trial]) -> None:
    """A trial that hit the account's usage limit stops the batch; unlike a config error the job
    is kept: those trials are infrastructure errors, rerun when the same --out runs again."""
    count = sum(1 for t in trials if t.exception_type in ACCOUNT_ERRORS)
    if count:
        raise Stop(
            f"{count} trial(s) of the {config} job failed with {', '.join(sorted(ACCOUNT_ERRORS))}"
            ": the model account's usage limit or balance ran out, not the agent. Stop and ask a "
            "human; once the account is topped up, rerun with the same --out to redo them"
        )


def finished_at(trial: Trial) -> str:
    return str(json.loads((trial.dir / "result.json").read_text()).get("finished_at") or "")


def stop_reason(config: str, job: Path, before: set[str], streak: int) -> str | None:
    """Why the running job must stop now, from the trials it finished since it started (not in
    `before`); None to let it run. Counts only, so no holdout task is named."""
    try:
        trials = [t for t in load_trials(job) if t.dir.name not in before]
        trials.sort(key=lambda t: (finished_at(t), t.dir.name))
    except (OSError, ValueError):  # no trial yet, or a result.json being written
        return None
    try:
        check_config_errors(config, job, trials)
        check_account_errors(config, trials)
    except Stop as exc:
        return str(exc)
    row: list[Trial] = []
    for trial in trials:
        row = [*row, trial] if is_infra_error(trial) else []
        if len(row) >= streak:
            kinds = ", ".join(sorted({str(t.exception_type) for t in row}))
            return (
                f"{len(row)} infrastructure errors in a row in the {config} job ({kinds}): the "
                "setup (Docker, network, the model API) is broken, not the agent. Stop and ask a "
                "human; once it is fixed, rerun with the same --out to redo them"
            )
    return None


def conditions(
    config: str, *, benchmark: str = DEFAULT_BENCHMARK, layers: list[str] | tuple[str, ...] = ()
) -> dict[str, str]:
    """What this checkout would run the config with, as its trials' version headers record it:
    the benchmark's base config, the config's layer file and the `--layer` files (`layers`, paths
    from evals/profiles), whose Skill directory (`layers/lsb/skill.toml`'s) is the run's."""
    run_config = load_config(layered_config(benchmark, config, layers))
    return {
        "git_commit": git_commit(),
        "skill_version": skill_version(run_config.skills_dir) if run_config.skill else "none",
    }


def check_conditions(
    config: str,
    job: Path,
    trials: list[Trial],
    *,
    benchmark: str = DEFAULT_BENCHMARK,
    layers: list[str] | tuple[str, ...] = (),
) -> None:
    """A job is reused (skipped or resumed) only under the code and Skills it was made with."""
    now = conditions(config, benchmark=benchmark, layers=layers)
    if now["git_commit"].endswith("-dirty"):
        raise Stop(
            f"this checkout has uncommitted changes, so it cannot be matched to the existing "
            f"{config} job; commit them, or use another --out"
        )
    # Infrastructure errors are dropped by the resume; one may end before the agent writes events.
    kept = [t for t in trials if not is_infra_error(t)]
    unversioned = sum(1 for t in kept if not has_versions(t))
    if unversioned:
        raise Stop(
            f"{unversioned} trial(s) of the {config} job have no recorded git_commit or "
            "skill_version in their event files' version headers, so they cannot be matched to "
            "this checkout; use another --out"
        )
    found = versions(trials)
    changed = [
        f"{key} {found[key]} there, {value!r} now"
        for key, value in now.items()
        if found[key] and found[key] != [value]
    ]
    if changed:
        raise Stop(
            f"the {config} job was run under other conditions ({'; '.join(changed)}); "
            "use another --out"
        )


def check_request(
    out: Path,
    model: str | None,
    split: str,
    tasks: list[str],
    agent_kwargs: list[str],
    benchmark: str = DEFAULT_BENCHMARK,
    config_sha256: str | None = None,
    layers: list[str] | tuple[str, ...] = (),
    manifest: str = REPO_MANIFEST_PATH,
) -> None:
    """OUT holds one request: finished jobs are reused, so another --model would otherwise get
    the table of the model OUT was first run with, and other tasks would meet jobs that never
    cover them. A holdout request records the model only, since the holdout is always run whole.
    The `--agent-kwarg`s are part of it when there are any (ticket 54: another timeout is
    another run), so an OUT written before them stays reusable. So is another benchmark than
    data-eng-bench, whose holdout request would otherwise match data-eng-bench's.
    `config_sha256`, the evaluation's config files' hash (`configs_sha256`; spec Q6), is part
    of it too: another hash on the same OUT is refused. An OUT whose request was written before
    the hash (ticket 146) stays reusable, as for the kwargs: its runs had the same parameters
    (the migration's snapshot guard), and the hash is recorded from then on. The `--layer`s
    (their contents are in the hash) and a manifest other than evals/manifest.json
    (`manifest_label`) are part of it when given (ticket 167), so an OUT from before stays
    reusable."""
    path = out / "request.json"
    now: dict[str, Any] = {"model": model or DEFAULT_MODEL}
    if split != "holdout":
        now |= {"split": split, "tasks": tasks}
    if agent_kwargs:
        now |= {"agent_kwargs": agent_kwargs}
    if benchmark != DEFAULT_BENCHMARK:
        now |= {"benchmark": benchmark}
    if config_sha256 is not None:
        now |= {"config_sha256": config_sha256}
    if layers:
        now |= {"layers": list(layers)}
    if manifest != REPO_MANIFEST_PATH:
        now |= {"manifest": manifest}
    if not path.is_file():
        path.write_text(json.dumps(now) + "\n")
        return
    try:
        before = json.loads(path.read_text())
    except ValueError as exc:
        raise Stop(f"cannot read {path}: {exc}; use another --out") from exc
    if (
        isinstance(before, dict)
        and "config_sha256" not in before
        and config_sha256 is not None
        and {**before, "config_sha256": config_sha256} == now
    ):
        path.write_text(json.dumps(now) + "\n")
        return
    if before != now:
        raise Stop(f"{out} was run for {before}, this call asks for {now}; use another --out")


def configs_sha256(benchmark: str, layers: list[str] | tuple[str, ...] = ()) -> str:
    """The hash of every config an OUT of `benchmark` may run: sha256 over each ablation's name
    and its effective config's sha256 (the base config and its layer file, read on this host;
    `run_config.profile_config`). One hash for the OUT, whichever `--config`s a call runs, so a
    call for fewer configs reuses it; an edit to the base config or any layer file refuses it.
    Not the trials' `config` event sha256, which folds in the trial's own environment
    (`DATA_AGENT_BASE_URL`) and command line. With `--layer`s (`layers`, ticket 167), each one's
    path and contents in order too; without, the hash is as before."""
    digest = hashlib.sha256()
    for name in LAYER_NAMES:
        digest.update(f"{name}\0{profile_config(benchmark, name).sha256}\n".encode())
    for item in layers:
        contents = hashlib.sha256((PROFILES_DIR / item).read_bytes()).hexdigest()
        digest.update(f"layer\0{item}\0{contents}\n".encode())
    return digest.hexdigest()


def guard_spend(out: Path, budget: str) -> None:
    """Spend under OUT: the jobs plus the event files of trials a resume dropped."""
    code, printed, err = evals_cli(["spend", str(out), "--budget", budget])
    _log(out / "logs" / "guards.log", printed, err)
    if code == 1:
        raise Stop(err.strip(), code=1)
    if code != 0:
        raise Stop(f"the spend guard cannot total the spend; see {out / 'logs' / 'guards.log'}")
    print(printed.strip(), flush=True)


def interrupted(job: Path) -> list[Path]:
    """The job's trial directories without a result.json: a trial Harbor was stopped in before it
    wrote its result. `harbor job resume` deletes every one of them and runs the attempt again
    (harbor/job.py `_maybe_init_existing_job`), the agent's event file with it."""
    return sorted(p for p in job.iterdir() if p.is_dir() and not (p / "result.json").is_file())


def keep_spend(out: Path, config: str, trial_dirs: list[Path]) -> None:
    """Move the event files of the trials a resume will delete to OUT/dropped/, where the spend
    guard still counts what they cost: moved, not copied, so a resume Harbor gives up on before
    deleting them leaves each counted once. Copy their result.json when they have one, which marks
    that the round had an infrastructure error even for a trial that broke before writing events
    (`evals accept`). An interrupted trial has no result.json; its directory is kept all the same,
    so `evals accept` also sees that the round lost a trial."""
    for trial_dir in trial_dirs:
        kept_dir = out / "dropped" / config / trial_dir.name
        kept_dir.mkdir(parents=True, exist_ok=True)
        if (trial_dir / "result.json").is_file():
            shutil.copyfile(trial_dir / "result.json", kept_dir / "result.json")
        for events in events_in(trial_dir):
            shutil.move(events, kept_dir / events.name)


def prefetch_wheels(tasks_dir: Path, tasks: list[str]) -> None:
    """Fill the wheel cache for the platforms of the tasks' containers (evals.wheels), so that no
    trial downloads the agent's dependencies within Harbor's agent setup limit."""
    try:
        images = {wheels.task_image(tasks_dir / task) for task in tasks}
    except (OSError, KeyError, ValueError, RuntimeError) as exc:
        raise Stop(f"cannot fill the wheel cache for the tasks' containers: {exc}") from exc
    fill_wheels(images)


def fill_wheels(images: set[str]) -> None:
    """Fill the wheel cache for the platforms of these images (evals.wheels)."""
    from evals.harbor_agent import build_artifacts  # imports Harbor

    try:
        _, requirements = build_artifacts()
        lines = wheels.fill(images, requirements, REPO_ROOT / "uv.lock")
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise Stop(f"cannot fill the wheel cache for the tasks' containers: {exc}") from exc
    for line in lines:
        print(f"wheels: {line}", flush=True)


def job_model(benchmark: str) -> str | None:
    """The first agent's `model_name` in the benchmark's job config, Harbor's model when no `-m`
    is given."""
    import yaml  # a Harbor dependency, as evals.board reads it

    config: dict[str, Any] = yaml.safe_load(JOB_CONFIGS[benchmark].read_text()) or {}
    agents: list[dict[str, Any]] = config.get("agents") or [{}]
    found = agents[0].get("model_name")
    return found if isinstance(found, str) else None


def model_host(
    benchmark: str,
    model: str | None,
    environ: Mapping[str, str],
    *,
    profiles: Path = PROFILES_DIR,
) -> str:
    """The hostname of the model API a trial of `benchmark` calls, the one host Harbor lets out of
    a LiveSQLBench task's network (`--allow-agent-host`, ticket 185). The trial's endpoint as the
    adapter folds it in (evals.lsb_single_shot_agent `ProfileModels.load`): `DATA_AGENT_BASE_URL`
    when `environ` sets it, else the base config's `[models.<main>].base_url`, the main model being
    Harbor's (`model`, else the job config's; its name after the provider, as Harbor parses it).
    Stop (exit 2) without a hostname: a run is never let out to the public network instead."""
    fold: dict[str, str] = {}
    if environ.get(BASE_URL_ENV):
        fold[BASE_URL_ENV] = environ[BASE_URL_ENV]
    if name := model or job_model(benchmark):
        fold[MODEL_ENV] = name.split("/", 1)[-1]
    path = profiles / f"{benchmark}.toml"
    try:
        config = load_effective_config([path], fold, {})
        models: dict[str, Any] = config.value("models") or {}
        url = (models.get(str(config.value("roles.main"))) or {}).get("base_url")
    except (OSError, ValueError) as exc:
        raise Stop(f"cannot read the model's endpoint from {path}: {exc}") from exc
    # The URL itself is not printed: it may carry a credential.
    host = urlsplit(url).hostname if isinstance(url, str) else None
    if not host:
        raise Stop(
            f"no model API hostname to let out of the tasks' network: set {BASE_URL_ENV}, or "
            f"the main model's base_url in {path}; without one no trial runs"
        )
    return host


def deb_egress_env(
    model: str | None, environ: Mapping[str, str], *, profiles: Path = PROFILES_DIR
) -> dict[str, str]:
    """The variables the data-eng-bench egress overlay (`DEB_EGRESS_OVERLAY`) reads: the model
    API's hostname (`model_host`, which stops with exit 2 without one) and Harbor's own
    egress-control sidecar build context."""
    from harbor.environments.docker import EGRESS_CONTROL_SIDECAR_CONTEXT_PATH

    return {
        MODEL_HOST_ENV: model_host(DEFAULT_BENCHMARK, model, environ, profiles=profiles),
        SIDECAR_CONTEXT_ENV: str(EGRESS_CONTROL_SIDECAR_CONTEXT_PATH),
    }


def isolate_deb(model: str | None) -> None:
    """Set `deb_egress_env` in this process's environment, which every `harbor` it starts
    inherits (`run_harbor`): the smoke, the job and a `harbor job resume`, whose config.json keeps
    the overlay but not the variables. Stops (exit 2) without a model API hostname."""
    os.environ.update(deb_egress_env(model, os.environ))


def harbor_run_args(
    args: argparse.Namespace,
    jobs: Path,
    config: str,
    tasks: list[str],
    trials: int,
    *,
    layers: list[str] | tuple[str, ...] = (),
) -> list[str]:
    """`harbor run` of the config on `tasks`, `trials` each, as job `jobs/<config>`, with the
    `--layer`s (`layers`, one JSON list: Harbor's `parse_kwargs`) and the `--agent-kwarg`s after
    its run config."""
    return [
        *("run", "--config", str(JOB_CONFIGS[args.benchmark]), "--path", str(args.tasks_dir)),
        *("-o", str(jobs), "--job-name", config, "-k", str(trials)),
        *("--ak", f"run_config={config}"),
        *(("--ak", f"layers={json.dumps(list(layers))}") if layers else ()),
        *(a for kwarg in args.agent_kwarg for a in ("--ak", kwarg)),
        *(("--ak", "trace=true") if args.trace else ()),
        *(("-m", args.model) if args.model else ()),
        *(a for task in tasks for a in ("-i", task)),
        # LiveSQLBench's tasks read the write credential from the host (`[verifier.env]`'s
        # `${LSB_PG_WRITE_PASSWORD}`); Harbor 0.24 asks before that (cli/jobs.py
        # `_confirm_host_env_access`) and aborts without a TTY, as under `da-remote start`. `-y`
        # also skips `--diff` and hub-sharing prompts, neither of which a run here uses.
        *(("-y",) if args.benchmark == LSB_BENCHMARK else ()),
        # The task's network lets out only this host (`[environment] network_mode = "no-network"`,
        # evals.livesqlbench; ticket 185). A `harbor job resume` keeps it: the job's config.json
        # holds it as each agent's `extra_allowed_hosts`.
        *(
            ("--allow-agent-host", model_host(args.benchmark, args.model, os.environ))
            if args.benchmark == LSB_BENCHMARK
            else ()
        ),
        # data-eng-bench's: the egress overlay, its variables set by `isolate_deb` (ticket 186).
        # Absolute, as Harbor keeps it in the job's config.json for a resume.
        *(
            ("--extra-docker-compose", str(DEB_EGRESS_OVERLAY))
            if args.benchmark == DEFAULT_BENCHMARK
            else ()
        ),
    ]


def spent(out: Path) -> Decimal:
    """What OUT's event files were billed so far, as the spend guard totals it."""
    found, unchecked = walk_files(out)
    if unchecked:
        raise Stop(f"cannot see every event file under {out}: {'; '.join(unchecked)}")
    try:
        return sum((file_spend(p).billed for p in found if p.suffix == ".jsonl"), Decimal(0))
    except (SpendUnknown, OSError, UnicodeDecodeError) as exc:
        raise Stop(f"cannot total the spend under {out}: {exc}") from exc


def check_balance(out: Path, budget: Decimal) -> None:
    """The model account can pay for what is left of the budget (ADR-0008 preflight)."""
    left = budget - spent(out)
    try:
        found = balance.read()
    except balance.BalanceUnknown as exc:
        raise Stop(f"cannot read the model account's balance ({exc}); no job starts") from exc
    if not found.available:
        raise Stop(
            f"the model account's balance ({found.describe()}) is not available for API calls; "
            "top it up, then rerun"
        )
    if found.usd < left:
        raise Stop(
            f"the model account's balance ({found.describe()}) is below the ${left:.2f} left of "
            "--budget; top it up or lower --budget, then rerun"
        )
    print(f"balance: {found.describe()}, covers the ${left:.2f} left of --budget", flush=True)


type RunArgs = Callable[[argparse.Namespace, Path, str, list[str], int], list[str]]


def smoke(
    args: argparse.Namespace,
    configs: list[str],
    task: str,
    stamp: str,
    run_args: RunArgs | None = None,
) -> list[dict[str, str]]:
    """Each config on one dev task, once, then scrub on its files: a broken config, key, image or
    scrub shows here, before the jobs spend hours (ADR-0008 preflight). Dev, not holdout, so the
    output may name the task. Returns the readiness warnings of the smoke trials, which pass.
    `run_args` builds the `harbor run` (default `harbor_run_args`: the local tasks dir)."""
    build = run_args or harbor_run_args
    jobs = args.out / "smoke" / stamp
    warnings: list[dict[str, str]] = []
    for config in configs:
        log = args.out / "logs" / f"smoke-{config}.log"
        print(f"smoke: {config} on {task} -> {log}", flush=True)
        code, _ = run_harbor(build(args, jobs, config, [task], 1), log, lambda: None)
        if code != 0:
            raise Stop(f"smoke run of {config}: harbor exited {code}, so no job starts; see {log}")
        try:
            (trial,) = load_trials(jobs / config)
        except ValueError as exc:
            raise Stop(f"smoke run of {config}: not one trial result ({exc}); see {log}") from exc
        check_account_errors(f"{config} smoke", [trial])
        failure = trial.exception_type or ("no reward" if trial.reward is None else None)
        if not failure and not has_versions(trial):
            failure = "no version header in its event files"
        if failure:
            raise Stop(
                f"smoke run of {config} on {task} failed ({failure}), so no job starts; "
                f"see {log} and {trial.dir}"
            )
        code, printed, err = evals_cli(["scrub", str(jobs / config)])
        _log(args.out / "logs" / "guards.log", printed, err)
        if code != 0:
            raise Stop(
                f"scrub could not check every file of the {config} smoke run, so no job starts; "
                f"see {args.out / 'logs' / 'guards.log'}"
            )
        print(f"smoke: {config} ok (reward {trial.reward:g}, ${trial.cost_usd:.4f})", flush=True)
        for found in readiness.smoke_warnings(config, task, trial):
            print(f"readiness warning: {found['reason']}", flush=True)
            warnings.append(found)
    return warnings


def concurrent_trials(
    args: argparse.Namespace, configs: list[str], tasks: list[str], job_config: Path = JOB_CONFIG
) -> int:
    """The most trials a job of this call can run at once, at most as many as a job has: a new
    job takes --n-concurrent, else the job config's (`job_config`); a resumed one the
    `n_concurrent_trials` its own config.json saved (`harbor job resume` reads it, not this
    call's)."""
    n = args.n_concurrent
    if n is None:
        found = re.search(r"^n_concurrent_trials:\s*(\d+)", job_config.read_text(), re.MULTILINE)
        if found is None:
            raise Stop(f"{job_config} sets no n_concurrent_trials; pass --n-concurrent")
        n = int(found.group(1))
    for config in configs:
        saved = args.out / "jobs" / config / "config.json"
        if saved.is_file():
            try:
                n = max(n, int(json.loads(saved.read_text()).get("n_concurrent_trials") or 0))
            except (ValueError, TypeError, AttributeError) as exc:
                raise Stop(f"cannot read n_concurrent_trials from {saved}: {exc}") from exc
    return min(n, len(tasks) * args.trials)


def benchmark_commit(tasks_dir: Path) -> str | None:
    """HEAD of the clone holding the tasks, `-dirty` with tracked changes; None outside git."""
    try:
        head = subprocess.run(
            ["git", "-C", str(tasks_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        status = subprocess.run(
            ["git", "-C", str(tasks_dir), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if head.returncode != 0 or status.returncode != 0:
        return None
    return head.stdout.strip() + ("-dirty" if status.stdout.strip() else "")


def tree_digest(tasks_dir: Path) -> str | None:
    """A digest of every file under the generated tasks (names and contents), standing for a
    benchmark commit where the tasks are no git clone (LiveSQLBench's); None when unreadable."""
    digest = hashlib.sha256()
    try:
        for path in sorted(p for p in tasks_dir.rglob("*") if p.is_file()):
            digest.update(str(path.relative_to(tasks_dir)).encode() + b"\0")
            digest.update(path.read_bytes() + b"\0")
    except OSError:
        return None
    return f"tree:{digest.hexdigest()}"


def make_record(
    args: argparse.Namespace, configs: list[str], layers: list[str] | tuple[str, ...] = ()
) -> dict[str, Any]:
    """What ADR-0008 compares before reusing results, beyond the version headers: the benchmark's
    commit (LiveSQLBench's: `tree_digest`) and the machine, under a human-given label. Also the
    `--layer`s (paths from evals/profiles, in order) and the manifest (`manifest_label`), which
    `da-remote pull` judges the run's tasks by (ticket 167)."""
    generated = args.benchmark == LSB_BENCHMARK
    return {
        "started_at": datetime.now(UTC).isoformat(),
        "benchmark_commit": (
            tree_digest(args.tasks_dir) if generated else benchmark_commit(args.tasks_dir)
        ),
        "machine": os.environ.get(MACHINE_ENV) or None,
        "git_commit": git_commit(),
        "model": args.model or DEFAULT_MODEL,
        "configs": configs,
        "layers": list(layers),
        "manifest": manifest_label(args.manifest),
        "smoke": not args.skip_smoke,
    }


def check_record(out: Path, tasks_dir: Path, record: dict[str, Any]) -> None:
    """Jobs under OUT are reused (skipped or resumed) only on the benchmark commit and machine of
    OUT's last run record: another checkout of the tasks or another machine would mix two versions
    in one job. A call this check refuses writes no record, so the last one is the jobs' own."""
    if not any((out / "jobs").glob("*/config.json")):
        return
    paths = sorted((out / "records").glob("*.json"))
    if not paths:
        raise Stop(
            f"{out} has jobs but no run record, so they cannot be matched to this benchmark "
            "checkout and machine; use another --out"
        )
    try:
        before = json.loads(paths[-1].read_text())
    except (OSError, ValueError) as exc:
        raise Stop(f"cannot read {paths[-1]}: {exc}; use another --out") from exc
    commit = record["benchmark_commit"]
    if commit is None or commit.endswith("-dirty"):
        raise Stop(
            f"the benchmark checkout of {tasks_dir} has uncommitted changes or is no git "
            f"clone, so it cannot be matched to the jobs under {out}; use a clean clone, "
            "or another --out"
        )
    if record["machine"] is None:
        raise Stop(
            f"{MACHINE_ENV} is not set, so this machine cannot be matched to the jobs under "
            f"{out}; set it to the label of the machine they ran on, or use another --out"
        )
    changed = [
        f"{label} {before.get(key)!r} there, {record[key]!r} now"
        for key, label in (("benchmark_commit", "benchmark commit"), ("machine", "machine"))
        if before.get(key) != record[key]
    ]
    if changed:
        raise Stop(
            f"the jobs under {out} were run under other conditions ({'; '.join(changed)}, "
            f"see {paths[-1]}); use another --out"
        )


def write_record(out: Path, record: dict[str, Any], stamp: str) -> Path:
    """OUT/records/<stamp>.json, one per call that `check_record` lets through."""
    path = out / "records" / f"{stamp}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(record, indent=2) + "\n")
    if record["machine"] is None:
        print(f"ablate: {MACHINE_ENV} is not set; the run record has no machine", file=sys.stderr)
    return path


def ensure_job(
    config: str,
    args: argparse.Namespace,
    tasks: list[str],
    prepare: Callable[[], None],
    *,
    layers: list[str] | tuple[str, ...] = (),
) -> None:
    """Run the config's job, or resume it when it exists and is not ready to score; `prepare`
    runs before Harbor does. `layers`: the `--layer`s (`check_layers`)."""
    jobs, logs = args.out / "jobs", args.out / "logs"
    job = jobs / config
    dropped: list[Path] = []
    own: list[Path] = []
    if (job / "config.json").is_file():
        trials = load_trials(job) if any(job.glob("*/result.json")) else []
        check_config_errors(config, job, trials)
        check_conditions(config, job, trials, benchmark=args.benchmark, layers=layers)
        if problem(trials, tasks, args.split, args.trials) is None:
            return
        errored = [t for t in trials if is_infra_error(t)]
        # A LiveSQLBench verifier that failed itself leaves Harbor's RewardFileNotFoundError,
        # which is also an agent's own missing reward (a scored 0): `-f` would rerun those too,
        # so these trials are deleted here (ticket 136) and `-f` gets the other errors' types.
        failed_itself = {t.dir for t in errored if verifier_failed(t)}
        own = sorted(failed_itself)
        infra = sorted({str(t.exception_type) for t in errored if t.dir not in failed_itself})
        # Both are deleted by the resume and run again; what they cost was billed all the same.
        dropped = [*(t.dir for t in errored), *interrupted(job)]
        harbor_args = ["job", "resume", "-p", str(job), *(a for e in infra for a in ("-f", e))]
    else:
        harbor_args = [
            *harbor_run_args(args, jobs, config, tasks, args.trials, layers=layers),
            *(("-n", str(args.n_concurrent)) if args.n_concurrent else ()),
        ]
    guard_spend(args.out, args.budget)
    prepare()
    keep_spend(args.out, config, dropped)  # after the guard, which would count them twice
    for trial_dir in own:  # kept by keep_spend; Harbor's resume runs the missing attempt
        shutil.rmtree(trial_dir)
    log = logs / f"{config}.log"
    print(f"{config}: harbor {' '.join(harbor_args[:2])} -> {log}", flush=True)
    before = {p.parent.name for p in job.glob("*/result.json")}
    code, reason = run_harbor(
        harbor_args, log, lambda: stop_reason(config, job, before, args.fail_fast)
    )
    # The watcher looks every few seconds; a job that ended in between is judged here.
    reason = reason or stop_reason(config, job, before, args.fail_fast)
    if reason:
        raise Stop(reason)
    if code != 0:
        raise Stop(f"harbor exited {code} on the {config} job; see {log}")
    try:
        trials = load_trials(job)
    except ValueError as exc:
        raise Stop(str(exc)) from exc
    check_config_errors(config, job, trials)
    check_account_errors(config, trials)


def header(events: Path) -> dict[str, Any]:
    with events.open() as f:
        return json.loads(f.readline() or "{}")


def has_versions(trial: Trial) -> bool:
    """The trial has event files, and each one's version header records the code and Skills."""
    files = event_files(trial)
    return bool(files) and all(
        header(events).get(key) for events in files for key in ("git_commit", "skill_version")
    )


def versions(trials: list[Trial]) -> dict[str, list[str]]:
    """The code, Skill version and model the trials ran with, from their event files' headers."""
    seen: dict[str, set[str]] = {"git_commit": set(), "skill_version": set(), "model": set()}
    for trial in trials:
        for events in event_files(trial):
            fields = header(events)
            for key, values in seen.items():
                if fields.get(key):
                    values.add(str(fields[key]))
    return {key: sorted(values) for key, values in seen.items()}


def write_reports(args: argparse.Namespace, configs: list[str], tasks: list[str]) -> Path:
    jobs = args.out / "jobs"
    ran_with = {config: versions(load_trials(jobs / config)) for config in configs}
    for key in ("git_commit", "model"):
        values = sorted({value for found in ran_with.values() for value in found[key]})
        if len(values) > 1:
            raise Stop(f"the configs ran with different values of {key} ({values}); no table")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    reports = args.out / "reports" / stamp
    reports.mkdir(parents=True)  # never an earlier report's directory
    manifest = args.manifest
    if args.split == "dev":  # the reports and comparisons cover the tasks run, maybe a subset
        manifest = reports / "tasks.json"
        manifest.write_text(json.dumps({"dev": tasks}, indent=2) + "\n")
    common = [
        *("--manifest", str(manifest), "--split", args.split, "--trials", str(args.trials)),
        *("--benchmark", args.benchmark),
    ]
    reference = args.reference
    rows: list[dict[str, Any]] = []
    for config in configs:
        argv = ["report", str(jobs / config), *common, "--out", str(reports / config)]
        code, _, err = evals_cli(argv)
        if code != 0:
            raise Stop(f"report on the {config} job: {err.strip()}")
        report = json.loads((reports / config / "report.json").read_text())
        rows.append({"config": config, **report, **ran_with[config]})
    contributions: list[dict[str, Any]] = []
    for config in configs:
        if config == reference:
            continue
        pair = ["--baseline", str(jobs / config), "--candidate", str(jobs / reference)]
        code, out, err = evals_cli(["compare", *pair, *common, "--json"])
        if code != 0:
            raise Stop(f"compare {reference} with {config}: {err.strip()}")
        layer = REFERENCE_LAYERS[reference][config]
        contributions.append({"layer": layer, "config": config, **json.loads(out)})
        if args.split == "dev":
            argv = ["diverge", *pair, "--manifest", str(manifest)]
            code, _, err = evals_cli([*argv, "--out", str(reports / "diverge" / config)])
            if code != 0:
                raise Stop(f"diverge of {config} against {reference}: {err.strip()}")
    table = {
        "split": args.split,
        "n_tasks": len(tasks),
        "trials_per_task": args.trials,
        "reference": reference,
        "configs": rows,
        "contributions": contributions,
        "readiness": readiness.summary(args.out),
    }
    # Trials whose verifier had no gold answer (evals.report): their 0 is no score.
    if unscored := sum(int(row.get("no_gold_answer_trials") or 0) for row in rows):
        table["no_gold_answer_trials"] = unscored
    (reports / "ablation.json").write_text(json.dumps(table, indent=2) + "\n")
    (reports / "ablation.md").write_text(markdown(table))
    return reports


def markdown(table: dict[str, Any]) -> str:
    rows: list[dict[str, Any]] = table["configs"]
    passes = sorted({key for row in rows for key in row if key.startswith("pass_at_")})
    lines = [
        f"# Ablation: {table['split']}, {table['n_tasks']} tasks x {table['trials_per_task']} "
        "trials",
        "",
        "| config | accuracy (%) | ± stderr | "
        + "".join(f"pass@{key.removeprefix('pass_at_')} | " for key in passes)
        + "trials | cost (USD) | input tokens (uncached / cached) | output tokens |",
        "|---|---:|---:|" + "---:|" * len(passes) + "---:|---:|---:|---:|",
    ]
    if unscored := table.get("no_gold_answer_trials"):
        lines[1:1] = [
            "",
            f"**Not scored**: {unscored} trial(s) ran without a gold answer (tasks generated "
            "before the answers were in hand), so their 0 is no score: the accuracies and the "
            "contributions below say nothing about the agent; the costs and tokens hold.",
        ]
    for row in rows:
        lines.append(
            f"| {row['config']} | {row['accuracy']:.1f} | {row['accuracy_stderr']:.1f} | "
            + "".join(f"{row[key]:.3f} | " for key in passes)
            + f"{row['n_trials']} | {row['cost_usd']:.4f} | "
            f"{row['uncached_input_tokens']:,} / {row['cached_input_tokens']:,} | "
            f"{row['output_tokens']:,} |"
        )
    lines += category_markdown(rows)
    lines += [
        "",
        f"Contribution of each layer: {table['reference']} minus the config without it, in "
        "accuracy points, paired bootstrap 95% interval over tasks.",
        "",
        "| layer | config | contribution (points) | 95% interval | significant |",
        "|---|---|---:|---|---|",
    ]
    for c in table["contributions"]:
        lines.append(
            f"| {c['layer']} | {c['config']} | {c['diff']:+.1f} | "
            f"[{c['ci_low']:+.1f}, {c['ci_high']:+.1f}] | {'yes' if c['significant'] else 'no'} |"
        )
    # Gates (eval-readiness ticket 04) and process metrics, timing among them, are in dev reports
    # only (evals.report; ADR-0004); a holdout row shows its infrastructure exclusions alone.
    lines += ["", *selection_markdown([selection_row(row["config"], row) for row in rows])]
    timings = [(row["config"], (row.get("process") or {}).get("timing")) for row in rows]
    lines += ["", *timing_markdown(timings)]
    lines += ["", *readiness.markdown(table.get("readiness"))]
    return "\n".join(lines) + "\n"


def category_markdown(rows: list[dict[str, Any]]) -> list[str]:
    """A LiveSQLBench run on both categories (evals.report `by_category`, ticket 168): each
    config's query, management and total rows, the total being the leaderboard's. Nothing for
    reports without it, so their table is as before."""
    split = [(row["config"], row["by_category"]) for row in rows if row.get("by_category")]
    if not split:
        return []
    lines = [
        "",
        "By category (the total is the leaderboard's score):",
        "",
        "| config | category | accuracy (%) | ± stderr | tasks |",
        "|---|---|---:|---:|---:|",
    ]
    for config, by in split:
        for label in ("query", "management", "total"):
            part = by[label]
            lines.append(
                f"| {config} | {label} | {part['accuracy']:.1f} | {part['accuracy_stderr']:.1f} "
                f"| {part['n_tasks']} |"
            )
    if fallback := sum(int(by.get("category_from_task_id") or 0) for _, by in split):
        lines += [
            "",
            f"The category of {fallback} trial(s) came from the task id (`_M_`): their verifier "
            "wrote none (an infrastructure error, or a task generated before ticket 168).",
        ]
    return lines


def run(args: argparse.Namespace) -> int:
    try:
        budget = Decimal(args.budget)
    except InvalidOperation:
        budget = None
    if budget is None or not budget.is_finite() or budget <= 0:
        print(f"ablate: budget must be a positive number, got {args.budget!r}", file=sys.stderr)
        return 2
    if args.fail_fast < 1:
        print(f"ablate: --fail-fast must be at least 1, got {args.fail_fast}", file=sys.stderr)
        return 2
    if args.n_concurrent is not None and args.n_concurrent < 1:
        print(
            f"ablate: --n-concurrent must be at least 1, got {args.n_concurrent}", file=sys.stderr
        )
        return 2
    # The reference and the configs it has a layer label against (all six for full).
    allowed = {args.reference, *REFERENCE_LAYERS[args.reference]}
    configs = [c for c in CONFIGS if c in (args.config or allowed)]
    if args.reference not in configs:
        print(f"ablate: --config must include {args.reference}, the reference", file=sys.stderr)
        return 2
    unlabelled = [c for c in configs if c not in allowed]
    if unlabelled:
        print(
            f"ablate: --reference {args.reference} has no layer for --config "
            f"{', '.join(unlabelled)}",
            file=sys.stderr,
        )
        return 2
    try:
        layers = check_layers(args.layer, configs, args.benchmark)
    except ValueError as exc:
        print(f"ablate: {exc}", file=sys.stderr)
        return 2
    try:  # before anything is written
        if args.benchmark == LSB_BENCHMARK:  # harbor_run_args asks for it again
            model_host(args.benchmark, args.model, os.environ)
        elif args.benchmark == DEFAULT_BENCHMARK:
            isolate_deb(args.model)
    except Stop as exc:
        print(f"ablate: {exc}", file=sys.stderr)
        return exc.code
    try:
        manifest = json.loads(args.manifest.read_text())
        tasks = benchmark_tasks(manifest, args.split, args.benchmark)
        dev = of_benchmark(manifest.get("dev") or [], args.benchmark)
    except (OSError, ValueError, KeyError, AttributeError) as exc:
        print(
            f"ablate: cannot read the {args.split} tasks from {args.manifest}: {exc}",
            file=sys.stderr,
        )
        return 2
    if args.split == "dev":
        # A dev run's reports name their tasks (ADR-0004 allows that for dev only): no task the
        # given manifest or the repo's (on the server, the real one) holds out. evals.report and
        # evals.diverge check the same way; here it comes before any spend.
        try:
            check_dev_list(manifest, args.manifest)
        except (ValueError, KeyError, TypeError) as exc:
            print(f"ablate: {exc}", file=sys.stderr)
            return 2
    if args.task:
        if args.split != "dev":
            print("ablate: --task needs --split dev; the holdout is run whole", file=sys.stderr)
            return 2
        unknown = sorted(set(args.task) - set(tasks))
        if unknown:
            print(f"ablate: not in the manifest's dev list: {', '.join(unknown)}", file=sys.stderr)
            return 2
        tasks = [task for task in tasks if task in args.task]
    if not tasks:
        print(
            f"ablate: the manifest's {args.split} split has no {args.benchmark} task",
            file=sys.stderr,
        )
        return 2
    if args.benchmark == LSB_BENCHMARK and args.split == "holdout":
        # A task generated before the answers were in hand scores 0 that is no score.
        without = sum(1 for task in tasks if not has_gold_answer(args.tasks_dir / task))
        if without:
            print(
                f"ablate: {without} of the {len(tasks)} holdout tasks have no gold answer "
                f"in {args.tasks_dir}; regenerate them with the answers first",
                file=sys.stderr,
            )
            return 2
    if not dev and not args.skip_smoke:
        print("ablate: the manifest has no dev task to smoke-test on", file=sys.stderr)
        return 2
    (args.out / "jobs").mkdir(parents=True, exist_ok=True)
    (args.out / "logs").mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    try:
        record = make_record(args, configs, layers)
        check_record(args.out, args.tasks_dir, record)
        record_path = write_record(args.out, record, stamp)
        check_request(
            args.out,
            args.model,
            args.split,
            tasks,
            args.agent_kwarg,
            args.benchmark,
            config_sha256=configs_sha256(args.benchmark, layers),
            layers=layers,
            manifest=manifest_label(args.manifest),
        )
        print(f"record: {record_path}", flush=True)
        prepared: list[bool] = []

        def prepare() -> None:  # once, and only when a job is to run: the preflight
            if prepared:
                return
            check_balance(args.out, budget)
            try:
                resources, checked = readiness.check_environment(
                    concurrent_trials(args, configs, tasks, JOB_CONFIGS[args.benchmark]),
                    args.agent_kwarg,
                )
            except readiness.NotReady as exc:
                raise Stop(f"readiness: {exc}; no job starts") from exc
            if resources["free_disk_bytes"] is None:
                print(
                    f"readiness: Docker's data root {resources['docker_root']} is not on this "
                    "host; its disk is not measured",
                    flush=True,
                )
            smoke_tasks = [] if args.skip_smoke else dev[:1]
            prefetch_wheels(args.tasks_dir, [*tasks, *smoke_tasks])
            prepared.append(True)
            warnings: list[dict[str, str]] = []
            if smoke_tasks:
                # The smoke runs with the --layers too.
                run_args = functools.partial(harbor_run_args, layers=layers)
                warnings = smoke(args, configs, smoke_tasks[0], stamp, run_args)
                checked.extend(readiness.SMOKE_CHECKS)
            readiness.record(args.out, stamp, checked, warnings, resources)

        for config in configs:
            ensure_job(config, args, tasks, prepare, layers=layers)
        left = {}
        for config in configs:
            trials = load_trials(args.out / "jobs" / config)
            reason = problem(trials, tasks, args.split, args.trials)
            if reason:
                left[config] = reason
        if left:
            details = "; ".join(f"{config}: {reason}" for config, reason in left.items())
            raise Stop(f"not ready to score ({details}). rerun with the same --out to redo them")
        # Only this table's jobs, all finished: scrub redacts the paths in a job's Harbor config,
        # so another config's unfinished job would no longer resume.
        for config in configs:
            code, out, err = evals_cli(["scrub", str(args.out / "jobs" / config)])
            _log(args.out / "logs" / "guards.log", out, err)
            if code != 0:
                raise Stop(
                    f"scrub could not check every file of the {config} job, so no report; "
                    f"see {args.out / 'logs' / 'guards.log'}"
                )
        reports = write_reports(args, configs, tasks)
    except Stop as exc:
        print(f"ablate: {exc}", file=sys.stderr)
        return exc.code
    print((reports / "ablation.md").read_text(), end="")
    print(f"-> {reports}")
    return 0
