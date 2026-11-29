"""`scripts/da-remote` without a server: a fake `ssh` runs the remote script locally with a fake
server home, a fake `rsync` records its arguments, and a fake `uv` on the server records its own."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DA_REMOTE = REPO_ROOT / "scripts" / "da-remote"

FAKE_SSH = """#!/usr/bin/env bash
printf '%s\\n' "$@" >> "$FAKE_LOG/ssh.args"
echo --- >> "$FAKE_LOG/ssh.args"
if [ -n "${FAKE_SSH_FAIL:-}" ]; then
  echo "ssh: connect to host $FAKE_SSH_FAIL port 22: Connection refused" >&2
  exit 255
fi
cd "$FAKE_SERVER_HOME" && HOME="$FAKE_SERVER_HOME" exec bash -c "${@: -1}"
"""

FAKE_RSYNC = """#!/usr/bin/env bash
printf '%s\\n' "$@" > "$FAKE_LOG/rsync.args"
"""

# The server's uv: `sync` succeeds; `run --no-sync python -m evals spend ...` reports a spend line;
# `run --no-sync python -m evals.balance` a balance line (exit FAKE_BALANCE_EXIT); any other evals
# command prints whether the env file was loaded, then waits for `release`.
# `run -q --no-sync python ...` (pull's dev-set check) runs this test's own Python.
FAKE_UV = """#!/usr/bin/env bash
if [ "$1 $2 $3 $4" = "run -q --no-sync python" ]; then shift 4; exec "$FAKE_PYTHON" "$@"; fi
printf '%s\\n' "$@" > "$HOME/uv.last"
[ "$1" = sync ] && { echo "fake uv sync"; exit 0; }
[ "$6" = spend ] && { echo "spend: \\$0.1200 over 1 event file(s); budget \\$$9"; exit 0; }
if [ "$5" = evals.balance ]; then
  echo "balance: 110.00 CNY (about \\$15.07), env loaded: ${DATA_AGENT_SMOKE:-no}"
  exit "${FAKE_BALANCE_EXIT:-0}"
fi
echo "env loaded: ${DATA_AGENT_SMOKE:-no}, machine: ${DATA_AGENT_MACHINE:-none}"
while [ ! -e "$HOME/release" ]; do sleep 0.05; done
exit "$(cat "$HOME/release")"
"""


def write_exe(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.log = tmp_path / "log"
        self.log.mkdir()
        self.server = tmp_path / "server-home"
        self.repo = self.server / "data-agent"
        self.local = tmp_path / "mac-checkout"
        self.local.mkdir()
        git("init", "-q", cwd=self.local)
        bin_dir = tmp_path / "bin"
        write_exe(bin_dir / "ssh", FAKE_SSH)
        write_exe(bin_dir / "rsync", FAKE_RSYNC)
        write_exe(self.server / ".local" / "bin" / "uv", FAKE_UV)
        envf = self.server / ".config" / "data-agent" / "env"
        envf.parent.mkdir(parents=True)
        envf.write_text("DATA_AGENT_SMOKE=yes\n")
        self.origin = self.make_origin()
        self.vars = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(tmp_path / "mac-home"),
            "FAKE_LOG": str(self.log),
            "FAKE_SERVER_HOME": str(self.server),
            "FAKE_PYTHON": sys.executable,
            "DA_REMOTE_DIR": str(self.repo),
            "DA_REMOTE_REPO": str(self.origin),
        }

    def make_origin(self) -> Path:
        work = self.tmp / "upstream"
        work.mkdir()
        git("init", "-q", "-b", "main", cwd=work)
        git("config", "user.email", "t@example.com", cwd=work)
        git("config", "user.name", "t", cwd=work)
        (work / ".gitignore").write_text("runs/\n.venv/\n")
        git("add", ".", cwd=work)
        git("commit", "-q", "-m", "first", cwd=work)
        origin = self.tmp / "origin.git"
        git("clone", "-q", "--bare", str(work), str(origin), cwd=self.tmp)
        self.upstream = work
        return origin

    def commit_upstream(self, message: str) -> str:
        (self.upstream / f"{message}.txt").write_text(message)
        git("add", ".", cwd=self.upstream)
        git("commit", "-q", "-m", message, cwd=self.upstream)
        git("push", "-q", str(self.origin), "main", cwd=self.upstream)
        return git("rev-parse", "HEAD", cwd=self.upstream)

    def run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(DA_REMOTE), *args],
            cwd=self.local,
            env=self.vars | extra,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def ssh_calls(self) -> int:
        path = self.log / "ssh.args"
        return path.read_text().count("---\n") if path.exists() else 0

    def wait_for(self, path: Path) -> None:
        deadline = time.monotonic() + 20
        while not path.exists():
            assert time.monotonic() < deadline, f"{path} never appeared"
            time.sleep(0.05)

    def wait_for_evals(self) -> None:
        """Until the server's uv was last called for the evals run (setup calls it for `sync`)."""
        last = self.server / "uv.last"
        deadline = time.monotonic() + 20
        while not (last.exists() and last.read_text().startswith("run\n")):
            assert time.monotonic() < deadline, "the evals run never started"
            time.sleep(0.05)

    def finish(self, code: int = 0) -> None:
        """Let the fake evals run exit with `code` and wait until da-remote's runner noticed."""
        (self.server / "release").write_text(str(code))
        self.wait_for(self.repo / "runs" / "smoke" / "exit")


@pytest.fixture
def env(tmp_path: Path):
    e = Env(tmp_path)
    yield e
    (e.server / "release").write_text("0")  # never leave a fake run waiting


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "../x", "a b", "$(id)", "x;y", "é"])
@pytest.mark.parametrize("command", ["start", "status", "pull", "push"])
def test_bad_run_names_are_refused_before_any_connection(env: Env, command: str, name: str):
    args = [command, name, "--", "ablate"] if command == "start" else [command, name]
    proc = env.run(*args)
    assert proc.returncode == 2
    assert "name" in proc.stderr
    assert env.ssh_calls() == 0
    assert not (env.log / "rsync.args").exists()


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["nope"],
        ["start"],
        ["start", "smoke"],
        ["start", "smoke", "ablate"],
        ["start", "smoke", "--"],
        ["pull"],
        ["push"],
        ["setup", "a", "b"],
        ["setup", "--upload-pack=x"],
    ],
)
def test_usage_errors_exit_2_without_connecting(env: Env, args: list[str]):
    proc = env.run(*args)
    assert proc.returncode == 2
    assert "usage" in proc.stderr
    assert env.ssh_calls() == 0


@pytest.mark.parametrize("command", [["check"], ["setup"], ["status"], ["status", "smoke"]])
def test_server_addresses_are_masked_and_the_ssh_exit_code_kept(env: Env, command: list[str]):
    for address in ("203.0.113.7", "2001:db8:0:0:0:0:0:1", "2001:db8::1"):
        proc = env.run(*command, FAKE_SSH_FAIL=address)
        assert proc.returncode == 255
        assert address not in proc.stdout + proc.stderr
        assert "<server>" in proc.stdout


def test_ssh_goes_through_the_host_alias_in_batch_mode(env: Env):
    env.run("status", DA_REMOTE_HOST="my-alias")
    args = (env.log / "ssh.args").read_text().splitlines()
    assert args[:5] == ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "my-alias"]
    assert args[5] == "bash -s"  # the script comes on stdin, never on the remote command line


def test_setup_clones_checks_out_origin_main_and_syncs(env: Env):
    head = git("rev-parse", "HEAD", cwd=env.upstream)
    proc = env.run("setup")
    assert proc.returncode == 0, proc.stdout
    assert git("rev-parse", "HEAD", cwd=env.repo) == head
    assert head[:7] in proc.stdout
    assert "fake uv sync" in proc.stdout
    assert (env.server / "uv.last").read_text() == "sync\n"


