"""Reading Memory at a conversation turn's start (ticket 177; .scratch/memory/spec.md "读取",
decisions.md M15-M17, C6, C10), beyond the acceptance tests in
tests/acceptance/test_memory_read.py: the snapshot's directory and its atomic write, the turn's
open sources, an empty snapshot, an unreadable store, the platforms and the location check."""

import os
import subprocess
import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from data_agent import cli
from data_agent.config import load_effective_config
from data_agent.im.adapter import Adapter
from data_agent.im.platform import Capabilities, Limits
from data_agent.settings import memory
from data_agent.settings.store import Store, open_store
from data_agent.web import launcher as launcher_module
from data_agent.web.conversations import Conversations
from data_agent.web.launcher import MEMORY_FILE, Launcher
from data_agent.web.runs import RunsDir
from data_agent.web.sources import config_sources

BY = "local"
SHOP_TEXT = "Revenue means order amount net of refunds."
CRM_TEXT = "Customer ids are case sensitive."


def run_events(source: str, text: str, tag: str) -> list[dict[str, Any]]:
    message = f"msg-{tag}"
    return [
        {"type": "version"},
        {"type": "task", "message_id": message, "sender": BY},
        {
            "type": "memory_proposal",
            "tool_use_id": f"toolu-{tag}",
            "candidate": {
                "source": source,
                "kind": "definition",
                "text": text,
                "evidence_refs": [message],
                "replaces": None,
                "queries": {},
            },
        },
        {"type": "result", "subtype": "success"},
    ]


def seed(store: Store, source: str, text: str, sources: Sequence[str]) -> None:
    [row] = memory.ingest(
        store, f"seed-{source}", run_events(source, text, source), sources=sources, started_by=BY
    )
    memory.approve(store, row.id, by=BY, sources=sources)


@dataclass
class Turns:
    conversations: Conversations
    store: Store
    runs_dir: Path
    started: list[list[str]]

    def turn(self, platform: str | None = None) -> list[str]:
        conversation = self.conversations.create()
        self.conversations.send(conversation, "How many orders?", platform=platform)
        self.conversations.launcher.current.process.wait(timeout=30)  # type: ignore[union-attr]
        return self.started[-1]


MEMORY_ON = "[memory]\nenabled = true\n"


def write_config(root: Path, extra: str, docs: Path | None) -> Path:
    """`[sources.shop]` (with `docs`) and `[sources.crm]`, each an empty DuckDB file, then
    `extra`."""
    parts = []
    for name in ("shop", "crm"):
        db = root / "sources" / f"{name}.duckdb"
        db.parent.mkdir(parents=True, exist_ok=True)
        db.write_bytes(b"")
        part = f'[sources.{name}]\nkind = "duckdb"\npath = "{db}"\n'
        if docs is not None and name == "shop":
            part += f'docs = "{docs}"\n'
        parts.append(part)
    path = root / "config" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts) + "\n" + extra, encoding="utf-8")
    return path


@contextmanager
def turns(
    root: Path,
    extra: str = MEMORY_ON,
    runs_dir: Path | None = None,
    store_path: Path | None = None,
    docs: Path | None = None,
) -> Generator[Turns]:
    """A launcher and its conversations on a config of `shop` and `crm`; each run is recorded
    and exits at once."""
    config = load_effective_config([write_config(root, extra, docs)], {}, {})
    runs_dir = runs_dir or root / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    store = open_store(store_path or runs_dir / "settings.sqlite", config)
    started: list[list[str]] = []
    processes: list[subprocess.Popen[bytes]] = []

    def start_run(args: Sequence[str], cwd: Path) -> "subprocess.Popen[bytes]":
        started.append(list(args))
        process = subprocess.Popen([sys.executable, "-c", "pass"], cwd=cwd)
        processes.append(process)
        return process

    runs = RunsDir(runs_dir)
    sources = config_sources(config)
    launcher = Launcher(runs, sources, start_run, config=config, network=False, store=store)
    try:
        yield Turns(Conversations(runs, launcher, sources), store, runs_dir, started)
    finally:
        for process in processes:
            process.wait(timeout=30)


def flag(args: Sequence[str], name: str) -> str | None:
    return args[args.index(name) + 1] if name in args else None


def snapshot_files(runs_dir: Path) -> list[Path]:
    return sorted(p for p in runs_dir.rglob(f"{MEMORY_FILE}*") if p.is_file())


