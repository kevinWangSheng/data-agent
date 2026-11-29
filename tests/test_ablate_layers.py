"""Ticket 167: `evals ablate --layer` (config files stacked on a named config), the leaderboard's
data source layer `layers/lsb/sources.toml`, the LSB Skill directory and layer, and the LSB
leaderboard manifest `evals/lsb-leaderboard.json` with `check_dev_list` and `da-remote pull`.
No database and no model: runs are stopped at the SDK's client (the product-config acceptance
tests' seam, imported, not changed); Harbor is `FakeHarbor` (tests/test_eval_ablate.py) and the
server the fake one of tests/test_da_remote.py."""

import argparse
import hashlib
import importlib
import json
import os
import re
import shlex
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
from test_da_remote import SUMMARY_FILTERS, Env, git
from test_eval_ablate import FakeHarbor

from data_agent.agent import DIALECT_SKILLS, skill_version
from data_agent.run_config import LAYER_NAMES, PROFILES_DIR, REPO_ROOT, profile_config
from evals import ablate, report
from evals.__main__ import main as evals_main
from evals.livesqlbench import compose

sys.path.insert(0, str(Path(__file__).parent / "acceptance"))
support: Any = importlib.import_module("product_config_support")

SOURCES_LAYER = "layers/lsb/sources.toml"
SKILL_LAYER = "layers/lsb/skill.toml"
# The data source name `layers/lsb/sources.toml` fixes (169 and 170's layers use it).
SOURCE = "database"
LSB_SKILLS = PROFILES_DIR / "livesqlbench" / "skills"
# The LSB Skill's name (a placeholder; ticket 171 writes its body).
LSB_SKILL = "livesqlbench"
SHARED_SKILLS = ("sql-workflow", *DIALECT_SKILLS.values())
CONTAINER_PROFILES = "/installed-agent/profiles"
LEADERBOARD = REPO_ROOT / "evals" / "lsb-leaderboard.json"
REPO_MANIFEST = json.loads((REPO_ROOT / "evals" / "manifest.json").read_text())
OLD_LSB_HOLDOUT = [t for t in REPO_MANIFEST["holdout"] if t.startswith("lsb-")]
OLD_LSB_DEV = [t for t in REPO_MANIFEST["dev"] if t.startswith("lsb-")]


def lsb_agent(root: Path, layer: str, layers: list[str] | None = None) -> Any:
    from evals.harbor_agent import DataAgent

    logs = root / "logs" / "agent"
    logs.mkdir(parents=True, exist_ok=True)
    extra: dict[str, Any] = {} if layers is None else {"layers": layers}
    return DataAgent(
        logs_dir=logs,
        model_name="deepseek/deepseek-flash",
        environment_logs_dir=PurePosixPath(logs),
        run_config=layer,
        benchmark="livesqlbench",
        **extra,
    )


def query_command(agent: Any) -> str:
    return agent._run_command(support.LSB_TASK)  # pyright: ignore[reportPrivateUsage]


def flag_values(command: str, flag: str) -> list[str]:
    words = shlex.split(command)
    return [words[i + 1] for i, word in enumerate(words) if word == flag]


# --- harbor_agent: the trial's command -----------------------------------------------------


def test_without_layers_the_trial_command_is_as_before(tmp_path: Path):
    agent = lsb_agent(tmp_path, "full")
    expected = (
        f"--config {CONTAINER_PROFILES}/livesqlbench.toml "
        f"--config {CONTAINER_PROFILES}/layers/full.toml --no-dictionary-cache"
    )
    assert agent._config_args() == expected  # pyright: ignore[reportPrivateUsage]
    command = query_command(agent)
    assert "--data-source-name" not in command
    assert f"--postgres-env LSB_DATABASE_URL {expected} --sandbox local " in command


