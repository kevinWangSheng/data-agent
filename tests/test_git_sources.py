"""Context from git (cloud-deploy ticket 154) beyond tests/acceptance/test_cloud_git_sources.py:
writing a git value, `[server].refresh`, the switch a refresh makes while a reader goes on, the
token through `GIT_ASKPASS` only, the config with its values replaced, the web server's refresh,
`config show`, and a `data-agent run` reading git-sourced Skills and instructions.

A local repository in `tmp_path` stands in for the remote one (`git+file://`); nothing goes on the
network."""

import argparse
import importlib
import logging
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from data_agent import cli
from data_agent.config import (
    ConfigFileError,
    duration_seconds,
    load_effective_config,
    resolve_git,
    with_pulls,
)
from data_agent.git_sources import (
    CURRENT,
    GitSources,
    GitValue,
    GitValueError,
    PullError,
    parse,
    server_root,
)
from data_agent.settings.resolve import resolve
from data_agent.settings.store import SettingsError, open_store
from data_agent.web.app import refresh_git
from data_agent.web.conversations import Conversations
from data_agent.web.launcher import Launcher
from data_agent.web.runs import RunsDir
from data_agent.web.sources import config_sources

sys.path.insert(0, str(Path(__file__).parent / "acceptance"))
support: Any = importlib.import_module("product_config_support")

REAL_GIT = shutil.which("git")
TOKEN = "gtk-" + "Zp4q" + "-made-up-token"
USER_SKILLS = Path(__file__).parent / "fixtures" / "product_config" / "user_skills"


def real_git() -> str:
    assert REAL_GIT is not None, "git is not installed"
    return REAL_GIT


def git(*args: str, cwd: Path) -> str:
    done = subprocess.run([real_git(), *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.strip()


@dataclass
class Repo:
    path: Path

    def commit(self, files: dict[str, str]) -> str:
        for name, text in files.items():
            target = self.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        git("add", "-A", cwd=self.path)
        git("commit", "-q", "-m", "change", cwd=self.path)
        return git("rev-parse", "HEAD", cwd=self.path)

    def value(self, ref: str | None = "main", path: str | None = "skills") -> str:
        at = "" if ref is None else f"@{ref}"
        hashed = "" if path is None else f"#{path}"
        return f"git+file://{self.path}{at}{hashed}"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Repo:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Git Sources Tests")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "git-sources-tests@example.invalid")
    path = tmp_path / "remote" / "context"
    path.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=path)
    git("config", "uploadpack.allowReachableSHA1InWant", "true", cwd=path)
    made = Repo(path)
    made.commit({"skills/demo/SKILL.md": "v1", "notes.md": "notes v1"})
    return made


def sources(tmp_path: Path, token: str | None = None) -> GitSources:
    return GitSources(tmp_path / "runs" / ".cache" / "git", dict(os.environ), token=token)


def write_config(tmp_path: Path, text: str, name: str = "config.toml") -> Path:
    path = tmp_path / "config" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


# --- Writing a git value --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "parsed"),
    [
        (
            "git+https://github.com/acme/context.git@main#skills",
            GitValue("https://github.com/acme/context.git", "main", "skills"),
        ),
        (
            "git+https://github.com/acme/context@feature/new-skills#team/skills",
            GitValue("https://github.com/acme/context", "feature/new-skills", "team/skills"),
        ),
        (
            "git+https://github.com/acme/context@0123456789abcdef0123456789abcdef01234567#notes.md",
            GitValue(
                "https://github.com/acme/context",
                "0123456789abcdef0123456789abcdef01234567",
                "notes.md",
            ),
        ),
        # No `@`: the default branch; no `#`: the repository's top.
        (
            "git+https://github.com/acme/context#skills",
            GitValue("https://github.com/acme/context", None, "skills"),
        ),
        (
            "git+https://github.com/acme/context@v2",
            GitValue("https://github.com/acme/context", "v2", ""),
        ),
        (
            "git+https://github.com/acme/context",
            GitValue("https://github.com/acme/context", None, ""),
        ),
        # A user name in the URL is not the ref.
        (
            "git+https://bot@git.example.com/acme/context.git@main#skills",
            GitValue("https://bot@git.example.com/acme/context.git", "main", "skills"),
        ),
        ("git+file:///srv/repo@main#a/./b", GitValue("file:///srv/repo", "main", "a/b")),
    ],
)
def test_a_git_value_is_its_url_ref_and_path(value: str, parsed: GitValue) -> None:
    assert parse(value) == parsed


@pytest.mark.parametrize(
    ("value", "words"),
    [
        ("git+ssh://git@github.com/acme/context@main", "https:// or file://"),
        ("git+github.com/acme/context@main", "https:// or file://"),
        ("git+https://github.com/acme/context@main#", "nothing after #"),
        ("git+https://github.com/acme/context@#skills", "nothing after @"),
        ("git+https://github.com/acme/context@main#../etc", "without .."),
        ("git+https://github.com/acme/context@main#/etc", "without .."),
        ("git+https://github.com/acme/context@--upload-pack=x", "not a branch"),
        ("git+https:///acme/context@main", "no host"),
        ("git+https://github.com@main", "no repository"),
        ("git+https://me:hunter2@github.com/acme/context@main", "git_token"),
        # The URL parser's own errors (a fullwidth at sign U+FF20, an unclosed IPv6 bracket),
        # its message left out: it repeats the URL's authority, password included.
        ("git+https://me:hunter2\uff20github.com/acme/context@main", "not a URL"),
        ("git+https://me:hunter2@[github.com/acme/context@main", "not a URL"),
    ],
)
def test_a_git_value_written_wrong_is_refused(value: str, words: str) -> None:
    with pytest.raises(GitValueError, match=words) as raised:
        parse(value)
    assert "hunter2" not in str(raised.value)