def test_the_snapshot_s_directory_is_the_server_s_own_name_in_the_run_s_directory(
    tmp_path: Path,
) -> None:
    with turns(tmp_path) as t:
        seed(t.store, "shop", SHOP_TEXT, ["shop", "crm"])
        args = t.turn()
    directory = Path(flag(args, "--memory-dir") or "")
    assert directory.is_absolute()
    run_dir = Path(flag(args, "--events-dir") or "")
    assert directory.parent == run_dir
    assert "shop" not in directory.name and "crm" not in directory.name
    assert (directory / MEMORY_FILE).read_text(
        encoding="utf-8"
    ) == f"## shop\n- [definition #1] {SHOP_TEXT}\n"
    # Nothing left beside it (no temporary file).
    assert [p.name for p in directory.iterdir()] == [MEMORY_FILE]


def test_the_snapshot_is_written_to_a_temporary_file_then_renamed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    renamed: list[tuple[Path, Path, bool]] = []
    real_replace = os.replace

    def replace(src: Any, dst: Any) -> None:
        renamed.append((Path(src), Path(dst), Path(dst).exists()))
        real_replace(src, dst)

    monkeypatch.setattr(launcher_module.os, "replace", replace)
    with turns(tmp_path) as t:
        seed(t.store, "shop", SHOP_TEXT, ["shop", "crm"])
        args = t.turn()
    directory = Path(flag(args, "--memory-dir") or "")
    [(src, dst, existed)] = [r for r in renamed if r[1].name == MEMORY_FILE]
    assert dst == directory / MEMORY_FILE and src.parent == directory and src != dst
    assert not existed


def test_a_turn_s_snapshot_has_only_the_sources_its_settings_open(tmp_path: Path) -> None:
    with turns(tmp_path) as t:
        seed(t.store, "shop", SHOP_TEXT, ["shop", "crm"])
        seed(t.store, "crm", CRM_TEXT, ["shop", "crm"])
        t.store.set("org", "chat.sources", ["crm"], by="slack:U0ROOT001")
        args = t.turn()
    text = (Path(flag(args, "--memory-dir") or "") / MEMORY_FILE).read_text(encoding="utf-8")
    assert CRM_TEXT in text and SHOP_TEXT not in text, text


def test_with_no_memory_yet_the_turn_still_has_memory_on_with_an_empty_snapshot(
    tmp_path: Path,
) -> None:
    """The same switch registers `remember` (M26): with nothing approved yet, the turn must still
    be able to propose."""
    with turns(tmp_path) as t:
        args = t.turn()
    assert "--memory-off" not in args
    assert (Path(flag(args, "--memory-dir") or "") / MEMORY_FILE).read_text() == ""


def test_an_unreadable_store_turns_memory_off_with_its_reason(tmp_path: Path) -> None:
    """The run records the reason in its `version` event: the acceptance test replays such a
    turn's arguments through `data-agent run`."""
    with turns(tmp_path) as t:
        seed(t.store, "shop", SHOP_TEXT, ["shop", "crm"])
        # The memory table gone: rendering fails as a damaged store does.
        with t.store.writing() as con:
            con.execute("DROP TABLE memories")
        args = t.turn()
    assert "--memory-dir" not in args
    assert flag(args, "--memory-off") == "snapshot_failed"
    assert snapshot_files(t.runs_dir) == []
    assert not [p for p in (t.runs_dir).rglob("memory-*")]


def test_a_failed_write_leaves_no_snapshot_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_replace = os.replace

    def replace(src: Any, dst: Any) -> None:
        if Path(dst).name == MEMORY_FILE:
            raise OSError("No space left on device")
        real_replace(src, dst)

    monkeypatch.setattr(launcher_module.os, "replace", replace)
    with turns(tmp_path) as t:
        args = t.turn()
    assert flag(args, "--memory-off") == "snapshot_failed"
    assert not [p for p in t.runs_dir.rglob("memory-*")]


def test_memory_disabled_turns_are_off(tmp_path: Path) -> None:
    with turns(tmp_path, extra="") as t:
        args = t.turn()
    assert flag(args, "--memory-off") == "disabled" and "--memory-dir" not in args


@pytest.mark.parametrize("platform", ["telegram", "discord"])
def test_telegram_and_discord_turns_are_off(tmp_path: Path, platform: str) -> None:
    with turns(tmp_path) as t:
        seed(t.store, "shop", SHOP_TEXT, ["shop", "crm"])
        args = t.turn(platform)
    assert flag(args, "--memory-off") == "platform" and "--memory-dir" not in args
    assert snapshot_files(t.runs_dir) == []


def test_a_slack_turn_has_its_snapshot(tmp_path: Path) -> None:
    with turns(tmp_path) as t:
        seed(t.store, "shop", SHOP_TEXT, ["shop", "crm"])
        args = t.turn("slack")
    assert SHOP_TEXT in (Path(flag(args, "--memory-dir") or "") / MEMORY_FILE).read_text()


