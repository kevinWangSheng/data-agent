"""The named run configs (ADR-0004): which layers each one turns on, and what must stay equal."""

import dataclasses
import hashlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import duckdb
import pytest
from claude_agent_sdk import ResultMessage
from run_configs import CONFIG_NAMES, load_config

from data_agent import agent, cli, run_config
from data_agent.agent import DBT_SKILLS, QUERY_SKILLS, SKILLS_DIR, Task
from data_agent.config import load_effective_config

SQL_DIALECTS = ("duckdb-sql", "postgres-sql")

ADR_CONFIGS = {"baseline", "full", "no-skill", "no-verifiers", "no-context", "full-old-skill"}
ALL_ON = {"skill": True, "verifiers": True, "context": True}


def layers(name: str) -> dict[str, bool]:
    return load_config(name).layers()


def test_the_six_adr_configs_exist() -> None:
    assert set(CONFIG_NAMES) == ADR_CONFIGS


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("baseline", {"skill": False, "verifiers": False, "context": False}),
        ("full", ALL_ON),
        ("no-skill", ALL_ON | {"skill": False}),
        ("no-verifiers", ALL_ON | {"verifiers": False}),
        ("no-context", ALL_ON | {"context": False}),
        ("full-old-skill", ALL_ON),
    ],
)
def test_each_config_switches_its_layers(name: str, expected: dict[str, bool]) -> None:
    assert layers(name) == expected


def test_every_config_has_the_same_turns_and_budget() -> None:
    """An ablation changes one layer; model, tools and budget stay equal (CONTEXT: Ablation)."""
    configs = [load_config(name) for name in CONFIG_NAMES]
    assert {(tuple(sorted(c.max_turns.items())), c.max_budget_usd) for c in configs} == {
        ((("dbt", 200), ("large", 75), ("query", 50)), 1.0)
    }


def test_full_loads_the_current_skills() -> None:
    assert load_config("full").skills_dir == SKILLS_DIR


def test_full_old_skill_loads_a_frozen_skill_version() -> None:
    """The old Skills are a frozen copy named by its own skill_version, so an edit to the copy (or
    a copy that drifted from what was frozen) shows as a name/hash mismatch."""
    skills_dir = load_config("full-old-skill").skills_dir
    assert skills_dir != SKILLS_DIR
    assert skills_dir.parent.name == "skills-frozen"
    assert agent.skill_version(skills_dir) == skills_dir.name


MISSING_SKILLS = '[skills]\ndirs = ["skills-v0"]\ntool = false\n'


def test_config_naming_a_missing_skill_directory_is_rejected(tmp_path: Path) -> None:
    """A Skill version absent from this install (e.g. not packaged into the wheel) must not run
    silently with no Skills."""
    (tmp_path / "full.toml").write_text(MISSING_SKILLS)
    with pytest.raises(ValueError, match="skills-v0"):
        run_config.load_config(load_effective_config([tmp_path / "full.toml"], {}, {}))


def test_a_preloaded_skill_the_directory_lacks_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "c.toml").write_text('[skills]\npreload = ["sql-workflow", "nope-skill"]\n')
    with pytest.raises(ValueError, match="nope-skill"):
        run_config.load_config(load_effective_config([tmp_path / "c.toml"], {}, {}))


def test_with_the_skill_tool_on_skills_dirs_leave_the_built_in_directory(tmp_path: Path) -> None:
    """`[skills].dirs` replaces the Skill directory only with the Skill tool off (an evaluation's
    configs); with it on the directories are ticket 147's plugins."""
    (tmp_path / "c.toml").write_text('[skills]\ndirs = ["mine"]\n')
    (tmp_path / "mine").mkdir()
    config = run_config.load_config(load_effective_config([tmp_path / "c.toml"], {}, {}))
    assert config.skills_dir == SKILLS_DIR