def test_a_git_value_written_wrong_names_the_file_and_the_key(tmp_path: Path) -> None:
    path = write_config(tmp_path, '[skills]\ndirs = ["git+https://github.com/acme/context@"]\n')
    with pytest.raises(ConfigFileError, match="nothing after @") as raised:
        load_effective_config([path], {}, {})
    assert raised.value.path == path
    assert raised.value.key == "skills.dirs"
    assert f"{path}: skills.dirs:" in str(raised.value)


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ('[plugins]\ndirs = ["git+https://github.com/acme/plugin"]\n', "plugins.dirs"),
        ('[mcp]\nfile = "git+https://github.com/acme/mcp#servers.json"\n', "mcp.file"),
        (
            '[sources.shop]\nkind = "duckdb"\npath = "git+https://h.example/a#x"\n',
            "sources.shop.path",
        ),
    ],
)
def test_a_git_value_is_taken_by_the_three_context_keys_only(
    tmp_path: Path, text: str, key: str
) -> None:
    path = write_config(tmp_path, text)
    with pytest.raises(ConfigFileError, match="a git value is taken only in") as raised:
        load_effective_config([path], {}, {})
    assert raised.value.key == key


def test_git_values_load_as_written_and_plain_paths_as_before(tmp_path: Path) -> None:
    value = "git+https://github.com/acme/context@main#skills"
    path = write_config(
        tmp_path,
        f'[skills]\ndirs = ["{value}"]\n\n[instructions]\nfiles = ["notes.md"]\n\n'
        f'[sources.shop]\nkind = "postgres"\nenv = "SHOP_URL"\ndocs = "{value}"\n',
    )
    config = load_effective_config([path], {}, {})
    assert config.value("skills.dirs") == [value]
    assert config.value("sources.shop.docs") == value
    assert [str(p) for p in config.value("instructions.files") or []] == [
        str(path.parent / "notes.md")
    ]
    assert config.git == {"skills.dirs": [value], "sources.shop.docs": value}


# --- `[server].refresh` ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "seconds"), [("30s", 30.0), ("10m", 600.0), ("1h", 3600.0), ("2d", 172800.0)]
)
def test_refresh_is_a_whole_number_and_a_unit(tmp_path: Path, text: str, seconds: float) -> None:
    path = write_config(tmp_path, f'[server]\nrefresh = "{text}"\n')
    config = load_effective_config([path], {}, {})
    assert config.value("server.refresh") == text
    assert duration_seconds(text) == seconds


@pytest.mark.parametrize("value", ['"0h"', '"1.5h"', '"1 h"', '"1w"', '"h"', '"-1m"', "3600"])
def test_a_refresh_written_wrong_names_the_file_and_the_key(tmp_path: Path, value: str) -> None:
    path = write_config(tmp_path, f"[server]\nrefresh = {value}\n")
    with pytest.raises(ConfigFileError, match="whole number and a unit") as raised:
        load_effective_config([path], {}, {})
    assert raised.value.path == path
    assert raised.value.key == "server.refresh"


def test_refresh_left_out_is_unset() -> None:
    assert load_effective_config([], {}, {}).value("server.refresh") is None


def test_the_git_token_is_a_reference_only(tmp_path: Path) -> None:
    path = write_config(tmp_path, f'[server]\ngit_token = "{TOKEN}"\n')
    with pytest.raises(ConfigFileError, match="plaintext secret") as raised:
        load_effective_config([path], {}, {})
    assert TOKEN not in str(raised.value)


# --- Pulling and switching ------------------------------------------------------------------


def test_a_value_of_a_file_in_the_repository_is_its_path(repo: Repo, tmp_path: Path) -> None:
    path = sources(tmp_path).resolve(repo.value(path="notes.md"))
    assert Path(path).read_text() == "notes v1"


def test_two_values_of_one_repository_and_ref_share_a_pull(repo: Repo, tmp_path: Path) -> None:
    git_sources = sources(tmp_path)
    skills = Path(git_sources.resolve(repo.value()))
    notes = Path(git_sources.resolve(repo.value(path="notes.md")))
    assert skills.parent == notes.parent


def test_a_path_not_in_the_repository_fails_naming_it(repo: Repo, tmp_path: Path) -> None:
    with pytest.raises(PullError, match="no missing in it"):
        sources(tmp_path).resolve(repo.value(path="missing"))


def test_a_value_without_a_ref_pulls_the_default_branch(repo: Repo, tmp_path: Path) -> None:
    path = sources(tmp_path).resolve(repo.value(ref=None))
    assert (Path(path) / "demo" / "SKILL.md").read_text() == "v1"


def test_a_reader_of_the_old_path_sees_its_whole_content_through_a_refresh(
    repo: Repo, tmp_path: Path
) -> None:
    """The switch is atomic for a run going on: while a refresh pulls and switches, every read of
    the path given out before finds the same complete old tree, never a half-written one."""
    files = {f"skills/part-{n}.md": f"old {n}" for n in range(40)}
    repo.commit(files)
    git_sources = sources(tmp_path)
    old = Path(git_sources.resolve(repo.value()))
    expected = {name.removeprefix("skills/"): text for name, text in files.items()}
    expected["demo/SKILL.md"] = "v1"
    repo.commit({name: text.replace("old", "new") for name, text in files.items()})

    seen: list[dict[str, str]] = []
    done = threading.Event()

    def read() -> None:
        while not done.is_set():
            seen.append(
                {str(p.relative_to(old)): p.read_text() for p in old.rglob("*") if p.is_file()}
            )

    reader = threading.Thread(target=read)
    reader.start()
    try:
        git_sources.refresh()
    finally:
        done.set()
        reader.join()
    assert seen, "the reader never read"
    assert all(snapshot == expected for snapshot in seen)
    new = Path(git_sources.resolve(repo.value()))
    assert new != old and not new.is_symlink() and not old.is_symlink()
    assert (new / "part-0.md").read_text() == "new 0"
    # The switch is recorded for `config show`.
    assert (new.parent.parent / CURRENT).read_text().strip() == new.parent.name