def test_setup_fetches_and_moves_to_the_requested_commit(env: Env):
    assert env.run("setup").returncode == 0
    first = git("rev-parse", "HEAD", cwd=env.repo)
    second = env.commit_upstream("second")
    assert env.run("setup").returncode == 0
    assert git("rev-parse", "HEAD", cwd=env.repo) == second
    proc = env.run("setup", first[:10])
    assert proc.returncode == 0, proc.stdout
    assert git("rev-parse", "HEAD", cwd=env.repo) == first


def test_setup_refuses_a_dirty_worktree_and_an_unknown_commit(env: Env):
    assert env.run("setup").returncode == 0
    head = git("rev-parse", "HEAD", cwd=env.repo)
    env.commit_upstream("second")
    (env.repo / ".gitignore").write_text("changed\n")
    proc = env.run("setup")
    assert proc.returncode == 1
    assert "uncommitted" in proc.stdout
    assert git("rev-parse", "HEAD", cwd=env.repo) == head

    (env.repo / ".gitignore").unlink()
    git("checkout", "-q", "--", ".gitignore", cwd=env.repo)
    proc = env.run("setup", "no-such-commit")
    assert proc.returncode == 1
    assert "unknown commit" in proc.stdout
    assert git("rev-parse", "HEAD", cwd=env.repo) == head


def test_setup_refuses_a_directory_that_is_not_a_repo(env: Env):
    env.repo.mkdir()
    proc = env.run("setup")
    assert proc.returncode == 1
    assert "not a git repo" in proc.stdout


def test_start_runs_evals_in_the_background_with_the_server_env(env: Env):
    assert env.run("setup").returncode == 0
    head = git("rev-parse", "--short", "HEAD", cwd=env.repo)
    odd = "a b $HOME 'q' \"d\" `id` ;x"
    proc = env.run("start", "smoke", "--", "ablate", "--budget", "1", "--note", odd)
    assert proc.returncode == 0, proc.stdout
    assert head in proc.stdout
    run = env.repo / "runs" / "smoke"
    env.wait_for_evals()
    uv_args = (env.server / "uv.last").read_text().split("\n")[:-1]
    assert uv_args == [
        *("run", "--no-sync", "python", "-m", "evals"),
        *("ablate", "--budget", "1", "--note", odd),
    ]

    env.finish(3)
    log = (run / "run.log").read_text()
    assert head in log
    assert "env loaded: yes" in log
    assert (run / "exit").read_text().strip() == "3"


def test_a_run_gets_the_host_alias_as_its_machine_label(env: Env):
    """ablate's run record names the machine (ADR-0008) by a human-given label, not its address."""
    assert env.run("setup").returncode == 0
    assert env.run("start", "smoke", "--", "ablate", DA_REMOTE_HOST="eval-box").returncode == 0
    env.wait_for_evals()
    env.finish(0)
    assert "machine: eval-box" in (env.repo / "runs" / "smoke" / "run.log").read_text()


def test_an_address_as_host_never_becomes_the_machine_label(env: Env):
    assert env.run("setup").returncode == 0
    assert env.run("start", "smoke", "--", "ablate", DA_REMOTE_HOST="203.0.113.7").returncode == 0
    env.wait_for_evals()
    env.finish(0)
    log = (env.repo / "runs" / "smoke" / "run.log").read_text()
    script = (env.repo / "runs" / "smoke" / "run.sh").read_text()
    assert "machine: <server>" in log
    assert "203.0.113.7" not in log + script


@pytest.mark.parametrize(("code", "mark"), [("0", "ok   "), ("1", "FAIL ")])
def test_check_reports_the_model_account_balance(env: Env, code: str, mark: str):
    assert env.run("setup").returncode == 0
    proc = env.run("check", FAKE_BALANCE_EXIT=code)
    line = f"  {mark} model account balance: 110.00 CNY (about $15.07), env loaded: yes"
    assert line in proc.stdout.splitlines(), proc.stdout


def test_check_without_the_repo_cannot_read_the_balance(env: Env):
    proc = env.run("check")
    assert "FAIL  model account balance unknown: needs the repo and the env file" in proc.stdout


def test_a_running_name_is_refused_and_a_finished_one_can_start_again(env: Env):
    assert env.run("setup").returncode == 0
    assert env.run("start", "smoke", "--", "ablate", "--budget", "1").returncode == 0
    proc = env.run("start", "smoke", "--", "ablate", "--budget", "1")
    assert proc.returncode == 1
    assert "already running" in proc.stdout
    assert env.run("setup").returncode == 1  # would change the code under the run

    env.finish(0)
    (env.server / "release").unlink()
    assert env.run("start", "smoke", "--", "ablate", "--budget", "1").returncode == 0
    assert not (env.repo / "runs" / "smoke" / "exit").exists()
    assert (env.repo / "runs" / "smoke" / "run.log").read_text().count("da-remote start") == 2


def test_start_needs_the_repo_and_the_env_file(env: Env):
    proc = env.run("start", "smoke", "--", "ablate")
    assert proc.returncode == 1
    assert "da-remote setup" in proc.stdout

    assert env.run("setup").returncode == 0
    (env.server / ".config" / "data-agent" / "env").unlink()
    proc = env.run("start", "smoke", "--", "ablate")
    assert proc.returncode == 1
    assert "env file" in proc.stdout
    assert not (env.repo / "runs" / "smoke" / "run.pid").exists()


def test_status_shows_state_log_tail_and_spend(env: Env):
    assert env.run("setup").returncode == 0
    assert env.run("start", "smoke", "--", "ablate", "--budget=2.5").returncode == 0
    env.wait_for_evals()
    for _ in range(100):  # the runner's first log line
        if "env loaded" in (env.repo / "runs" / "smoke" / "run.log").read_text():
            break
        time.sleep(0.05)
    proc = env.run("status", "smoke")
    assert proc.returncode == 0, proc.stdout
    assert "smoke: running" in proc.stdout
    assert "env loaded: yes" in proc.stdout
    assert "spend: $0.1200" in proc.stdout
    assert "budget $2.5" in proc.stdout

    env.finish(0)
    proc = env.run("status", "smoke")
    assert "smoke: finished, exit 0" in proc.stdout
    listing = env.run("status")
    assert listing.returncode == 0
    assert "smoke" in listing.stdout and "finished, exit 0" in listing.stdout


def test_a_run_samples_memory_and_status_shows_the_peak(env: Env):
    assert env.run("setup").returncode == 0
    assert env.run("start", "smoke", "--", "ablate", "--budget", "1").returncode == 0
    run = env.repo / "runs" / "smoke"
    env.wait_for(run / "memory.log")
    env.finish(0)

    (run / "memory.log").write_text(
        "2026-10-20T10:00:00Z used_mb=900 total_mb=7900\n"
        "  da-dab-postgres 50MiB / 7.7GiB\n"
        "2026-10-20T10:00:05Z used_mb=2100 total_mb=7900\n"
        "2026-10-20T10:00:10Z used_mb=1500 total_mb=7900\n"
    )
    proc = env.run("status", "smoke")
    assert "memory peak: 2100 MB used (total_mb=7900), at 2026-10-20T10:00:05Z" in proc.stdout

    (env.server / "release").unlink()
    assert env.run("start", "smoke", "--", "ablate", "--budget", "1").returncode == 0
    log = run / "memory.log"  # the peak is this run's
    assert not log.exists() or "used_mb=2100" not in log.read_text()
    env.finish(0)


def test_status_of_an_unknown_run(env: Env):
    assert env.run("setup").returncode == 0
    proc = env.run("status", "smoke")
    assert proc.returncode == 1
    assert "no run named smoke" in proc.stdout
    proc = env.run("status")
    assert proc.returncode == 0
    assert "no runs" in proc.stdout


def test_a_run_killed_without_an_exit_code_reads_as_stopped(env: Env):
    assert env.run("setup").returncode == 0
    run = env.repo / "runs" / "smoke"
    run.mkdir(parents=True)
    (run / "run.pid").write_text("999999\n")
    (run / "run.log").write_text("")
    proc = env.run("status", "smoke")
    assert "smoke: stopped without an exit code" in proc.stdout
    assert "spend" in proc.stdout


