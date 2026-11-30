"""`da-remote pull-submission <name>` (ticket 172) without a server, on `tests/test_da_remote.py`'s
fake ssh and rsync: only runs/<name>/submission/*.jsonl.gz comes back, nothing is printed but names
and byte sizes, and a file already here is never overwritten."""

from pathlib import Path

import pytest

from tests.test_da_remote import Env, git

SECRET_LINE = "SELECT 'every trajectory is in here'"


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def server_run(env: Env) -> Path:
    """A server run with two submission files, a stray file beside them, and the job dir."""
    run = env.repo / "runs" / "full"
    sub = run / "submission"
    sub.mkdir(parents=True)
    (sub / "attempt-1.jsonl.gz").write_text(SECRET_LINE)
    (sub / "attempt-2.jsonl.gz").write_text(SECRET_LINE + "!")
    (sub / "notes.txt").write_text("stray")
    (sub / "nested.jsonl.gz").mkdir()
    (run / "jobs" / "full" / "lsb-x__a").mkdir(parents=True)
    return run


def local_root(env: Env) -> Path:
    return Path(git("rev-parse", "--show-toplevel", cwd=env.local))


def test_only_the_submission_files_come_back_with_names_and_sizes(env: Env):
    server_run(env)
    proc = env.run("pull-submission", "full")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (env.log / "rsync.args").read_text().splitlines()
    assert args[3:-2] == [
        "--include=/attempt-1.jsonl.gz",
        "--include=/attempt-2.jsonl.gz",
        "--exclude=*",
    ]
    local = local_root(env)
    assert args[-2:] == [
        f"da-server:{env.repo}/runs/full/submission/",
        f"{local}/runs/full/submission/",
    ]
    out = proc.stdout + proc.stderr
    assert "attempt-1.jsonl.gz 36 bytes" in out
    assert "attempt-2.jsonl.gz 37 bytes" in out
    assert SECRET_LINE not in out
    assert "notes.txt" not in out
    assert "jobs" not in out


def test_an_existing_local_file_is_refused_before_copying(env: Env):
    server_run(env)
    mine = local_root(env) / "runs" / "full" / "submission" / "attempt-2.jsonl.gz"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine")
    proc = env.run("pull-submission", "full")
    assert proc.returncode == 1
    assert "attempt-2.jsonl.gz exists here" in proc.stderr
    assert not (env.log / "rsync.args").exists()
    assert mine.read_text() == "mine"


def test_a_run_without_submission_files_is_refused(env: Env):
    (env.repo / "runs" / "full" / "submission").mkdir(parents=True)
    proc = env.run("pull-submission", "full")
    assert proc.returncode == 1
    assert "no *.jsonl.gz" in proc.stderr
    assert not (env.log / "rsync.args").exists()


def test_a_run_without_a_submission_dir_is_refused(env: Env):
    proc = env.run("pull-submission", "full")
    assert proc.returncode == 1
    assert "no runs/full/submission on the server" in proc.stderr
    assert not (env.log / "rsync.args").exists()


@pytest.mark.parametrize("args", [[], ["a", "b"], ["../x"]])
def test_bad_arguments_are_refused_without_connecting(env: Env, args: list[str]):
    proc = env.run("pull-submission", *args)
    assert proc.returncode == 2
    assert env.ssh_calls() == 0