def test_prune_keeps_the_current_pulls_only(repo: Repo, tmp_path: Path) -> None:
    git_sources = sources(tmp_path)
    leftover = git_sources.root / "earlier-server-clone" / "20260101T000000-0000"
    leftover.mkdir(parents=True)
    old = Path(git_sources.resolve(repo.value()))
    repo.commit({"skills/demo/SKILL.md": "v2"})
    git_sources.refresh()
    new = Path(git_sources.resolve(repo.value()))
    git_sources.prune()
    assert new.is_dir()
    assert not old.exists()
    assert not leftover.parent.exists()


def test_a_path_linking_out_of_the_repository_is_refused(repo: Repo, tmp_path: Path) -> None:
    secret = tmp_path / "host-secret.txt"
    secret.write_text("host only")
    (repo.path / "linked.md").symlink_to(secret)
    repo.commit({})
    with pytest.raises(PullError, match="link out of the repository"):
        sources(tmp_path).resolve(repo.value(path="linked.md"))


@pytest.mark.parametrize(
    "link",
    ["file", "directory", "chain", "through-a-directory", "loop"],
)
def test_a_link_out_of_the_repository_below_a_values_path_is_refused(
    repo: Repo, tmp_path: Path, link: str
) -> None:
    host = tmp_path / "host"
    (host / "data").mkdir(parents=True)
    (host / "data" / "secret.txt").write_text("host only")
    demo = repo.path / "skills" / "demo"
    if link == "file":
        (demo / "host-data.txt").symlink_to(host / "data" / "secret.txt")
    elif link == "directory":
        (demo / "host-dir").symlink_to(host / "data")
    elif link == "loop":
        (demo / "host-data.txt").symlink_to("host-data.txt")
    elif link == "through-a-directory":
        # A link to a directory in the repository holding a link out of it.
        (repo.path / "other").mkdir()
        (repo.path / "other" / "out.txt").symlink_to(host / "data" / "secret.txt")
        (demo / "host-dir").symlink_to(Path("..") / ".." / "other")
    else:
        # A link to a link in the repository that leads out of it.
        (repo.path / "hop").symlink_to(host / "data" / "secret.txt")
        (demo / "host-data.txt").symlink_to(Path("..") / ".." / "hop")
    repo.commit({})
    git_sources = sources(tmp_path)
    with pytest.raises(
        PullError, match=r"skills/demo/host-\w+(\.txt|/out\.txt)? is a link (out of|loop)"
    ):
        git_sources.resolve(repo.value())
    # Nothing of the refused pull is left, not even its clone's directory.
    assert not any(git_sources.root.iterdir())


@pytest.mark.parametrize("loop", ["ancestor", "each-other"])
def test_a_directory_link_a_copy_would_follow_forever_is_refused(
    repo: Repo, tmp_path: Path, loop: str
) -> None:
    skills = repo.path / "skills"
    if loop == "ancestor":
        (skills / "demo" / "up").symlink_to("..")
    else:
        (skills / "a").mkdir()
        (skills / "b").mkdir()
        (skills / "a" / "to-b").symlink_to(Path("..") / "b")
        (skills / "b" / "to-a").symlink_to(Path("..") / "a")
    repo.commit({})
    with pytest.raises(PullError, match=r"skills/\S+ is a link loop"):
        sources(tmp_path).resolve(repo.value())


def test_a_dangling_link_inside_the_repository_is_taken(repo: Repo, tmp_path: Path) -> None:
    (repo.path / "skills" / "demo" / "gone").symlink_to("no-such-file")
    repo.commit({})
    path = Path(sources(tmp_path).resolve(repo.value()))
    assert (path / "demo" / "gone").is_symlink()


def test_a_link_to_a_sibling_directory_is_taken(repo: Repo, tmp_path: Path) -> None:
    (repo.path / "skills" / "alias").symlink_to("demo")
    repo.commit({})
    path = Path(sources(tmp_path).resolve(repo.value()))
    assert (path / "alias" / "SKILL.md").read_text() == "v1"


def test_a_link_inside_the_repository_below_a_values_path_is_taken(
    repo: Repo, tmp_path: Path
) -> None:
    (repo.path / "skills" / "demo" / "notes.md").symlink_to(Path("..") / ".." / "notes.md")
    repo.commit({})
    path = Path(sources(tmp_path).resolve(repo.value()))
    assert (path / "demo" / "notes.md").read_text() == "notes v1"


