"""Context from git (cloud-deploy ticket 154; spec "上下文从 git"; decisions.md Q8 git 来源).

A `[skills].dirs`, `[instructions].files` or `[sources.<name>].docs` value may be a git value,
`git+<url>[@<branch, tag or commit>][#<path in the repository>]`, with `<url>` an `https://` or
`file://` one. `GitSources.resolve` turns it into the absolute path of `<path>` in a shallow
clone (one commit) under its root; without `@` the repository's default branch, without `#` the
clone's top. A server pulls into `<runs_dir>/.cache/git` once at start and again every
`[server].refresh` (`GitSources.refresh`); a `data-agent run` on its own pulls once into
`~/.data-agent/cache/git` (`HOME_ROOT`) and removes its clones when it ends (`discard`).

A pull goes into a directory of its own and only then becomes the value's path: a path given out
before is a real directory (no link) that keeps its content, so a run going on (and its
sandbox, which bind-mounts the directory) reads what it started with. `prune` removes the
directories no value points to any more; the server calls it only while no run is going. Each
switch also writes `<root>/<clone>/current` (renamed into place) so `data-agent config show`
can show the server's paths without pulling (`pulled`).

The token (`[server].git_token`, a `${VAR}` reference) reaches git through `GIT_ASKPASS` only: a
script outside the root reads it from a variable set on the git process alone. It never goes
into a command's arguments, a URL, `.git/config` or any other file, a log record or an error's
text; git's credential helpers are turned off, so none stores it. A URL carrying a password is
refused for the same reason.

Not copied from nao (`cli/nao_core/context/git.py`, the reference): nao clones with
`--branch`, refreshes in place (fetch, reset) and puts the token in the URL. A pin to a commit
needs a fetch by id, so every pull here is `git init`, `git fetch --depth 1 <url> <ref>`, and a
checkout of `FETCH_HEAD`; the URL is given to `fetch` on its command line, so `.git/config`
holds no remote at all.
"""

import errno
import hashlib
import logging
import os
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import threading
from collections.abc import Generator, Iterable, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

PREFIX = "git+"
SCHEMES = ("https", "file")
# Where a `data-agent run` (or `mcp-server`) on its own pulls (decisions.md "改票后主会话再定的").
HOME_ROOT = Path(".data-agent") / "cache" / "git"
# Under a server's runs directory: hidden, so no run in the list (`web.runs`).
SERVER_ROOT = Path(".cache") / "git"
# The file in a clone's directory naming its current pull.
CURRENT = "current"
# A pull that takes longer is a failed one.
PULL_TIMEOUT_SECONDS = 300.0
# The variable the askpass script reads the token from, set on the git process only.
TOKEN_VARIABLE = "DATA_AGENT_GIT_ASKPASS_TOKEN"
# The user name the askpass script answers with when the URL names none (GitHub takes any).
USERNAME = "x-access-token"
ASKPASS = f"""#!/bin/sh
case "$1" in
  Username*) printf '%s\\n' {USERNAME} ;;
  *) printf '%s\\n' "${TOKEN_VARIABLE}" ;;
esac
"""
# The git commands `GitSources.git` runs, for its messages.
GIT_COMMANDS = ("init", "fetch", "checkout", "rev-parse")
# What a clone's directory name keeps of the repository's name.
SLUG = re.compile(r"[^A-Za-z0-9._-]+")
# What a value's path must be in a pull (`expect`; by key, `config.GIT_KEYS`).
Kind = Literal["directory", "file"]
DIRECTORY: Kind = "directory"
FILE: Kind = "file"
# A path in a pull, and what it must be (None: anything there).
Need = tuple[str, Kind | None]


class GitValueError(ValueError):
    """A git value written wrong; the message never holds a credential."""


class PullError(RuntimeError):
    """A pull that failed; the message names the repository and never holds the token. `path`
    is the path after `#` the checkout failed for (`check_paths`), None when git failed."""

    def __init__(self, message: str, path: str | None = None) -> None:
        super().__init__(message)
        self.path = path


def is_git_value(value: object) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


@dataclass(frozen=True)
class GitValue:
    """A parsed git value: the repository's URL (without `git+`), the ref (None: the default
    branch) and the path in the repository ("" for its top)."""

    url: str
    ref: str | None
    path: str

    @property
    def clone(self) -> tuple[str, str | None]:
        """What one clone serves: two values of one repository and ref share it."""
        return (self.url, self.ref)

    def where(self) -> str:
        return self.url if self.ref is None else f"{self.url}@{self.ref}"


