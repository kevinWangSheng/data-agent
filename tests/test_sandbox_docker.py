"""The docker backend on real Docker (ticket 97): network on and off, nothing of the host outside
the workspace, files the sandbox writes show on the host, dbt parses with the stub profile.

colima mounts only $HOME into its VM: a directory elsewhere (pytest's tmp_path, under
/var/folders) is empty in the container, so these workspaces live under ~/.cache.
"""

import os
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

from data_agent.dbt_execute import DbtExecutor, DbtRun
from data_agent.gateway import QueryResult
from data_agent.run_config import REPO_ROOT, skills_path
from data_agent.sandbox import (
    RUN_LABEL,
    SANDBOX_IMAGE,
    DockerSandbox,
    Execution,
    QueryResults,
    execute_tool,
    labelled,
    remove_run_containers,
    skill_text,
)
from data_agent.web.launcher import prepare_workspace
from data_agent.web.sources import DataSource

pytestmark = pytest.mark.integration

TESTS_ROOT = Path.home() / ".cache" / "data-agent-tests"


@pytest.fixture(scope="module", autouse=True)
def image() -> None:
    """Built (or found in the build cache) once per test run, so it matches the Dockerfile."""
    subprocess.run(
        ["docker", "build", "-q", "-t", SANDBOX_IMAGE, str(REPO_ROOT / "sandbox-image")],
        check=True,
        capture_output=True,
        timeout=1800,
    )


@pytest.fixture
def root() -> Iterator[Path]:
    TESTS_ROOT.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(dir=TESTS_ROOT))
    (path / "workspace").mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def sandboxes() -> Iterator[list[DockerSandbox]]:
    """The sandboxes a test makes; their containers are removed after it."""
    made: list[DockerSandbox] = []
    yield made
    for sandbox in made:
        remove_run_containers(sandbox.run_id)


def make(sandboxes: list[DockerSandbox], root: Path, network: bool = False) -> DockerSandbox:
    sandbox = DockerSandbox(
        root / "workspace", skills_path("skills"), f"test-{uuid.uuid4().hex[:8]}", network
    )
    sandboxes.append(sandbox)
    return sandbox


def run(sandbox: DockerSandbox, command: str, timeout: float = 300) -> Execution:
    return sandbox.execute(command, timeout)


def running(sandbox: DockerSandbox) -> Execution:
    """The command line of every process in the container, one per line. From /proc: the image
    has no `ps`."""
    listing = run(sandbox, 'for f in /proc/[0-9]*/cmdline; do tr "\\0" " " < "$f"; echo; done')
    assert listing.exit_code == 0 and "bash" in listing.stdout, listing
    return listing


# Reinstalled, so pip has to download it even though the image has it already.
INSTALL = (
    "pip install --no-cache-dir --disable-pip-version-check --timeout 20 --retries 0 "
    "--force-reinstall --no-deps six"
)


def test_pip_install_works_with_the_network_on(root: Path, sandboxes: list[DockerSandbox]) -> None:
    done = run(make(sandboxes, root, network=True), f"{INSTALL} && python -c 'import six'")
    assert done.exit_code == 0, done.stderr


def test_pip_install_fails_with_the_network_off(root: Path, sandboxes: list[DockerSandbox]) -> None:
    done = run(make(sandboxes, root), INSTALL)
    assert done.exit_code != 0