def test_with_the_skill_tool_off_one_skill_directory_at_most(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    (tmp_path / "c.toml").write_text('[skills]\ndirs = ["a", "b"]\ntool = false\n')
    with pytest.raises(ValueError, match="several"):
        run_config.load_config(load_effective_config([tmp_path / "c.toml"], {}, {}))


# --- The evaluations' config files (ticket 146) ------------------------------------------------


def test_every_benchmark_has_a_base_config_and_every_ablation_a_layer_file() -> None:
    assert set(run_config.LAYER_NAMES) == ADR_CONFIGS
    for benchmark in run_config.BENCHMARKS:
        for name in run_config.LAYER_NAMES:
            base, layer = run_config.profile_files(benchmark, name)
            assert base == run_config.PROFILES_DIR / f"{benchmark}.toml"
            assert layer == run_config.PROFILES_DIR / "layers" / f"{name}.toml"


@pytest.mark.parametrize("benchmark", run_config.BENCHMARKS)
@pytest.mark.parametrize("name", sorted(ADR_CONFIGS))
def test_an_evaluation_config_is_its_ablation(benchmark: str, name: str) -> None:
    """Base config plus layer file: the old run config's layers, caps and Skill directory, named
    after the layer, the Skill tool off, nothing of the user's, offline (spec Q4, Q5)."""
    effective = run_config.profile_config(benchmark, name)
    config = run_config.load_config(effective)
    old = load_config(name)
    assert config.name == name
    assert (config.layers(), config.skills_dir) == (old.layers(), old.skills_dir)
    assert (dict(config.max_turns), config.max_budget_usd) == (
        dict(old.max_turns),
        old.max_budget_usd,
    )
    assert effective.value("skills.tool") is False
    assert effective.value("policy.network") is False
    assert effective.value("sandbox.network") is False
    assert effective.value("mcp.servers") is None
    assert effective.value("mcp.claude_code_config") is False
    assert effective.value("plugins.dirs") == []
    assert effective.value("instructions.files") == []
    assert config.effective is effective


@pytest.mark.parametrize(
    ("benchmark", "task_type", "dialects", "expected"),
    [
        ("data-eng-bench", "dbt", ("duckdb",), DBT_SKILLS),
        # jaffle's dbt cases: the dialect Skill is Postgres's, as `skill_names` swapped it.
        (
            "data-eng-bench",
            "dbt",
            ("postgres",),
            ("dbt-workflow", "dbt-write", "dbt-debugging", "postgres-sql"),
        ),
        ("livesqlbench", "query", ("postgres",), ("sql-workflow", "postgres-sql")),
        ("livesqlbench", "query", ("duckdb", "postgres"), ("sql-workflow", *SQL_DIALECTS)),
    ],
)
def test_the_preload_list_is_the_skills_injected_before_it(
    benchmark: str, task_type: str, dialects: tuple[str, ...], expected: tuple[str, ...]
) -> None:
    """Migration step 1: `[skills].preload` gives the Skills `skill_names` gave the task type."""
    config = run_config.load_config(run_config.profile_config(benchmark, "full"))
    got = agent.injected_skills(task_type, config, dialects)  # type: ignore[arg-type]
    assert got == expected == agent.skill_names(task_type, dialects)  # type: ignore[arg-type]


def test_only_a_known_dialect_skill_is_swapped() -> None:
    """A user's Skill named like a dialect one (`acme-sql`) is kept as it is."""
    known = agent.DIALECT_SKILLS.values()
    names = ("sql-workflow", "acme-sql", "duckdb-sql")
    assert agent.with_dialects(names, ["postgres-sql"], known) == (
        "sql-workflow",
        "acme-sql",
        "postgres-sql",
    )


def test_the_config_event_text_is_masked_and_hashed_as_recorded() -> None:
    """The event log masks the endpoint's host; the text is masked first, so `sha256` is the
    hash of the text the event file holds (a `base_url` on that host included)."""
    config = run_config.load_config(run_config.profile_config("livesqlbench", "full"))
    event = agent.config_event(config, ["api.deepseek.com"])
    assert "api.deepseek.com" not in event["config"] and "[REDACTED]" in event["config"]
    assert event["sha256"] == hashlib.sha256(event["config"].encode()).hexdigest()
    plain = agent.config_event(config)
    assert plain["sha256"] == config.effective.sha256  # type: ignore[union-attr]


def test_an_in_process_run_gives_our_server_every_file_it_was_read_from() -> None:
    effective = run_config.profile_config("data-eng-bench", "no-skill")
    config = run_config.load_config(effective)
    base, layer = run_config.profile_files("data-eng-bench", "no-skill")
    assert config.server_args() == ["--config", str(base), "--config", str(layer)]
    written = dataclasses.replace(config, server_config="/tmp/x/no-skill.toml")
    assert written.server_args() == ["--config", "/tmp/x/no-skill.toml"]
    assert dataclasses.replace(config, effective=None).server_args() == ["--config", "no-skill"]


def test_ablates_configs_are_the_layer_files() -> None:
    from evals import ablate

    assert set(ablate.CONFIGS) == set(run_config.LAYER_NAMES)


def test_a_layer_off_injects_no_preloaded_skill() -> None:
    config = run_config.load_config(run_config.profile_config("data-eng-bench", "no-skill"))
    assert agent.injected_skills("dbt", config, ("duckdb",)) == ()


@pytest.mark.parametrize(("benchmark", "name"), [("nope", "full"), ("dab", "nope")])
def test_an_unknown_evaluation_config_is_refused(benchmark: str, name: str) -> None:
    with pytest.raises(ValueError, match="nope"):
        run_config.profile_files(benchmark, name)


def test_run_refuses_an_ablation_name_as_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["run", "--config", "full", "--duckdb", str(tmp_path / "x.duckdb")]
    args += ["--task", "q", "--type", "query", "--workspace", str(tmp_path)]
    args += ["--events-dir", str(tmp_path / "events")]
    with pytest.raises(SystemExit) as exit_info:
        cli.main(args)
    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert "--config full" in err and "evals/profiles/layers/full.toml" in err


def test_a_file_named_like_an_ablation_is_still_a_config_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "full").write_text("[layers]\nskill = false\n")
    monkeypatch.chdir(tmp_path)
    parser = cli.argparse.ArgumentParser()
    config, _ = cli.run_config(parser, ["full"], tmp_path)
    assert config.name == "full" and not config.skill