@pytest.mark.parametrize("layer", ["full", "no-verifiers"])
def test_the_sources_layer_comes_after_the_named_layer_and_names_the_source(
    tmp_path: Path, layer: str
):
    command = query_command(lsb_agent(tmp_path, layer, [SOURCES_LAYER]))
    assert flag_values(command, "--config") == [
        f"{CONTAINER_PROFILES}/livesqlbench.toml",
        f"{CONTAINER_PROFILES}/layers/{layer}.toml",
        f"{CONTAINER_PROFILES}/{SOURCES_LAYER}",
    ]
    assert flag_values(command, "--data-source-name") == [SOURCE]


def test_two_layers_follow_the_named_layer_in_the_order_given(tmp_path: Path):
    for layers in ([SOURCES_LAYER, SKILL_LAYER], [SKILL_LAYER, SOURCES_LAYER]):
        command = query_command(lsb_agent(tmp_path, "no-verifiers", layers))
        assert flag_values(command, "--config")[2:] == [
            f"{CONTAINER_PROFILES}/{item}" for item in layers
        ]


def test_the_layers_kwarg_goes_through_harbors_parsing():
    from harbor.cli.utils import parse_kwargs

    from evals.harbor_agent import DataAgentOptions

    args = harbor_args(layers=[SOURCES_LAYER, SKILL_LAYER])
    kwargs = [args[i + 1] for i, a in enumerate(args) if a == "--ak"]
    assert kwargs == [
        "run_config=no-verifiers",
        f"layers={json.dumps([SOURCES_LAYER, SKILL_LAYER])}",
    ]
    options = DataAgentOptions(**parse_kwargs(kwargs))
    assert options.layers == [SOURCES_LAYER, SKILL_LAYER]


@pytest.mark.parametrize(
    "item",
    ["../pyproject.toml", "layers/lsb/missing.toml", "livesqlbench/skills/livesqlbench/SKILL.md"],
)
def test_the_agent_refuses_a_layer_outside_the_profiles_or_missing(item: str):
    from pydantic import ValidationError

    from evals.harbor_agent import DataAgentOptions

    with pytest.raises(ValidationError, match=r"no \.toml file under"):
        DataAgentOptions(layers=[item])


# --- ablate: --layer -----------------------------------------------------------------------


def namespace(**extra: Any) -> argparse.Namespace:
    values: dict[str, Any] = {
        "benchmark": "livesqlbench",
        "tasks_dir": Path("tasks"),
        "agent_kwarg": [],
        "trace": False,
        "model": None,
        "manifest": REPO_ROOT / "evals" / "manifest.json",
        "skip_smoke": False,
    }
    return argparse.Namespace(**(values | extra))


def harbor_args(**kwargs: Any) -> list[str]:
    return ablate.harbor_run_args(namespace(), Path("jobs"), "no-verifiers", ["lsb-a"], 3, **kwargs)


def test_without_layers_harbor_run_and_the_hash_are_as_before():
    assert harbor_args() == [
        *("run", "--config", str(ablate.JOB_CONFIGS["livesqlbench"]), "--path", "tasks"),
        *("-o", "jobs", "--job-name", "no-verifiers", "-k", "3"),
        *("--ak", "run_config=no-verifiers", "-i", "lsb-a", "-y"),
    ]
    for benchmark in ("data-eng-bench", "livesqlbench"):
        digest = hashlib.sha256()
        for name in LAYER_NAMES:
            digest.update(f"{name}\0{profile_config(benchmark, name).sha256}\n".encode())
        assert ablate.configs_sha256(benchmark) == digest.hexdigest()
        assert ablate.configs_sha256(benchmark, [SOURCES_LAYER]) != digest.hexdigest()


def ablate_exit(capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, str]:
    capsys.readouterr()
    code = evals_main(
        [
            *("ablate", "--benchmark", "livesqlbench", "--tasks-dir", "tasks"),
            *("--manifest", "none.json", "--out", "out", "--budget", "1", *extra),
        ]
    )
    return code, capsys.readouterr().err


