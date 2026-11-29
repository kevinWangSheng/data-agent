"""Skills, plugins and the user's Claude Code MCP servers (ticket 147) beyond
tests/acceptance/test_config_skills.py: the Skill tool's event, where a run packages its
`[skills].dirs` and whether that stays, the Claude Code config read from a fake home, `config
show` and the `version` event listing those servers, the web form's and IM's runs getting the
Skill tool, the `config` event hashing plugin files, and the `[skills]`/`[plugins]` checks."""

import argparse
import importlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import duckdb
import pytest
from claude_agent_sdk import AssistantMessage, ToolUseBlock

from data_agent import agent, cli
from data_agent.agent import Task
from data_agent.config import ConfigFileError, load_effective_config
from data_agent.events import EventLog
from data_agent.external_mcp import (
    CLAUDE_CODE_SOURCE,
    McpConfigError,
    claude_code_config,
    claude_code_path,
    with_claude_code,
)
from data_agent.run_config import LAYERS_DIR, from_effective

# The product-config acceptance tests' helpers (in-process runs stopped at the SDK's client, the
# web app with a recording `start_run`), read-only.
sys.path.insert(0, str(Path(__file__).parent / "acceptance"))
support: Any = importlib.import_module("product_config_support")

PLUGIN = Path(__file__).parent / "fixtures" / "product_config" / "user_plugin"
USER_SKILLS = Path(__file__).parent / "fixtures" / "product_config" / "user_skills"


class Log:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def emit(self, type: str, **fields: Any) -> None:
        self.events.append((type, fields))


def config_of(tmp_path: Path, text: str) -> agent.RunConfig:
    """The run config of the `full` layer file and `text` after it (the Skill tool on)."""
    extra = tmp_path / "extra.toml"
    extra.write_text(text)
    return from_effective(load_effective_config([LAYERS_DIR / "full.toml", extra], {}, {}))


# --- The Skill tool's event -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("arguments", "fields"),
    [
        (
            {"skill": "data-agent:duckdb-sql"},
            {"skill": "data-agent:duckdb-sql", "plugin": "data-agent"},
        ),
        (
            {"skill": "acme-tools:acme-report", "args": "monthly"},
            {"skill": "acme-tools:acme-report", "plugin": "acme-tools", "args": "monthly"},
        ),
        ({"skill": "dataviz"}, {"skill": "dataviz", "plugin": None}),
    ],
)
def test_each_skill_tool_call_writes_a_skill_event(
    arguments: dict[str, Any], fields: dict[str, Any]
) -> None:
    log = Log()
    block = ToolUseBlock(id="t1", name="Skill", input=arguments)
    agent.record_message(log, AssistantMessage(content=[block], model="m"), {})  # type: ignore[arg-type]
    kinds = [kind for kind, _ in log.events]
    assert kinds == ["tool_start", "skill"]
    assert log.events[1][1] == {"tool_use_id": "t1", "parent": None, **fields}


def test_another_tool_call_writes_no_skill_event() -> None:
    log = Log()
    block = ToolUseBlock(id="t1", name="Read", input={"file_path": "/x"})
    agent.record_message(log, AssistantMessage(content=[block], model="m"), {})  # type: ignore[arg-type]
    assert [kind for kind, _ in log.events] == ["tool_start"]


# --- Where `[skills].dirs` are packaged, and whether it stays ---------------------------------


def test_a_single_runs_skill_plugins_are_removed_when_it_ends(tmp_path: Path) -> None:
    config = config_of(tmp_path, f"[skills]\ndirs = [{json.dumps(str(USER_SKILLS))}]\n")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    with agent.plugin_directory(config, workspace, None) as root:
        assert root is not None
        plugins = agent.run_plugins(config, root)
        assert plugins is not None
        packaged = [path for path in plugins.paths if root in path.parents]
        assert len(packaged) == 1
        skill = packaged[0] / "skills" / "acme-sql" / "SKILL.md"
        assert skill.read_text() == (USER_SKILLS / "acme-sql" / "SKILL.md").read_text()
        assert not skill.is_symlink()
        assert f"{packaged[0].name}:acme-sql" in plugins.skills
    assert not root.exists()


