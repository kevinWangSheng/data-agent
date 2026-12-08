"""A stand-in for `data-agent run` in the Memory acceptance tests (ticket 174,
tests/acceptance/memory_support.py `Recorder`).

`python fake_memory_run.py --script FILE --gate-dir DIR <data-agent run arguments>` writes one
event file the way `data-agent run` does (`<events-dir>/run-<stamp>.jsonl`, `seq` from 0, the
file made with "x"), one event per line of FILE (a JSON object without `seq` and `ts`), then
exits 0. In FILE:

- the string `<message-id>` anywhere is the run's `--message-id` (a fixed id without one), and
  `<sender>` its `--sender` (`local` without one): what the server handed the run (contract 8);
- `{"__gate__": true}` waits until `<gate-dir>/<events-dir name>` exists (the test's go-ahead),
  so a test can steer or cancel the run meanwhile; while waiting, every stdin line
  (`{"id", "text", "sender"}`) becomes a `steer_delivered` event with those fields;
- `{"__exit__": N}` stops there and exits with N (a run that dies without its `result`).

What it wrote is copied, byte for byte, to `<events-dir>/fake-written.bin` before it exits, and
the stdin lines it read to `<events-dir>/fake-stdin.txt`, so a test can tell that nothing was
appended to the event file afterwards, and what the run was handed.
"""

import argparse
import json
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GATE_TIMEOUT_SECONDS = 120
FALLBACK_MESSAGE_ID = "00000000-0000-4000-8000-000000000000"


def substituted(value: Any, values: dict[str, str]) -> Any:
    if isinstance(value, str):
        for old, new in values.items():
            value = value.replace(old, new)
        return value
    if isinstance(value, dict):
        return {key: substituted(item, values) for key, item in value.items()}
    if isinstance(value, list):
        return [substituted(item, values) for item in value]
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", type=Path, required=True)
    parser.add_argument("--gate-dir", type=Path, required=True)
    parser.add_argument("--events-dir", type=Path, required=True)
    parser.add_argument("--message-id")
    parser.add_argument("--sender")
    args, _ = parser.parse_known_args()

    values = {
        "<message-id>": args.message_id or FALLBACK_MESSAGE_ID,
        "<sender>": args.sender or "local",
    }
    lines = [line for line in args.script.read_text().splitlines() if line.strip()]
    args.events_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = args.events_dir / f"run-{stamp}.jsonl"
    stdin_lines: list[str] = []
    lock = threading.Lock()
    seq = 0
    code = 0
    with path.open("x", encoding="utf-8") as file:

        def emit(event: dict[str, Any]) -> None:
            nonlocal seq
            with lock:
                stamped = {"seq": seq, "ts": datetime.now(UTC).isoformat(), **event}
                file.write(json.dumps(stamped) + "\n")
                file.flush()
                seq += 1

        def read_steers() -> None:
            for line in sys.stdin:
                stdin_lines.append(line)
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and "id" in message:
                    emit(
                        {
                            "type": "steer_delivered",
                            "id": message.get("id"),
                            "text": message.get("text"),
                            "sender": message.get("sender"),
                        }
                    )

        threading.Thread(target=read_steers, daemon=True).start()
        for line in lines:
            event = substituted(json.loads(line), values)
            if event.get("__gate__"):
                gate = args.gate_dir / args.events_dir.name
                deadline = time.monotonic() + GATE_TIMEOUT_SECONDS
                while not gate.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                continue
            if "__exit__" in event:
                code = int(event["__exit__"])
                break
            emit(event)
    with lock:
        written = path.read_bytes()
    (args.events_dir / "fake-written.bin").write_bytes(written)
    (args.events_dir / "fake-stdin.txt").write_text("".join(stdin_lines))
    sys.exit(code)


if __name__ == "__main__":
    main()
