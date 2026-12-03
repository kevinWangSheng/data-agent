"""Ticket 171: the LSB Skill's body (`evals/profiles/livesqlbench/skills/livesqlbench/SKILL.md`)
and the reminder its layer `layers/lsb/skill.toml` adds to the end of the base config's answer
rule. No database and no model: runs are stopped at the SDK's client, as in
tests/test_ablate_layers.py (ticket 167), whose helpers these tests use."""

import json
import re
import tomllib
from pathlib import Path

import pytest
from test_ablate_layers import (
    LSB_SKILL,
    LSB_SKILLS,
    SKILL_LAYER,
    SOURCES_LAYER,
    stopped_lsb_run,
    support,
)

from data_agent.run_config import PROFILES_DIR, REPO_ROOT

SKILL_FILE = LSB_SKILLS / LSB_SKILL / "SKILL.md"
REMINDER = (
    "Before writing `/app/pred.json`, check your final SQL against each rule of the "
    f"`{LSB_SKILL}` Skill."
)
# The leaderboard layers ticket 167 fixed; any other file in layers/lsb/ (169's, 170's) is
# stacked after them, as E3 does.
LSB_LAYERS = PROFILES_DIR / "layers" / "lsb"


def base_answer_rule() -> str:
    """The base config's answer rule, read at run time (not written out here)."""
    config = tomllib.loads((PROFILES_DIR / "livesqlbench.toml").read_text())
    return config["prompts"]["answer_rule"].strip()


def skill_text() -> str:
    return SKILL_FILE.read_text()


def front_matter(text: str) -> dict[str, str]:
    match = re.match(r"---\n(.*?)\n---\n", text, flags=re.S)
    assert match, "no front matter"
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip().strip('"')
    return fields


def body_paragraphs(text: str) -> list[str]:
    body = text[text.index("\n---\n", 3) + len("\n---\n") :]
    return [p for p in body.split("\n\n") if p.strip() and not p.lstrip().startswith("#")]


def last_paragraph(prompt: str) -> str:
    return prompt.rstrip("\n").split("\n\n")[-1]


# --- The Skill file -----------------------------------------------------------------------


def test_the_skill_is_short_and_has_a_name_and_description():
    text = skill_text()
    assert len(text.splitlines()) <= 80
    fields = front_matter(text)
    assert fields.get("name") == LSB_SKILL
    assert fields.get("description")
    assert "placeholder" not in text.lower()


QUERY_HEADING = "## Query-result tasks"
MANAGEMENT_HEADING = "## Tasks that create objects or change data"


def query_section(text: str) -> str:
    """The query-result section: from its heading to the management section's heading."""
    start = text.index(QUERY_HEADING)
    return text[start : text.index(MANAGEMENT_HEADING, start)]


def test_the_first_paragraph_names_both_kinds_of_task():
    first = " ".join(body_paragraphs(skill_text())[0].split())
    assert "result of a query" in first and "SELECT" in first
    assert "create objects" in first and "change data" in first


def test_the_query_section_has_no_rule_for_modifying_statements():
    words = r"\b(INSERT|UPDATE|DELETE|MERGE|ALTER|DROP|CREATE|TRUNCATE|GRANT|COMMIT|ROLLBACK)\b"
    assert not re.findall(words, query_section(skill_text()), flags=re.I)


@pytest.mark.parametrize(
    "rule, phrases",
    [
        ("sort only by the given keys", ["sort only by the keys", "no tie-breaking", "direction"]),
        ("ID is the primary key, associated X its name", ['"id"', "primary key", "name column"]),
        ("knowledge base as written", ["exactly as written", "no scaling", "similar name"]),
        ("grain first, then aggregate", ["grain", "then aggregate"]),
        ("rank before filtering", ["rank", "before filtering"]),
        ("no unasked filter or dedup", ["no filter, deduplication"]),
        ("no unasked COALESCE or NULLS LAST", ["`coalesce`", "`nulls last`", "these rules win"]),
        ("only the asked columns, native dates", ["only the columns", "native"]),
        ("ROUND on numeric", ["`round", "numeric"]),
        ("run the final SQL once", ["run the final sql exactly"]),
        ("re-read on a suspicious result", ["same value on every row", "empty", "re-read"]),
        ("age from the current date", ["current date", "extract(year from age(current_date"]),
    ],
)
def test_each_p0_rule_is_in_the_skill(rule: str, phrases: list[str]):
    text = " ".join(skill_text().lower().split())
    missing = [p for p in phrases if p not in text]
    assert not missing, f"{rule}: {missing}"


