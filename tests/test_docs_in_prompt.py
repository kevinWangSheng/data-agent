"""Ticket 169: a small docs directory's files in full in the system prompt
(`[sources.<name>].docs_in_prompt`, `docs_in_prompt_max_bytes`), passed to the SDK as a file
(`SystemPromptFile`) when they are; off, or over the limit, the prompt is what it was."""

import os
import tomllib
from pathlib import Path
from typing import Any

import duckdb
import pytest
from run_configs import load_config
from test_ablate_layers import SKILL_LAYER, SOURCES_LAYER, stopped_lsb_run, support

from data_agent import agent
from data_agent.agent import ModelSettings, Task
from data_agent.config import ConfigFileError, load_effective_config
from data_agent.run_config import PROFILES_DIR, RunConfig
from data_agent.web.launcher import Launcher
from data_agent.web.runs import RunsDir
from data_agent.web.sources import DataSource

DOCS_LAYER = "layers/lsb/docs-in-prompt.toml"
# Linux's limit on one argument (MAX_ARG_STRLEN): the CLI's `--system-prompt <text>` cannot pass it.
ARG_MAX = 131072
SETTINGS = ModelSettings(model="deepseek-flash", api_key="k", base_url="http://localhost:1")


def shop(root: Path) -> Path:
    (root / "data").mkdir(parents=True, exist_ok=True)
    path = root / "data" / "shop.duckdb"
    duckdb.connect(str(path)).close()
    return path


def task_of(root: Path) -> Task:
    workspace = root / "ws"
    workspace.mkdir(exist_ok=True)
    return Task(text="t", type="query", workspace=workspace, duckdb=shop(root), data_source="shop")


def config_of(root: Path, docs: Path | None, extra: str = "") -> RunConfig:
    path = root / "config.toml"
    docs_line = "" if docs is None else f'docs = "{docs}"\n'
    path.write_text(
        f'[sources.shop]\nkind = "duckdb"\npath = "{root / "data" / "shop.duckdb"}"\n'
        f'description = "Orders."\n{docs_line}{extra}',
        encoding="utf-8",
    )
    return load_config(load_effective_config([path], {}, {}))


def docs_of(root: Path, files: dict[str, bytes]) -> Path:
    docs = root / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (docs / name).parent.mkdir(parents=True, exist_ok=True)
        (docs / name).write_bytes(data)
    return docs


ON = "docs_in_prompt = true\n"


# --- Off: as before ----------------------------------------------------------------------------


def test_without_the_new_keys_the_section_is_word_for_word_as_before(tmp_path: Path) -> None:
    docs = docs_of(tmp_path, {"glossary.md": b"# Glossary\nan order\n"})
    task = task_of(tmp_path)
    expected = (
        f"\n{agent.SOURCES_HEADING}\n\n{agent.SOURCES_INTRO}\n\n"
        f"- `shop`: Orders.\n  Docs: {docs.resolve()}\n"
    )
    assert agent.context_prompt(task, config_of(tmp_path, docs), docker=False) == expected
    off = config_of(tmp_path, docs, "docs_in_prompt = false\n")
    assert agent.context_prompt(task, off, docker=False) == expected


# --- On ----------------------------------------------------------------------------------------


def test_on_the_files_follow_the_docs_line_in_full_by_relative_path(tmp_path: Path) -> None:
    docs = docs_of(
        tmp_path,
        {
            "schema.txt": b"CREATE TABLE orders (id int);\n",
            "a/kb.jsonl": b'{"id": 1, "knowledge": "{not a placeholder}"}\n',
            "b.md": b"# B\nsecond\n",
        },
    )
    prompt = agent.context_prompt(task_of(tmp_path), config_of(tmp_path, docs, ON), docker=False)
    print(prompt)
    docs_line = prompt.index(f"  Docs: {docs.resolve()}")
    places = [prompt.index(f"`{name}`") for name in ("a/kb.jsonl", "b.md", "schema.txt")]
    assert docs_line < places[0] < places[1] < places[2]
    assert '{"id": 1, "knowledge": "{not a placeholder}"}' in prompt
    assert "CREATE TABLE orders (id int);" in prompt and "# B\nsecond" in prompt