def parse(value: str) -> GitValue:
    """`git+<url>[@<ref>][#<path>]`; GitValueError naming what is wrong. The `@` is the last one
    in the URL's path, so a user name in the URL (`https://me@host/...`) is not taken for it."""
    if not is_git_value(value):
        raise GitValueError("a git value starts with git+")
    rest, hashed, path = value[len(PREFIX) :].partition("#")
    if hashed and not path:
        raise GitValueError("nothing after # (leave # out for the repository's top)")
    try:
        parts = urlsplit(rest)
    except ValueError:
        # Its message repeats the URL's authority, a password in it included.
        raise GitValueError("not a URL the git value's scheme takes") from None
    if parts.scheme not in SCHEMES:
        raise GitValueError(f"a git value's URL is {' or '.join(s + '://' for s in SCHEMES)}")
    if parts.password is not None:
        raise GitValueError(
            'the URL holds a password; give the token as [server].git_token = "${VAR}"'
        )
    if parts.query or parts.fragment:
        raise GitValueError("the URL may not have a query")
    repo_path, at, ref = parts.path.rpartition("@")
    if not at:
        repo_path, ref = parts.path, ""
    elif not ref:
        raise GitValueError("nothing after @ (leave @ out for the default branch)")
    if parts.scheme == "https" and not parts.hostname:
        raise GitValueError("the URL names no host")
    if not repo_path.strip("/"):
        raise GitValueError("the URL names no repository")
    if ref.startswith("-") or any(c.isspace() for c in ref):
        raise GitValueError("not a branch, tag or commit after @")
    inner = PurePosixPath(path)
    if path and (inner.is_absolute() or ".." in inner.parts or "\\" in path):
        raise GitValueError("the path after # is relative to the repository, without ..")
    url = parts._replace(path=repo_path).geturl()
    return GitValue(url, ref or None, "/".join(p for p in inner.parts if p != ".") if path else "")