@pytest.mark.parametrize(
    "rule, phrases",
    [
        (
            "Q1 join on declared keys",
            ["foreign key", "surrogate id", "second equality key", "child table"],
        ),
        (
            "Q2 ID from the table storing the rows",
            ["table that stores the listed rows", "display id"],
        ),
        ("Q3 formula from base columns", ["base columns", "stored derived column"]),
        (
            "Q4 values as computed",
            ["`percent_rank()`", "by 100", "`trim`", "`string_agg`", "decimal literal"],
        ),
        ("Q5 window by owning entity", ["`lag`", "`lead`", "`partition by`", "owns the rows"]),
        (
            "Q6 small conventions",
            [
                "stated bounds",
                "`else`",
                "natural log",
                "`ln`",
                "base 10",
                "event timestamp",
                "every condition of that definition",
                "floating-point values in their native type",
                "final two-argument `round`",
            ],
        ),
        (
            "M1 names",
            ["exactly as given", "column names", "snake_case", "full concept", "abbreviat"],
        ),
        ("M2 new JSON keys at the top level", ["json column", "top level", "path"]),
    ],
)
def test_each_e4_rule_is_in_the_skill(rule: str, phrases: list[str]):
    text = " ".join(skill_text().lower().split())
    missing = [p for p in phrases if p not in text]
    assert not missing, f"{rule}: {missing}"


def lsb_names() -> set[str]:
    """The public LSB names a Skill must not hold (ADR-0005): database names, the init script's
    template databases (Lite and Full), and the instance ids of every lsb- task in the repo
    manifest and the leaderboard list. No answer file is read."""
    evals = REPO_ROOT / "evals"
    names = set(json.loads((evals / "livesqlbench_databases.json").read_text()).values())
    init = (evals / "livesqlbench_images" / "init-db.sh").read_text()
    templates = set(re.findall(r'\["(\w+)_template"\]', init))
    assert templates, "no template database found in init-db.sh"
    names |= templates
    manifest = json.loads((evals / "manifest.json").read_text())
    leaderboard = json.loads((evals / "lsb-leaderboard.json").read_text())
    tasks = [*manifest["dev"], *manifest["holdout"], *leaderboard["dev"], *leaderboard["holdout"]]
    names |= {task.removeprefix("lsb-") for task in tasks if task.startswith("lsb-")}
    return names


def test_the_skill_names_no_database_or_task():
    names = lsb_names()
    assert len(names) > 100
    text = skill_text()
    found = [
        name
        for name in sorted(names)
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, flags=re.I)
    ]
    assert not found


# --- The stopped run: system prompt and task prompt ---------------------------------------


def test_the_skill_layer_gives_the_skill_and_the_answer_rule_with_the_reminder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    docs = tmp_path / "lsb_docs"
    docs.mkdir()
    layers = [SOURCES_LAYER, SKILL_LAYER]
    run, capture, _ = stopped_lsb_run(tmp_path, capsys, monkeypatch, layers, docs)
    session = support.assert_session(run, capture)
    assert skill_text().strip() in support.system_prompt_of(session.options)
    last = last_paragraph(session.prompt)
    assert last == f"{base_answer_rule()} {REMINDER}"


def later_layers() -> list[str]:
    """The other leaderboard layers (169's, 170's once merged), in name order."""
    fixed = {Path(SOURCES_LAYER).name, Path(SKILL_LAYER).name}
    return [
        f"layers/lsb/{path.name}"
        for path in sorted(LSB_LAYERS.glob("*.toml"))
        if path.name not in fixed
    ]


def test_no_other_leaderboard_layer_sets_prompts():
    # A guard for the layers merged later (169, 170): none exists yet, so it loops over nothing.
    for layer in later_layers():
        assert "prompts" not in tomllib.loads((PROFILES_DIR / layer).read_text()), layer


def test_the_reminder_still_ends_the_prompt_with_every_leaderboard_layer_stacked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    docs = tmp_path / "lsb_docs"
    docs.mkdir()
    layers = [SOURCES_LAYER, SKILL_LAYER, *later_layers()]
    run, capture, _ = stopped_lsb_run(tmp_path, capsys, monkeypatch, layers, docs)
    assert last_paragraph(support.assert_session(run, capture).prompt).endswith(REMINDER)