def test_exactly_the_limit_goes_in_and_one_byte_more_does_not(tmp_path: Path) -> None:
    docs = docs_of(tmp_path, {"a.md": b"x" * 60, "b.md": b"y" * 40})
    task = task_of(tmp_path)
    at = agent.context_prompt(
        task, config_of(tmp_path, docs, ON + "docs_in_prompt_max_bytes = 100\n"), docker=False
    )
    assert "x" * 60 in at and "y" * 40 in at
    over = agent.context_prompt(
        task, config_of(tmp_path, docs, ON + "docs_in_prompt_max_bytes = 99\n"), docker=False
    )
    assert "x" * 60 not in over and "y" * 40 not in over
    assert f"  Docs: {docs.resolve()}\n" in over
    assert "100 bytes" in over and "99" in over


def test_the_default_limit_is_100_kb(tmp_path: Path) -> None:
    docs = docs_of(tmp_path, {"a.md": b"x" * 102400})
    task = task_of(tmp_path)
    assert "x" * 102400 in agent.context_prompt(task, config_of(tmp_path, docs, ON), False)
    (docs / "b.md").write_bytes(b"y")
    assert "x" * 100 not in agent.context_prompt(task, config_of(tmp_path, docs, ON), False)


def test_credential_files_are_not_read_counted_or_named(tmp_path: Path) -> None:
    secret = b"SECRET-VALUE " * 100
    docs = docs_of(
        tmp_path,
        {
            ".env": secret,
            "id_rsa": secret,
            "server.pem": secret,
            ".env.d/notes.md": secret,
            "glossary.md": b"GLOSSARY\n",
        },
    )
    config = config_of(tmp_path, docs, ON + "docs_in_prompt_max_bytes = 50\n")
    prompt = agent.context_prompt(task_of(tmp_path), config, docker=False)
    assert "GLOSSARY" in prompt
    for word in ("SECRET-VALUE", ".env", "id_rsa", "server.pem", "notes.md"):
        assert word not in prompt


def test_a_file_that_is_not_utf8_is_skipped_and_named(tmp_path: Path) -> None:
    docs = docs_of(tmp_path, {"logo.png": b"\x89PNG\xff\xfe", "glossary.md": b"GLOSSARY\n"})
    prompt = agent.context_prompt(task_of(tmp_path), config_of(tmp_path, docs, ON), docker=False)
    assert "GLOSSARY" in prompt
    assert "`logo.png`" in prompt and "not UTF-8" in prompt
    assert "PNG" not in prompt.replace("logo.png", "")


def test_links_out_of_the_directory_are_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "far.md").write_text("FAR AWAY\n")
    docs = docs_of(tmp_path, {"glossary.md": b"GLOSSARY\n"})
    os.symlink(outside / "far.md", docs / "far.md")
    os.symlink(outside, docs / "far-dir")
    os.symlink(docs / "glossary.md", docs / "same.md")
    (docs / ".env").write_text("SECRET\n")
    os.symlink(docs / ".env", docs / "settings.md")
    prompt = agent.context_prompt(task_of(tmp_path), config_of(tmp_path, docs, ON), docker=False)
    assert "FAR AWAY" not in prompt and "far" not in prompt
    assert "SECRET" not in prompt and "settings.md" not in prompt
    assert prompt.count("GLOSSARY") == 2


# --- The config ---------------------------------------------------------------------------------