def test_a_store_inside_a_source_s_docs_turns_memory_off(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    store = docs / "settings.sqlite"
    extra = f'[server]\ndb_path = "{store}"\n\n{MEMORY_ON}'
    with turns(tmp_path, extra, store_path=store, docs=docs) as t:
        seed(t.store, "shop", SHOP_TEXT, ["shop", "crm"])
        args = t.turn()
    assert flag(args, "--memory-off") == "unsafe_location" and "--memory-dir" not in args
    assert snapshot_files(t.runs_dir) == []


def test_a_snapshot_directory_inside_a_skills_directory_turns_memory_off(tmp_path: Path) -> None:
    """The runs directory, where every snapshot goes, inside a directory the agent reads."""
    skills = tmp_path / "skills"
    skills.mkdir()
    runs_dir = skills / "runs"
    with turns(tmp_path, f'[skills]\ndirs = ["{skills}"]\n\n{MEMORY_ON}', runs_dir) as t:
        seed(t.store, "shop", SHOP_TEXT, ["shop", "crm"])
        args = t.turn()
    assert flag(args, "--memory-off") == "unsafe_location" and "--memory-dir" not in args
    assert snapshot_files(t.runs_dir) == []


@pytest.mark.parametrize("name", ["crm", "-archive"])
def test_a_dropped_source_s_name_reaches_the_run_s_parser_as_one_value(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A source name may start with `-` (Codex review): it must not read as an option."""
    tokens = launcher_module.dropped_arg(name)
    capsys.readouterr()
    with pytest.raises(SystemExit):
        # No --memory-dir: parsed, then refused by the run's own check, after the value is read.
        cli.main(["run", "--task", "x", "--type", "query", *tokens])
    err = capsys.readouterr().err
    assert "expected one argument" not in err, err
    assert "required: --workspace" in err or "--memory-dropped goes with" in err, err


class RecordingConversations:
    """A scoped `send` that records its keyword arguments and starts a turn."""

    def __init__(self, runs: RunsDir) -> None:
        self.runs = runs
        self.sent: list[dict[str, Any]] = []

    def create(self) -> str:
        return "conv1"

    def send(self, conversation: str, text: str, **kwargs: Any) -> dict[str, Any]:
        self.sent.append(kwargs)
        run_id = f"20261208T0900{len(self.sent):02d}Z-run{len(self.sent):02d}"
        (self.runs.path / run_id).mkdir()
        self.runs.write_record(run_id, {"id": run_id, "task": text, "status": "running"})
        return {"kind": "turn", "turn": 1, "run_id": run_id}

    def cancel(self, conversation: str) -> dict[str, Any]:
        return {}


class QuietPlatform:
    def __init__(self, name: str) -> None:
        self.name = name
        self.capabilities = Capabilities(edit=False, buttons=False, typing=False)
        self.limits = Limits(max_chars=3000, edit_interval=1.5)

    async def start(self, on_message: Any, on_press: Any) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def send(self, chat_id: str, thread_id: str | None, message: Any) -> str:
        return "m1"

    async def edit(self, chat_id: str, message_id: str, message: Any) -> None:
        pass

    async def typing(self, chat_id: str, thread_id: str | None) -> None:
        pass


async def test_a_telegram_turn_with_no_thread_settings_still_names_its_platform(
    tmp_path: Path,
) -> None:
    """With a config, a turn whose thread the adapter has no settings for (a press) still tells
    the conversations its platform, so Memory stays off there (C6; spec review)."""
    runs = RunsDir(tmp_path)
    conversations = RecordingConversations(runs)
    config = load_effective_config([write_config(tmp_path, MEMORY_ON, None)], {}, {})
    adapter = Adapter(QuietPlatform("telegram"), conversations, runs, ["42"], config=config)
    key = ("telegram", "-100777", None)
    assert await adapter.send_turn("conv1", "How many orders?", "-100777", None, key, None)
    assert conversations.sent == [{"platform": "telegram"}]


async def test_a_slack_turn_with_no_thread_settings_names_its_sender(tmp_path: Path) -> None:
    """Ticket 178 (M10): the press path's scoped `send` carries the platform user who sent it."""
    runs = RunsDir(tmp_path)
    conversations = RecordingConversations(runs)
    config = load_effective_config([write_config(tmp_path, MEMORY_ON, None)], {}, {})
    adapter = Adapter(QuietPlatform("slack"), conversations, runs, ["U0ALICE01"], config=config)
    key = ("slack", "C0SALES01", None)
    sender = adapter.sender("U0ALICE01")
    assert await adapter.send_turn("conv1", "Yes.", "C0SALES01", None, key, None, sender)
    assert conversations.sent == [{"platform": "slack", "sender": "slack:U0ALICE01"}]
