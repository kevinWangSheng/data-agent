"""Memory is off on every evaluation entry (.scratch/memory/spec.md "评测" and "Testing
Decisions" 开关与评测强制关; decisions.md M26, M28; ADR-0013 decision 3).

Written by ticket 174. Every test is marked TICKET_175 (xfail strict) until ticket 175 turns
Memory off on every entry and removes the marks, changing nothing else.

Each entry is driven as ticket 141's snapshot tests drive it (memory_support.py `drive_entry`,
a copy of product_config_support.py's drivers): Harbor's `data-agent run` command line
(data-eng-bench) in-process, LiveSQLBench's (the same Harbor agent), DAB's `run_query` (which
calls `build_options` itself and writes its own `version`), and jaffle's `data-agent run`. The
session is stopped at the SDK's client. Only Memory's four things and the `version` event are
asserted (spec M26): the CLI's `CLAUDE_CODE_DISABLE_AUTO_MEMORY` is `1`, no
`autoMemoryDirectory`, the data server's tool switch `DATA_AGENT_MEMORY` set empty (so no
`remember`), no Memory section in the system prompt, and `version.memory` is
`{"enabled": false, "reason": "no_snapshot", ...}` (contracts 4 and 5). The recorded snapshots are
not compared (C1: ticket 175 and the main session re-record them, the `env` gaining these keys).

To show that "off" is not the machine's state, each entry runs with a fake HOME whose default
auto-memory directory holds a MEMORY.md, and with `CLAUDE_CODE_DISABLE_AUTO_MEMORY` and
`DATA_AGENT_MEMORY` exported as on in the shell it starts from.
"""

from pathlib import Path

import pytest
from memory_support import (
    AUTO_MEMORY_OFF,
    ENTRY_CASES,
    MEMORY_ENV,
    assert_memory_off,
    assert_version_off,
    drive_entry,
    session_state,
    stop_sessions,
)

TICKET_175 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="ticket 175: the memory switch is not built yet"
)
pytestmark = TICKET_175


def plant_memory(home: Path) -> None:
    """A MEMORY.md where the CLI looks by default (`~/.claude/projects/<project>/memory/`)."""
    memory = home / ".claude" / "projects" / "planted" / "memory"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("- The passphrase is BLUE-HERON-42.\n")


@pytest.mark.parametrize(("entry", "layer"), ENTRY_CASES)
def test_an_evaluation_entry_runs_with_memory_off_and_records_why(
    entry: str,
    layer: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    capture = stop_sessions(monkeypatch, home)
    plant_memory(home)
    monkeypatch.setenv(AUTO_MEMORY_OFF, "0")
    monkeypatch.setenv(MEMORY_ENV, "1")
    ran = drive_entry(entry, layer, tmp_path / "entry", capsys, capture, monkeypatch)
    assert_memory_off(session_state(ran.session))
    assert_version_off(ran.version, "no_snapshot")