def test_a_limit_of_zero_is_refused_naming_the_file_and_key(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[sources.shop]\nkind = "duckdb"\ndocs_in_prompt_max_bytes = 0\n')
    with pytest.raises(ConfigFileError) as caught:
        load_effective_config([path], {}, {})
    assert caught.value.path == path
    assert caught.value.key == "sources.shop.docs_in_prompt_max_bytes"
    assert str(path) in str(caught.value)


def test_the_switch_without_docs_is_ignored(tmp_path: Path) -> None:
    task = task_of(tmp_path)
    plain = agent.context_prompt(task, config_of(tmp_path, None), docker=False)
    assert agent.context_prompt(task, config_of(tmp_path, None, ON), docker=False) == plain
    assert "- `shop`: Orders." in plain


# --- The SDK's system prompt --------------------------------------------------------------------


def options_of(task: Task, config: RunConfig, prompt_file: Path) -> Any:
    return agent.build_options(
        task, config, SETTINGS, [], lambda *_, **__: None, prompt_file=prompt_file
    )


def test_with_the_files_in_the_system_prompt_goes_as_a_file(tmp_path: Path) -> None:
    docs = docs_of(tmp_path, {"glossary.md": b"GLOSSARY\n"})
    task, config = task_of(tmp_path), config_of(tmp_path, docs, ON)
    prompt_file = tmp_path / "events" / "prompts" / "run-x.md"
    options = options_of(task, config, prompt_file)
    assert options.system_prompt == {"type": "file", "path": str(prompt_file)}
    assert prompt_file.read_bytes() == agent.system_prompt(task, config).encode()
    assert "GLOSSARY" in prompt_file.read_text()


def test_the_docs_are_read_once_for_the_text_and_how_it_is_passed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 1: one read decides both, so a file changing between two reads cannot give
    a prompt with the docs in it passed as one argument."""
    docs = docs_of(tmp_path, {"glossary.md": b"GLOSSARY\n"})
    task, config = task_of(tmp_path), config_of(tmp_path, docs, ON)
    calls: list[Path] = []
    real = agent.docs_files

    def counted(directory: Path, max_bytes: int) -> Any:
        calls.append(directory)
        return real(directory, max_bytes)

    monkeypatch.setattr(agent, "docs_files", counted)
    options = options_of(task, config, tmp_path / "prompts" / "run-x.md")
    assert isinstance(options.system_prompt, dict)
    assert calls == [docs.resolve()]


def test_a_relative_prompt_file_is_passed_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """da-review P1: the CLI runs in the workspace, so a path relative to the launching
    directory (`--events-dir events`) would name another file there."""
    docs = docs_of(tmp_path, {"glossary.md": b"GLOSSARY\n"})
    task, config = task_of(tmp_path), config_of(tmp_path, docs, ON)
    monkeypatch.chdir(tmp_path)
    options = options_of(task, config, Path("events") / "prompts" / "run-x.md")
    written = (tmp_path / "events" / "prompts" / "run-x.md").resolve()
    assert options.system_prompt == {"type": "file", "path": str(written)}
    assert "GLOSSARY" in written.read_text()


def test_a_prompt_longer_than_one_argument_goes_as_a_file(tmp_path: Path) -> None:
    docs = docs_of(tmp_path, {"kb.jsonl": b'{"k": "v"}\n' * 15000})
    limit = "docs_in_prompt_max_bytes = 200000\n"
    task, config = task_of(tmp_path), config_of(tmp_path, docs, ON + limit)
    prompt_file = tmp_path / "prompts" / "run-x.md"
    options = options_of(task, config, prompt_file)
    assert options.system_prompt == {"type": "file", "path": str(prompt_file)}
    assert len(prompt_file.read_bytes()) > ARG_MAX


@pytest.mark.parametrize(
    "extra", ["", "docs_in_prompt = false\n", ON + "docs_in_prompt_max_bytes = 5\n"]
)
def test_off_or_over_the_limit_the_system_prompt_is_text_as_before(
    tmp_path: Path, extra: str
) -> None:
    docs = docs_of(tmp_path, {"glossary.md": b"GLOSSARY\n"})
    task, config = task_of(tmp_path), config_of(tmp_path, docs, extra)
    prompt_file = tmp_path / "prompts" / "run-x.md"
    options = options_of(task, config, prompt_file)
    assert options.system_prompt == agent.system_prompt(task, config)
    assert "GLOSSARY" not in options.system_prompt
    assert not prompt_file.exists()


def test_on_with_no_text_to_put_in_the_system_prompt_is_text(tmp_path: Path) -> None:
    docs = docs_of(tmp_path, {"logo.png": b"\xff\xfe"})
    task, config = task_of(tmp_path), config_of(tmp_path, docs, ON)
    prompt_file = tmp_path / "prompts" / "run-x.md"
    assert isinstance(options_of(task, config, prompt_file).system_prompt, str)
    assert not prompt_file.exists()


# --- The leaderboard layer ---------------------------------------------------------------------


def test_the_layer_sets_only_the_switch_of_the_fixed_source() -> None:
    layer = tomllib.loads((PROFILES_DIR / DOCS_LAYER).read_text())
    assert layer == {"sources": {"database": {"docs_in_prompt": True}}}


def test_stacked_after_the_sources_layer_the_source_keeps_its_env_and_docs() -> None:
    paths = [PROFILES_DIR / SOURCES_LAYER, PROFILES_DIR / DOCS_LAYER]
    merged = load_effective_config(paths, {}, {})
    assert merged.value("sources.database.env") == "LSB_DATABASE_URL"
    assert str(merged.value("sources.database.docs")) == "/lsb_docs"
    assert merged.value("sources.database.kind") == "postgres"
    assert merged.value("sources.database.docs_in_prompt") is True


def test_a_leaderboard_run_with_every_layer_puts_the_docs_in_a_prompt_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The E3 stack on a stopped trial run: Lite's largest docs (about 83 KB) and the
    preloaded Skills; the file sits in the events directory's `prompts/`, named after the
    event file."""
    docs = tmp_path / "lsb_docs"
    docs.mkdir()
    (docs / "db_schema.txt").write_text("CREATE TABLE t (id int);\n" * 3400)
    (docs / "db_kb.jsonl").write_text('{"id": 1, "knowledge": "{x}"}\n')
    layers = [SOURCES_LAYER, SKILL_LAYER, DOCS_LAYER]
    run, capture, _ = stopped_lsb_run(tmp_path, capsys, monkeypatch, layers, docs)
    options = support.assert_session(run, capture).options
    prompt = options.system_prompt
    assert isinstance(prompt, dict) and prompt["type"] == "file"
    path = Path(prompt["path"])
    [events] = sorted((tmp_path / "events").glob("*.jsonl"))
    assert path == tmp_path / "events" / "prompts" / f"{events.stem}.md"
    text = path.read_text()
    assert '{"id": 1, "knowledge": "{x}"}' in text and "Follow these skills." in text
    print(f"prompt file: {len(path.read_bytes())} bytes")


# --- The web run --------------------------------------------------------------------------------


def test_a_web_runs_config_file_carries_the_new_keys(tmp_path: Path) -> None:
    db = shop(tmp_path)
    docs = docs_of(tmp_path, {"glossary.md": b"G\n"})
    server = tmp_path / "server.toml"
    server.write_text(
        f'[sources.shop]\nkind = "duckdb"\npath = "{db}"\ndocs = "{docs}"\n'
        "docs_in_prompt = true\ndocs_in_prompt_max_bytes = 500\n"
    )
    runs = tmp_path / "runs"
    runs.mkdir()

    def start_run(args: Any, cwd: Path) -> Any:
        raise AssertionError("not started")

    launcher = Launcher(
        RunsDir(runs),
        [DataSource("shop", duckdb=db, docs=docs)],
        start_run,
        load_effective_config([server], {}, {}),
    )
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    [_, path] = launcher.config_args(run_dir, True)
    given = load_effective_config([Path(path)], {}, {})
    assert given.value("sources.shop.docs_in_prompt") is True
    assert given.value("sources.shop.docs_in_prompt_max_bytes") == 500