@pytest.mark.parametrize(
    ("remote_dir", "remote_path"),
    [("~/data-agent", "data-agent/runs/smoke/"), ("/srv/da", "/srv/da/runs/smoke/")],
)
def test_pull_copies_the_server_run_into_the_checkout(env: Env, remote_dir: str, remote_path: str):
    proc = env.run("pull", "smoke", DA_REMOTE_DIR=remote_dir, DA_REMOTE_HOST="my-alias")
    assert proc.returncode == 0, proc.stderr
    local = Path(git("rev-parse", "--show-toplevel", cwd=env.local))
    args = (env.log / "rsync.args").read_text().splitlines()
    assert args[:3] == ["-a", "-e", "ssh -o BatchMode=yes -o ConnectTimeout=10"]
    assert args[-2:] == [f"my-alias:{remote_path}", f"{local}/runs/smoke/"]
    assert (local / "runs").is_dir()


SUMMARY_FILTERS = [
    "--include=/reports/***",
    *(f"--include=/{f}" for f in ("run.log", "exit", "budget", "subcommand", "request.json")),
    "--exclude=*",
]


def test_pull_of_a_holdout_run_takes_the_summary_only(env: Env):
    """ADR-0004: an ablate run is on the holdout; its trial dirs and Harbor logs name tasks and stay
    on the server. The reports, the run log (aggregates only) and the control files come back."""
    assert env.run("setup").returncode == 0
    assert env.run("start", "smoke", "--", "ablate", "--budget", "1").returncode == 0
    env.finish(0)
    assert (env.repo / "runs" / "smoke" / "subcommand").read_text().strip() == "ablate"
    proc = env.run("pull", "smoke")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "summary only" in proc.stdout
    args = (env.log / "rsync.args").read_text().splitlines()
    assert args[3:-2] == SUMMARY_FILTERS


@pytest.mark.parametrize("trial_dir", ["jobs", "logs", "dropped", "smoke"])
def test_a_summary_pull_refuses_a_local_dir_holding_trials(env: Env, trial_dir: str):
    """rsync's filters keep old local files, so per-task files from an earlier full pull would stay
    next to the summary; pull refuses instead of deleting anything local."""
    local = Path(git("rev-parse", "--show-toplevel", cwd=env.local))
    (local / "runs" / "smoke" / trial_dir / "full").mkdir(parents=True)
    (local / "runs" / "smoke" / "manifest.json").write_text("{}")  # a pushed input is fine
    proc = env.run("pull", "smoke")
    assert proc.returncode == 1
    assert f"runs/smoke/{trial_dir}" in proc.stderr
    assert not (env.log / "rsync.args").exists()
    assert (local / "runs" / "smoke" / trial_dir / "full").is_dir()


def test_pull_of_a_run_with_no_recorded_subcommand_takes_the_summary_only(env: Env):
    """Fail closed: a run da-remote did not start may be a holdout run."""
    (env.repo / "runs" / "smoke").mkdir(parents=True)
    proc = env.run("pull", "smoke")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (env.log / "rsync.args").read_text().splitlines()
    assert args[3:-2] == SUMMARY_FILTERS


def test_pull_of_a_dev_or_dab_run_takes_the_whole_dir(env: Env):
    assert env.run("setup").returncode == 0
    (env.server / ".config" / "data-agent" / "dab.env").write_text("")
    assert env.run("start", "smoke", "--", "dab", "--budget", "1").returncode == 0
    env.finish(0)
    proc = env.run("pull", "smoke")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (env.log / "rsync.args").read_text().splitlines()
    assert not any(a.startswith(("--include", "--exclude")) for a in args)


# The server checkout's real manifest; a run's jobs are judged against it.
LONG_DEV = "dbt-fix-customer-snapshot-and-build-dimension"  # over Harbor's 32-character cut
SERVER_MANIFEST = {
    "seed": 0,
    "dev": ["dbt-alpha", "dbt-bravo", LONG_DEV],
    "holdout": ["dbt-delta"],
}


def ablate_run(env: Env, jobs: dict[str, list[str]]) -> Path:
    """A finished ablate run on the server: per config, a Harbor job over `tasks` (its config.json
    names them, as `-i` gave them) with one finished trial per task, its log, and a report."""
    assert env.run("setup").returncode == 0
    (env.repo / "evals").mkdir(exist_ok=True)
    (env.repo / "evals" / "manifest.json").write_text(json.dumps(SERVER_MANIFEST))
    assert env.run("start", "smoke", "--", "ablate", "--budget", "1").returncode == 0
    env.finish(0)
    run = env.repo / "runs" / "smoke"
    for config, tasks in jobs.items():
        job = run / "jobs" / config
        job.mkdir(parents=True)
        datasets = [{"path": "[redacted-home]/tasks", "task_names": tasks}]
        (job / "config.json").write_text(json.dumps({"job_name": config, "datasets": datasets}))
        for task in tasks:
            (job / f"{task}__abc").mkdir()
            (job / f"{task}__abc" / "result.json").write_text(json.dumps({"task_name": task}))
        (run / "logs").mkdir(exist_ok=True)
        (run / "logs" / f"{config}.log").write_text("harbor output\n")
    (run / "logs" / "guards.log").write_text("spend ok\n")
    (run / "reports" / "t1").mkdir(parents=True)
    return run


def pulled_whole(env: Env) -> bool:
    proc = env.run("pull", "smoke")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (env.log / "rsync.args").read_text().splitlines()
    if args[3:-2] == SUMMARY_FILTERS:
        assert "summary only" in proc.stdout
        return False
    assert args[3:-2] == []
    assert "dev set" in proc.stdout
    return True


def test_pull_of_an_ablate_run_on_dev_tasks_only_takes_the_whole_dir(env: Env):
    """ADR-0008: dev-set trajectories are read by a human; ADR-0004 guards the holdout only."""
    run = ablate_run(env, {"full": ["dbt-alpha", LONG_DEV], "baseline": ["dbt-bravo"]})
    # Harbor names a trial `<task[:32] without trailing - or _>__<7 chars>`: a trial still running
    # (no result.json yet) and the trials a resume dropped are judged by that name.
    (run / "jobs" / "full" / "dbt-alpha__run1234" / "agent").mkdir(parents=True)
    (run / "dropped" / "full" / f"{LONG_DEV[:32].rstrip('-_')}__drop123").mkdir(parents=True)
    # The preflight's smoke job (ticket 27): one dev task per config, its own Harbor log.
    smoke = run / "smoke" / "20261031T000000.000000Z" / "full"
    smoke.mkdir(parents=True)
    datasets = [{"path": "[redacted-home]/tasks", "task_names": ["dbt-bravo"]}]
    (smoke / "config.json").write_text(json.dumps({"job_name": "full", "datasets": datasets}))
    trial = smoke / "dbt-bravo__smk1234"
    trial.mkdir()
    (trial / "result.json").write_text(json.dumps({"task_name": "dbt-bravo"}))
    (run / "logs" / "smoke-full.log").write_text("harbor output\n")
    # A config smoked whose job never started (the batch stopped first) is judged by its smoke job.
    smoke = run / "smoke" / "20261031T000000.000000Z" / "no-skill"
    smoke.mkdir(parents=True)
    (smoke / "config.json").write_text(json.dumps({"job_name": "no-skill", "datasets": datasets}))
    (run / "logs" / "smoke-no-skill.log").write_text("harbor output\n")
    assert pulled_whole(env)


def test_pull_of_an_ablate_run_with_a_holdout_trial_takes_the_summary_only(env: Env):
    run = ablate_run(env, {"full": ["dbt-alpha"]})
    # A trial the job's config does not name, of a holdout task.
    (run / "jobs" / "full" / "dbt-delta__x").mkdir()
    (run / "jobs" / "full" / "dbt-delta__x" / "result.json").write_text(
        json.dumps({"task_name": "org/dbt-delta"})
    )
    assert not pulled_whole(env)