@pytest.mark.parametrize(
    "layer, words",
    [
        (str(REPO_ROOT / "pyproject.toml"), "not under"),
        (str(PROFILES_DIR / "layers" / "lsb" / "missing.toml"), "no .toml file"),
        (str(LSB_SKILLS / LSB_SKILL / "SKILL.md"), "no .toml file"),
        (str(PROFILES_DIR / "layers" / "full.toml"), "already a config's"),
    ],
)
def test_ablate_refuses_a_bad_layer(capsys: pytest.CaptureFixture[str], layer: str, words: str):
    code, err = ablate_exit(capsys, "--config", "full", "--layer", layer)
    assert code == 2
    assert words in err


def test_ablate_refuses_layer_names_that_clash(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    profiles = tmp_path / "profiles"
    for name in ("other/full.toml", "a/extra.toml", "b/extra.toml"):
        (profiles / name).parent.mkdir(parents=True, exist_ok=True)
        (profiles / name).write_text("[layers]\nskill = true\n")
    monkeypatch.setattr(ablate, "PROFILES_DIR", profiles)
    code, err = ablate_exit(
        capsys, "--config", "full", "--layer", str(profiles / "other/full.toml")
    )
    assert (code, "'full' is already a config's" in err) == (2, True)
    layers = ["--layer", str(profiles / "a/extra.toml"), "--layer", str(profiles / "b/extra.toml")]
    code, err = ablate_exit(capsys, "--config", "full", *layers)
    assert (code, "'extra' is already a config's or another --layer's" in err) == (2, True)


def test_ablate_refuses_the_skill_layer_with_full_old_skill(capsys: pytest.CaptureFixture[str]):
    configs = ["--config", "full", "--config", "full-old-skill"]
    code, err = ablate_exit(capsys, *configs, "--layer", str(PROFILES_DIR / SKILL_LAYER))
    assert code == 2
    assert "sets [skills].dirs, as --config full-old-skill's layer file does" in err


def test_ablate_refuses_a_layers_agent_kwarg(capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit) as exc:
        ablate_exit(capsys, "--config", "full", "--agent-kwarg", 'layers=["x.toml"]')
    assert exc.value.code == 2
    assert "--layer sets layers" in capsys.readouterr().err


def test_check_layers_gives_paths_from_the_profiles_in_order(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.chdir(REPO_ROOT)
    given = [Path("evals/profiles") / SKILL_LAYER, PROFILES_DIR / SOURCES_LAYER]
    found = ablate.check_layers(given, ["full", "no-verifiers"], "livesqlbench")
    assert found == [SKILL_LAYER, SOURCES_LAYER]


# --- ablate: request, record, conditions --------------------------------------------------


def test_the_request_is_as_before_without_layers_and_another_manifest(tmp_path: Path):
    ablate.check_request(tmp_path, None, "holdout", [], [], "livesqlbench", config_sha256="h")
    # `run` passes the manifest's label: evals/manifest.json's is the default, left unrecorded.
    label = ablate.manifest_label(REPO_ROOT / "evals" / "manifest.json")
    assert label == ablate.REPO_MANIFEST_PATH
    request = json.loads((tmp_path / "request.json").read_text())
    assert request == {
        "model": ablate.DEFAULT_MODEL,
        "benchmark": "livesqlbench",
        "config_sha256": "h",
    }


def test_a_changed_layer_file_or_manifest_refuses_the_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    profiles = tmp_path / "profiles"
    layer = profiles / "layers" / "x.toml"
    layer.parent.mkdir(parents=True)
    layer.write_text("[layers]\nskill = true\n")
    monkeypatch.setattr(ablate, "PROFILES_DIR", profiles)
    out = tmp_path / "out"
    out.mkdir()

    def request(manifest: str = "evals/lsb-leaderboard.json") -> None:
        ablate.check_request(
            *(out, None, "dev", ["lsb-a"], [], "livesqlbench"),
            config_sha256=ablate.configs_sha256("livesqlbench", ["layers/x.toml"]),
            layers=["layers/x.toml"],
            manifest=manifest,
        )

    request()
    request()  # the same request reuses it
    saved = json.loads((out / "request.json").read_text())
    assert saved["layers"] == ["layers/x.toml"]
    assert saved["manifest"] == "evals/lsb-leaderboard.json"
    with pytest.raises(ablate.Stop, match="use another --out"):
        request("evals/other.json")
    layer.write_text("[layers]\nskill = false\n")
    with pytest.raises(ablate.Stop, match="use another --out"):
        request()


def test_the_run_record_names_the_layers_and_the_manifest(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(ablate, "tree_digest", lambda _: "tree:x")
    args = namespace(manifest=LEADERBOARD)
    record = ablate.make_record(args, ["no-verifiers"], [SOURCES_LAYER, SKILL_LAYER])
    assert record["layers"] == [SOURCES_LAYER, SKILL_LAYER]
    assert record["manifest"] == "evals/lsb-leaderboard.json"


def test_conditions_without_layers_are_as_before_for_livesqlbench():
    for name in LAYER_NAMES:
        before = ablate.conditions(name)
        assert ablate.conditions(name, benchmark="livesqlbench") == before
        assert ablate.conditions(name, benchmark="livesqlbench", layers=[SOURCES_LAYER]) == before


def test_the_skill_layer_gives_the_lsb_skill_directorys_version():
    found = ablate.conditions("no-verifiers", benchmark="livesqlbench", layers=[SKILL_LAYER])
    assert found["skill_version"] == skill_version(LSB_SKILLS)
    assert found["skill_version"] != ablate.conditions("no-verifiers")["skill_version"]


# --- The LSB Skill directory ---------------------------------------------------------------


def test_each_shared_skill_file_is_a_file_link_to_skills():
    missing: list[str] = []
    for name in SHARED_SKILLS:
        source = REPO_ROOT / "skills" / name
        for path in sorted(p for p in source.rglob("*") if p.is_file()):
            relative = path.relative_to(source)
            link = LSB_SKILLS / name / relative
            if not (link.is_symlink() and link.resolve() == path.resolve()):
                missing.append(f"{name}/{relative.as_posix()}")
    assert not missing, f"no file link in {LSB_SKILLS} for: {', '.join(missing)}"
    # Real directories: `skill_version`'s rglob does not enter a linked one.
    assert not [p for p in LSB_SKILLS.rglob("*") if p.is_dir() and p.is_symlink()]
    assert (LSB_SKILLS / LSB_SKILL / "SKILL.md").is_file()
    assert not (LSB_SKILLS / LSB_SKILL / "SKILL.md").is_symlink()


def test_the_wheel_has_the_lsb_skills_under_the_same_skill_version(tmp_path: Path):
    out = tmp_path / "dist"
    subprocess.run(
        ["uv", "--directory", str(REPO_ROOT), "build", "--wheel", "--out-dir", str(out)],
        env={**os.environ, "DATA_AGENT_WHEEL_UI": "0"},
        check=True,
        capture_output=True,
    )
    (wheel,) = out.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(tmp_path / "unpacked")
    packaged = tmp_path / "unpacked" / "data_agent" / "evals" / "profiles" / "livesqlbench"
    packaged /= "skills"
    for name in SHARED_SKILLS:
        text = (REPO_ROOT / "skills" / name / "SKILL.md").read_text()
        assert (packaged / name / "SKILL.md").read_text() == text
    assert skill_version(packaged) == skill_version(LSB_SKILLS)
    # The container reads the layer files from the wheel (`profiles` links its copy).
    profiles = tmp_path / "unpacked" / "data_agent" / "evals" / "profiles"
    for layer in (SOURCES_LAYER, SKILL_LAYER):
        assert (profiles / layer).read_text() == (PROFILES_DIR / layer).read_text()


# --- The stopped run: system prompt --------------------------------------------------------


def with_docs(layer: str, docs: Path, root: Path) -> Path:
    """A copy of a layer file with its `docs` pointed at `docs` (the container's /lsb_docs)."""
    text = (PROFILES_DIR / layer).read_text()
    text, n = re.subn(r'^docs = ".*"$', f"docs = {json.dumps(str(docs))}", text, flags=re.M)
    assert n == 1
    path = root / "layer-copy" / Path(layer).name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def stopped_lsb_run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    layers: list[str],
    docs: Path,
) -> tuple[Any, Any, Path]:
    """A LiveSQLBench trial's `data-agent run` (`_query_command` with `layers` on
    `no-verifiers`, as `support.livesqlbench_entry` builds it), in-process, stopped at the SDK
    client; the sources layer's docs at `docs`. The CLI run, the capture and the layer copy."""
    capture = support.stop_sessions(monkeypatch, support.fake_home(tmp_path))
    support.dictionary_from_duckdb(monkeypatch, tmp_path)
    monkeypatch.setenv(support.LSB_URL_ENV, support.PG_URL)
    args = support.harbor_command_args(query_command(lsb_agent(tmp_path, "no-verifiers", layers)))
    assert args[args.index("--postgres-env") + 1] == support.LSB_URL_ENV
    assert args[args.index("--data-source-name") + 1] == SOURCE
    workspace = tmp_path / "app"
    workspace.mkdir()
    events = tmp_path / "events"
    args = support.substitute(args, {"--workspace": str(workspace), "--events-dir": str(events)})
    copy = with_docs(SOURCES_LAYER, docs, tmp_path)
    args = [str(copy) if a.endswith(SOURCES_LAYER) else a for a in args]
    return support.run_cli(capsys, ["run", *args]), capture, copy


def test_the_sources_layer_puts_the_database_and_its_docs_in_the_system_prompt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    docs = tmp_path / "lsb_docs"
    docs.mkdir()
    run, capture, _ = stopped_lsb_run(tmp_path, capsys, monkeypatch, [SOURCES_LAYER], docs)
    prompt = support.system_prompt_of(support.assert_session(run, capture).options)
    section = prompt[prompt.index("## Data sources") :]
    section = section[: section.index("\n## ", 1) if "\n## " in section[1:] else None]
    print(section.split("Follow these skills.")[0])
    assert f"- `{SOURCE}`: " in section
    assert f"Docs: {docs.resolve()}" in section
    # A layered run is named after its last file (docs/setup.md "标签规则").
    events = support.read_events(tmp_path / "events")
    assert support.event_at(events, 0, "version")["config"] == "sources"


def test_a_missing_docs_directory_is_refused_naming_the_file_and_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    docs = tmp_path / "no-such-docs"
    run, capture, copy = stopped_lsb_run(tmp_path, capsys, monkeypatch, [SOURCES_LAYER], docs)
    support.assert_refused_before_session(run, capture)
    assert run.code == 2
    assert str(copy) in run.stderr
    assert f"sources.{SOURCE}.docs" in run.stderr
    assert str(docs) in run.stderr


def test_the_skill_layer_preloads_the_lsb_skills_in_order(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    docs = tmp_path / "lsb_docs"
    docs.mkdir()
    layers = [SOURCES_LAYER, SKILL_LAYER]
    run, capture, _ = stopped_lsb_run(tmp_path, capsys, monkeypatch, layers, docs)
    prompt = support.system_prompt_of(support.assert_session(run, capture).options)
    at = [
        prompt.index((LSB_SKILLS / name / "SKILL.md").read_text().strip())
        for name in ("sql-workflow", "postgres-sql", LSB_SKILL)
    ]
    assert at == sorted(at)


# --- The generated task's compose file -----------------------------------------------------


def test_compose_mounts_the_assets_read_only_in_and_outside_the_workspace():
    main = compose("alien")
    main = main[: main.index("\n  postgresql:\n") + 1]
    assert "      - ./db_assets:/app/db_assets:ro\n" in main
    assert "      - ./db_assets:/lsb_docs:ro\n" in main


# --- The leaderboard manifest and check_dev_list -------------------------------------------


def test_the_leaderboard_dev_list_holds_every_lite_query_task_once():
    leaderboard = json.loads(LEADERBOARD.read_text())
    dev, holdout = leaderboard["dev"], leaderboard["holdout"]
    assert set(OLD_LSB_DEV + OLD_LSB_HOLDOUT) <= set(dev)
    assert all(task.startswith("lsb-") for task in dev + holdout)
    # Lite's 180 query and 90 management tasks; Full's 600 held out (ticket 168).
    assert len(dev) == len(set(dev)) == 270
    assert sum("_M_" in task for task in dev) == 90
    assert len(holdout) == len(set(holdout)) == 600
    assert not set(dev) & set(holdout)
    # da-remote pull tells a trial's task by Harbor's trial name, the task's first 32 characters.
    assert len({task[:32] for task in dev}) == len(dev)


def test_no_full_task_shares_its_first_32_characters_with_a_dev_task():
    # da-remote pull judges a dev trial without result.json by `task[:32]` (evals/livesqlbench.py
    # module docstring); two Full ids may share a prefix, a Full id and a dev id may not.
    leaderboard = json.loads(LEADERBOARD.read_text())
    dev = {task[:32] for task in leaderboard["dev"]}
    assert not {task[:32] for task in leaderboard["holdout"]} & dev


def test_check_dev_list_lets_old_lite_holdout_tasks_through(tmp_path: Path):
    assert OLD_LSB_HOLDOUT
    leaderboard = json.loads(LEADERBOARD.read_text())
    report.check_dev_list(leaderboard, LEADERBOARD)
    tasks = {"dev": OLD_LSB_HOLDOUT[:3]}
    report.check_dev_list(tasks, tmp_path / "tasks.json")


def test_check_dev_list_refuses_the_leaderboard_holdout_and_other_holdout_tasks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    path = tmp_path / "lsb-leaderboard.json"
    path.write_text(json.dumps({"dev": OLD_LSB_HOLDOUT, "holdout": ["lsb-full_1"]}))
    monkeypatch.setattr(report, "LEADERBOARD_MANIFEST", path)
    with pytest.raises(ValueError, match=r"lsb-leaderboard\.json holds out"):
        report.check_dev_list({"dev": ["lsb-full_1"]}, tmp_path / "tasks.json")
    report.check_dev_list({"dev": OLD_LSB_HOLDOUT[:2]}, tmp_path / "tasks.json")
    other = [t for t in REPO_MANIFEST["holdout"] if not t.startswith("lsb-")]
    assert other
    with pytest.raises(ValueError, match=r"manifest\.json holds out"):
        report.check_dev_list({"dev": other[:1]}, tmp_path / "tasks.json")
    # An lsb- holdout task the leaderboard's dev does not list is still held out.
    path.write_text(json.dumps({"dev": OLD_LSB_HOLDOUT[1:], "holdout": []}))
    with pytest.raises(ValueError, match=r"manifest\.json holds out"):
        report.check_dev_list({"dev": OLD_LSB_HOLDOUT[:1]}, tmp_path / "tasks.json")


def test_write_reports_runs_report_and_diverge_on_old_lite_holdout_tasks(tmp_path: Path):
    tasks = OLD_LSB_HOLDOUT[:2]
    out = tmp_path / "out"
    args = namespace(out=out, manifest=LEADERBOARD, split="dev", trials=3, reference="full")
    harbor = FakeHarbor(outcome=lambda _config, _task, attempt: (float(attempt == 0), None))
    configs = ["full", "no-verifiers"]
    for config in configs:
        run_args = ablate.harbor_run_args(
            args, out / "jobs", config, tasks, 3, layers=[SOURCES_LAYER]
        )
        assert harbor(run_args, out / "logs" / f"{config}.log", lambda: None) == (0, None)
    # As a layered trial writes it: the version event is named after the last layer file.
    for events in (out / "jobs").glob("*/*/agent/events/run.jsonl"):
        lines = events.read_text().splitlines()
        header = json.loads(lines[0])
        assert header["type"] == "version"
        lines[0] = json.dumps({**header, "config": "sources"})
        events.write_text("\n".join(lines) + "\n")
    reports = ablate.write_reports(args, configs, tasks)
    table = json.loads((reports / "ablation.json").read_text())
    assert [row["config"] for row in table["configs"]] == configs
    assert (reports / "diverge" / "no-verifiers").is_dir()


def test_an_lsb_dev_run_with_a_layer_runs_and_resumes_with_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    """E0's shape (ticket Context 8) through `evals ablate`, Harbor faked as in
    tests/test_eval_ablate.py (its autouse fixtures' stand-ins set here): the smoke and the job
    both carry the layer, the request and the run record name it and the manifest, a rerun reuses
    the job, and a rerun with another layer is refused."""
    from evals import balance, readiness

    monkeypatch.chdir(REPO_ROOT)  # --layer and --manifest as the server's commands give them
    monkeypatch.setattr(ablate, "git_commit", lambda: "c0ffee")
    monkeypatch.setenv("DATA_AGENT_MACHINE", "mac-colima")
    reply = {"is_available": True, "balance_infos": [{"currency": "USD", "total_balance": "500"}]}
    monkeypatch.setattr(balance, "fetch", lambda: reply)
    root = tmp_path / "docker-root"
    root.mkdir()
    monkeypatch.setattr(readiness, "docker_info", lambda: (16 * readiness.GIB, str(root)))
    monkeypatch.setattr(readiness, "free_disk", lambda _path: 100 * readiness.GIB)
    monkeypatch.setattr(ablate, "prefetch_wheels", lambda *_: None)
    harbor = FakeHarbor()
    monkeypatch.setattr(ablate, "run_harbor", harbor)
    out = tmp_path / "out"
    task = OLD_LSB_HOLDOUT[0]
    argv = [
        *("ablate", "--benchmark", "livesqlbench", "--tasks-dir", str(tmp_path / "tasks")),
        *("--manifest", "evals/lsb-leaderboard.json", "--split", "dev", "--task", task),
        *("--config", "no-verifiers", "--reference", "no-verifiers"),
        *("--config", "baseline", "--trials", "1", "--out", str(out), "--budget", "5"),
        *("--layer", f"evals/profiles/{SOURCES_LAYER}"),
    ]
    assert evals_main(argv) == 0, capsys.readouterr().err
    kwarg = f"layers={json.dumps([SOURCES_LAYER])}"
    assert harbor.smoke and all(kwarg in call for call in harbor.smoke)
    assert len(harbor.calls) == 2 and all(kwarg in call for call in harbor.calls)
    request = json.loads((out / "request.json").read_text())
    assert (request["layers"], request["manifest"]) == (
        [SOURCES_LAYER],
        "evals/lsb-leaderboard.json",
    )
    (record,) = [json.loads(p.read_text()) for p in (out / "records").glob("*.json")]
    assert (record["layers"], record["manifest"]) == (
        [SOURCES_LAYER],
        "evals/lsb-leaderboard.json",
    )
    calls = len(harbor.calls) + len(harbor.smoke)
    assert evals_main(argv) == 0, capsys.readouterr().err
    assert len(harbor.calls) + len(harbor.smoke) == calls
    capsys.readouterr()
    assert evals_main([*argv, "--layer", f"evals/profiles/{SKILL_LAYER}"]) == 2
    assert "use another --out" in capsys.readouterr().err
    assert len(harbor.calls) + len(harbor.smoke) == calls


# --- da-remote pull: the run's own manifest ------------------------------------------------

LITE_TASK = OLD_LSB_HOLDOUT[0]
FULL_TASK = "lsb-full_query_1"
SERVER_LEADERBOARD = {"dev": [LITE_TASK], "holdout": [FULL_TASK]}


@pytest.fixture
def server(tmp_path: Path):
    """The fake server, its checkout with the leaderboard manifest committed."""
    env = Env(tmp_path)
    (env.upstream / "evals").mkdir()
    (env.upstream / "evals" / "lsb-leaderboard.json").write_text(json.dumps(SERVER_LEADERBOARD))
    (env.upstream / "evals" / "spare.json").write_text(json.dumps(SERVER_LEADERBOARD))
    git("add", ".", cwd=env.upstream)
    git("commit", "-q", "-m", "leaderboard", cwd=env.upstream)
    git("push", "-q", str(env.origin), "main", cwd=env.upstream)
    yield env
    (env.server / "release").write_text("0")


def lsb_run(env: Env, tasks: list[str], manifests: list[Any]) -> Path:
    """A finished ablate run on `tasks` (one job), one run record per entry of `manifests` (the
    record's `manifest`; None: a record without one)."""
    from test_da_remote import ablate_run

    run = ablate_run(env, {"no-verifiers": tasks})
    (run / "records").mkdir()
    for i, manifest in enumerate(manifests):
        record: dict[str, Any] = {"configs": ["no-verifiers"]}
        if manifest is not None:
            record["manifest"] = manifest
        (run / "records" / f"2026112{i}T000000Z.json").write_text(json.dumps(record))
    return run


def pulled_whole(env: Env) -> bool:
    proc = env.run("pull", "smoke")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (env.log / "rsync.args").read_text().splitlines()
    if args[3:-2] == SUMMARY_FILTERS:
        return False
    assert args[3:-2] == []
    return True


def test_pull_judges_a_run_by_the_leaderboard_manifest_its_records_name(server: Env):
    manifest = "evals/lsb-leaderboard.json"
    lsb_run(server, [LITE_TASK], [manifest, manifest])
    assert pulled_whole(server)


def test_pull_takes_a_full_task_run_as_summary_only(server: Env):
    manifest = "evals/lsb-leaderboard.json"
    lsb_run(server, [LITE_TASK, FULL_TASK], [manifest])
    assert not pulled_whole(server)


@pytest.mark.parametrize(
    "spoil",
    [
        "records differ",
        "a record without one",
        "no records",
        "missing file",
        "uncommitted change",
        "staged, not committed",
        "outside evals",
        "climbs out",
        "absolute path",
    ],
)
def test_pull_falls_back_to_the_repo_manifest(server: Env, spoil: str):
    manifest = "evals/lsb-leaderboard.json"
    manifests: list[Any] = {
        "records differ": [manifest, "evals/spare.json"],
        "a record without one": [manifest, None],
        "no records": [],
        "missing file": ["evals/missing.json"],
        "uncommitted change": [manifest],
        "staged, not committed": ["evals/staged.json"],
        "outside evals": ["leaderboard.json"],
        "climbs out": ["evals/../evals/lsb-leaderboard.json"],
        "absolute path": [str(server.repo / manifest)],
    }[spoil]
    lsb_run(server, [LITE_TASK], manifests)
    repo = server.repo
    if spoil == "uncommitted change":
        (repo / manifest).write_text(json.dumps({**SERVER_LEADERBOARD, "x": 1}))
    if spoil == "staged, not committed":
        (repo / "evals" / "staged.json").write_text(json.dumps(SERVER_LEADERBOARD))
        git("add", "evals/staged.json", cwd=repo)
    if spoil == "outside evals":
        (repo / "leaderboard.json").write_text(json.dumps(SERVER_LEADERBOARD))
    # The repo manifest (test_da_remote.SERVER_MANIFEST) holds no lsb- task: summary only.
    assert not pulled_whole(server)
