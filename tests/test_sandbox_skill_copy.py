"""Ticket 163: the docker sandbox gets its Skills as a read-only copy, not a bind mount (a daemon
reached through a mounted socket resolves a bind's source on its own host, where the Skills
packaged in data-agent's image are not), and each instance removes only its own orphaned
sandboxes (an owner pid means something only in the pid namespace, and the boot, that wrote it).
docker is `FakeDocker`, so no Docker."""

import io
import os
import socket
import stat
import subprocess
import sys
import tarfile
from collections.abc import Sequence
from pathlib import Path
from typing import IO

import pytest
from fake_docker import FakeDocker, install

from data_agent import sandbox
from data_agent.sandbox import (
    BOOT_LABEL,
    INSTANCE_LABEL,
    LIFETIME_S,
    OWNER_LABEL,
    RUN_LABEL,
    DockerSandbox,
    SandboxError,
)


@pytest.fixture
def docker(monkeypatch: pytest.MonkeyPatch) -> FakeDocker:
    return install(monkeypatch)


def skill_dir(root: Path, name: str) -> Path:
    """A Skill directory holding `name/SKILL.md` and an executable `name/run.py`."""
    skill = root / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(f"# {name}\n")
    (skill / "run.py").write_text("print('ran')\n")
    (skill / "run.py").chmod(0o755)
    return root


def members(archive: bytes) -> dict[str, tarfile.TarInfo]:
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        return {member.name: member for member in tar.getmembers()}


def flag_values(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i, arg in enumerate(argv) if arg == flag]


# --- Skills: copied in once the container is up, read-only ---------------------------------


def test_the_container_has_no_skill_bind_mount_and_gets_one_copy_of_every_skill_directory(
    tmp_path: Path, docker: FakeDocker
) -> None:
    builtin = skill_dir(tmp_path / "builtin", "sql-workflow")
    plugin = skill_dir(tmp_path / "acme", "acme-sql")
    target = "/opt/given/acme"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    box = DockerSandbox(workspace, builtin, "r-1", skill_mounts=((str(plugin), target),))
    box.execute("true", 30)
    [run] = docker.verb("run")
    assert flag_values(run, "--mount") == [
        f"type=bind,source={workspace.resolve()},target=/workspace"
    ]
    assert [call[:2] for call in docker.calls] == [["run", "-d"], ["cp", "-"], ["exec", "-w"]]
    [(container, archive)] = docker.copies
    assert container == box.container
    names = set(members(archive))
    assert {
        "skills",
        "skills/sql-workflow/SKILL.md",
        "skills/sql-workflow/run.py",
        "opt/given/acme",
        "opt/given/acme/acme-sql/SKILL.md",
        "opt/given/acme/acme-sql/run.py",
    } <= names
    # Only the copied directories: a header for a parent (`opt`, `opt/given`) would reset the
    # owner and mode of a directory the image already has.
    assert not {"opt", "opt/given"} & names


def test_the_copy_is_roots_and_has_no_write_permission(tmp_path: Path, docker: FakeDocker) -> None:
    builtin = skill_dir(tmp_path / "builtin", "sql-workflow")
    (builtin / "sql-workflow" / "notes.md").write_text("x")
    (builtin / "sql-workflow" / "notes.md").chmod(0o666)
    DockerSandbox(tmp_path, builtin, "r-1").execute("true", 30)
    [(_, archive)] = docker.copies
    for name, member in members(archive).items():
        assert (member.uid, member.gid) == (0, 0), name
        assert member.mode & 0o222 == 0, name
    script = members(archive)["skills/sql-workflow/run.py"]
    assert script.mode & stat.S_IXUSR, "scripts stay executable"


def test_a_skill_kept_private_on_the_host_is_readable_by_the_sandbox_user(
    tmp_path: Path, docker: FakeDocker
) -> None:
    """da-review round 1: as root's, a 0700 directory and a 0600 file would be closed to the
    sandbox's (non-root) user, who only has the bits for others."""
    builtin = skill_dir(tmp_path / "builtin", "private")
    (builtin / "private").chmod(0o700)
    (builtin / "private" / "SKILL.md").chmod(0o600)
    (builtin / "private" / "run.py").chmod(0o700)
    DockerSandbox(tmp_path, builtin, "r-1").execute("true", 30)
    [(_, archive)] = docker.copies
    found = members(archive)
    assert found["skills/private"].mode == 0o555
    assert found["skills/private/SKILL.md"].mode == 0o444
    assert found["skills/private/run.py"].mode == 0o555


def test_links_in_a_skill_directory_stay_links(tmp_path: Path, docker: FakeDocker) -> None:
    """As the bind mount had them: a plugin's Skill that links out (147's `linked_skill_dirs`)
    is copied at the path the link names, and nothing the link reaches is copied with it."""
    builtin = skill_dir(tmp_path / "builtin", "sql-workflow")
    (tmp_path / "secret.txt").write_text("host file")
    (builtin / "sql-workflow" / "peek").symlink_to(tmp_path / "secret.txt")
    DockerSandbox(tmp_path, builtin, "r-1").execute("true", 30)
    [(_, archive)] = docker.copies
    link = members(archive)["skills/sql-workflow/peek"]
    assert link.issym() and link.linkname == str(tmp_path / "secret.txt")