@pytest.mark.parametrize("name", ["nope", "FULL", "../full"])
def test_unknown_config_is_rejected(name: str) -> None:
    with pytest.raises(ValueError, match="unknown run config"):
        load_config(name)


def test_skill_version_is_a_hash_of_the_skill_directory(tmp_path: Path) -> None:
    skills = tmp_path / "skills"
    (skills / "a").mkdir(parents=True)
    (skills / "a" / "SKILL.md").write_text("step 1")
    before = agent.skill_version(skills)
    assert agent.skill_version(skills) == before
    (skills / "a" / "SKILL.md").write_text("step 1, then 2")
    edited = agent.skill_version(skills)
    (skills / "a" / "notes.md").write_text("extra")
    assert len({before, edited, agent.skill_version(skills)}) == 3


async def run_scripted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config: str, task_type: str = "query"
) -> tuple[Any, list[dict[str, Any]]]:
    """One run with the SDK replaced; returns the options it was given and the events."""
    seen: list[Any] = []

    async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:
        # Kept on the options so tests can check the task prompt too.
        options.user_prompt = prompt
        seen.append(options)
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s",
            result="42",
        )

    monkeypatch.setattr(agent, "query", fake_query)
    db = tmp_path / "x.duckdb"
    duckdb.connect(str(db)).close()
    task = Task(text="q", type=task_type, workspace=tmp_path, duckdb=db)  # type: ignore[arg-type]
    env = {"DATA_AGENT_API_KEY": "sk-test"}
    outcome = await agent.run(task, load_config(config), tmp_path / "events", env)
    events = [json.loads(line) for line in outcome.events_path.read_text().splitlines()]
    return seen[0], events


async def test_full_run_loads_skills_and_records_their_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    options, events = await run_scripted(monkeypatch, tmp_path, "full")
    # A layer file alone has the Skill tool on (ticket 147): only the workflow Skill is preloaded,
    # the others are the Skill tool's.
    assert agent.load_skills(("sql-workflow",), SKILLS_DIR) in options.system_prompt
    assert agent.load_skills(("duckdb-sql",), SKILLS_DIR) not in options.system_prompt
    assert "data-agent:duckdb-sql" in (options.skills or [])
    header = events[0]
    assert header["type"] == "version"
    assert header["config"] == "full"
    assert header["skill_version"] == agent.skill_version(SKILLS_DIR)
    assert header["layers"] == ALL_ON