def test_nothing_outside_the_workspace_is_visible(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    (root / "outside-secret-marker.txt").write_text("secret")
    sandbox = make(sandboxes, root)
    done = run(
        sandbox,
        "cat ../outside-secret-marker.txt; "
        "find / -xdev -name 'outside-secret-marker*' 2>/dev/null; "
        f"ls {root} {Path.home()} 2>&1; env",
    )
    assert "secret\n" not in done.stdout
    assert "outside-secret-marker.txt\n" not in done.stdout
    assert "No such file or directory" in done.stdout
    assert "DATA_AGENT" not in done.stdout
    # The Skills are there, and read-only.
    skills = run(sandbox, "ls /skills/dbt-workflow && touch /skills/x")
    assert "scan_project.py" in skills.stdout and skills.exit_code != 0


def test_files_the_sandbox_writes_show_in_the_workspace(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    sandbox = make(sandboxes, root)
    done = run(sandbox, "mkdir -p outputs && echo made > outputs/report.txt")
    assert done.exit_code == 0, done.stderr
    assert (root / "workspace" / "outputs" / "report.txt").read_text() == "made\n"


def test_dbt_parses_the_workspace_project_with_the_stub_profile(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    shutil.copytree(REPO_ROOT / "tests" / "fixtures" / "dbt_shop", root / "workspace" / "shop")
    done = run(make(sandboxes, root), "cd shop && dbt parse")
    assert done.exit_code == 0, done.stdout + done.stderr


def test_dbt_parses_two_workspace_projects_with_different_profiles(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    for name in ("shop", "billing"):
        project = root / "workspace" / name
        project.mkdir()
        (project / "dbt_project.yml").write_text(
            f"name: {name}\nversion: '1.0.0'\nconfig-version: 2\nprofile: {name}\n"
        )
    sandbox = make(sandboxes, root)
    for name in ("shop", "billing"):
        done = run(
            sandbox,
            f"python3 /skills/dbt-workflow/validate_project.py /workspace/{name}",
        )
        assert done.exit_code == 0, done.stdout + done.stderr


def test_timeout_stops_the_command_in_the_container(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    sandbox = make(sandboxes, root)
    done = run(sandbox, "echo started; sleep 60", timeout=2)
    assert done.timed_out and done.stdout == "started\n"
    left = running(sandbox)
    assert "sleep 60" not in left.stdout


def test_a_command_that_ignores_term_is_killed_and_times_out(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    sandbox = make(sandboxes, root)
    done = run(sandbox, "trap '' TERM; echo started; sleep 60", timeout=2)
    assert done.timed_out and done.stdout == "started\n"


def test_a_child_that_ignores_term_is_killed_with_the_command(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    """Codex review, round 2: `timeout` stops waiting once the shell dies; the child it leaves
    must not live on in the container."""
    sandbox = make(sandboxes, root)
    child = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    done = run(sandbox, f'python3 -c "{child}" & wait', timeout=2)
    assert done.timed_out
    left = running(sandbox)
    assert "time.sleep(60)" not in left.stdout, left.stdout


def test_data_files_go_into_a_data_directory_the_sandbox_made(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    """Commands run as the host's user, so the host can still write in what they make."""
    sandbox = make(sandboxes, root)
    results = QueryResults()
    result_id = results.add(QueryResult(["x"], [(1,)]))
    execute_tool(sandbox, results, "mkdir -p data && echo old > data/query_1.csv", 60, [])
    reply = execute_tool(sandbox, results, "cat data/query_1.csv", 60, [result_id])
    assert reply == "exit_code: 0\nstdout:\nx\n1\n"
    owner = (root / "workspace" / "data").stat().st_uid
    assert owner == os.getuid()


def test_the_skills_are_a_read_only_copy_at_the_paths_the_skills_name(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    """Ticket 163: the Skills are copied in (a bind's source is on the daemon's host), at
    /skills and at each path the Skill tool names a Skill by, whose parents the image does not
    have; the copy is root's and nothing in it can be changed, while its scripts run."""
    plugin = root / "plugins" / "acme"
    shutil.copytree(skills_path("skills") / "dbt-workflow", plugin / "skills" / "dbt-workflow")
    # Kept private on the host: still readable by the sandbox's user (da-review round 1).
    subprocess.run(["chmod", "-R", "go-rwx", str(plugin)], check=True)
    target = str(plugin)
    sandbox = DockerSandbox(
        root / "workspace",
        skills_path("skills"),
        f"test-{uuid.uuid4().hex[:8]}",
        skill_mounts=((str(plugin), target),),
    )
    sandboxes.append(sandbox)
    skill = f"{target}/skills/dbt-workflow"
    read = run(sandbox, f"head -1 {skill}/SKILL.md && head -1 /skills/dbt-workflow/SKILL.md")
    assert read.exit_code == 0 and read.stdout.count("---") == 2, read
    owners = run(sandbox, f"stat -c '%u %g %A' {skill} {skill}/SKILL.md /skills")
    assert owners.exit_code == 0 and len(owners.stdout.splitlines()) == 3, owners
    for line in owners.stdout.splitlines():
        uid, gid, mode = line.split()
        assert (uid, gid) == ("0", "0") and "w" not in mode, owners.stdout
    for write in (
        f"echo x > {skill}/SKILL.md",
        f"echo x >> {skill}/SKILL.md",
        f"touch {skill}/new.txt",
        f"rm -f {skill}/SKILL.md",
        f"mv {skill} {target}/moved",
        f"chmod u+w {skill}/SKILL.md",
        "touch /skills/x",
        "rm -rf /skills/dbt-workflow",
    ):
        done = run(sandbox, write)
        assert done.exit_code != 0, f"{write}: {done}"
    script = skill_text(
        sandbox, "dbt-workflow", 'python3 "${CLAUDE_SKILL_DIR}/scan_project.py" /workspace'
    )
    ran = run(sandbox, script.replace("/skills/dbt-workflow", skill))
    assert ran.exit_code == 0, ran.stdout + ran.stderr
    builtin = run(sandbox, script)
    assert builtin.exit_code == 0, builtin.stdout + builtin.stderr


def test_the_runs_container_is_removed(root: Path, sandboxes: list[DockerSandbox]) -> None:
    sandbox = make(sandboxes, root)
    run(sandbox, "true")
    assert labelled(f"{RUN_LABEL}={sandbox.run_id}")
    remove_run_containers(sandbox.run_id)
    assert labelled(f"{RUN_LABEL}={sandbox.run_id}") == []


# Started in a session of its own two ways: `setsid`, and Python's start_new_session.
ESCAPED = (
    "setsid sleep 600 & "
    'python3 -c \'import subprocess; subprocess.Popen(["sleep", "601"], '
    "start_new_session=True)'; "
    "sleep 60"
)


def test_processes_that_left_the_commands_process_group_are_killed_at_the_timeout(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    """Codex PR review, round 1 return: the kill reached only `timeout`'s process group, so a
    process in a session of its own lived on in the container the run keeps using."""
    sandbox = make(sandboxes, root)
    done = run(sandbox, ESCAPED, timeout=2)
    assert done.timed_out
    left = running(sandbox)
    assert "sleep 600" not in left.stdout and "sleep 601" not in left.stdout, left.stdout


def test_a_process_an_earlier_call_left_running_outlives_a_later_timeout(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    """Processes stay between calls (the tool says so); a timeout ends only its command's."""
    sandbox = make(sandboxes, root)
    assert run(sandbox, "setsid sleep 602 >/dev/null 2>&1 &").exit_code == 0
    assert run(sandbox, "sleep 60", timeout=2).timed_out
    left = running(sandbox)
    assert "sleep 602" in left.stdout, left.stdout


def test_a_web_dbt_runs_database_and_profiles_are_out_of_the_sandboxs_reach(
    root: Path, sandboxes: list[DockerSandbox]
) -> None:
    """Ticket 99: the web UI's dbt run keeps its DuckDB file and the profile dbt_execute writes
    outside the workspace, the sandbox's one mount; dbt_execute still runs, from the host."""
    marker = f"secretdb{uuid.uuid4().hex[:8]}"
    project = root / "source" / "dbt_shop"
    shutil.copytree(REPO_ROOT / "tests" / "fixtures" / "dbt_shop", project)
    (project / "profiles.yml").write_text(
        f"shop:\n  target: dev\n  outputs:\n    dev:\n      type: duckdb\n"
        f"      path: {marker}.duckdb\n"
    )
    con = duckdb.connect(str(project / f"{marker}.duckdb"))
    try:
        con.execute((REPO_ROOT / "tests" / "fixtures" / "shop.sql").read_text())
    finally:
        con.close()
    run_dir = root / "runs" / "20261118T000000Z-abc123"
    run_dir.mkdir(parents=True)
    workspace = run_dir / "workspace"
    source = DataSource("shop", duckdb=project / f"{marker}.duckdb", dbt_project=project)
    args = prepare_workspace(workspace, source, "dbt", root / "runs")
    dbt_run = DbtRun.of_run("scratch", run_dir)
    assert dbt_run.profiles_dir is not None
    db = Path(args[args.index("--duckdb") + 1])
    executor = DbtExecutor(workspace, "scratch", "r1", dbt_run.profiles_dir, duckdb=db)
    reply = executor.execute("run", env=os.environ)
    assert "exit_code: 0" in reply, reply
    assert (dbt_run.profiles_dir / "profiles.yml").is_file()

    sandbox = DockerSandbox(workspace, skills_path("skills"), f"test-{uuid.uuid4().hex[:8]}")
    sandboxes.append(sandbox)
    # dbt's logs and run_results in the workspace name the profiles directory (dbt's argv), and
    # the compiled SQL the database's catalog name (the file's stem); the file, its path and the
    # profile are not there.
    done = run(
        sandbox,
        f"find / -xdev \\( -name '{marker}*' -o -name '*.duckdb*' -o -name profiles.yml \\) "
        f"-not -path '/proc/*' 2>/dev/null; grep -rlF {db.resolve()} / --exclude-dir=proc "
        "--exclude-dir=sys 2>/dev/null; ls ../db ../profiles 2>&1; echo end",
    )
    lines = set(done.stdout.split("\n"))
    # The stub profile (stub_profile.py) is the only profile there; it names no database file.
    assert lines - {"", "end"} == {
        "/tmp/stub-profiles/profiles.yml",
        "ls: cannot access '../db': No such file or directory",
        "ls: cannot access '../profiles': No such file or directory",
    }, done.stdout
    # The project still parses there with the stub profile.
    parsed = run(sandbox, "dbt parse")
    assert parsed.exit_code == 0, parsed.stdout + parsed.stderr
