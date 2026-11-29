"""A LiveSQLBench task's instruction, word for word, and the steps that write the tasks (the
`tasks` step, `prepare`). Kept from ticket 139's tests when ticket 169 took its switch (the
assets written into the instruction) out: the instruction is the one before ticket 139.

No database, model, download or server. The fixture data is tests/fixtures/livesqlbench/.
"""

import json
from pathlib import Path

import pytest

from evals import livesqlbench, livesqlbench_server
from evals.__main__ import main as evals_main

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "livesqlbench"
PUBLIC = FIXTURE / "public.jsonl"
DB_ASSETS = FIXTURE / "db_assets"
PASSWORD = "unitTestWrite" + "Credential0001"
HIDDEN = {
    "sol_sql": ["SELECT 'sentinel-sol-sql-0139'"],
    "test_cases": ["sentinel-test-case-0139"],
    "external_knowledge": ["sentinel-external-knowledge-0139"],
}

# The instruction of lsb-tide_q1, as before ticket 139.
TIDE_Q1_INSTRUCTION = """\
# Write PostgreSQL to answer a question

Database: `tide_gauges` (PostgreSQL). Answer this question about it:

List every gauge station with its average daily high-water mark for March, highest first.

Files describing the database:
- `/app/db_assets/tide_gauges_schema.txt`: its schema and sample rows
- `/app/db_assets/tide_gauges_column_meaning_base.json`: what its columns mean
- `/app/db_assets/tide_gauges_kb.jsonl`: the knowledge base about the database

## Output format (mandatory)

Write the SQL that answers the question to the file `/app/pred.json`, with exactly this JSON:

```json
{"instance_id": "tide_q1", "predicted_sql": ["<SQL1>", "<SQL2>", "..."]}
```

- `predicted_sql` is always a JSON list, even with one statement; the result of the last \
statement is the answer.
- SQL strings only: no markdown fences or comments.
"""


def answers(tmp_path: Path, hidden: bool) -> Path:
    path = tmp_path / ("answers.jsonl" if hidden else "no-answers.jsonl")
    lines = [json.dumps({"instance_id": iid} | HIDDEN) for iid in ("tide_q1", "orchard_q1")]
    path.write_text("\n".join(lines) + "\n" if hidden else "")
    return path


def generate(tmp_path: Path, name: str, *, hidden: bool = True) -> dict[str, Path]:
    tasks = livesqlbench.generate_tasks(
        PUBLIC, answers(tmp_path, hidden), DB_ASSETS, tmp_path / name, write_password=PASSWORD
    )
    return {t.name: t for t in tasks}


# --- the instruction ---


def test_the_instruction_is_the_one_before_ticket_139(tmp_path: Path) -> None:
    tasks = generate(tmp_path, "tasks")
    assert (tasks["lsb-tide_q1"] / "instruction.md").read_text() == TIDE_Q1_INSTRUCTION
    record = next(r for r in livesqlbench.read_jsonl(PUBLIC) if r["instance_id"] == "tide_q1")
    assert livesqlbench.instruction(record) == TIDE_Q1_INSTRUCTION


def test_no_hidden_field_nor_the_answer_file_reaches_the_instruction(tmp_path: Path) -> None:
    given = generate(tmp_path, "given", hidden=True)
    none = generate(tmp_path, "none", hidden=False)
    for task, task_dir in given.items():
        text = (task_dir / "instruction.md").read_text()
        assert text == (none[task] / "instruction.md").read_text()
        for values in HIDDEN.values():
            for value in values:
                assert value not in text
        assert "answers.jsonl" not in text and str(tmp_path) not in text
        payload = json.loads((task_dir / "tests" / "task_payload.json").read_text())
        assert payload["sol_sql"] == HIDDEN["sol_sql"]


# --- the server steps ---


def test_the_tasks_step_writes_the_instruction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(livesqlbench.WRITE_PASSWORD_ENV, PASSWORD)
    common = [
        *("livesqlbench", "tasks", "--public", str(PUBLIC)),
        *("--answers", str(answers(tmp_path, False)), "--db-assets", str(DB_ASSETS)),
    ]
    assert evals_main([*common, "--out", str(tmp_path / "plain")]) == 0
    assert f"tasks: 2 in {tmp_path / 'plain'}" in capsys.readouterr().out
    plain = (tmp_path / "plain" / "lsb-tide_q1" / "instruction.md").read_text()
    assert plain == TIDE_Q1_INSTRUCTION


def test_prepare_writes_the_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(livesqlbench.WRITE_PASSWORD_ENV, PASSWORD)
    data = tmp_path / "data"
    data.mkdir()
    (data / livesqlbench.PUBLIC_FILE).write_bytes(PUBLIC.read_bytes())
    for db in ("orchard_ledger", "tide_gauges"):
        (data / db).mkdir()
        for suffix in livesqlbench.ASSET_SUFFIXES:
            (data / db / f"{db}{suffix}").write_bytes(
                (DB_ASSETS / db / f"{db}{suffix}").read_bytes()
            )
    databases = tmp_path / "databases.json"
    databases.write_text(
        json.dumps({"lsb-orchard_q1": "orchard_ledger", "lsb-tide_q1": "tide_gauges"})
    )
    monkeypatch.setattr(livesqlbench_server, "DATABASES", databases)
    monkeypatch.setattr(livesqlbench_server, "fetch", lambda data, **_: 0)
    monkeypatch.setattr(livesqlbench_server, "images", lambda run, root, dbs, v=None: None)
    livesqlbench_server.prepare(tmp_path, tmp_path / "missing-answers.jsonl")
    printed = capsys.readouterr().out
    assert f"tasks: 3 in {tmp_path / 'tasks'}" in printed  # 2 query, 1 management (ticket 168)
    plain = (tmp_path / "tasks" / "lsb-tide_q1" / "instruction.md").read_text()
    assert plain == TIDE_Q1_INSTRUCTION
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_dir()) == ["data", "tasks"]