def test_a_linked_skill_directory_is_copied_from_its_real_place(
    tmp_path: Path, docker: FakeDocker
) -> None:
    real = skill_dir(tmp_path / "real", "sql-workflow")
    linked = tmp_path / "linked"
    linked.symlink_to(real)
    DockerSandbox(tmp_path, linked, "r-1").execute("true", 30)
    [(_, archive)] = docker.copies
    found = members(archive)
    assert found["skills"].isdir() and "skills/sql-workflow/SKILL.md" in found


def test_a_failed_copy_removes_the_container_and_a_later_call_starts_afresh(
    tmp_path: Path, docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    builtin = skill_dir(tmp_path / "builtin", "sql-workflow")
    box = DockerSandbox(tmp_path, builtin, "r-1")
    real = docker.__call__
    failures = [sandbox.Execution(1, "", "copy refused\n", False)]

    def fail_once(
        args: Sequence[str], timeout: float = 60, stdin: IO[bytes] | None = None
    ) -> sandbox.Execution:
        if args[0] == "cp" and failures:
            docker.calls.append(list(args))
            return failures.pop()
        return real(args, timeout, stdin)

    monkeypatch.setattr(sandbox, "run_docker", fail_once)
    with pytest.raises(SandboxError, match="copy refused"):
        box.execute("true", 30)
    assert docker.containers == {}
    assert box.execute("true", 30).exit_code == 0
    assert len(docker.verb("run")) == 2 and len(docker.copies) == 1


def test_a_skill_directory_that_is_not_there_stops_the_start(
    tmp_path: Path, docker: FakeDocker
) -> None:
    with pytest.raises(SandboxError, match="not-there"):
        DockerSandbox(tmp_path, tmp_path / "not-there", "r-1").execute("true", 30)
    assert docker.containers == {}


def test_the_container_removes_itself_past_its_lifetime(tmp_path: Path, docker: FakeDocker) -> None:
    DockerSandbox(tmp_path, skill_dir(tmp_path / "b", "s"), "r-1").execute("true", 30)
    [run] = docker.verb("run")
    assert "--rm" in run
    assert run[-2:] == ["sleep", str(LIFETIME_S)]
    assert LIFETIME_S >= 24 * 3600


# --- Orphans: each instance removes only its own -------------------------------------------


def dead_pid() -> int:
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


def labels(instance: str, boot: str, owner: int | str, run: str = "r") -> dict[str, str]:
    return {RUN_LABEL: run, OWNER_LABEL: str(owner), INSTANCE_LABEL: instance, BOOT_LABEL: boot}


def test_the_label_names_the_instance_and_its_boot(
    tmp_path: Path, docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "boot_id", lambda: "boot-7")
    DockerSandbox(tmp_path, skill_dir(tmp_path / "b", "s"), "r-1").execute("true", 30)
    [found] = docker.containers.values()
    assert found[INSTANCE_LABEL] == socket.gethostname()
    assert found[BOOT_LABEL] == "boot-7"
    assert found[OWNER_LABEL] == str(os.getpid())


def test_an_instance_removes_only_its_own_orphans(
    docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "boot_id", lambda: "this-boot")
    me = socket.gethostname()
    docker.containers = {
        "mine-killed": labels(me, "this-boot", dead_pid()),
        "mine-live": labels(me, "this-boot", os.getpid()),
        "mine-last-boot": labels(me, "last-boot", os.getpid()),
        "mine-last-boot-pid-1": labels(me, "last-boot", 1),
        "other-instance-dead-pid": labels("elsewhere", "this-boot", dead_pid()),
        "other-instance-pid-1": labels("elsewhere", "other-boot", 1),
        "other-instance-old-boot": labels("elsewhere", "last-boot", dead_pid()),
        "no-instance-label": {RUN_LABEL: "old", OWNER_LABEL: str(dead_pid())},
    }
    sandbox.remove_orphaned_containers()
    assert set(docker.containers) == {
        "mine-live",
        "other-instance-dead-pid",
        "other-instance-pid-1",
        "other-instance-old-boot",
        "no-instance-label",
    }


def test_the_boot_id_is_the_same_for_every_process_of_a_boot(tmp_path: Path) -> None:
    """The MCP server labels the container and the run process removes it: both must see one boot
    id, and so must every other run of the boot (a per-process id would have concurrent runs
    remove each other's live sandboxes)."""
    script = "from data_agent.sandbox import boot_id; print(boot_id())"
    other = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
    )
    assert other.stdout.strip() == sandbox.boot_id() != ""