@pytest.mark.parametrize(
    "spoil",
    [
        "holdout task in the job config",
        "job without a task list",
        "job without config.json",
        "unreadable result.json",
        "log of a job not on disk",
        "dropped trials of a job not on disk",
        "no jobs",
        "no server manifest",
        "holdout trial without result.json",
        "dropped trial of a holdout task",
        "dropped file named like a dev trial",
        "smoke trial of a holdout task",
        "smoke job naming a holdout task",
        "smoke log without its smoke job",
        "file in the smoke dir",
    ],
)
def test_pull_of_an_ablate_run_it_cannot_judge_takes_the_summary_only(env: Env, spoil: str):
    """Fail closed: anything not shown to be dev-set only stays on the server."""
    run = ablate_run(env, {"full": ["dbt-alpha"]})
    config = run / "jobs" / "full" / "config.json"
    if spoil == "holdout task in the job config":  # no trial written yet
        ablate_run_config = json.loads(config.read_text())
        ablate_run_config["datasets"][0]["task_names"].append("dbt-delta")
        config.write_text(json.dumps(ablate_run_config))
    elif spoil == "job without a task list":  # Harbor runs every task in the path
        config.write_text(json.dumps({"datasets": [{"path": "[redacted-home]/tasks"}]}))
    elif spoil == "job without config.json":
        config.unlink()
    elif spoil == "unreadable result.json":
        (run / "jobs" / "full" / "dbt-alpha__abc" / "result.json").write_text("{")
    elif spoil == "log of a job not on disk":
        (run / "logs" / "no-skill.log").write_text("harbor output\n")
    elif spoil == "dropped trials of a job not on disk":
        (run / "dropped" / "no-skill" / "x__y").mkdir(parents=True)
    elif spoil == "no jobs":
        for path in sorted((run / "jobs").rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
    elif spoil == "no server manifest":
        (env.repo / "evals" / "manifest.json").unlink()
    elif spoil == "holdout trial without result.json":
        (run / "jobs" / "full" / "dbt-delta__run1234" / "agent").mkdir(parents=True)
    elif spoil == "dropped trial of a holdout task":
        (run / "dropped" / "full" / "dbt-delta__drop123").mkdir(parents=True)
    elif spoil == "dropped file named like a dev trial":  # a trial is a dir; a file is unknown
        (run / "dropped" / "full").mkdir(parents=True)
        (run / "dropped" / "full" / "dbt-alpha__drop123").write_text("dbt-delta trajectory\n")
    elif spoil.startswith("smoke") and spoil != "smoke log without its smoke job":
        smoke = run / "smoke" / "20261031T000000.000000Z" / "full"
        smoke.mkdir(parents=True)
        task = "dbt-delta"
        names = ["dbt-delta" if spoil == "smoke job naming a holdout task" else "dbt-alpha"]
        datasets = [{"path": "[redacted-home]/tasks", "task_names": names}]
        (smoke / "config.json").write_text(json.dumps({"job_name": "full", "datasets": datasets}))
        if spoil != "smoke job naming a holdout task":
            (smoke / f"{task}__smk1234").mkdir()
    elif spoil == "smoke log without its smoke job":  # Harbor failed before the job dir
        (run / "logs" / "smoke-full.log").write_text("dbt-delta output\n")
    elif spoil == "file in the smoke dir":
        (run / "smoke").mkdir()
        (run / "smoke" / "dbt-delta.json").write_text("{}")
    assert not pulled_whole(env)


def board_run(env: Env, *args: str) -> Path:
    """A finished `evals board` run on the server: two batch jobs holding trials of dev, other
    (in neither split) and holdout tasks, an interrupted trial, Harbor's logs, a dropped trial, a
    smoke job and a report; `args` are more evals arguments."""
    assert env.run("setup").returncode == 0
    (env.repo / "evals").mkdir(exist_ok=True)
    (env.repo / "evals" / "manifest.json").write_text(json.dumps(SERVER_MANIFEST))
    assert env.run("start", "smoke", "--", "board", "--budget", "1", *args).returncode == 0
    env.finish(0)
    run = env.repo / "runs" / "smoke"
    batches = {"batch-1a2b3c": ["dbt-alpha", "dbt-other"], "all": ["dbt-delta", LONG_DEV]}
    for job_name, tasks in batches.items():
        job = run / "jobs" / job_name
        job.mkdir(parents=True)
        names = [f"snowflake-labs/{task}" for task in tasks]
        (job / "config.json").write_text(json.dumps({"datasets": [{"task_names": names}]}))
        (job / "result.json").write_text(json.dumps({"trials": [f"{t}__x" for t in tasks]}))
        for task in tasks:
            trial = job / f"{task[:32].rstrip('-_')}__abc1234"
            (trial / "agent").mkdir(parents=True)
            (trial / "result.json").write_text(json.dumps({"task_name": f"snowflake-labs/{task}"}))
    (run / "jobs" / "all" / "dbt-delta__run9999").mkdir()  # interrupted: no result.json
    (run / "logs").mkdir()
    (run / "logs" / "all.log").write_text("dbt-delta output\n")
    (run / "dropped" / "all" / "dbt-delta__drop123").mkdir(parents=True)
    (run / "smoke" / "20261109T000000.000000Z" / "no-verifiers").mkdir(parents=True)
    (run / "reports" / "t1").mkdir(parents=True)
    return run


def test_pull_of_a_board_run_takes_the_reports_and_the_non_holdout_trials(env: Env):
    """ADR-0004: the registry holds the holdout tasks; their trials stay on the server for a
    human to upload, and nothing that names them comes back."""
    board_run(env)
    proc = env.run("pull", "smoke")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (env.log / "rsync.args").read_text().splitlines()
    long_trial = f"{LONG_DEV[:32].rstrip('-_')}__abc1234"
    assert args[3:-2] == [
        "--include=/reports/***",
        *(f"--include=/{f}" for f in ("run.log", "exit", "budget", "subcommand", "request.json")),
        "--include=/jobs/",
        "--include=/jobs/all/",
        f"--include=/jobs/all/{long_trial}/***",
        "--include=/jobs/batch-1a2b3c/",
        "--include=/jobs/batch-1a2b3c/dbt-alpha__abc1234/***",
        "--include=/jobs/batch-1a2b3c/dbt-other__abc1234/***",
        "--exclude=*",
    ]
    assert "dbt-delta" not in proc.stdout + proc.stderr + "\n".join(args)
    assert "holdout" in proc.stdout


def test_pull_of_a_board_run_without_a_readable_manifest_takes_the_reports_only(env: Env):
    """Fail closed: without the server's holdout list no trial can be shown to be outside it."""
    board_run(env)
    (env.repo / "evals" / "manifest.json").write_text("{")
    proc = env.run("pull", "smoke")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (env.log / "rsync.args").read_text().splitlines()
    assert not any(a.startswith("--include=/jobs") for a in args)
    assert args[-3] == "--exclude=*"


def test_a_board_pull_leaves_a_run_log_naming_a_holdout_task_on_the_server(env: Env):
    """`da-remote start` writes the evals arguments to run.log, a batch's `--task`s too."""
    run = board_run(env, "--task", "dbt-delta")
    assert "dbt-delta" in (run / "run.log").read_text()
    proc = env.run("pull", "smoke")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (env.log / "rsync.args").read_text().splitlines()
    assert "--include=/run.log" not in args
    assert "--include=/exit" in args and "--include=/reports/***" in args
    assert "dbt-delta" not in proc.stdout + proc.stderr + "\n".join(args)


def test_a_board_pull_of_a_live_run_leaves_its_run_log(env: Env):
    """A live run's log may grow, past the holdout check, before rsync copies it."""
    assert env.run("setup").returncode == 0
    (env.repo / "evals").mkdir(exist_ok=True)
    (env.repo / "evals" / "manifest.json").write_text(json.dumps(SERVER_MANIFEST))
    assert env.run("start", "smoke", "--", "board", "--budget", "1").returncode == 0
    proc = env.run("pull", "smoke")
    env.finish(0)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (env.log / "rsync.args").read_text().splitlines()
    assert "--include=/run.log" not in args


def test_a_board_pull_without_a_readable_manifest_leaves_the_run_log(env: Env):
    board_run(env)
    (env.repo / "evals" / "manifest.json").write_text("{")
    assert env.run("pull", "smoke").returncode == 0
    args = (env.log / "rsync.args").read_text().splitlines()
    assert "--include=/run.log" not in args


@pytest.mark.parametrize(
    "local_file",
    [
        "logs/all.log",
        "dropped/all/dbt-delta__drop123/result.json",
        "smoke/20261109T000000.000000Z/no-verifiers/config.json",
        "jobs/all/dbt-delta__abc1234/result.json",  # a holdout trial from elsewhere
        "jobs/all/config.json",  # a job file, which names every task
    ],
)
def test_a_board_pull_refuses_a_local_dir_holding_other_files(env: Env, local_file: str):
    """rsync's filters keep old local files, so holdout files already here would stay next to the
    pulled trials; pull refuses instead of deleting anything local."""
    board_run(env)
    local = Path(git("rev-parse", "--show-toplevel", cwd=env.local))
    path = local / "runs" / "smoke" / local_file
    path.parent.mkdir(parents=True)
    path.write_text("{}")
    proc = env.run("pull", "smoke")
    assert proc.returncode == 1
    assert "move runs/smoke aside" in proc.stderr
    assert "dbt-delta" not in proc.stderr
    assert not (env.log / "rsync.args").exists()
    assert path.is_file()


def test_a_board_pull_again_over_its_own_trials_is_fine(env: Env):
    board_run(env)
    local = Path(git("rev-parse", "--show-toplevel", cwd=env.local))
    trial = local / "runs" / "smoke" / "jobs" / "batch-1a2b3c" / "dbt-alpha__abc1234"
    (trial / "agent").mkdir(parents=True)
    (trial / "result.json").write_text("{}")
    (local / "runs" / "smoke" / "reports" / "t0").mkdir(parents=True)
    proc = env.run("pull", "smoke")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_push_copies_a_local_run_dir_to_the_server(env: Env):
    assert env.run("setup").returncode == 0
    local = Path(git("rev-parse", "--show-toplevel", cwd=env.local))
    proc = env.run("push", "smoke")
    assert proc.returncode == 1
    assert "no runs/smoke" in proc.stderr

    (local / "runs" / "smoke").mkdir(parents=True)
    proc = env.run("push", "smoke")
    assert proc.returncode == 0, proc.stdout
    assert (env.repo / "runs").is_dir()  # rsync creates only the last path component
    args = (env.log / "rsync.args").read_text().splitlines()
    assert args[-2:] == [f"{local}/runs/smoke/", f"da-server:{env.repo}/runs/smoke/"]


def test_push_never_touches_a_live_run_or_its_control_files(env: Env):
    assert env.run("setup").returncode == 0
    assert env.run("start", "smoke", "--", "ablate", "--budget", "1").returncode == 0
    local = Path(git("rev-parse", "--show-toplevel", cwd=env.local))
    (local / "runs" / "smoke").mkdir(parents=True)
    proc = env.run("push", "smoke")
    assert proc.returncode == 1
    assert "running" in proc.stdout
    assert not (env.log / "rsync.args").exists()

    env.finish(0)
    assert env.run("push", "smoke").returncode == 0
    args = (env.log / "rsync.args").read_text().splitlines()
    for control in ("run.pid", "run.sh", "run.log", "exit", "budget", "subcommand", "memory.log"):
        assert f"--exclude=/{control}" in args


def test_setup_clones_over_ssh_by_default():
    """The server reads the private repo with a deploy key, which GitHub accepts over SSH only."""
    text = DA_REMOTE.read_text()
    assert 'DA_REMOTE_REPO:-git@github.com:kevinWangSheng/data-agent.git}"' in text


def test_pull_outside_a_checkout_is_refused(env: Env, tmp_path: Path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    proc = subprocess.run(
        [str(DA_REMOTE), "pull", "smoke"],
        cwd=elsewhere,
        env=env.vars | {"GIT_CEILING_DIRECTORIES": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert "checkout" in proc.stderr
    assert not (env.log / "rsync.args").exists()


def test_the_script_is_shellcheck_clean():
    shellcheck = shutil.which("shellcheck")
    if shellcheck is None:
        pytest.skip("shellcheck not installed")
    proc = subprocess.run([shellcheck, str(DA_REMOTE)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout


# `benchmarks` and the benchmark lines of `check`: fake git (clones of the public benchmark repos;
# anything else goes to the real git), docker, uv and curl on the server record their calls.
FAKE_BENCH_GIT = """#!/usr/bin/env bash
printf '%s|LFS=%s\\n' "$*" "${GIT_LFS_SKIP_SMUDGE:-}" >> "$HOME/git.calls"
if [ "$1" = clone ] && [[ $* == *github.com* ]]; then
  dir="${@: -1}"
  mkdir -p "$dir/.git"
  echo upstream-head > "$dir/.git/FAKE_HEAD"
  case $dir in
    */DataAgentBench)
      mkdir -p "$dir/query_x"
      printf 'stub' > "$dir/query_x/data.db"
      printf '# path\\tsha256\\tsize\\nquery_x/data.db\\tabc\\t5\\n' > "$dir/dataset_manifest.tsv"
      ;;
    */data-eng-bench)
      mkdir -p "$dir/tasks/t1" && touch "$dir/tasks/t1/task.toml"
      ;;
  esac
  exit 0
fi
if [ "$1" = -C ] && [[ $2 == */da-benchmarks/* ]]; then
  d=$2
  shift 2
  case $1 in
    rev-parse) exec cat "$d/.git/FAKE_HEAD" 2>/dev/null ;;
    diff) [[ $d == */DataAgentBench ]] && printf 'query_x/data.db\\n%s' "${FAKE_DAB_EDITED:-}" ;;
    cat-file) exit 1 ;;
    checkout) echo "${@: -1}" > "$d/.git/FAKE_HEAD" ;;
  esac
  exit 0
fi
exec REAL_GIT "$@"
"""

# download.sh "fetches" the data file; the probe reports both databases up unless FAKE_DB_DOWN;
# `evals livesqlbench prepare` records the write credential it was given (FAKE_LSB_FAIL fails it)
# and `evals livesqlbench check` reports one ready and one missing item.
FAKE_BENCH_UV = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$HOME/uv.calls"
case "$*" in
  *download.sh*)
    if [ -n "${FAKE_DOWNLOAD_FAIL:-}" ]; then echo "  [FAIL] query_x/data.db"; exit 1; fi
    echo "  [ok  ] query_y/other.db"
    echo "  [get ] query_x/data.db (0.0 MB)"
    printf '12345' > query_x/data.db
    echo "All datasets present and verified."
    ;;
  *dab-requirements.txt*)
    cat > /dev/null
    printf '%s' "$PG_PASSWORD" > "$HOME/probe.password"
    if [ -n "${FAKE_DB_DOWN:-}" ]; then
      echo "postgres FAIL OperationalError: connection refused"; echo "mongodb ok"; exit 1
    fi
    if [ -n "${FAKE_PROBE_BROKEN:-}" ]; then echo "error: no interpreter found"; exit 2; fi
    echo "postgres ok"; echo "mongodb ok"
    ;;
  *"livesqlbench prepare"*)
    printf '%s' "${LSB_PG_WRITE_PASSWORD:-}" > "$HOME/lsb-prepare.password"
    if [ -n "${FAKE_LSB_FAIL:-}" ]; then echo "livesqlbench: the dump download failed"; exit 1; fi
    echo "tasks: 180 in tasks, 0 with a gold answer"
    ;;
  *"livesqlbench check"*)
    echo "  ok    LiveSQLBench data at 507d7d9: 54 of 54 asset files"
    echo "  FAIL  LiveSQLBench tasks: 0 in tasks, 0 with a gold answer"
    exit 1
    ;;
esac
"""

FAKE_DOCKER = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$HOME/docker.calls"
st="$HOME/docker-state"
mkdir -p "$st"
case $1 in
  info) exit 0 ;;
  image)
    # `image ls`: LiveSQLBench's database images, present only with FAKE_LSB_IMAGES.
    if [ "$2" = ls ]; then [ -n "${FAKE_LSB_IMAGES:-}" ] && echo 0123456789ab; exit 0; fi
    [ -e "$st/image" ]
    ;;
  build) touch "$st/image" ;;
  inspect) [ -e "$st/${@: -1}" ] && cat "$st/${@: -1}" ;;
  start) echo true > "$st/$2" ;;
  run)
    while [ $# -gt 0 ]; do [ "$1" = --name ] && name=$2; shift; done
    echo true > "$st/$name"
    printf '%s' "${POSTGRES_PASSWORD:-}" > "$st/$name.password"
    echo 0123456789ab
    ;;
esac
"""

FAKE_CURL = """#!/usr/bin/env bash
printf 401
"""

DEB_SHA = "a3278ad102829a6084dde086244a0ef665a8011c"
DAB_SHA = "6ad9d689393ff13b51a6bdcc0b98d1d4d8209f36"


@pytest.fixture
def bench(env: Env) -> Env:
    real_git = shutil.which("git")
    assert real_git
    server_bin = env.server / ".local" / "bin"
    write_exe(server_bin / "git", FAKE_BENCH_GIT.replace("REAL_GIT", real_git))
    write_exe(server_bin / "uv", FAKE_BENCH_UV)
    write_exe(server_bin / "docker", FAKE_DOCKER)
    write_exe(server_bin / "curl", FAKE_CURL)
    (env.repo / "evals").mkdir(parents=True)
    (env.repo / "evals" / "dab-requirements.txt").write_text("pymongo\n")
    return env


def calls(env: Env, tool: str) -> list[str]:
    path = env.server / f"{tool}.calls"
    return path.read_text().splitlines() if path.exists() else []


def test_benchmarks_prepares_both_benchmarks_and_the_dab_databases(bench: Env):
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    base = bench.server / "da-benchmarks"
    git_calls = calls(bench, "git")
    for url, path in [
        ("https://github.com/Snowflake-Labs/data-eng-bench.git", base / "data-eng-bench"),
        ("https://github.com/ucbepic/DataAgentBench.git", base / "DataAgentBench"),
    ]:
        assert f"clone --quiet {url} {path}|LFS=1" in git_calls
    assert (base / "data-eng-bench" / ".git" / "FAKE_HEAD").read_text().strip() == DEB_SHA
    assert (base / "DataAgentBench" / ".git" / "FAKE_HEAD").read_text().strip() == DAB_SHA

    uv_calls = calls(bench, "uv")
    assert "run -q --no-project --with huggingface_hub>=0.23 bash download.sh" in uv_calls
    assert "[get ] query_x/data.db" in proc.stdout
    assert "[ok  ]" not in proc.stdout  # matched files are not listed one by one
    for setting in ("process ", "clean ", "smudge ", "required false"):
        assert f"-C {base / 'DataAgentBench'} config filter.lfs.{setting}|LFS=" in git_calls
    assert "only the downloaded data differs from the LFS stubs" in proc.stdout

    docker = calls(bench, "docker")
    assert f"build -q -t python-data:3.12 {base / 'DataAgentBench'}" in docker
    runs = [c for c in docker if c.startswith("run ")]
    assert len(runs) == 2
    for c in runs:
        published = [a for a in c.split() if a.count(":") == 2 and not a.endswith(":ro")]
        assert published and all(p.startswith("127.0.0.1:") for p in published)
        assert f"{base / 'DataAgentBench'}:{base / 'DataAgentBench'}:ro" in c
    assert "--name da-dab-postgres" in runs[0] and "postgres:17" in runs[0]
    assert "--name da-dab-mongo" in runs[1] and "mongo:8" in runs[1]

    settings = bench.server / ".config" / "data-agent" / "dab.env"
    assert settings.stat().st_mode & 0o777 == 0o600
    password = next(
        line.split("=", 1)[1]
        for line in settings.read_text().splitlines()
        if line.startswith("PG_PASSWORD=")
    )
    assert len(password) == 32
    assert password not in proc.stdout + proc.stderr
    assert not any(password in c for c in docker)  # off the command line
    state = bench.server / "docker-state"
    assert (state / "da-dab-postgres.password").read_text() == password
    assert (bench.server / "probe.password").read_text() == password
    for tool in ("psql", "mongorestore"):
        assert os.access(base / "bin" / tool, os.X_OK)
    assert "postgres ok" in proc.stdout and "mongodb ok" in proc.stdout
    assert "--tasks-dir ../da-benchmarks/data-eng-bench/tasks" in proc.stdout


@pytest.mark.parametrize(
    ("tool", "container"), [("psql", "da-dab-postgres"), ("mongorestore", "da-dab-mongo")]
)
def test_the_loader_wrappers_leave_the_mcp_stream_alone(bench: Env, tool: str, container: str):
    """DAB's loaders run inside its MCP server; a wrapper that passed stdin to `docker exec -i`
    swallowed the MCP handshake, and the server never connected (ticket 21, bookreview run)."""
    assert bench.run("benchmarks").returncode == 0
    recorder = bench.tmp / "docker-bin" / "docker"
    write_exe(recorder, '#!/usr/bin/env bash\nprintf \'%s\\n\' "$*" > "$OUT"\ncat > "$OUT.stdin"\n')
    out = bench.tmp / f"{tool}.args"
    proc = subprocess.run(
        [str(bench.server / "da-benchmarks" / "bin" / tool), "-d", "db", "-f", "/x.sql"],
        input="initialize request",
        env=os.environ
        | {"PATH": f"{recorder.parent}{os.pathsep}{os.environ['PATH']}", "OUT": str(out)},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    args = out.read_text().split()
    assert args[0] == "exec" and "-i" not in args and container in args
    assert args[-4:] == ["-d", "db", "-f", "/x.sql"]
    assert Path(f"{out}.stdin").read_text() == ""


def test_the_dab_mongo_runs_no_server_javascript_and_restarts(bench: Env):
    # A `$where` query once crashed mongod in its JS engine (SIGILL) and nothing brought it back.
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    mongo = next(c for c in calls(bench, "docker") if c.startswith("run ") and "mongo:8" in c)
    args = mongo.split()
    image_at = args.index("mongo:8")
    docker_args, mongod_args = args[:image_at], args[image_at + 1 :]
    assert docker_args[docker_args.index("--restart") + 1] == "unless-stopped"
    assert "--noscripting" in mongod_args
    assert mongod_args[mongod_args.index("--wiredTigerCacheSizeGB") + 1] == "0.5"


def test_benchmarks_skips_what_is_ready(bench: Env):
    assert bench.run("benchmarks").returncode == 0
    settings = bench.server / ".config" / "data-agent" / "dab.env"
    before = settings.read_text()
    for tool in ("git", "uv", "docker"):
        (bench.server / f"{tool}.calls").unlink()
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert settings.read_text() == before  # the password stays the one the database has
    assert not any(c.startswith("clone") or " checkout " in c for c in calls(bench, "git"))
    # The data is hashed again every time: a size check misses a changed byte.
    assert sum("download.sh" in c for c in calls(bench, "uv")) == 1
    assert not any(c.startswith(("build", "run", "start")) for c in calls(bench, "docker"))
    assert proc.stdout.count("already") == 5


def test_benchmarks_starts_stopped_containers(bench: Env):
    assert bench.run("benchmarks").returncode == 0
    (bench.server / "docker-state" / "da-dab-mongo").write_text("false\n")
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "start da-dab-mongo" in calls(bench, "docker")
    assert "da-dab-mongo: started" in proc.stdout


def test_benchmarks_names_tracked_dab_changes_besides_the_data(bench: Env):
    proc = bench.run("benchmarks", FAKE_DAB_EDITED="common_scaffold/config.py\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "1 tracked file(s) changed besides the data" in proc.stdout
    assert "common_scaffold/config.py" in proc.stdout


def test_benchmarks_stops_when_dab_download_fails(bench: Env):
    proc = bench.run("benchmarks", FAKE_DOWNLOAD_FAIL="1")
    assert proc.returncode == 1
    assert "download.sh failed" in proc.stdout
    assert "[FAIL] query_x/data.db" in proc.stdout
    assert not any(c.startswith(("build", "run")) for c in calls(bench, "docker"))


def test_benchmarks_needs_the_repo(bench: Env):
    shutil.rmtree(bench.repo / "evals")
    proc = bench.run("benchmarks")
    assert proc.returncode == 1
    assert "da-remote setup" in proc.stdout
    assert calls(bench, "git") == []


@pytest.mark.parametrize("args", [["benchmarks", "x"], ["check", "x"]])
def test_benchmarks_and_check_take_no_arguments(env: Env, args: list[str]):
    proc = env.run(*args)
    assert proc.returncode == 2
    assert "usage" in proc.stderr
    assert env.ssh_calls() == 0


def test_check_reports_the_benchmarks(bench: Env):
    proc = bench.run("check")
    for missing in [
        "FAIL  data-eng-bench missing",
        "FAIL  no data-eng-bench tasks",
        "FAIL  DataAgentBench missing",
        "FAIL  no image python-data:3.12",
        "FAIL  DAB database settings missing",
    ]:
        assert missing in proc.stdout, proc.stdout

    assert bench.run("benchmarks").returncode == 0
    proc = bench.run("check")
    for ready in [
        "ok    data-eng-bench at a3278ad",
        "ok    data-eng-bench tasks: 1",
        "ok    DataAgentBench at 6ad9d68",
        "ok    DAB data: all 1 files of dataset_manifest.tsv, sizes match",
        "ok    image python-data:3.12",
        "ok    DAB database settings present, mode 600",
        "ok    postgres and mongodb reachable",
    ]:
        assert ready in proc.stdout

    (bench.server / "da-benchmarks" / "DataAgentBench" / "query_x" / "data.db").write_text("x")
    proc = bench.run("check", FAKE_DB_DOWN="1")
    assert "FAIL  DAB data: 1 of 1 files missing or of the wrong size" in proc.stdout
    assert "FAIL  DAB databases not both reachable (exit 1)" in proc.stdout
    assert "postgres FAIL OperationalError" in proc.stdout


def test_a_probe_that_cannot_run_is_not_reachable(bench: Env):
    """A probe that never got to connect (uv or its packages failed) proves nothing."""
    assert bench.run("benchmarks").returncode == 0
    proc = bench.run("check", FAKE_PROBE_BROKEN="1")
    assert "FAIL  DAB databases not both reachable (exit 2)" in proc.stdout
    assert "no interpreter found" in proc.stdout
    assert "postgres and mongodb reachable" not in proc.stdout


def test_a_dab_run_gets_dab_packages_and_database_settings(env: Env):
    assert env.run("setup").returncode == 0
    proc = env.run("start", "smoke", "--", "dab", "--budget", "1")
    assert proc.returncode == 1
    assert "da-remote benchmarks" in proc.stdout
    assert not (env.repo / "runs" / "smoke").exists()

    (env.server / ".config" / "data-agent" / "dab.env").write_text("DATA_AGENT_SMOKE=dab\n")
    assert env.run("start", "smoke", "--", "dab", "--budget", "1").returncode == 0
    env.wait_for_evals()
    uv_args = (env.server / "uv.last").read_text().split("\n")[:-1]
    assert uv_args == [
        *("run", "--no-sync", "--with-requirements", "evals/dab-requirements.txt"),
        *("python", "-m", "evals", "dab", "--budget", "1"),
    ]
    env.finish(0)
    assert "env loaded: dab" in (env.repo / "runs" / "smoke" / "run.log").read_text()


def test_exec_masks_server_addresses_in_the_command_output(env: Env):
    env.repo.mkdir(parents=True)
    proc = env.run("exec", "--", "bash", "-c", "echo inet 192.0.2.10; echo inet6 2001:db8::5 >&2")
    assert proc.returncode == 0
    assert "192.0.2.10" not in proc.stdout + proc.stderr
    assert "2001:db8::5" not in proc.stdout + proc.stderr
    assert proc.stdout.splitlines() == ["inet <server>", "inet6 <server>"]


@pytest.mark.parametrize("code", [1, 3, 42])
def test_exec_returns_the_remote_exit_code(env: Env, code: int):
    env.repo.mkdir(parents=True)
    assert env.run("exec", "--", "bash", "-c", f"exit {code}").returncode == code


def test_exec_args_arrive_verbatim_in_the_repo_dir(env: Env):
    env.repo.mkdir(parents=True)
    args = ["a b", "it's", 'say "hi"', "x; touch pwned", "$(touch pwned2)", "*", ""]
    proc = env.run("exec", "--", "bash", "-c", 'pwd; printf "[%s]\\n" "$@"', "_", *args)
    assert proc.returncode == 0, proc.stdout
    lines = proc.stdout.splitlines()
    assert lines[0] == str(env.repo)
    assert lines[1:] == [f"[{a}]" for a in args]
    for where in (env.local, env.server, env.repo):
        assert not (where / "pwned").exists() and not (where / "pwned2").exists()


def test_exec_without_the_repo_dir_runs_nothing(env: Env):
    proc = env.run("exec", "--", "touch", "ran")
    assert proc.returncode == 1
    assert "setup" in proc.stdout
    assert not (env.server / "ran").exists()


@pytest.mark.parametrize("args", [["exec"], ["exec", "--"], ["exec", "ls"], ["exec", "ls", "--"]])
def test_exec_usage_errors_exit_2_without_connecting(env: Env, args: list[str]):
    proc = env.run(*args)
    assert proc.returncode == 2
    assert "usage" in proc.stderr
    assert env.ssh_calls() == 0


def test_exec_takes_a_dash_word_as_the_command_not_an_option(env: Env):
    env.repo.mkdir(parents=True)
    proc = env.run("exec", "--", "-a", "x", "echo", "hi")
    assert proc.returncode == 127
    assert "hi" not in proc.stdout.splitlines()


def test_exec_runs_in_the_default_home_relative_repo_dir(env: Env):
    env.repo.mkdir(parents=True)
    proc = env.run("exec", "--", "pwd", DA_REMOTE_DIR="~/data-agent")
    assert proc.returncode == 0, proc.stdout
    assert proc.stdout.splitlines() == [str(env.repo)]


# --- LiveSQLBench (ticket 128) ---

LSB_ENV = Path(".config") / "data-agent" / "livesqlbench.env"


def lsb_password(env: Env) -> str:
    lines = (env.server / LSB_ENV).read_text().splitlines()
    return next(
        line.split("=", 1)[1] for line in lines if line.startswith("LSB_PG_WRITE_PASSWORD=")
    )


def test_benchmarks_writes_the_livesqlbench_credential_and_prepares_its_tasks(bench: Env):
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (bench.server / LSB_ENV).stat().st_mode & 0o777 == 0o600
    password = lsb_password(bench)
    assert len(password) == 32 and password.isalnum()
    assert password not in proc.stdout + proc.stderr
    # Only `prepare` gets it, from the environment; never on a command line.
    assert (bench.server / "lsb-prepare.password").read_text() == password
    assert not any(password in c for c in calls(bench, "uv") + calls(bench, "docker"))
    base = bench.server / "da-benchmarks"
    prepare = (
        f"run --no-sync python -m evals livesqlbench prepare --root {base / 'livesqlbench'} "
        f"--answers {base / 'livesqlbench-answers.jsonl'}"
    )
    assert prepare in calls(bench, "uv")
    assert "LiveSQLBench answers: none at" in proc.stdout
    assert "tasks: 180 in tasks" in proc.stdout
    assert "LiveSQLBench: --tasks-dir ../da-benchmarks/livesqlbench/tasks (query" in proc.stdout
    assert "../da-benchmarks/livesqlbench/tasks-inline for its query tasks" in proc.stdout
    assert "--tasks-dir ../da-benchmarks/livesqlbench-full/tasks" in proc.stdout


def test_benchmarks_prepares_and_check_checks_livesqlbench_full_once_its_root_exists(bench: Env):
    """Ticket 168: Full (a dump and 22 images) only after a human made its ROOT, having checked
    the disk; until then neither `benchmarks` nor `check` touches it."""
    (bench.repo / ".git").mkdir()
    base = bench.server / "da-benchmarks"
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "LiveSQLBench Full: not prepared" in proc.stdout
    bench.run("check")
    assert not any("--variant full" in c for c in calls(bench, "uv"))

    (base / "livesqlbench-full").mkdir()
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    full = (
        "run --no-sync python -m evals livesqlbench prepare --variant full "
        f"--root {base / 'livesqlbench-full'} --answers {base / 'livesqlbench-full-answers.jsonl'}"
    )
    assert full in calls(bench, "uv")
    assert "LiveSQLBench Full answers: none at" in proc.stdout
    bench.run("check")
    check = f"check --variant full --root {base / 'livesqlbench-full'}"
    assert any(check in c for c in calls(bench, "uv"))


def test_benchmarks_keeps_the_livesqlbench_credential(bench: Env):
    assert bench.run("benchmarks").returncode == 0
    before = (bench.server / LSB_ENV).read_text()
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (bench.server / LSB_ENV).read_text() == before
    assert "LiveSQLBench write credential: kept in" in proc.stdout


def test_benchmarks_names_the_livesqlbench_answers_a_human_put_there(bench: Env):
    answers = bench.server / "da-benchmarks" / "livesqlbench-answers.jsonl"
    answers.parent.mkdir(parents=True)
    answers.write_text("{}\n")
    proc = bench.run("benchmarks")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"LiveSQLBench answers: {answers}" in proc.stdout
    assert "LiveSQLBench answers: none at" not in proc.stdout


def test_benchmarks_mints_no_credential_for_existing_livesqlbench_images(bench: Env):
    proc = bench.run("benchmarks", FAKE_LSB_IMAGES="1")
    assert proc.returncode == 1
    assert "their password is lost" in proc.stdout
    assert not (bench.server / LSB_ENV).exists()
    assert not any("livesqlbench prepare" in c for c in calls(bench, "uv"))


def test_benchmarks_stops_when_livesqlbench_prepare_fails(bench: Env):
    proc = bench.run("benchmarks", FAKE_LSB_FAIL="1")
    assert proc.returncode == 1
    assert "the dump download failed" in proc.stdout
    assert "LiveSQLBench prepare failed (exit 1)" in proc.stdout
    assert "benchmarks: ready" not in proc.stdout


def test_check_reports_livesqlbench_readiness(bench: Env):
    (bench.repo / ".git").mkdir()
    proc = bench.run("check")
    assert "FAIL  LiveSQLBench write credential missing (da-remote benchmarks)" in proc.stdout
    assert "ok    LiveSQLBench data at 507d7d9" in proc.stdout
    assert "FAIL  LiveSQLBench tasks: 0 in tasks" in proc.stdout
    root = bench.server / "da-benchmarks" / "livesqlbench"
    check = f"run -q --no-sync python -m evals livesqlbench check --variant lite --root {root}"
    assert check in calls(bench, "uv")

    assert bench.run("benchmarks").returncode == 0
    proc = bench.run("check")
    assert "ok    LiveSQLBench write credential present, mode 600" in proc.stdout
    assert lsb_password(bench) not in proc.stdout
    (bench.server / LSB_ENV).chmod(0o644)
    assert "FAIL  LiveSQLBench write credential mode 644" in bench.run("check").stdout


def test_check_without_the_repo_cannot_read_livesqlbench_readiness(bench: Env):
    proc = bench.run("check")
    assert "FAIL  LiveSQLBench readiness unknown: needs the repo" in proc.stdout


@pytest.mark.parametrize("flag", [["--benchmark", "livesqlbench"], ["--benchmark=livesqlbench"]])
def test_a_livesqlbench_ablate_run_gets_the_write_credential(env: Env, flag: list[str]):
    assert env.run("setup").returncode == 0
    proc = env.run("start", "smoke", "--", "ablate", *flag, "--budget", "1")
    assert proc.returncode == 1
    assert "no LiveSQLBench write credential" in proc.stdout
    assert not (env.repo / "runs" / "smoke").exists()

    (env.server / LSB_ENV).write_text("DATA_AGENT_SMOKE=lsb\n")
    assert env.run("start", "smoke", "--", "ablate", *flag, "--budget", "1").returncode == 0
    env.wait_for_evals()
    env.finish(0)
    assert "env loaded: lsb" in (env.repo / "runs" / "smoke" / "run.log").read_text()


@pytest.mark.parametrize(
    "args",
    [
        ["ablate"],
        ["ablate", "--benchmark", "data-eng-bench"],
        ["board", "--benchmark", "livesqlbench"],
    ],
)
def test_other_runs_do_not_get_the_livesqlbench_credential(env: Env, args: list[str]):
    assert env.run("setup").returncode == 0
    (env.server / LSB_ENV).write_text("DATA_AGENT_SMOKE=lsb\n")
    assert env.run("start", "smoke", "--", *args, "--budget", "1").returncode == 0
    env.wait_for_evals()
    env.finish(0)
    log = (env.repo / "runs" / "smoke" / "run.log").read_text()
    assert "env loaded: yes" in log and "env loaded: lsb" not in log


# --- ticket 136: the oracle and parity check ---


def test_a_livesqlbench_parity_run_gets_the_write_credential(env: Env):
    """Both verifiers it runs need the write role (evals.livesqlbench_parity)."""
    assert env.run("setup").returncode == 0
    args = ("livesqlbench-parity", "run", "--root", "../da-benchmarks/livesqlbench")
    proc = env.run("start", "smoke", "--", *args, "--out", "runs/smoke")
    assert proc.returncode == 1
    assert "no LiveSQLBench write credential" in proc.stdout

    (env.server / LSB_ENV).write_text("DATA_AGENT_SMOKE=lsb\n")
    proc = env.run("start", "smoke", "--", *args, "--out", "runs/smoke")
    assert proc.returncode == 0, proc.stdout
    env.wait_for_evals()
    env.finish(0)
    assert "env loaded: lsb" in (env.repo / "runs" / "smoke" / "run.log").read_text()


def test_a_single_shot_baseline_run_gets_the_write_credential(env: Env):
    """Ticket 138: a Harbor run of the LiveSQLBench tasks, whose verifiers need the write role."""
    assert env.run("setup").returncode == 0
    args = ("lsb-single-shot", "--tasks-dir", "t", "--split", "dev", "--out", "runs/smoke")
    proc = env.run("start", "smoke", "--", *args, "--budget", "3")
    assert proc.returncode == 1
    assert "no LiveSQLBench write credential" in proc.stdout

    (env.server / LSB_ENV).write_text("DATA_AGENT_SMOKE=lsb\n")
    proc = env.run("start", "smoke", "--", *args, "--budget", "3")
    assert proc.returncode == 0, proc.stdout
    env.wait_for_evals()
    env.finish(0)
    assert "env loaded: lsb" in (env.repo / "runs" / "smoke" / "run.log").read_text()


def test_pull_of_a_livesqlbench_parity_run_takes_the_summary_only(env: Env):
    """Its scratch is outside runs/ already; a pull still brings back only the reports, the run
    log and the control files, as for any subcommand it cannot judge."""
    assert env.run("setup").returncode == 0
    (env.server / LSB_ENV).write_text("DATA_AGENT_SMOKE=lsb\n")
    args = ("livesqlbench-parity", "run", "--root", "r", "--out", "runs/smoke")
    assert env.run("start", "smoke", "--", *args).returncode == 0
    env.finish(0)
    proc = env.run("pull", "smoke")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "summary only" in proc.stdout
    assert (env.log / "rsync.args").read_text().splitlines()[3:-2] == SUMMARY_FILTERS