async def test_the_config_event_follows_the_version_and_names_no_key_sources(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """decisions.md Q6: where each key came from is `config show`'s alone (141 round 2, N3)."""
    _, events = await run_scripted(monkeypatch, tmp_path, "full-old-skill")
    assert [e["type"] for e in events[:2]] == ["version", "config"]
    recorded = events[1]
    assert {"config", "sha256", "files", "file_hashes"} <= set(recorded)
    assert "sources" not in recorded and "source" not in json.dumps(list(recorded))
    assert "# " not in recorded["config"]  # no `config show` source comments either
    frozen = load_config("full-old-skill").skills_dir
    assert recorded["files"] == [str(run_config.LAYERS_DIR / "full-old-skill.toml")]
    skill_file = frozen / "sql-workflow" / "SKILL.md"
    assert (
        recorded["file_hashes"][str(skill_file)]
        == agent.content_hashes(skill_file)[str(skill_file)]
    )
    assert not any("__pycache__" in path for path in recorded["file_hashes"])


async def test_a_run_config_built_in_code_records_the_code_defaults(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import dataclasses

    from data_agent.config import default_config

    config = dataclasses.replace(load_config("full"), effective=None)
    assert agent.config_event(config)["sha256"] == default_config().sha256
    assert agent.config_event(config)["files"] == []


@pytest.mark.parametrize("config", ["baseline", "no-skill"])
async def test_skill_off_loads_no_skill_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config: str
) -> None:
    options, events = await run_scripted(monkeypatch, tmp_path, config)
    for name in QUERY_SKILLS:
        assert f"name: {name}" not in options.system_prompt, name
    assert "skill" not in options.system_prompt.lower()
    assert events[0]["skill_version"] == "none"
    assert events[0]["layers"] == layers(config)


async def test_full_dbt_run_loads_the_dbt_skills_from_the_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    options, events = await run_scripted(monkeypatch, tmp_path, "full", "dbt")
    config = load_config("full")
    assert agent.load_skills(("dbt-workflow",), config.skills_dir) in options.system_prompt
    for name in DBT_SKILLS[1:]:
        assert f"data-agent:{name}" in (options.skills or []), name
        assert agent.load_skills((name,), config.skills_dir) not in options.system_prompt
    assert options.max_turns == 200
    assert events[0]["skill_version"] == agent.skill_version(config.skills_dir)


@pytest.mark.parametrize("config", ["baseline", "no-skill"])
async def test_skill_off_dbt_run_loads_no_skill_text_or_scripts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config: str
) -> None:
    options, events = await run_scripted(monkeypatch, tmp_path, config, "dbt")
    for name in DBT_SKILLS:
        assert f"name: {name}" not in options.system_prompt, name
    assert "skill" not in options.system_prompt.lower()
    assert events[0]["skill_version"] == "none"
    assert "dbt-workflow" not in options.user_prompt


@pytest.mark.parametrize("config", sorted(ADR_CONFIGS))
async def test_every_config_gets_the_same_turns_budget_and_mcp_server(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config: str
) -> None:
    options, _ = await run_scripted(monkeypatch, tmp_path, config)
    # deepseek-flash: the SDK gets the backstop for the configured $1 (agent.backstop_usd).
    assert options.max_turns == 50
    assert options.max_budget_usd == agent.backstop_usd(1.0, agent.PRICES[agent.DEFAULT_MODEL])
    args = options.mcp_servers[agent.MCP_SERVER]["args"]
    # In-process, our server gets the layer file it was read from (ticket 146).
    assert args[args.index("--config") + 1] == str(run_config.LAYERS_DIR / f"{config}.toml")


@pytest.mark.parametrize("command", ["run", "mcp-server"])
def test_cli_reports_a_broken_config_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    (tmp_path / "full.toml").write_text(MISSING_SKILLS)
    config = str(tmp_path / "full.toml")
    args = [command, "--config", config, "--duckdb", str(tmp_path / "x.duckdb")]
    if command == "run":
        args += ["--task", "q", "--type", "query", "--workspace", str(tmp_path)]
        args += ["--events-dir", str(tmp_path / "events")]
    with pytest.raises(SystemExit) as exit_info:
        cli.main(args)
    assert exit_info.value.code == 2
    assert "skills-v0" in capsys.readouterr().err