def test_a_conversations_skill_plugins_stay_and_are_made_afresh_each_turn(tmp_path: Path) -> None:
    config = config_of(tmp_path, f"[skills]\ndirs = [{json.dumps(str(USER_SKILLS))}]\n")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    conversation = tmp_path / "conversations" / "c1"
    conversation.mkdir(parents=True)
    with agent.plugin_directory(config, workspace, agent.ConversationTurn(conversation, 1)) as root:
        assert root is not None
        assert root == (conversation / "plugins").resolve()
        agent.run_plugins(config, root)
        (root / "stale").write_text("left by turn 1")
    assert (root / "user-skills" / "skills" / "acme-sql" / "SKILL.md").is_file()
    with agent.plugin_directory(
        config, workspace, agent.ConversationTurn(conversation, 2)
    ) as again:
        assert again == root
        assert not (root / "stale").exists()
        agent.run_plugins(config, again)
    assert (root / "user-skills" / "skills" / "acme-sql" / "SKILL.md").is_file()


def test_a_run_without_skill_dirs_makes_no_plugin_directory(tmp_path: Path) -> None:
    config = config_of(tmp_path, "")
    with agent.plugin_directory(config, tmp_path, None) as root:
        assert root is None


# --- Which Skills and plugins ---------------------------------------------------------------


def test_disabled_names_a_skill_alone_or_with_its_plugin(tmp_path: Path) -> None:
    config = config_of(
        tmp_path,
        f'[skills]\ndisabled = ["duckdb-sql", "acme-tools:acme-report"]\n\n'
        f"[plugins]\ndirs = [{json.dumps(str(PLUGIN))}]\n",
    )
    plugins = agent.run_plugins(config, None)
    assert plugins is not None
    assert "data-agent:duckdb-sql" not in plugins.skills
    assert "acme-tools:acme-report" not in plugins.skills
    assert "data-agent:sql-workflow" in plugins.skills
    assert PLUGIN in plugins.paths


def test_plugins_enabled_naming_no_plugin_is_refused(tmp_path: Path) -> None:
    config = config_of(
        tmp_path, f'[plugins]\ndirs = [{json.dumps(str(PLUGIN))}]\nenabled = ["other"]\n'
    )
    with pytest.raises(agent.ConfigError, match=r"plugins\.enabled: no plugin other"):
        agent.run_plugins(config, None)


def test_plugins_enabled_naming_the_plugin_keeps_it(tmp_path: Path) -> None:
    config = config_of(
        tmp_path, f'[plugins]\ndirs = [{json.dumps(str(PLUGIN))}]\nenabled = ["acme-tools"]\n'
    )
    plugins = agent.run_plugins(config, None)
    assert plugins is not None
    assert PLUGIN in plugins.paths
    assert "acme-tools:acme-report" in plugins.skills


def test_with_the_skill_tool_off_there_is_no_plugin_or_skill_tool(tmp_path: Path) -> None:
    """Every evaluation's configs (`[skills].tool = false`): the options as before ticket 147."""
    config = config_of(tmp_path, "[skills]\ntool = false\n")
    assert agent.run_plugins(config, None) is None
    task = agent.Task(text="t", type="query", workspace=tmp_path, duckdb=tmp_path / "x.duckdb")
    settings = agent.ModelSettings.from_env({"DATA_AGENT_API_KEY": "k"})
    options = agent.build_options(task, config, settings, [], lambda *_, **__: None)
    assert "Skill" not in (options.tools or [])
    assert options.skills == []
    assert options.plugins == []
    assert options.strict_mcp_config is True
    assert agent.load_skills(agent.QUERY_SKILLS, config.skills_dir) in str(options.system_prompt)


def test_with_the_skill_tool_off_the_plugin_directories_still_load(tmp_path: Path) -> None:
    """Spec: `[plugins].dirs` are each loaded as a local plugin, the Skill tool on or off (their
    hooks and MCP servers work without it); only the Skill tool, its Skills and the built-in
    plugin go."""
    config = config_of(
        tmp_path, f"[skills]\ntool = false\n\n[plugins]\ndirs = [{json.dumps(str(PLUGIN))}]\n"
    )
    plugins = agent.run_plugins(config, None)
    assert plugins is not None
    assert plugins.paths == (PLUGIN,)
    assert plugins.skills == () and plugins.mounts == ()
    task = agent.Task(text="t", type="query", workspace=tmp_path, duckdb=tmp_path / "x.duckdb")
    settings = agent.ModelSettings.from_env({"DATA_AGENT_API_KEY": "k"})
    options = agent.build_options(task, config, settings, [], lambda *_, **__: None)
    assert options.plugins == [{"type": "local", "path": str(PLUGIN)}]
    assert "Skill" not in (options.tools or [])
    assert options.skills == []


def test_the_builtin_plugin_lists_every_skill_directory() -> None:
    names = agent.plugin_skills(agent.SKILLS_DIR)
    on_disk = sorted(p.parent.name for p in agent.SKILLS_DIR.glob("*/SKILL.md"))
    assert names == on_disk
    assert agent.plugin_name(agent.SKILLS_DIR) == agent.PLUGIN_NAME