def test_a_refresh_bringing_a_nested_link_out_keeps_the_previous_pull(
    repo: Repo, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    git_sources = sources(tmp_path)
    old = git_sources.resolve(repo.value())
    secret = tmp_path / "host-secret.txt"
    secret.write_text("host only")
    (repo.path / "skills" / "demo" / "host-data.txt").symlink_to(secret)
    repo.commit({"skills/demo/SKILL.md": "v2"})
    with caplog.at_level(logging.ERROR):
        git_sources.refresh()
    assert git_sources.resolve(repo.value()) == old
    assert (Path(old) / "demo" / "SKILL.md").read_text() == "v1"
    assert any(
        "skills/demo/host-data.txt is a link out of" in r.getMessage() for r in caplog.records
    )


def test_a_second_value_of_a_pull_is_checked_too(repo: Repo, tmp_path: Path) -> None:
    secret = tmp_path / "host-secret.txt"
    secret.write_text("host only")
    (repo.path / "linked.md").symlink_to(secret)
    repo.commit({})
    git_sources = sources(tmp_path)
    git_sources.resolve(repo.value())
    with pytest.raises(PullError, match=r"no missing\.md in it"):
        git_sources.resolve(repo.value(path="missing.md"))
    with pytest.raises(PullError, match="link out of the repository"):
        git_sources.resolve(repo.value(path="linked.md"))


def test_a_refresh_losing_any_values_path_keeps_the_previous_pull(
    repo: Repo, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    git_sources = sources(tmp_path)
    notes = git_sources.resolve(repo.value(path="notes.md"))
    skills = git_sources.resolve(repo.value())
    (repo.path / "notes.md").unlink()
    repo.commit({"skills/demo/SKILL.md": "v2"})
    with caplog.at_level(logging.ERROR):
        git_sources.refresh()
    assert git_sources.resolve(repo.value(path="notes.md")) == notes
    assert git_sources.resolve(repo.value()) == skills
    assert Path(notes).read_text() == "notes v1"
    assert any("no notes.md in it" in r.getMessage() for r in caplog.records)


def test_a_git_like_string_on_another_key_is_left_alone(tmp_path: Path) -> None:
    text = "git+https://example.invalid/context"
    path = write_config(
        tmp_path,
        f'[sources.shop]\nkind = "postgres"\nenv = "SHOP_URL"\ndescription = "{text}"\n',
    )
    config = load_effective_config([path], {}, {})
    assert config.git == {}
    assert resolve_git(config, lambda value: "/cache/clone") is config
    assert config.value("sources.shop.description") == text


def test_a_restarted_server_whose_first_pull_fails_keeps_the_earlier_pull(
    repo: Repo, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    root = tmp_path / "runs" / ".cache" / "git"
    earlier = GitSources(root, dict(os.environ), keep_previous=True)
    path = earlier.resolve(repo.value())
    repo.path.rename(tmp_path / "moved")
    restarted = GitSources(root, dict(os.environ), keep_previous=True)
    with caplog.at_level(logging.ERROR):
        assert restarted.resolve(repo.value()) == path
    assert any(str(repo.path) in r.getMessage() for r in caplog.records)
    restarted.prune()
    assert (Path(path) / "demo" / "SKILL.md").read_text() == "v1"
    # A run on its own does not take another's pull.
    with pytest.raises(PullError):
        GitSources(root, dict(os.environ)).resolve(repo.value())


def test_a_restarted_server_whose_new_commit_lacks_a_later_values_path_keeps_the_earlier_pull(
    repo: Repo, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    root = tmp_path / "runs" / ".cache" / "git"
    path = write_config(
        tmp_path,
        f'[skills]\ndirs = ["{repo.value()}"]\n\n'
        f'[instructions]\nfiles = ["{repo.value(path="notes.md")}"]\n',
    )
    config = load_effective_config([path], {}, {})
    earlier = cli.pull_git(argparse.ArgumentParser(), config, cli.git_sources(config, root, True))
    (repo.path / "notes.md").unlink()
    repo.commit({"skills/demo/SKILL.md": "v2"})
    restarted = cli.git_sources(config, root, server=True)
    with caplog.at_level(logging.ERROR):
        again = cli.pull_git(argparse.ArgumentParser(), config, restarted)
    assert again.value("skills.dirs") == earlier.value("skills.dirs")
    assert again.value("instructions.files") == earlier.value("instructions.files")
    dirs = again.value("skills.dirs")
    assert dirs
    skills = Path(str(dirs[0]))
    assert (skills / "demo" / "SKILL.md").read_text() == "v1"
    # `current` still names the earlier pull, for the next restart.
    assert restarted.pulled(repo.value()) == str(skills)
    assert any("no notes.md in it" in r.getMessage() for r in caplog.records)


def test_a_first_pull_missing_a_later_values_path_names_that_values_key(
    repo: Repo, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_config(
        tmp_path,
        f'[skills]\ndirs = ["{repo.value()}"]\n\n'
        f'[instructions]\nfiles = ["{repo.value(path="missing.md")}"]\n',
    )
    config = load_effective_config([path], {}, {})
    git_sources = cli.git_sources(config, tmp_path / "runs" / ".cache" / "git", server=True)
    with pytest.raises(SystemExit):
        cli.pull_git(argparse.ArgumentParser(), config, git_sources)
    stderr = capsys.readouterr().err
    assert f"{path}: instructions.files: " in stderr and "no missing.md in it" in stderr


def typed_config(repo: Repo, tmp_path: Path, db: Path) -> Path:
    """`[skills].dirs`, `[instructions].files` and `[sources.shop].docs`, each a git value."""
    return write_config(
        tmp_path,
        f'[skills]\ndirs = ["{repo.value()}"]\n\n'
        f'[instructions]\nfiles = ["{repo.value(path="notes.md")}"]\n\n'
        f'[sources.shop]\nkind = "duckdb"\npath = "{db}"\ndocs = "{repo.value(path="docs")}"\n',
    )


def make_docs_a_file(repo: Repo) -> None:
    shutil.rmtree(repo.path / "docs")
    repo.commit({"docs": "a file now"})


def make_notes_a_directory(repo: Repo) -> None:
    (repo.path / "notes.md").unlink()
    repo.commit({"notes.md/inside.md": "a directory now"})


@pytest.mark.parametrize(
    ("change", "key", "words"),
    [
        (make_docs_a_file, "sources.shop.docs", "docs is no directory"),
        (make_notes_a_directory, "instructions.files", "notes.md is no file"),
    ],
)
def test_a_first_pull_whose_path_is_the_wrong_type_for_its_key_names_the_key(
    repo: Repo,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    change: Callable[[Repo], None],
    key: str,
    words: str,
) -> None:
    repo.commit({"docs/shop.md": "# shop v1"})
    change(repo)
    path = typed_config(repo, tmp_path, support.build_shop_duckdb(tmp_path / "shop.duckdb"))
    config = load_effective_config([path], {}, {})
    git_sources = cli.git_sources(config, tmp_path / "runs" / ".cache" / "git", server=True)
    with pytest.raises(SystemExit):
        cli.pull_git(argparse.ArgumentParser(), config, git_sources)
    stderr = capsys.readouterr().err
    assert f"{path}: {key}: " in stderr and words in stderr


@pytest.mark.parametrize(
    ("change", "words"),
    [(make_docs_a_file, "docs is no directory"), (make_notes_a_directory, "notes.md is no file")],
)
def test_a_web_refresh_whose_path_is_the_wrong_type_keeps_the_previous_pull(
    repo: Repo,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    change: Callable[[Repo], None],
    words: str,
) -> None:
    repo.commit({"docs/shop.md": "# shop v1"})
    path = typed_config(repo, tmp_path, support.build_shop_duckdb(tmp_path / "shop.duckdb"))
    runs = tmp_path / "runs"
    runs.mkdir()
    loaded = load_effective_config([path], {}, {})
    git_sources = cli.git_sources(loaded, server_root(runs), server=True)
    config = cli.pull_git(argparse.ArgumentParser(), loaded, git_sources)
    data_sources = config_sources(config)
    launcher = Launcher(RunsDir(runs), data_sources, lambda args, cwd: None, config)  # type: ignore[arg-type,return-value]
    conversations = Conversations(RunsDir(runs), launcher, data_sources)
    docs = launcher.sources["shop"].docs
    notes = config.value("instructions.files")
    change(repo)
    with caplog.at_level(logging.ERROR):
        refresh_git(git_sources, launcher, conversations)
    # Not taken: the runs from now on keep the previous pull, which no prune removed.
    assert launcher.config.raw == config.raw
    assert launcher.sources["shop"].docs == docs
    assert docs is not None and (docs / "shop.md").read_text() == "# shop v1"
    assert notes and Path(str(notes[0])).read_text() == "notes v1"
    assert git_sources.pulled(repo.value()) == str(config.value("skills.dirs")[0])  # type: ignore[index]
    assert any(
        words in r.getMessage() and "still using the previous pull" in r.getMessage()
        for r in caplog.records
    )


def test_a_restarted_server_whose_new_commit_has_a_path_of_the_wrong_type_keeps_the_earlier_pull(
    repo: Repo, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    repo.commit({"docs/shop.md": "# shop v1"})
    path = typed_config(repo, tmp_path, support.build_shop_duckdb(tmp_path / "shop.duckdb"))
    root = tmp_path / "runs" / ".cache" / "git"
    config = load_effective_config([path], {}, {})
    earlier = cli.pull_git(argparse.ArgumentParser(), config, cli.git_sources(config, root, True))
    make_docs_a_file(repo)
    restarted = cli.git_sources(config, root, server=True)
    with caplog.at_level(logging.ERROR):
        again = cli.pull_git(argparse.ArgumentParser(), config, restarted)
    assert again.raw == earlier.raw
    assert (Path(str(again.value("sources.shop.docs"))) / "shop.md").read_text() == "# shop v1"
    assert any("docs is no directory" in r.getMessage() for r in caplog.records)


def test_a_refresh_finding_the_same_commit_keeps_the_directory(repo: Repo, tmp_path: Path) -> None:
    git_sources = sources(tmp_path)
    path = git_sources.resolve(repo.value())
    git_sources.refresh()
    assert git_sources.resolve(repo.value()) == path
    assert len([p for p in Path(path).parent.parent.iterdir() if p.is_dir()]) == 1


def test_discard_removes_what_it_pulled(repo: Repo, tmp_path: Path) -> None:
    git_sources = sources(tmp_path)
    path = Path(git_sources.resolve(repo.value()))
    git_sources.discard()
    assert not path.exists()
    # Its clone's directory and `current` file go too: nothing else was pulled there.
    assert not path.parent.parent.exists()
    assert git_sources.root.is_dir() and not any(git_sources.root.iterdir())


def test_discard_keeps_another_runs_pull_and_no_current_names_a_removed_one(
    repo: Repo, tmp_path: Path
) -> None:
    first = sources(tmp_path)
    first_path = Path(first.resolve(repo.value())).parent
    second = sources(tmp_path)
    repo.commit({"skills/demo/SKILL.md": "v2"})
    second_path = Path(second.resolve(repo.value())).parent
    clone_dir = second_path.parent
    assert first_path.parent == clone_dir and first_path != second_path
    # `current` names the second run's pull; it ends first.
    second.discard()
    assert not second_path.exists()
    assert (first_path / "skills" / "demo" / "SKILL.md").read_text() == "v1"
    current = clone_dir / CURRENT
    assert not current.exists() or (clone_dir / current.read_text().strip()).is_dir()
    first.discard()
    assert not clone_dir.exists()


def test_a_refresh_that_fails_keeps_the_pull_and_logs_once_per_repository(
    repo: Repo, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    git_sources = sources(tmp_path)
    old = git_sources.resolve(repo.value())
    git_sources.resolve(repo.value(path="notes.md"))
    repo.path.rename(tmp_path / "moved")
    with caplog.at_level(logging.ERROR):
        git_sources.refresh()
    assert git_sources.resolve(repo.value()) == old
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1 and str(repo.path) in errors[0].getMessage()


# --- The token ------------------------------------------------------------------------------


@pytest.fixture
def asking_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A `git` first on PATH that, for a fetch, asks `$GIT_ASKPASS` for a password as git does
    over https and writes the answer to `asked`, then runs the real git; its arguments go to
    `argv`."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wrapper = bin_dir / "git"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{tmp_path / "argv"}"\n'
        'case "$*" in *" fetch "*)\n'
        '  "$GIT_ASKPASS" "Password for \'https://x-access-token@host\': "'
        f' > "{tmp_path / "asked"}"\n;; esac\n'
        f'exec "{real_git()}" "$@"\n'
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return tmp_path


def test_the_token_reaches_git_through_askpass_only(
    repo: Repo, asking_git: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    git_sources = sources(asking_git, token=TOKEN)
    path = Path(git_sources.resolve(repo.value()))
    assert (asking_git / "asked").read_text().strip() == TOKEN
    assert TOKEN not in (asking_git / "argv").read_text()
    assert "credential.helper=" in (asking_git / "argv").read_text()
    assert TOKEN not in (path.parent / ".git" / "config").read_text()
    held = [
        p for p in git_sources.root.rglob("*") if p.is_file() and TOKEN in p.read_text("latin-1")
    ]
    assert held == []
    assert TOKEN not in caplog.text
    # The askpass script was outside the root and is gone.
    assert not list(git_sources.root.rglob("askpass*"))


def test_a_failing_git_that_prints_the_token_is_scrubbed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wrapper = bin_dir / "git"
    wrapper.write_text(
        '#!/bin/sh\ncase "$*" in *" fetch "*)\n'
        '  echo "fatal: auth failed for $($GIT_ASKPASS Password)" >&2; exit 128 ;;\nesac\n'
        f'exec "{real_git()}" "$@"\n'
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    git_sources = sources(tmp_path, token=TOKEN)
    with pytest.raises(PullError) as raised:
        git_sources.resolve("git+https://git.example.invalid/acme/context@main")
    assert "auth failed for ***" in str(raised.value)
    assert TOKEN not in str(raised.value)
    assert "https://git.example.invalid/acme/context" in str(raised.value)
    assert TOKEN not in caplog.text


# --- The config with its values replaced ----------------------------------------------------


def test_resolving_replaces_the_values_in_raw_values_and_text(repo: Repo, tmp_path: Path) -> None:
    value = repo.value()
    path = write_config(
        tmp_path,
        f'[skills]\ndirs = ["{value}"]\n\n'
        f'[instructions]\nfiles = ["{repo.value(path="notes.md")}"]\n',
    )
    written = load_effective_config([path], {}, {})
    git_sources = sources(tmp_path)
    config = resolve_git(written, git_sources.resolve)
    local = git_sources.resolve(value)
    assert config.raw["skills.dirs"] == [local]
    assert config.value("skills.dirs") == [Path(local)]
    assert "git+" not in config.text and local in config.text
    assert config.sha256 != written.sha256
    assert config.git == written.git
    repo.commit({"skills/demo/SKILL.md": "v2"})
    git_sources.refresh()
    again = resolve_git(config, git_sources.resolve)
    assert again.raw["skills.dirs"] == [git_sources.resolve(value)] != [local]


def test_a_config_without_git_values_is_unchanged(tmp_path: Path) -> None:
    config = load_effective_config([], {}, {})
    assert resolve_git(config, lambda value: "/elsewhere") is config


# --- The web server -------------------------------------------------------------------------


def web_config(repo: Repo, tmp_path: Path) -> tuple[Any, GitSources, Launcher, Conversations]:
    db = support.build_shop_duckdb(tmp_path / "shop.duckdb")
    path = write_config(
        tmp_path,
        f'[skills]\ndirs = ["{repo.value()}"]\n\n'
        f'[sources.shop]\nkind = "duckdb"\npath = "{db}"\ndocs = "{repo.value(path="docs")}"\n',
    )
    runs = tmp_path / "runs"
    runs.mkdir()
    git_sources = GitSources(server_root(runs), dict(os.environ))
    config = resolve_git(load_effective_config([path], {}, {}), git_sources.resolve)
    data_sources = config_sources(config)
    launcher = Launcher(RunsDir(runs), data_sources, lambda args, cwd: None, config)  # type: ignore[arg-type,return-value]
    conversations = Conversations(RunsDir(runs), launcher, data_sources)
    return config, git_sources, launcher, conversations


def test_a_web_refresh_gives_new_runs_the_new_paths(repo: Repo, tmp_path: Path) -> None:
    repo.commit({"docs/shop.md": "# shop v1"})
    _, git_sources, launcher, conversations = web_config(repo, tmp_path)
    old = git_sources.resolve(repo.value())
    old_docs = launcher.sources["shop"].docs
    repo.commit({"docs/shop.md": "# shop v2"})
    refresh_git(git_sources, launcher, conversations)
    new = git_sources.resolve(repo.value())
    assert new != old
    assert launcher.config.raw["skills.dirs"] == [new]
    docs = launcher.sources["shop"].docs
    assert docs is not None and docs != old_docs and (docs / "shop.md").read_text() == "# shop v2"
    assert conversations.sources[0].docs == docs
    args = launcher.config_args(tmp_path / "runs" / "a-run", network=False)
    text = Path(args[1]).read_text()
    assert new in text and str(docs.resolve()) in text and "git+" not in text
    # No run was going: the old pull is gone.
    assert not Path(old).exists()


# --- With the settings store (ticket 158) ----------------------------------------------------
# The store's org layer is seeded from the files as written, so it holds the git values, not a
# pull's paths (which a refresh replaces and `prune` removes): the paths come after the layers.


def seeded_store(repo: Repo, tmp_path: Path, config: Any) -> Any:
    """The store a server opens on first start, its org layer seeded from `config`'s files."""
    store = open_store(tmp_path / "runs" / "settings.sqlite", config)
    assert store.overrides("org")["skills.dirs"] == [repo.value()], "the seed is as written"
    return store


def test_the_layers_over_a_pulled_config_get_its_paths(repo: Repo, tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        f'[skills]\ndirs = ["{repo.value()}"]\n\n'
        f'[instructions]\nfiles = ["{repo.value(path="notes.md")}"]\n',
    )
    written = load_effective_config([path], {}, {})
    (tmp_path / "runs").mkdir()
    store = seeded_store(repo, tmp_path, written)
    git_sources = sources(tmp_path)
    pulled = resolve_git(written, git_sources.resolve)
    settings = resolve(pulled, store)
    # The files and the org layer agree: both are the git values as written.
    assert settings.mismatches == ()
    layered = with_pulls(settings.config, pulled)
    assert layered.raw["skills.dirs"] == [git_sources.resolve(repo.value())]
    assert layered.raw["instructions.files"] == [git_sources.resolve(repo.value(path="notes.md"))]
    assert "git+" not in layered.text
    # Kept for `config show`'s note.
    assert layered.git["skills.dirs"] == [repo.value()]


def test_the_files_git_values_win_over_the_seeded_copies_in_the_store(
    repo: Repo, tmp_path: Path
) -> None:
    """decisions.md "主会话定" 15: a git value is the files' always. The store was seeded with
    `@main`; the files now name another ref, and the run gets that ref's pull, with no
    mismatch noted (the seeded copy is ignored, not set against the files)."""
    first = write_config(tmp_path, f'[skills]\ndirs = ["{repo.value()}"]\n')
    (tmp_path / "runs").mkdir()
    store = seeded_store(repo, tmp_path, load_effective_config([first], {}, {}))
    git("checkout", "-q", "-b", "next", cwd=repo.path)
    repo.commit({"skills/demo/SKILL.md": "v-next"})
    git("checkout", "-q", "main", cwd=repo.path)
    changed = write_config(tmp_path, f'[skills]\ndirs = ["{repo.value(ref="next")}"]\n')
    git_sources = sources(tmp_path)
    pulled = resolve_git(load_effective_config([changed], {}, {}), git_sources.resolve)
    settings = resolve(pulled, store)
    assert settings.mismatches == ()
    layered = with_pulls(settings.config, pulled)
    [path] = layered.raw["skills.dirs"]
    assert path == git_sources.resolve(repo.value(ref="next"))
    assert (Path(path) / "demo" / "SKILL.md").read_text() == "v-next"
    assert layered.git["skills.dirs"] == [repo.value(ref="next")]
    # The store keeps its seed as it is.
    assert store.overrides("org")["skills.dirs"] == [repo.value()]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("skills.dirs", ["git+file:///elsewhere@main#skills"]),
        ("instructions.files", ["/abs/notes.md", "git+file:///elsewhere@main#notes.md"]),
    ],
)
@pytest.mark.parametrize("scope", ["org", "workspace:slack:T0WS00001"])
def test_the_store_refuses_a_git_value_naming_its_key(
    repo: Repo, tmp_path: Path, scope: str, key: str, value: Any
) -> None:
    """decisions.md "主会话定" 15: the server pulls only the files' git values, so a store layer
    takes none (any scope); the files' git values it was seeded with stay as written.
    `sources.*.docs` is no settings key: the store refuses it already."""
    written = load_effective_config(
        [write_config(tmp_path, f'[skills]\ndirs = ["{repo.value()}"]\n')], {}, {}
    )
    (tmp_path / "runs").mkdir()
    store = seeded_store(repo, tmp_path, written)
    with pytest.raises(SettingsError, match=r"git") as caught:
        store.set(scope, key, value, by="slack:U0ROOT001")
    assert caught.value.key == key and key in str(caught.value)
    assert "config file" in str(caught.value)
    seeded = [repo.value()] if (scope, key) == ("org", "skills.dirs") else None
    assert store.get(scope, key) == seeded


def test_a_web_run_with_a_seeded_store_gets_the_pull_paths(repo: Repo, tmp_path: Path) -> None:
    repo.commit({"docs/shop.md": "# shop v1"})
    config, git_sources, launcher, conversations = web_config(repo, tmp_path)
    launcher.store = seeded_store(repo, tmp_path, config)
    args = launcher.config_args(tmp_path / "runs" / "a-run", False, launcher.settings())
    assert git_sources.resolve(repo.value()) in Path(args[1]).read_text()
    repo.commit({"docs/shop.md": "# shop v2"})
    refresh_git(git_sources, launcher, conversations)
    args = launcher.config_args(tmp_path / "runs" / "b-run", False, launcher.settings())
    text = Path(args[1]).read_text()
    assert git_sources.resolve(repo.value()) in text and "git+" not in text


def test_a_web_run_reads_its_settings_and_source_under_the_lock(
    repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refresh (`refresh_git`, under the lock) between reading a run's settings and starting
    it would prune the pull those settings name: the run reads them under the lock too."""
    repo.commit({"docs/shop.md": "# shop v1"})
    _, _, launcher, _ = web_config(repo, tmp_path)
    held: list[tuple[str, bool]] = []
    settings, check = launcher.settings, launcher.check

    def locked_settings(where: Any = None) -> Any:
        held.append(("settings", launcher.lock.locked()))
        return settings(where)

    def locked_check(*args: Any) -> Any:
        held.append(("check", launcher.lock.locked()))
        return check(*args)

    network_for = launcher.network_for

    def locked_network_for(*args: Any) -> Any:
        held.append(("network_for", launcher.lock.locked()))
        return network_for(*args)

    monkeypatch.setattr(launcher, "settings", locked_settings)
    monkeypatch.setattr(launcher, "network_for", locked_network_for)
    monkeypatch.setattr(launcher, "check", locked_check)
    monkeypatch.setattr(launcher, "launch", lambda *args, **kwargs: argparse.Namespace(run_id="r"))
    assert launcher.submit("how many orders?", "query", "shop") == "r"
    assert held == [("settings", True), ("network_for", True), ("check", True)]


def test_a_web_refresh_keeps_old_pulls_while_a_run_goes(
    repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.commit({"docs/shop.md": "# shop v1"})
    _, git_sources, launcher, conversations = web_config(repo, tmp_path)
    old = git_sources.resolve(repo.value())
    monkeypatch.setattr(launcher, "active", lambda: object())
    repo.commit({"docs/shop.md": "# shop v2"})
    refresh_git(git_sources, launcher, conversations)
    assert Path(old).is_dir()
    assert launcher.config.raw["skills.dirs"] == [git_sources.resolve(repo.value())]


def test_the_web_server_refuses_to_start_when_a_first_pull_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    gone = tmp_path / "no-such-repo"
    path = write_config(tmp_path, f'[skills]\ndirs = ["git+file://{gone}@main#skills"]\n')
    run = support.run_cli(capsys, ["web", "--config", str(path), "--runs-dir", str(runs)])
    assert run.code == 2
    assert "skills.dirs" in run.stderr and str(gone) in run.stderr


# --- `config show` --------------------------------------------------------------------------


def test_config_show_gives_the_servers_pull_or_says_it_is_not_pulled(
    repo: Repo, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    value = repo.value()
    path = write_config(
        tmp_path, f'[skills]\ndirs = ["{value}"]\n\n[server]\nruns_dir = "{runs}"\n'
    )
    before = support.run_cli(capsys, ["config", "show", "--config", str(path)])
    assert f'skills.dirs = ["{value}"]' in before.stdout
    assert "not pulled yet" in before.stdout
    assert not (runs / ".cache").exists(), "config show pulled"
    local = GitSources(server_root(runs), dict(os.environ)).resolve(value)
    after = support.run_cli(capsys, ["config", "show", "--config", str(path)])
    assert f'skills.dirs = ["{local}"]' in after.stdout
    assert f'git: ["{value}"], pulled by the server' in after.stdout


def test_config_show_with_a_store_gives_the_servers_pull(
    repo: Repo, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    value = repo.value()
    path = write_config(
        tmp_path, f'[skills]\ndirs = ["{value}"]\n\n[server]\nruns_dir = "{runs}"\n'
    )
    seeded_store(repo, tmp_path, load_effective_config([path], {}, {}))
    local = GitSources(server_root(runs), dict(os.environ)).resolve(value)
    shown = support.run_cli(capsys, ["config", "show", "--config", str(path)])
    # The files' value, not the org layer's seeded copy (decisions.md "主会话定" 15).
    assert f'skills.dirs = ["{local}"]  # {path} (git: ["{value}"], pulled by the server)' in (
        shown.stdout
    )
    assert "disagree" not in shown.stdout


# --- A run on its own -----------------------------------------------------------------------


def skill_texts(options: Any) -> list[str]:
    plugins = [Path(str(p["path"])) for p in options.plugins or [] if p.get("type") == "local"]
    return [path.read_text() for root in plugins for path in sorted(root.rglob("SKILL.md"))]


@pytest.fixture
def run_repo(repo: Repo) -> Iterator[Repo]:
    skill = USER_SKILLS / "acme-sql" / "SKILL.md"
    repo.commit({"team/skills/acme-sql/SKILL.md": skill.read_text(), "team/notes.md": "GIT-NOTE"})
    yield repo


def test_a_run_reads_the_skills_and_instructions_of_its_git_values(
    run_repo: Repo,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home = support.fake_home(tmp_path)
    capture = support.stop_sessions(monkeypatch, home)
    capture.probe = skill_texts
    monkeypatch.setattr(cli.atexit, "register", lambda function: None)
    config = write_config(
        tmp_path,
        f'[skills]\ndirs = ["{run_repo.value(path="team/skills")}"]\n\n'
        f'[instructions]\nfiles = ["{run_repo.value(path="team/notes.md")}"]\n',
    )
    argv, _ = support.query_args(tmp_path / "run", "--config", str(config))
    session = support.assert_session(support.run_cli(capsys, argv), capture)
    texts = session.probed
    assert isinstance(texts, list), f"the probe failed: {texts!r}"
    skill = (USER_SKILLS / "acme-sql" / "SKILL.md").read_text()
    assert skill in texts, "the git Skill directory is no plugin of the run"
    assert "GIT-NOTE" in support.system_prompt_of(session.options)
    # Pulled under the home's cache, not the server's.
    assert list((home / ".data-agent" / "cache" / "git").iterdir())


def test_a_run_whose_store_was_seeded_from_its_git_values_reads_their_pull(
    run_repo: Repo,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home = support.fake_home(tmp_path)
    capture = support.stop_sessions(monkeypatch, home)
    capture.probe = skill_texts
    monkeypatch.setattr(cli.atexit, "register", lambda function: None)
    db = tmp_path / "settings.sqlite"
    config = write_config(
        tmp_path,
        f'[skills]\ndirs = ["{run_repo.value(path="team/skills")}"]\n\n'
        f'[instructions]\nfiles = ["{run_repo.value(path="team/notes.md")}"]\n\n'
        f'[server]\ndb_path = "{db}"\n',
    )
    store = open_store(db, load_effective_config([config], {}, {}))
    assert store.overrides("org")["skills.dirs"] == [run_repo.value(path="team/skills")]
    argv, _ = support.query_args(tmp_path / "run", "--config", str(config))
    session = support.assert_session(support.run_cli(capsys, argv), capture)
    texts = session.probed
    assert isinstance(texts, list), f"the probe failed: {texts!r}"
    assert (USER_SKILLS / "acme-sql" / "SKILL.md").read_text() in texts
    assert "GIT-NOTE" in support.system_prompt_of(session.options)


def test_a_run_reads_the_pull_of_the_files_git_ref_changed_after_the_seed(
    run_repo: Repo,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """decisions.md "主会话定" 15: the files changed a git value's ref after the store was
    seeded; the run reads the new ref's pull, without `use_file`."""
    home = support.fake_home(tmp_path)
    capture = support.stop_sessions(monkeypatch, home)
    capture.probe = skill_texts
    monkeypatch.setattr(cli.atexit, "register", lambda function: None)
    db = tmp_path / "settings.sqlite"

    def config_at(ref: str) -> Path:
        return write_config(
            tmp_path,
            f'[instructions]\nfiles = ["{run_repo.value(ref=ref, path="team/notes.md")}"]\n\n'
            f'[server]\ndb_path = "{db}"\n',
        )

    open_store(db, load_effective_config([config_at("main")], {}, {}))
    git("checkout", "-q", "-b", "next", cwd=run_repo.path)
    run_repo.commit({"team/notes.md": "NEXT-NOTE"})
    git("checkout", "-q", "main", cwd=run_repo.path)
    argv, _ = support.query_args(tmp_path / "run", "--config", str(config_at("next")))
    session = support.assert_session(support.run_cli(capsys, argv), capture)
    prompt = support.system_prompt_of(session.options)
    assert "NEXT-NOTE" in prompt and "GIT-NOTE" not in prompt


def test_the_app_pulls_again_at_the_refresh_interval_while_it_serves(
    repo: Repo, tmp_path: Path
) -> None:
    from fastapi.testclient import TestClient

    from data_agent.web.app import create_app

    repo.commit({"docs/shop.md": "# shop v1"})
    config, git_sources, _, _ = web_config(repo, tmp_path)
    old = git_sources.resolve(repo.value())
    repo.commit({"skills/demo/SKILL.md": "v2"})
    app = create_app(
        tmp_path / "runs",
        config_sources(config),
        lambda args, cwd: None,  # type: ignore[arg-type,return-value]
        config=config,
        git=git_sources,
        refresh_seconds=0.05,
    )
    deadline = time.monotonic() + 20
    with TestClient(app):
        while git_sources.resolve(repo.value()) == old and time.monotonic() < deadline:
            time.sleep(0.05)
    new = git_sources.resolve(repo.value())
    assert new != old and (Path(new) / "demo" / "SKILL.md").read_text() == "v2"
