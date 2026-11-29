"""The business context a config gives a run (ticket 148, spec "分节"): `[instructions].files`
and `[sources.<name>].description` in the system prompt, and `[sources.<name>].docs`, a directory
that stays outside the workspace and that the agent only reads (decisions.md "调研后定" 3). What
tests/acceptance/test_config_prompts.py pins is not repeated here: the checks on the files, the
credential files in a docs directory, the docker sandbox's read-only mount and the prompt text."""

import argparse
import asyncio
from pathlib import Path
from typing import Any

import duckdb
import pytest
from run_configs import load_config

from data_agent import agent, cli, sandbox
from data_agent.agent import ConfigError, ModelSettings, Task
from data_agent.config import ConfigFileError, check_context, load_effective_config
from data_agent.run_config import RunConfig, profile_config
from data_agent.sandbox import SandboxRun
from data_agent.web import launcher
from data_agent.web.sources import DataSource, config_sources, source_leaves
from data_agent.workspace_guard import workspace_guard

DOCS_MARKER = "DOCS-MARKER"


def shop(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "shop.duckdb"
    duckdb.connect(str(path)).close()
    return path


def docs_dir(root: Path) -> Path:
    docs = root / "docs"
    docs.mkdir(parents=True)
    (docs / "glossary.md").write_text(f"# Glossary\n{DOCS_MARKER}: an order is a paid cart.\n")
    return docs


def run_config_of(path: Path) -> RunConfig:
    return load_config(load_effective_config([path], {}, {}))


def config_file(root: Path, text: str) -> Path:
    path = root / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def source_task(root: Path, task_type: str = "query") -> Task:
    workspace = root / "ws"
    workspace.mkdir(exist_ok=True)
    return Task(
        text="t",
        type=task_type,  # type: ignore[arg-type]
        workspace=workspace,
        duckdb=shop(root / "data"),
        data_source="shop",
    )


def context_config(root: Path, description: str = "Orders since 2019.") -> RunConfig:
    docs = docs_dir(root)
    rules = root / "rules.md"
    rules.write_text("Order amounts exclude shipping. {not a placeholder}\n")
    return run_config_of(
        config_file(
            root,
            f'[instructions]\nfiles = ["{rules}"]\n\n'
            f'[sources.shop]\nkind = "duckdb"\npath = "{root / "data" / "shop.duckdb"}"\n'
            f'description = "{description}"\ndocs = "{docs}"\n',
        )
    )


# --- The checks on the files ---------------------------------------------------------------


def test_a_missing_instructions_file_is_named(tmp_path: Path) -> None:
    missing = tmp_path / "rules.md"
    path = config_file(tmp_path, f'[instructions]\nfiles = ["{missing}"]\n')
    config = load_effective_config([path], {}, {})
    with pytest.raises(ConfigFileError) as caught:
        check_context(config)
    assert str(missing) in str(caught.value) and str(path) in str(caught.value)
    assert caught.value.key == "instructions.files" and caught.value.path == path


def test_a_docs_value_that_is_no_directory_is_named(tmp_path: Path) -> None:
    file = tmp_path / "notes.md"
    file.write_text("x")
    path = config_file(
        tmp_path, f'[sources.shop]\nkind = "duckdb"\npath = "shop.duckdb"\ndocs = "{file}"\n'
    )
    with pytest.raises(ConfigFileError, match=r"sources\.shop\.docs: no docs directory"):
        check_context(load_effective_config([path], {}, {}))


def test_data_agent_run_refuses_a_missing_instructions_file_before_any_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def no_run(*_: Any, **__: Any) -> Any:
        raise AssertionError("the run started")

    monkeypatch.setattr(cli, "run", no_run)
    missing = tmp_path / "gone.md"
    path = config_file(tmp_path, f'[instructions]\nfiles = ["{missing}"]\n')
    (tmp_path / "ws").mkdir()
    argv = [
        *("run", "--task", "t", "--type", "query", "--workspace", str(tmp_path / "ws")),
        *("--duckdb", str(shop(tmp_path / "data")), "--config", str(path)),
        *("--events-dir", str(tmp_path / "events"), "--sandbox", "local"),
    ]
    with pytest.raises(SystemExit) as exited:
        cli.main(argv)
    assert exited.value.code == 2
    assert str(missing) in capsys.readouterr().err


# --- The system prompt ---------------------------------------------------------------------


def test_the_system_prompt_has_the_description_the_docs_path_and_the_instructions(
    tmp_path: Path,
) -> None:
    config = context_config(tmp_path)
    prompt = agent.system_prompt(source_task(tmp_path), config)
    assert "- `shop`: Orders since 2019." in prompt
    assert f"Docs: {(tmp_path / 'docs').resolve()}" in prompt
    assert "Order amounts exclude shipping. {not a placeholder}" in prompt
    assert agent.SOURCES_HEADING in prompt and agent.INSTRUCTIONS_HEADING in prompt
    assert "in `sandbox_exec`" not in prompt
    docker = agent.system_prompt(source_task(tmp_path), config, docker=True)
    assert f"Docs: {(tmp_path / 'docs').resolve()} (in `sandbox_exec`: /docs/shop)" in docker


def test_without_context_the_system_prompt_has_no_such_section(tmp_path: Path) -> None:
    task = source_task(tmp_path)
    for config in (load_config("full"), load_config(profile_config("dab", "full"))):
        prompt = agent.system_prompt(task, config)
        assert agent.SOURCES_HEADING not in prompt and agent.INSTRUCTIONS_HEADING not in prompt


def test_a_source_given_only_as_a_file_has_no_context(tmp_path: Path) -> None:
    """`--duckdb` without `--data-source-name`: the source is named after the file, which no
    `[sources.<name>]` is."""
    config = context_config(tmp_path)
    task = Task(text="t", type="query", workspace=tmp_path, duckdb=tmp_path / "data/shop.duckdb")
    assert agent.source_contexts(task, config) == []


# --- The guard -----------------------------------------------------------------------------


async def decision(guard: Any, tool: str, tool_input: dict[str, Any]) -> str:
    hook_input: Any = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
    output: Any = await guard(hook_input, "u", {"signal": None})
    return output.get("hookSpecificOutput", {}).get("permissionDecision", "none")


async def test_the_guard_lets_the_docs_be_read_but_not_their_credential_files(
    tmp_path: Path,
) -> None:
    docs = docs_dir(tmp_path)
    (docs / ".env").write_text("TOKEN=x")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    guard = workspace_guard(workspace, read_dirs=[docs])
    assert await decision(guard, "Read", {"file_path": str(docs / "glossary.md")}) == "none"
    assert await decision(guard, "Glob", {"pattern": "*.md", "path": str(docs)}) == "none"
    grep = {"pattern": DOCS_MARKER, "path": str(docs), "glob": "*.md"}
    assert await decision(guard, "Grep", grep) == "none"
    assert await decision(guard, "Read", {"file_path": str(docs / ".env")}) == "deny"
    # A Grep of the whole directory would read the dotenv file.
    assert await decision(guard, "Grep", {"pattern": "TOKEN", "path": str(docs)}) == "deny"
    write = {"file_path": str(docs / "new.md"), "content": "x"}
    assert await decision(guard, "Write", write) == "deny"
    edit = {"file_path": str(docs / "glossary.md"), "old_string": "a", "new_string": "b"}
    assert await decision(guard, "Edit", edit) == "deny"
    # Only the docs directory: its parent stays out of reach.
    assert await decision(guard, "Read", {"file_path": str(tmp_path / "data.txt")}) == "deny"
    climb = {"pattern": "../*", "path": str(docs)}
    assert await decision(guard, "Glob", climb) == "deny"


def test_a_runs_guard_reads_the_docs_of_its_sources(tmp_path: Path) -> None:
    config = context_config(tmp_path)
    settings = ModelSettings.from_env({"DATA_AGENT_API_KEY": "k"})
    options = agent.build_options(
        source_task(tmp_path), config, settings, [], lambda *_, **__: None
    )
    [matcher] = (options.hooks or {})["PreToolUse"][:1]
    [guard] = matcher.hooks
    read = {"file_path": str(tmp_path / "docs" / "glossary.md")}
    assert asyncio.run(decision(guard, "Read", read)) == "none"


# --- The docker sandbox --------------------------------------------------------------------


def test_docs_mounts_are_safe_names_under_docs() -> None:
    mounts = sandbox.docs_mounts(
        {"shop": Path("/a"), "shop orders": Path("/b"), "shop-orders": Path("/c"), "..": Path("/d")}
    )
    assert mounts == {
        "shop": "/docs/shop",
        "shop orders": "/docs/shop-orders",
        "shop-orders": "/docs/shop-orders-2",
        "..": "/docs/source",
    }
    assert all(sandbox.is_docs_target(target) for target in mounts.values())
    assert not sandbox.is_docs_target("/docs/../etc")
    assert not sandbox.is_docs_target("/workspace/x")


def test_the_container_mounts_each_docs_directory_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    def run_docker(args: Any, timeout: float = 0, stdin: Any = None) -> sandbox.Execution:
        calls.append(list(args))
        return sandbox.Execution(0, "", "", False)

    monkeypatch.setattr(sandbox, "run_docker", run_docker)
    docs = docs_dir(tmp_path)
    box = sandbox.DockerSandbox(tmp_path, tmp_path, "r1", docs=(("/docs/shop", docs),))
    box.start()
    assert f"type=bind,source={docs},target=/docs/shop,readonly" in calls[0]


def test_a_docker_run_hands_its_server_the_docs_and_a_local_one_does_not(tmp_path: Path) -> None:
    config = context_config(tmp_path)
    settings = ModelSettings.from_env({"DATA_AGENT_API_KEY": "k"})
    task = source_task(tmp_path)

    def server_args(backend: str) -> list[str]:
        options = agent.build_options(
            task,
            config,
            settings,
            [],
            lambda *_, **__: None,
            sandbox=SandboxRun(backend, "r-1"),  # type: ignore[arg-type]
        )
        servers: Any = options.mcp_servers
        return list(servers["data"]["args"])

    docker = server_args("docker")
    at = docker.index("--docs")
    assert docker[at : at + 3] == ["--docs", "/docs/shop", str((tmp_path / "docs").resolve())]
    assert "--docs" not in server_args("local")


def test_the_server_builds_its_docker_sandbox_with_the_docs(tmp_path: Path) -> None:
    docs = docs_dir(tmp_path)
    config = load_effective_config([], {}, {})
    args = argparse.Namespace(
        sandbox="docker",
        run_id="r1",
        network=False,
        workspace=tmp_path,
        docs=[["/docs/shop", str(docs)]],
    )
    built = cli.server_sandbox(argparse.ArgumentParser(), args, load_config(config), config)
    assert isinstance(built, sandbox.DockerSandbox)
    assert built.docs == (("/docs/shop", docs.resolve()),)
    args.docs = [["/etc", str(docs)]]
    with pytest.raises(SystemExit):
        cli.server_sandbox(argparse.ArgumentParser(), args, load_config(config), config)
    args.sandbox, args.run_id, args.docs = "local", None, [["/docs/shop", str(docs)]]
    with pytest.raises(SystemExit):
        cli.server_sandbox(argparse.ArgumentParser(), args, load_config(config), config)


@pytest.mark.parametrize("name", [".env", "id_rsa", "shop.duckdb"])
def test_a_docker_run_refuses_docs_with_credential_or_database_files(
    tmp_path: Path, name: str
) -> None:
    """The docker sandbox mounts the docs directory: a credential file
    (`workspace_guard.credential_files`) or a DuckDB file in it would reach the sandbox, which holds
    neither (ADR-0010)."""
    config = context_config(tmp_path)
    (tmp_path / "docs" / "sub").mkdir()
    (tmp_path / "docs" / "sub" / name).write_text("x")
    with pytest.raises(ConfigError, match=r"\[sources\.shop\]\.docs"):
        task = source_task(tmp_path)
        agent.check_docs(task, agent.source_contexts(task, config))


def test_docs_without_such_files_pass(tmp_path: Path) -> None:
    config = context_config(tmp_path)
    task = source_task(tmp_path)
    agent.check_docs(task, agent.source_contexts(task, config))
    agent.check_docs_outside(task, agent.source_contexts(task, config))


def test_a_docker_run_refuses_docs_holding_its_own_database_under_any_name(
    tmp_path: Path,
) -> None:
    """Codex on ticket 148: a declared DuckDB file without the `.duckdb` suffix is found by its
    path, not its name."""
    docs = docs_dir(tmp_path)
    db = docs / "shop.db"
    duckdb.connect(str(db)).close()
    config = run_config_of(
        config_file(tmp_path, f'[sources.shop]\nkind = "duckdb"\npath = "{db}"\ndocs = "{docs}"\n')
    )
    (tmp_path / "ws").mkdir()
    task = Task(text="t", type="query", workspace=tmp_path / "ws", duckdb=db, data_source="shop")
    with pytest.raises(ConfigError, match="the run's DuckDB file"):
        agent.check_docs(task, agent.source_contexts(task, config))


@pytest.mark.parametrize("inside", ["docs-in-workspace", "workspace-in-docs"])
def test_docs_and_workspace_that_contain_one_another_are_refused(
    tmp_path: Path, inside: str
) -> None:
    """Codex on ticket 148: docs inside the workspace stay writable through it."""
    root = tmp_path / "project"
    docs = docs_dir(root)
    workspace = root if inside == "docs-in-workspace" else docs / "ws"
    workspace.mkdir(exist_ok=True)
    db = shop(tmp_path / "data")
    config = run_config_of(
        config_file(tmp_path, f'[sources.shop]\nkind = "duckdb"\npath = "{db}"\ndocs = "{docs}"\n')
    )
    task = Task(text="t", type="dbt", workspace=workspace, duckdb=db, data_source="shop")
    with pytest.raises(ConfigError, match="contain one another"):
        agent.check_docs_outside(task, agent.source_contexts(task, config))


def test_a_web_dbt_runs_copy_of_the_project_leaves_the_docs_behind(tmp_path: Path) -> None:
    """Codex on ticket 148: docs inside `dbt_project` are not copied into the run's workspace,
    neither as the directory nor through a link to it."""
    project = tmp_path / "project"
    (project / "models").mkdir(parents=True)
    (project / "models" / "orders.sql").write_text("select 1")
    (project / "dbt_project.yml").write_text("name: shop\n")
    docs = docs_dir(project)
    (project / "models" / "glossary_link").symlink_to(docs)
    source = DataSource("shop", postgres_env="SHOP_URL", dbt_project=project, docs=docs)
    workspace = tmp_path / "runs" / "r1" / "workspace"
    workspace.parent.mkdir(parents=True)
    launcher.prepare_workspace(workspace, source, "dbt", tmp_path / "runs")
    assert (workspace / "models" / "orders.sql").is_file()
    assert not (workspace / "docs").exists()
    assert not (workspace / "models" / "glossary_link").exists()


# --- The data sources the web server offers ------------------------------------------------


def test_a_web_source_carries_its_description_and_docs_as_written(tmp_path: Path) -> None:
    docs = docs_dir(tmp_path)
    path = config_file(
        tmp_path,
        '[sources.shop]\nkind = "duckdb"\npath = "shop.duckdb"\n'
        'description = "Orders of ${SHOP_REGION}"\ndocs = "docs"\n',
    )
    config = load_effective_config([path], {"SHOP_REGION": "EU"}, {})
    [source] = config_sources(config)
    assert source.description == "Orders of ${SHOP_REGION}"
    assert source.docs == docs.resolve()
    leaves = source_leaves([source])
    assert leaves["sources.shop.description"] == "Orders of ${SHOP_REGION}"
    assert leaves["sources.shop.docs"] == str(docs.resolve())


@pytest.mark.parametrize("where", ["docs-is-the-project", "docs-holds-the-project"])
def test_a_web_dbt_run_refuses_a_project_inside_its_docs(tmp_path: Path, where: str) -> None:
    """Spec review on ticket 148: with the project inside the docs directory, the copy would
    either hold the docs or (skipping them) be empty; the run is refused instead."""
    docs = docs_dir(tmp_path)
    project = docs if where == "docs-is-the-project" else docs / "dbt"
    (project / "models").mkdir(parents=True)
    (project / "models" / "orders.sql").write_text("select 1")
    source = DataSource("shop", postgres_env="SHOP_URL", dbt_project=project, docs=docs)
    runs = tmp_path / "runs"
    (runs / "r1").mkdir(parents=True)
    with pytest.raises(launcher.Refused, match="inside its docs directory"):
        launcher.prepare_workspace(runs / "r1" / "workspace", source, "dbt", runs)
    assert not (runs / "r1" / "workspace").exists()