# --- The user's Claude Code MCP config (fake home) ------------------------------------------


def write_claude_json(directory: Path, servers: dict[str, Any]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ".claude.json"
    path.write_text(json.dumps({"numStartups": 3, "mcpServers": servers}))
    return path


def test_claude_code_servers_are_read_from_the_home_with_every_tool(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_claude_json(
        home,
        {
            "notes": {"type": "http", "url": "https://n.example", "headers": {"X-Key": "k-123456"}},
            "gh": {"command": "gh-mcp", "env": {"TOKEN": "${GH_TOKEN}"}},
        },
    )
    found = claude_code_config({"HOME": str(home), "GH_TOKEN": "ghp-secret"}, {})
    assert found.path == home / ".claude.json"
    assert [s.name for s in found.servers] == ["notes", "gh"]
    external = with_claude_code(None, found)
    assert external.sdk_servers()["gh"] == {"command": "gh-mcp", "env": {"TOKEN": "${GH_TOKEN}"}}
    assert external.allowed_tools() == ["mcp__notes", "mcp__gh"]
    assert {"k-123456", "ghp-secret"} <= set(external.secrets())
    assert external.summary() == [
        {"name": "notes", "allowed_tools": ["*"], "source": CLAUDE_CODE_SOURCE},
        {"name": "gh", "allowed_tools": ["*"], "source": CLAUDE_CODE_SOURCE},
    ]


@pytest.mark.parametrize("form", ["referenced", "literal", "template"])
def test_a_claude_code_url_value_has_its_password_and_host_masked_in_events(
    tmp_path: Path, form: str
) -> None:
    # Ticket 166: a server's connection error may quote the password or host alone.
    password = "pw-" + "Qz71"
    dotted = "mongodb://reader:" + password + "@db.example:27017/x"
    single = "postgres://reader:" + password + "@mongo-1:5432/x"
    values = {"DOTTED": dotted, "SINGLE": single}
    env = {"HOME": str(tmp_path)}
    if form == "referenced":
        server_env = {k: "${" + k + "}" for k in values}
        env |= values
    elif form == "literal":
        server_env = values
    else:
        # The URL is written around a reference to its password.
        server_env = {k: v.replace(password, "${PW}") for k, v in values.items()}
        env["PW"] = password
    servers = {"m": {"command": "m-mcp", "env": server_env}}
    write_claude_json(tmp_path, servers)
    external = with_claude_code(None, claude_code_config(env, {}))
    path = tmp_path / "events.jsonl"
    with EventLog(path, external.secrets(), external.names()) as log:
        log.emit("error", stderr_tail=f"auth failed: {password} at db.example; mongo-1 refused")
    text = path.read_text()
    for part in (password, "db.example", "mongo-1"):
        assert part not in text


def test_claude_config_dir_moves_the_file_as_the_cli_reads_it(tmp_path: Path) -> None:
    env = {"HOME": str(tmp_path / "home"), "CLAUDE_CONFIG_DIR": str(tmp_path / "cfg")}
    assert claude_code_path(env) == tmp_path / "cfg" / ".claude.json"
    assert claude_code_path({"HOME": str(tmp_path)}) == tmp_path / ".claude.json"


def test_no_claude_code_config_means_no_server(tmp_path: Path) -> None:
    assert claude_code_config({"HOME": str(tmp_path)}, {}).servers == ()


def test_a_table_narrows_a_claude_code_server_and_may_hold_nothing_else(tmp_path: Path) -> None:
    write_claude_json(tmp_path, {"notes": {"type": "http", "url": "https://n.example"}})
    env = {"HOME": str(tmp_path)}
    narrowed = claude_code_config(env, {"notes": {"allowedTools": ["search"]}})
    assert with_claude_code(None, narrowed).allowed_tools() == ["mcp__notes__search"]
    with pytest.raises(McpConfigError, match="only allowedTools; it also gives url"):
        claude_code_config(env, {"notes": {"allowedTools": ["a"], "url": "https://x.example"}})


@pytest.mark.parametrize(
    ("servers", "words"),
    [
        ({"data": {"command": "x"}}, "data-agent's own server"),
        ({"a__b": {"command": "x"}}, "no '__'"),
        ({"x": "not an object"}, "is not an object"),
    ],
)
def test_a_claude_code_server_we_cannot_mount_is_refused(
    tmp_path: Path, servers: dict[str, Any], words: str
) -> None:
    write_claude_json(tmp_path, servers)
    with pytest.raises(McpConfigError, match=words):
        claude_code_config({"HOME": str(tmp_path)}, {})


def test_config_show_lists_the_claude_code_servers_and_their_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = support.fake_home(tmp_path)
    write_claude_json(
        home,
        {
            "notes": {"type": "http", "url": "https://n.example"},
            "gh": {"command": "gh-mcp"},
        },
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    config = tmp_path / "c.toml"
    config.write_text(
        '[mcp]\nclaude_code_config = true\n\n[mcp.servers.gh]\nallowedTools = ["issues"]\n'
    )
    cli.main(["config", "show", "--config", str(config)])
    out = capsys.readouterr().out
    claude_json = home / ".claude.json"
    assert f"# mcp: Claude Code MCP server notes ({claude_json}): allowed tools *" in out
    assert f"# mcp: Claude Code MCP server gh ({claude_json}): allowed tools issues" in out


# --- The `version` event, and the web form's and IM's runs ----------------------------------


@pytest.fixture
def capture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    support.no_docker(monkeypatch)
    home = support.fake_home(tmp_path)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return support.stop_sessions(monkeypatch, home)


def test_the_web_forms_run_has_the_skill_tool(
    tmp_path: Path, capture: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    with support.web_app(tmp_path / "web") as web:
        args = support.submit_form(web)
        support.assert_session(support.replay(capsys, args, tmp_path / "replayed"), capture)
    options = capture.only().options
    assert "Skill" in (options.tools or [])
    assert "data-agent:duckdb-sql" in (options.skills or [])


def test_an_im_turn_has_the_skill_tool(
    tmp_path: Path, capture: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    with support.web_app(tmp_path / "web") as web:
        args = support.im_turn(web)
        support.assert_session(support.replay(capsys, args, tmp_path / "replayed"), capture)
    options = capture.only().options
    assert "Skill" in (options.tools or [])
    assert "data-agent:sql-workflow" in (options.skills or [])


def test_the_version_event_lists_the_claude_code_servers_and_their_tools(
    tmp_path: Path, capture: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    write_claude_json(tmp_path / "home", {"notes": {"type": "http", "url": "https://n.example"}})
    config = tmp_path / "c.toml"
    config.write_text("[mcp]\nclaude_code_config = true\n")
    with support.web_app(tmp_path / "web") as web:
        args = support.submit_form(web)
    events_dir = tmp_path / "replayed"
    support.assert_session(
        support.replay(capsys, [*args, "--config", str(config)], events_dir), capture
    )
    version = support.read_events(events_dir)[0]
    assert version["type"] == "version"
    assert {"name": "notes", "allowed_tools": ["*"], "source": CLAUDE_CODE_SOURCE} in version[
        "external_mcp_servers"
    ]
    assert "data-agent:duckdb-sql" in version["skill_tool_skills"]
    assert capture.only().options.strict_mcp_config is False


# --- The `config` event and the config checks -----------------------------------------------


def test_the_config_event_hashes_the_plugin_directories_files(tmp_path: Path) -> None:
    config = config_of(tmp_path, f"[plugins]\ndirs = [{json.dumps(str(PLUGIN))}]\n")
    hashes = agent.config_event(config)["file_hashes"]
    for file in (PLUGIN / ".claude-plugin" / "plugin.json", PLUGIN / "skills" / "acme-report"):
        files = [file] if file.is_file() else sorted(file.rglob("*"))
        for path in files:
            assert str(path.resolve()) in hashes, path
    assert str((agent.SKILLS_DIR / agent.PLUGIN_MANIFEST).resolve()) in hashes


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ('[skills]\ndirs = ["/no/such/skill/dir"]\n', "skills.dirs: no directory"),
        ('[plugins]\ndirs = ["/no/such/plugin"]\n', "plugins.dirs: no directory"),
        (
            '[skills]\npreload = ["dbt-write"]\ndisabled = ["dbt-write"]\n',
            "dbt-write is also in skills.disabled",
        ),
    ],
)
def test_skill_and_plugin_keys_are_checked(tmp_path: Path, text: str, words: str) -> None:
    path = tmp_path / "c.toml"
    path.write_text(text)
    with pytest.raises(ConfigFileError, match=words):
        load_effective_config([path], {}, {})


def test_a_directory_with_a_comma_is_refused(tmp_path: Path) -> None:
    odd = tmp_path / "a,b"
    odd.mkdir()
    path = tmp_path / "c.toml"
    path.write_text(f"[skills]\ndirs = [{json.dumps(str(odd))}]\n")
    with pytest.raises(ConfigFileError, match="may not hold a comma"):
        load_effective_config([path], {}, {})


# --- The docker sandbox copies the Skill directories where the Skills name them -------------


def test_the_docker_sandbox_copies_each_skill_directory_to_its_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy since ticket 163 (a mount until then): no bind mount of a Skill directory, and each
    one's files at its path in the container."""
    import io
    import tarfile

    from data_agent import sandbox

    calls: list[list[str]] = []
    archives: list[bytes] = []

    def run_docker(args: Any, timeout: float = 0, stdin: Any = None) -> Any:
        calls.append(list(args))
        if stdin is not None:
            archives.append(stdin.read())
        return sandbox.Execution(0, "container-1\n", "", False)

    monkeypatch.setattr(sandbox, "run_docker", run_docker)
    for name in ("skills", "acme-sql"):
        (tmp_path / "real" / name).mkdir(parents=True)
        (tmp_path / "real" / name / "SKILL.md").write_text(name)
    pairs = [
        [str(tmp_path / "real" / "skills"), "/given/skills"],
        [str(tmp_path / "real" / "acme-sql"), "/tmp/p/skills/acme-sql"],
    ]
    mounts = sandbox.skill_mounts({sandbox.SKILL_MOUNTS_ENV: json.dumps(pairs)})
    box = sandbox.DockerSandbox(tmp_path, agent.SKILLS_DIR, "r-1", skill_mounts=mounts)
    box.start()
    argv = calls[0]
    assert not any(arg.endswith(",readonly") for arg in argv)
    [archive] = archives
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        names = set(tar.getnames())
    for _, target in pairs:
        assert f"{target.lstrip('/')}/SKILL.md" in names
    assert "at the paths the Skills name them by" in sandbox.tool_description(box)
    plain = sandbox.DockerSandbox(tmp_path, agent.SKILLS_DIR, "r-2")
    assert "at the paths the Skills name them by" not in sandbox.tool_description(plain)
    assert sandbox.skill_mounts({}) == ()


# --- Review fixes (da-review round 1) -------------------------------------------------------


def test_a_fallback_the_cli_expands_to_is_masked(tmp_path: Path) -> None:
    write_claude_json(tmp_path, {"n": {"command": "x", "env": {"T": "${TOKEN:-fallback-cred}"}}})
    found = claude_code_config({"HOME": str(tmp_path)}, {})
    assert "fallback-cred" in found.secrets
    set_found = claude_code_config({"HOME": str(tmp_path), "TOKEN": "real-cred"}, {})
    assert "real-cred" in set_found.secrets
    assert "fallback-cred" not in set_found.secrets


def test_a_table_allowing_no_tool_leaves_the_claude_code_server_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not read as a server of the config's own (which would need a command)."""
    write_claude_json(tmp_path / "home", {"notes": {"type": "http", "url": "https://n.example"}})
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    path = tmp_path / "c.toml"
    path.write_text("[mcp]\nclaude_code_config = true\n\n[mcp.servers.notes]\nallowedTools = []\n")
    effective = load_effective_config([path], {}, {})
    external = cli.config_mcp(argparse.ArgumentParser(), effective, None)
    assert external is not None
    assert external.servers == ()
    assert external.claude_code == ()


def test_disabling_the_workflow_with_its_plugin_name_drops_its_preload(tmp_path: Path) -> None:
    config = config_of(tmp_path, '[skills]\ndisabled = ["data-agent:sql-workflow"]\n')
    assert agent.injected_skills("query", config, ("duckdb",)) == ()
    path = tmp_path / "c.toml"
    path.write_text('[skills]\npreload = ["dbt-write"]\ndisabled = ["data-agent:dbt-write"]\n')
    with pytest.raises(ConfigFileError, match=r"dbt-write is also in skills\.disabled"):
        load_effective_config([path], {}, {})


def test_two_plugins_of_one_name_are_refused(tmp_path: Path) -> None:
    twin = tmp_path / "twin"
    shutil.copytree(PLUGIN, twin)
    dirs = json.dumps([str(PLUGIN), str(twin)])
    config = config_of(tmp_path, f"[plugins]\ndirs = {dirs}\n")
    with pytest.raises(agent.ConfigError, match="both plugins named 'acme-tools'"):
        agent.run_plugins(config, None)


# --- Review fixes (PR #157, returned round 1) -----------------------------------------------


def test_a_file_server_named_like_a_claude_code_server_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Merging the two would connect Claude Code's `notes` yet allow the file's tools too."""
    claude_json = write_claude_json(
        tmp_path / "home", {"notes": {"type": "http", "url": "https://n.example"}}
    )
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    servers = tmp_path / "servers.json"
    servers.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "notes": {"command": "notes-mcp", "allowedTools": ["delete"]},
                    "gh": {"command": "gh-mcp", "allowedTools": ["issues"]},
                }
            }
        )
    )
    path = tmp_path / "c.toml"
    path.write_text(
        f"[mcp]\nclaude_code_config = true\nfile = {json.dumps(str(servers))}\n\n"
        '[mcp.servers.notes]\nallowedTools = ["search"]\n'
    )
    effective = load_effective_config([path], {}, {})
    with pytest.raises(SystemExit) as exited:
        cli.config_mcp(argparse.ArgumentParser(), effective, None)
    assert exited.value.code == 2
    err = capsys.readouterr().err
    assert "'notes'" in err
    assert str(servers) in err
    assert str(claude_json) in err


@pytest.mark.parametrize("tool", ["true", "false"])
@pytest.mark.parametrize("name", [".env", "id_rsa", "shop.duckdb"])
async def test_a_docker_run_refuses_a_skill_directory_holding_credentials_or_a_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, tool: str
) -> None:
    """Codex on the return: the docker sandbox mounts each Skill directory read-only (at its path
    with the Skill tool on; with it off the `[skills].dirs` directory replaces the built-in one at
    /skills), so a credential or DuckDB file in one would reach sandbox_exec (ADR-0010), as in the
    docs directories (`check_docs`). Refused before the run writes its events."""
    monkeypatch.setattr(agent, "query", lambda **_: pytest.fail("the session started"))
    skills = tmp_path / "my-skills"
    shutil.copytree(USER_SKILLS, skills)
    (skills / "acme-sql" / name).write_text("x")
    config = config_of(tmp_path, f"[skills]\ntool = {tool}\ndirs = [{json.dumps(str(skills))}]\n")
    db = tmp_path / "x.duckdb"
    duckdb.connect(str(db)).close()
    (tmp_path / "ws").mkdir()
    task = Task(text="q", type="query", workspace=tmp_path / "ws", duckdb=db)
    env = {"DATA_AGENT_API_KEY": "sk-test", "DATA_AGENT_BASE_URL": "https://llm.example/x"}
    with pytest.raises(agent.ConfigError, match="acme-sql"):
        await agent.run(task, config, tmp_path / "events", env, sandbox="docker")
    assert not (tmp_path / "events").exists()


def test_only_the_mounted_plugin_directories_are_checked(tmp_path: Path) -> None:
    """A `[plugins].dirs` directory `enabled` leaves out is never mounted, so not refused."""
    other = tmp_path / "other"
    shutil.copytree(PLUGIN, other)
    (other / ".claude-plugin" / "plugin.json").write_text('{"name": "other"}')
    (other / ".env").write_text("x")
    dirs = json.dumps([str(PLUGIN), str(other)])
    db = tmp_path / "x.duckdb"
    duckdb.connect(str(db)).close()
    task = Task(text="q", type="query", workspace=tmp_path / "ws", duckdb=db)
    agent.check_skill_mounts(
        task, config_of(tmp_path, f'[plugins]\ndirs = {dirs}\nenabled = ["acme-tools"]\n')
    )
    with pytest.raises(agent.ConfigError, match=r"plugins\.dirs .*other"):
        agent.check_skill_mounts(task, config_of(tmp_path, f"[plugins]\ndirs = {dirs}\n"))


# --- Review fixes (PR #157, returned round 2) -----------------------------------------------


@pytest.mark.parametrize(
    ("dialects", "preload", "disabled", "named"),
    [
        (("postgres",), ["duckdb-sql"], ["postgres-sql"], "postgres-sql"),
        (("postgres",), ["duckdb-sql"], ["data-agent:postgres-sql"], "postgres-sql"),
        (("duckdb", "postgres"), ["sql-workflow", "duckdb-sql"], ["postgres-sql"], "postgres-sql"),
        (("duckdb", "postgres"), ["postgres-sql"], ["data-agent:duckdb-sql"], "duckdb-sql"),
    ],
)
def test_a_preload_whose_dialect_swap_names_a_disabled_skill_is_refused(
    tmp_path: Path, dialects: tuple[str, ...], preload: list[str], disabled: list[str], named: str
) -> None:
    """Codex on return 1: the config check compares the names as written, so `duckdb-sql`
    preloaded and `postgres-sql` disabled passes it, and a Postgres run then swaps in the Skill
    disabled names and puts its whole text in the system prompt. Refused, not skipped."""
    config = config_of(
        tmp_path, f"[skills]\npreload = {json.dumps(preload)}\ndisabled = {json.dumps(disabled)}\n"
    )
    with pytest.raises(agent.ConfigError, match=rf"skills\.preload: {named}\b.*skills\.disabled"):
        agent.injected_skills("query", config, dialects)


def test_a_preload_whose_dialect_swap_leaves_out_the_disabled_skill_is_kept(
    tmp_path: Path,
) -> None:
    config = config_of(tmp_path, '[skills]\npreload = ["postgres-sql"]\ndisabled = ["duckdb-sql"]')
    assert agent.injected_skills("query", config, ("postgres",)) == ("postgres-sql",)


async def test_a_run_whose_preload_swaps_in_a_disabled_skill_is_refused_before_its_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent, "query", lambda **_: pytest.fail("the session started"))
    config = config_of(tmp_path, '[skills]\npreload = ["postgres-sql"]\ndisabled = ["duckdb-sql"]')
    db = tmp_path / "x.duckdb"
    duckdb.connect(str(db)).close()
    (tmp_path / "ws").mkdir()
    task = Task(text="q", type="query", workspace=tmp_path / "ws", duckdb=db)
    env = {"DATA_AGENT_API_KEY": "sk-test", "DATA_AGENT_BASE_URL": "https://llm.example/x"}
    with pytest.raises(agent.ConfigError, match=r"skills\.preload: duckdb-sql"):
        await agent.run(task, config, tmp_path / "events", env, sandbox="local")
    assert not (tmp_path / "events").exists()


def plugin_with_servers(tmp_path: Path, how: str) -> tuple[Path, Path]:
    """A copy of the user plugin declaring an MCP server `how`: in `.mcp.json` or in its
    manifest's `mcpServers`; and the file that declares it."""
    plugin = tmp_path / "acme"
    shutil.copytree(PLUGIN, plugin)
    servers = {"acme": {"command": "acme-mcp"}}
    if how == "file":
        declared = plugin / ".mcp.json"
        declared.write_text(json.dumps({"mcpServers": servers}))
    else:
        declared = plugin / ".claude-plugin" / "plugin.json"
        manifest = json.loads(declared.read_text())
        declared.write_text(json.dumps({**manifest, "mcpServers": servers}))
    return plugin, declared


@pytest.mark.parametrize("tool", ["true", "false"])
@pytest.mark.parametrize("how", ["file", "manifest"])
def test_a_plugin_declaring_mcp_servers_is_refused(tmp_path: Path, how: str, tool: str) -> None:
    """decisions.md 主会话定 10: the CLI may start a plugin's stdio server with its whole
    environment, and its tools are not in the allow list; refused until that is supported."""
    plugin, declared = plugin_with_servers(tmp_path, how)
    config = config_of(
        tmp_path, f"[skills]\ntool = {tool}\n\n[plugins]\ndirs = [{json.dumps(str(plugin))}]\n"
    )
    with pytest.raises(agent.ConfigError, match="'acme-tools'") as raised:
        agent.run_plugins(config, None)
    assert str(declared) in str(raised.value)
    with pytest.raises(agent.ConfigError, match="'acme-tools'"):
        agent.check_plugin_servers(config)


def test_a_plugin_enabled_leaves_out_may_declare_mcp_servers(tmp_path: Path) -> None:
    plugin, _ = plugin_with_servers(tmp_path, "file")
    (plugin / ".claude-plugin" / "plugin.json").write_text('{"name": "other"}')
    dirs = json.dumps([str(PLUGIN), str(plugin)])
    config = config_of(tmp_path, f'[plugins]\ndirs = {dirs}\nenabled = ["acme-tools"]\n')
    agent.check_plugin_servers(config)
    plugins = agent.run_plugins(config, None)
    assert plugins is not None
    assert plugin not in plugins.paths


async def test_a_run_with_a_plugin_declaring_mcp_servers_is_refused_before_its_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(agent, "query", lambda **_: pytest.fail("the session started"))
    plugin, declared = plugin_with_servers(tmp_path, "file")
    config = config_of(tmp_path, f"[plugins]\ndirs = [{json.dumps(str(plugin))}]\n")
    db = tmp_path / "x.duckdb"
    duckdb.connect(str(db)).close()
    (tmp_path / "ws").mkdir()
    task = Task(text="q", type="query", workspace=tmp_path / "ws", duckdb=db)
    env = {"DATA_AGENT_API_KEY": "sk-test", "DATA_AGENT_BASE_URL": "https://llm.example/x"}
    with pytest.raises(agent.ConfigError, match=str(declared)):
        await agent.run(task, config, tmp_path / "events", env, sandbox="local")
    assert not (tmp_path / "events").exists()


# --- da-review on return 2 --------------------------------------------------------------------


def test_a_fallback_holding_quotes_or_backslashes_is_masked_as_the_cli_expands_it(
    tmp_path: Path,
) -> None:
    """Read from the JSON text, the fallback would be its escaped form (`\\"`), which no event
    holds: the value the CLI hands the server is the unescaped one."""
    fallback = 'fall"back\\cred-é'
    write_claude_json(tmp_path, {"n": {"command": "x", "env": {"T": f"${{TOKEN:-{fallback}}}"}}})
    assert fallback in claude_code_config({"HOME": str(tmp_path)}, {}).secrets


def linked_plugin(tmp_path: Path) -> tuple[Path, Path]:
    """A copy of the user plugin whose Skill directory is a link to one outside the plugin
    (the linked-Skill layout of the ticket-142 probe); and the directory it links to."""
    plugin = tmp_path / "acme"
    shutil.copytree(PLUGIN, plugin)
    outside = tmp_path / "shared" / "acme-report"
    outside.parent.mkdir()
    shutil.move(plugin / "skills" / "acme-report", outside)
    (plugin / "skills" / "acme-report").symlink_to(outside, target_is_directory=True)
    return plugin, outside


def test_a_linked_skill_of_a_plugin_is_mounted_where_its_link_points(tmp_path: Path) -> None:
    """Mounting the plugin alone leaves the link pointing at nothing in the sandbox, so the
    Skill's scripts would not be found."""
    plugin, outside = linked_plugin(tmp_path)
    config = config_of(tmp_path, f"[plugins]\ndirs = [{json.dumps(str(plugin))}]\n")
    plugins = agent.run_plugins(config, None)
    assert plugins is not None
    assert "acme-tools:acme-report" in plugins.skills
    real = str(outside.resolve())
    assert (real, real) in plugins.mounts


def test_a_linked_skill_holding_credentials_is_refused(tmp_path: Path) -> None:
    plugin, outside = linked_plugin(tmp_path)
    (outside / ".env").write_text("x")
    db = tmp_path / "x.duckdb"
    duckdb.connect(str(db)).close()
    task = Task(text="q", type="query", workspace=tmp_path / "ws", duckdb=db)
    config = config_of(tmp_path, f"[plugins]\ndirs = [{json.dumps(str(plugin))}]\n")
    with pytest.raises(agent.ConfigError, match="acme-report"):
        agent.check_skill_mounts(task, config)


async def test_the_file_tools_may_read_but_not_write_a_loaded_skills_files(
    tmp_path: Path,
) -> None:
    """A Skill names its supporting files by `${CLAUDE_SKILL_DIR}`; Read of them is allowed,
    Write is not, and the credential-file rule still holds."""
    config = config_of(tmp_path, f"[plugins]\ndirs = [{json.dumps(str(PLUGIN))}]\n")
    (tmp_path / "ws").mkdir()
    task = Task(text="q", type="query", workspace=tmp_path / "ws", duckdb=tmp_path / "x.duckdb")
    settings = agent.ModelSettings.from_env({"DATA_AGENT_API_KEY": "k"})
    options = agent.build_options(task, config, settings, [], lambda *_, **__: None)
    guard = options.hooks["PreToolUse"][0].hooks[0]  # type: ignore[index]

    async def denied(tool: str, path: Path) -> bool:
        hook_input: Any = {
            "hook_event_name": "PreToolUse",
            "tool_name": tool,
            "tool_input": {"file_path": str(path), "content": "x"},
        }
        out: Any = await guard(hook_input, "t1", {"signal": None})
        return bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"

    skill_file = PLUGIN / "skills" / "acme-report" / "SKILL.md"
    builtin = agent.SKILLS_DIR / "sql-workflow" / "SKILL.md"
    assert not await denied("Read", skill_file)
    assert not await denied("Read", builtin)
    assert await denied("Write", skill_file)
    assert await denied("Read", PLUGIN / ".env")


def test_a_relative_link_through_a_linked_plugin_path_is_mounted_where_the_sandbox_follows_it(
    tmp_path: Path,
) -> None:
    """eng:code-review: the plugin is mounted at the path given (`plugins/acme`, `plugins` a
    link), so in the sandbox a relative link resolves from there, not from the real path."""
    real = tmp_path / "real-plugins"
    real.mkdir()
    shutil.copytree(PLUGIN, real / "acme")
    (real / "shared").mkdir()
    shutil.move(real / "acme" / "skills" / "acme-report", real / "shared" / "acme-report")
    (real / "acme" / "skills" / "acme-report").symlink_to(Path("../../shared/acme-report"))
    (tmp_path / "plugins").symlink_to(real, target_is_directory=True)
    plugin = tmp_path / "plugins" / "acme"
    config = config_of(tmp_path, f"[plugins]\ndirs = [{json.dumps(str(plugin))}]\n")
    plugins = agent.run_plugins(config, None)
    assert plugins is not None
    source = str((real / "shared" / "acme-report").resolve())
    assert (source, str(tmp_path / "plugins" / "shared" / "acme-report")) in plugins.mounts