class GitSources:
    """The git values a server or a run resolved, each at its current pull under `root` (ticket
    151 contract item 5). `environ` is the environment git runs with (git is the one its `PATH`
    finds); `token` the git token's value or None. Safe to call from several threads."""

    def __init__(
        self,
        root: Path,
        environ: Mapping[str, str],
        token: str | None = None,
        keep_previous: bool = False,
    ) -> None:
        self.root = Path(root)
        # A server's: a first pull that fails takes the pull an earlier server left under the
        # root, if any (`resolve`). Not a run's on its own: another run's pull goes with it.
        self.keep_previous = keep_previous
        self.environ = dict(environ)
        self.token = token or None
        # clone (url, ref) -> its current pull's directory
        self.current: dict[tuple[str, str | None], Path] = {}
        # Every value resolved, parsed.
        self.values: dict[str, GitValue] = {}
        # clone -> the paths of the values to be resolved and what each must be (`expect`),
        # checked by its first pull.
        self.expected: dict[tuple[str, str | None], set[Need]] = {}
        # value -> what its path must be (`expect`), checked by every pull of it.
        self.kinds: dict[str, set[Kind]] = {}
        # Every directory this instance pulled into (`discard`), and the commit it holds.
        self.pulled_dirs: list[Path] = []
        self.commits: dict[Path, str] = {}
        self.lock = threading.Lock()
        # One refresh at a time.
        self.refreshing = threading.Lock()

    # --- Resolving -----------------------------------------------------------------------

    def expect(self, values: Iterable[str], kind: Kind) -> None:
        """Names the values about to be resolved, so the first pull of a repository and ref
        checks every one's path before it becomes the current pull (`resolve`), and every pull
        of them (first, refresh, an earlier server's taken on a restart) checks their path is a
        `kind`. A value that is no git value, or one
        written wrong, is left to `resolve`."""
        for value in values:
            try:
                parsed = parse(value)
            except GitValueError:
                continue
            with self.lock:
                self.expected.setdefault(parsed.clone, set()).add((parsed.path, kind))
                self.kinds.setdefault(value, set()).add(kind)

    def resolve(self, value: str) -> str:
        """The absolute path `value` names in its current pull, pulled on the first call for
        its repository and ref; any other value back unchanged, nothing pulled. GitValueError
        on a git value written wrong, PullError on a first pull that fails (with
        `keep_previous`, only when no earlier pull is recorded under the root)."""
        if not is_git_value(value):
            return value
        parsed = parse(value)
        needs = self.needs(value, parsed)
        with self.lock:
            directory = self.current.get(parsed.clone)
            paths = self.expected.get(parsed.clone, set()) | set(needs)
        if directory is None:
            try:
                pulled = self.pull(parsed, paths)
            except PullError as exc:
                directory = self.recorded(parsed) if self.keep_previous else None
                if directory is None:
                    raise
                # A server restarted while the repository cannot be reached: the pull an
                # earlier one left (its `current` file) is the previous content (spec).
                check_paths(directory, parsed.where(), paths)
                log.error("%s; using the previous pull %s", exc, directory)
                pulled = directory
            with self.lock:
                # Another thread may have pulled it meanwhile: the first one in is kept.
                directory = self.current.setdefault(parsed.clone, pulled)
            if directory != pulled:
                self.forget(pulled)
            elif self.recorded(parsed) != pulled:
                self.write_current(directory)
        # Another value of a pull already there: its path is checked as a pull's are.
        check_paths(directory, parsed.where(), needs)
        with self.lock:
            self.values[value] = parsed
        return str(self.inside(directory, parsed))

    def needs(self, value: str, parsed: GitValue) -> list[Need]:
        """`value`'s path and what it must be (`expect`)."""
        with self.lock:
            kinds = self.kinds.get(value) or {None}
        return [(parsed.path, kind) for kind in sorted(kinds, key=str)]

    def pulled(self, value: str) -> str | None:
        """The path `value` names in the pull its root's `current` file records (a server's,
        `data-agent config show`), without pulling; None when there is none."""
        parsed = parse(value)
        directory = self.recorded(parsed)
        return None if directory is None else str(self.inside(directory, parsed))

    def recorded(self, parsed: GitValue) -> Path | None:
        """The pull directory the clone's `current` file names, None when there is none."""
        return current_pull(self.clone_dir(parsed))

    def inside(self, directory: Path, parsed: GitValue) -> Path:
        return directory / parsed.path if parsed.path else directory

    # --- Refreshing ----------------------------------------------------------------------

    def refresh(self) -> None:
        """Pulls every repository and ref resolved so far again, each into a new directory,
        then switches its values to it. A pull that fails leaves its values where they were and
        logs an ERROR naming the repository; nothing is raised."""
        with self.refreshing:
            with self.lock:
                values = dict(self.values)
            clones = {parsed.clone: parsed for parsed in values.values()}
            # Every value's path of a pull is checked in the new one before the switch.
            paths = {
                clone: [
                    need
                    for value, p in values.items()
                    if p.clone == clone
                    for need in self.needs(value, p)
                ]
                for clone in clones
            }
            for clone, parsed in clones.items():
                try:
                    directory = self.pull(parsed, paths[clone])
                except PullError as exc:
                    log.error("%s; still using the previous pull", exc)
                    continue
                with self.lock:
                    previous = self.current.get(clone)
                    unchanged = previous is not None and (
                        self.commits.get(previous) == self.commits.get(directory)
                    )
                    if not unchanged:
                        self.current[clone] = directory
                if unchanged:
                    # The same commit: the runs keep the directory they have.
                    self.forget(directory)
                    continue
                self.write_current(directory)
                log.info("pulled %s into %s", parsed.where(), directory)

    def prune(self) -> None:
        """Removes every directory under the root no value's current pull is: the ones a
        refresh switched away from, and what an earlier process left. Call it only while no run
        reads an older pull (the server: no run going)."""
        with self.lock:
            keep = {directory.resolve() for directory in self.current.values()}
            keep_clones = {directory.parent.resolve() for directory in self.current.values()}
        if not self.root.is_dir():
            return
        for clone_dir in self.root.iterdir():
            if not clone_dir.is_dir() or clone_dir.is_symlink():
                continue
            if clone_dir.resolve() not in keep_clones:
                shutil.rmtree(clone_dir, ignore_errors=True)
                continue
            for entry in clone_dir.iterdir():
                if entry.is_dir() and not entry.is_symlink() and entry.resolve() not in keep:
                    shutil.rmtree(entry, ignore_errors=True)

    def discard(self) -> None:
        """Removes every directory this instance pulled into (a run on its own, at its end), and
        each clone's directory nothing else is left in."""
        with self.lock:
            dirs, self.pulled_dirs = self.pulled_dirs, []
            self.current.clear()
            self.values.clear()
            self.expected.clear()
            self.kinds.clear()
        for directory in dirs:
            shutil.rmtree(directory, ignore_errors=True)
        for clone_dir in {directory.parent for directory in dirs}:
            # `current` never names a pull that is gone; a clone's directory with nothing left
            # in it goes too (`rmdir` leaves it to another run pulling into it meanwhile).
            if current_pull(clone_dir) is None:
                (clone_dir / CURRENT).unlink(missing_ok=True)
            with suppress(OSError):
                clone_dir.rmdir()

    # --- Pulling -------------------------------------------------------------------------

    def clone_dir(self, parsed: GitValue) -> Path:
        """`<root>/<repository name>-<ref>-<hash of URL and ref>`."""
        name = PurePosixPath(parsed.url.rstrip("/")).name.removesuffix(".git") or "repo"
        digest = hashlib.sha256(f"{parsed.url}\n{parsed.ref or ''}".encode()).hexdigest()[:12]
        ref = parsed.ref[:40] if parsed.ref else "HEAD"
        return self.root / SLUG.sub("-", f"{name}-{ref}-{digest}")

    def pull(self, parsed: GitValue, paths: Iterable[Need]) -> Path:
        """A new shallow clone of `parsed`'s repository at its ref, in a directory of its own;
        PullError naming the repository when git fails or one of `paths` is not in it as it must
        be (`check_paths`)."""
        clone_dir = self.clone_dir(parsed)
        clone_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        work = clone_dir / f".pull-{secrets.token_hex(4)}"
        where = parsed.where()
        try:
            self.git(where, "init", "-q", str(work))
            self.git(where, "-C", str(work), "fetch", "-q", "--depth", "1", "--no-tags", "--",
                     parsed.url, parsed.ref or "HEAD")  # fmt: skip
            self.git(where, "-C", str(work), "-c", "advice.detachedHead=false", "checkout", "-q",
                     "--detach", "FETCH_HEAD")  # fmt: skip
            commit = self.git(where, "-C", str(work), "rev-parse", "HEAD").strip()
            check_paths(work, where, paths)
            directory = clone_dir / f"{stamp}-{secrets.token_hex(4)}"
            work.rename(directory)
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            # A clone's directory this refused pull made goes too (`rmdir`: only when empty).
            with suppress(OSError):
                clone_dir.rmdir()
            raise
        with self.lock:
            self.pulled_dirs.append(directory)
            self.commits[directory] = commit
        return directory

    def forget(self, directory: Path) -> None:
        """Removes a pull of this instance's no value points to (never an earlier one's)."""
        with self.lock:
            self.commits.pop(directory, None)
            if directory not in self.pulled_dirs:
                return
            self.pulled_dirs.remove(directory)
        shutil.rmtree(directory, ignore_errors=True)

    def write_current(self, directory: Path) -> None:
        record = directory.parent / CURRENT
        temporary = directory.parent / f".{CURRENT}-{secrets.token_hex(4)}"
        temporary.write_text(directory.name + "\n", encoding="utf-8")
        os.replace(temporary, record)

    def git(self, where: str, *args: str) -> str:
        """git's output with `args`, the token (if any) through `GIT_ASKPASS`; PullError naming
        the command and `where` (the repository and ref) on a failure, git's first `fatal:` or
        `error:` line after it, the message scrubbed of the token."""
        command = next((arg for arg in args if arg in GIT_COMMANDS), "git")
        executable = shutil.which("git", path=self.environ.get("PATH", os.defpath))
        if executable is None:
            raise PullError("git is not installed (not on PATH)")
        with self.askpass() as env:
            try:
                done = subprocess.run(
                    [executable, "-c", "credential.helper=", *args],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=PULL_TIMEOUT_SECONDS,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                raise PullError(
                    self.scrub(
                        f"git {command} of {where} timed out after {PULL_TIMEOUT_SECONDS:g}s"
                    )
                ) from None
            except OSError as exc:
                raise PullError(self.scrub(f"git {command} of {where}: {exc.strerror}")) from None
        if done.returncode != 0:
            lines = done.stderr.strip().splitlines()
            said = [line for line in lines if line.startswith(("fatal:", "error:"))] or lines
            detail = said[0] if said else f"exit {done.returncode}"
            raise PullError(self.scrub(f"git {command} of {where} failed: {detail}"))
        return done.stdout

    @contextmanager
    def askpass(self) -> Generator[dict[str, str]]:
        """git's environment: never a prompt on the terminal; with a token, `GIT_ASKPASS` set to
        a script (in a temporary directory outside the root, removed after) that answers with
        it from `TOKEN_VARIABLE`."""
        env = {**self.environ, "GIT_TERMINAL_PROMPT": "0"}
        env.pop(TOKEN_VARIABLE, None)
        if self.token is None:
            yield env
            return
        with tempfile.TemporaryDirectory(prefix="data-agent-askpass-") as scratch:
            script = Path(scratch) / "askpass.sh"
            script.write_text(ASKPASS, encoding="utf-8")
            script.chmod(stat.S_IRWXU)
            yield {**env, "GIT_ASKPASS": str(script), TOKEN_VARIABLE: self.token}

    def scrub(self, text: str) -> str:
        return text.replace(self.token, "***") if self.token else text


def current_pull(clone_dir: Path) -> Path | None:
    """The pull directory `clone_dir`'s `current` file names, None when there is none (no
    file, or it names no pull directory there)."""
    try:
        name = (clone_dir / CURRENT).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    directory = clone_dir / name
    if not name or "/" in name or not directory.is_dir():
        return None
    return directory


def check_paths(directory: Path, where: str, paths: Iterable[Need]) -> None:
    """PullError when a path is not in the checkout `directory`, is not the directory or file
    its key needs (a run would fail on it, `cli.check_context`), or it or any link below it
    leads out of the checkout (a repository's link to a host file would put that file in a
    run's prompt: Skill packaging copies a link's target, `agent.packaged_skills`)."""
    top = directory.resolve()
    for path, kind in sorted(paths, key=lambda need: (need[0], need[1] or "")):
        target = directory / path if path else directory
        if not target.exists():
            raise PullError(f"git pull of {where}: no {path} in it", path)
        problem = link_problem(directory, top, target)
        if problem is not None:
            raise PullError(f"git pull of {where}: {problem}", path)
        if (kind == DIRECTORY and not target.is_dir()) or (kind == FILE and not target.is_file()):
            raise PullError(f"git pull of {where}: {path or '.'} is no {kind}", path)


def link_problem(directory: Path, top: Path, target: Path) -> str | None:
    """What is wrong with the first of `target` and the links below it, followed as a copy
    that follows links does (`agent.packaged_skills`), named by its path in the checkout
    `directory`: a link whose target, after every link on the way, is not under `top`, or one
    the copy would never finish (a loop, or a link to a directory holding the link); None when
    there is none."""
    # (path the copy reaches, the real directories holding the links followed to reach it)
    pending: list[tuple[Path, tuple[Path, ...]]] = [(target, ())]
    while pending:
        entry, holders = pending.pop()
        name = entry.relative_to(directory).as_posix()
        try:
            real = entry.resolve()
        except (OSError, RuntimeError):
            return f"{name} is a link loop"
        if not real.is_relative_to(top):
            return f"{name} is a link out of the repository"
        try:
            entry.stat()
        except OSError as exc:
            # A loop on a Python whose resolve() does not raise it; a link to nothing in the
            # checkout leads nowhere to follow.
            if exc.errno == errno.ELOOP:
                return f"{name} is a link loop"
            continue
        if not real.is_dir():
            continue
        if any(holder.is_relative_to(real) for holder in holders):
            return f"{name} is a link loop"
        for parent, dirs, files in os.walk(real):
            for found in (Path(parent) / found_name for found_name in (*dirs, *files)):
                if found.is_symlink():
                    pending.append((entry / found.relative_to(real), (*holders, found.parent)))
    return None


def home_root(environ: Mapping[str, str]) -> Path:
    """`~/.data-agent/cache/git`, under `HOME`."""
    home = environ.get("HOME")
    return (Path(home) if home else Path.home()) / HOME_ROOT


def server_root(runs_dir: Path) -> Path:
    return runs_dir / SERVER_ROOT
