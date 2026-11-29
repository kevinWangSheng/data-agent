"""What a run is given of the settings (ticket 158): the resolution's refinements, the file a web
run gets (`Launcher.config_args`) for the run form, a conversation's turn and an IM turn, and the
`data-agent run` path (the store its config names, only the sources and MCP servers the settings
open, `instructions.text` in the prompt). What tests/acceptance/test_settings_resolve.py pins is
not repeated."""

import asyncio
import json
import subprocess
import sys
import tomllib
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient

from data_agent import agent, cli
from data_agent.agent import Outcome, Task
from data_agent.config import EffectiveConfig, load_effective_config
from data_agent.im.adapter import Adapter
from data_agent.im.platform import Capabilities, Incoming, Limits, OnMessage, OnPress, Outgoing
from data_agent.run_config import RunConfig
from data_agent.settings.resolve import Where, opened, resolve
from data_agent.settings.store import ORG, SettingsError, Store, open_store
from data_agent.web.app import create_app
from data_agent.web.conversations import Conversations
from data_agent.web.launcher import Launcher, Refused
from data_agent.web.runs import RunsDir
from data_agent.web.sources import config_sources

BY = "slack:U0ROOT001"
ALICE = "user:slack:U0ALICE01"
FORM = {"task": "Count orders", "task_type": "query", "data_source": "shop"}
SERVERS = "".join(
    f'[mcp.servers.{name}]\ntype = "http"\nurl = "https://mcp.example/{name}"\n'
    'allowedTools = ["*"]\n\n'
    for name in ("acme", "wiki")
)


def shop_db(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE IF NOT EXISTS orders (id INTEGER)")
    con.close()
    return path


def write_config(root: Path, text: str = "", sources: Sequence[str] = ("shop",)) -> Path:
    tables = "".join(
        f'[sources.{name}]\nkind = "duckdb"\npath = "{shop_db(root / f"{name}.duckdb")}"\n\n'
        for name in sources
    )
    path = root / "config.toml"
    path.write_text(tables + text, encoding="utf-8")
    return path


def config_of(path: Path, environ: dict[str, str] | None = None) -> EffectiveConfig:
    return load_effective_config([path], environ or {}, {})


def leaves_of(args: Sequence[str]) -> dict[str, Any]:
    """The `--config` file of a run's arguments, as dotted keys."""
    path = Path(args[list(args).index("--config") + 1])
    leaves: dict[str, Any] = {}

    def walk(node: dict[str, Any], prefix: str) -> None:
        for key, value in node.items():
            if isinstance(value, dict):
                walk(value, f"{prefix}{key}.")
            else:
                leaves[f"{prefix}{key}"] = value

    walk(tomllib.loads(path.read_text(encoding="utf-8")), "")
    return leaves


# --- The resolution -------------------------------------------------------------------------------


def test_a_persons_access_key_is_stored_but_never_counts(tmp_path: Path) -> None:
    config = config_of(write_config(tmp_path))
    store = open_store(tmp_path / "s.sqlite", config)
    store.set(ALICE, "limits.max_budget_usd", 9.0, by="slack:U0ALICE01")
    store.set(ALICE, "chat.sources", [], by="slack:U0ALICE01")
    store.set(ALICE, "limits.effort", "high", by="slack:U0ALICE01")
    assert store.get(ALICE, "limits.max_budget_usd") == 9.0
    settings = resolve(config, store, Where(user=ALICE))
    assert (settings.value("limits.max_budget_usd"), settings.source("limits.max_budget_usd")) == (
        1.0,
        "default",
    )
    assert settings.value("chat.sources") is None
    assert (settings.value("limits.effort"), settings.source("limits.effort")) == ("high", "user")


def test_the_processs_own_values_stay_over_the_store(tmp_path: Path) -> None:
    """The environment's and the command line's values, over the files in ticket 143's order,
    stay over the store too; the store's value is what they override."""
    path = write_config(tmp_path, '[roles]\nmain = "deepseek-flash"\n')
    environ = {"DATA_AGENT_MODEL": "deepseek-v4-pro"}
    config = load_effective_config([path], environ, {"limits.effort": "low"})
    store = open_store(tmp_path / "s.sqlite", config)
    store.set(ORG, "roles.main", "model-x", by=BY)
    store.set(ORG, "limits.effort", "high", by=BY)
    settings = resolve(config, store, environ=environ)
    assert settings.value("roles.main") == "deepseek-v4-pro"
    assert settings.source("roles.main") == "env:DATA_AGENT_MODEL"
    assert settings.config.overridden == {"roles.main": ("model-x", "org")}
    assert (settings.value("limits.effort"), settings.source("limits.effort")) == ("low", "cli")
    # A message's override is over them all.
    over = resolve(config, store, overrides={"roles.main": "deepseek-flash"}, environ=environ)
    assert over.source("roles.main") == "override"
    assert over.config.overridden == {}


def test_a_default_budget_over_the_policy_is_held_at_the_policy(tmp_path: Path) -> None:
    config = config_of(write_config(tmp_path, "[policy]\nmax_budget_usd = 0.5\n"))
    settings = resolve(config, None)
    assert settings.value("limits.max_budget_usd") == 0.5
    assert settings.source("limits.max_budget_usd") == "policy"
    file_over = config_of(
        write_config(tmp_path, "[limits]\nmax_budget_usd = 3\n\n[policy]\nmax_budget_usd = 0.5\n")
    )
    with pytest.raises(SettingsError) as refused:
        resolve(file_over, None)
    assert refused.value.key == "limits.max_budget_usd"


def test_an_mcp_selection_names_only_the_deployments_servers(tmp_path: Path) -> None:
    config = config_of(write_config(tmp_path, SERVERS))
    store = open_store(tmp_path / "s.sqlite", config)
    store.set(ORG, "chat.mcp", ["acme", "nope"], by=BY)
    with pytest.raises(SettingsError) as refused:
        resolve(config, store)
    assert refused.value.key == "chat.mcp"


def test_a_selection_is_checked_as_its_references_expand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`chat.sources = ["${SOURCE_NAME}"]` and an inline `chat.mcp` reference name what the
    variable holds: the files alone resolve (PR #162 Codex review), and a message's override
    narrows from the expanded names."""
    monkeypatch.setenv("SOURCE_NAME", "shop")
    monkeypatch.setenv("SERVER_NAME", "wiki")
    environ = {"SOURCE_NAME": "shop", "SERVER_NAME": "wiki"}
    text = SERVERS + '[chat]\nsources = ["${SOURCE_NAME}"]\nmcp = ["${SERVER_NAME}"]\n'
    config = config_of(write_config(tmp_path, text, ("shop", "other")), environ)
    settings = resolve(config, None)
    assert (settings.value("chat.sources"), settings.value("chat.mcp")) == (["shop"], ["wiki"])
    narrowed = resolve(config, None, overrides={"chat.sources": ["shop"], "chat.mcp": ["wiki"]})
    assert (narrowed.value("chat.sources"), narrowed.value("chat.mcp")) == (["shop"], ["wiki"])
    with pytest.raises(SettingsError) as refused:
        resolve(config, None, overrides={"chat.sources": ["other"]})
    assert refused.value.key == "chat.sources"


def test_the_text_and_hash_are_made_again_and_unchanged_without_a_store(tmp_path: Path) -> None:
    config = config_of(write_config(tmp_path, '[limits]\neffort = "low"\n'))
    alone = resolve(config, None).config
    assert (alone.text, alone.sha256) == (config.text, config.sha256)
    store = open_store(tmp_path / "s.sqlite", config)
    store.set(ORG, "limits.effort", "high", by=BY)
    stored = resolve(config, store).config
    assert 'effort = "high"' in stored.text and stored.sha256 != config.sha256
    assert load_effective_config([write_toml(tmp_path, stored.text)], {}, {}).text == stored.text


def write_toml(root: Path, text: str) -> Path:
    path = root / "written.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_opened_leaves_out_what_the_settings_close(tmp_path: Path) -> None:
    path = write_config(tmp_path, SERVERS + '[chat]\nsources = ["b"]\nmcp = ["wiki"]\n', "abc")
    config = opened(config_of(path))
    assert config.names("sources") == ["b"]
    assert sorted(config.value("mcp.servers") or {}) == ["wiki"]
    assert "a.duckdb" not in config.text and "mcp.example/acme" not in config.text
    unchanged = config_of(write_config(tmp_path / "all", SERVERS, "ab"))
    assert opened(unchanged) is unchanged


# --- Web runs: the file each is given -------------------------------------------------------------


class Started:
    """A `start_run` that starts a process reading its stdin until the test ends."""

    def __init__(self) -> None:
        self.args: list[list[str]] = []
        self.processes: list[subprocess.Popen[bytes]] = []

    def __call__(self, args: Sequence[str], cwd: Path) -> "subprocess.Popen[bytes]":
        self.args.append(list(args))
        process = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"], stdin=subprocess.PIPE
        )
        self.processes.append(process)
        return process

    def end_all(self) -> None:
        for process in self.processes:
            if process.stdin is not None and not process.stdin.closed:
                process.stdin.close()
            process.wait(timeout=30)


@pytest.fixture
def started() -> Iterator[Started]:
    runs = Started()
    yield runs
    for process in runs.processes:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=30)


def served_store(tmp_path: Path, text: str = "") -> tuple[Path, EffectiveConfig, Store]:
    runs = tmp_path / "runs"
    runs.mkdir()
    db = tmp_path / "data" / "settings.sqlite"
    db.parent.mkdir()
    config = config_of(write_config(tmp_path, f'[server]\ndb_path = "{db}"\nport = 8770\n\n{text}'))
    store = open_store(db, config)
    store.set(ORG, "limits.max_turns.query", 5, by=BY)
    return runs, config, store


def test_the_form_and_a_conversations_turn_get_the_stores_value_at_their_start(
    tmp_path: Path, started: Started
) -> None:
    runs, config, store = served_store(tmp_path)
    app = create_app(runs, config_sources(config), started, config=config, store=store)
    with TestClient(app) as client:
        assert client.post("/api/runs", json=FORM).status_code == 201
        started.end_all()
        # Changed between two runs: the next run has the new value, no restart.
        store.set(ORG, "limits.max_turns.query", 6, by=BY)
        conversation = client.post("/api/conversations", json={}).json()["id"]
        response = client.post(f"/api/conversations/{conversation}/messages", json={"text": "q"})
        assert response.status_code == 201, response.text
        started.end_all()
    first, second = (leaves_of(args) for args in started.args)
    assert first["limits.max_turns.query"] == 5
    assert second["limits.max_turns.query"] == 6
    for leaves in (first, second):
        assert "server.db_path" not in leaves
        # The file's other [server] keys are kept (written ones only, ticket 165).
        assert leaves["server.port"] == 8770


def test_a_steer_reaches_the_running_turn_after_the_settings_break(
    tmp_path: Path, started: Started
) -> None:
    """A steer goes into the turn as it was started (PR #162 Codex review): a stored value the
    policy now refuses does not refuse it; the next turn, which would run on that value, is
    refused (400). A steer asking for the network is still checked (409)."""
    runs, config, store = served_store(tmp_path, "[policy]\nmax_budget_usd = 2\n")
    runs_dir = RunsDir(runs)
    sources = config_sources(config)
    launcher = Launcher(runs_dir, sources, started, config, network=False, store=store)
    conversations = Conversations(runs_dir, launcher, sources)
    conversation = conversations.create()
    assert conversations.send(conversation, "q")["kind"] == "turn"
    store.set(ORG, "limits.max_budget_usd", 5.0, by=BY)
    assert conversations.send(conversation, "and by month")["kind"] == "steer"
    with pytest.raises(Refused) as online:
        conversations.send(conversation, "look it up", network=True)
    assert online.value.status == 409
    started.end_all()
    # A turn the store gave the network takes a steer asking for it.
    store.set(ORG, "limits.max_budget_usd", 1.0, by=BY)
    store.set(ORG, "sandbox.network", True, by=BY)
    assert conversations.send(conversation, "q", network=True)["kind"] == "turn"
    assert conversations.send(conversation, "look it up", network=True)["kind"] == "steer"
    store.set(ORG, "limits.max_budget_usd", 5.0, by=BY)
    started.end_all()
    with pytest.raises(Refused) as refused:
        conversations.send(conversation, "next")
    assert refused.value.status == 400 and "limits.max_budget_usd" in refused.value.detail
    assert len(started.args) == 2


class Platform:
    name = "slack"
    capabilities = Capabilities(edit=False, buttons=False, typing=False)
    limits = Limits(max_chars=500, edit_interval=1.0)

    def __init__(self) -> None:
        self.sent: list[Outgoing] = []

    async def start(self, on_message: OnMessage, on_press: OnPress) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def send(self, chat_id: str, thread_id: str | None, message: Outgoing) -> str:
        self.sent.append(message)
        return f"m{len(self.sent)}"

    async def edit(self, chat_id: str, message_id: str, message: Outgoing) -> None:
        pass

    async def typing(self, chat_id: str, thread_id: str | None) -> None:
        pass


def test_an_im_turn_gets_the_stores_value(tmp_path: Path, started: Started) -> None:
    runs, config, store = served_store(tmp_path)
    runs_dir = RunsDir(runs)
    sources = config_sources(config)
    launcher = Launcher(runs_dir, sources, started, config, store=store)
    conversations = Conversations(runs_dir, launcher, sources)
    platform = Platform()

    async def turn() -> None:
        adapter = Adapter(platform, conversations, runs_dir, ["U1"], lambda: 0.0)
        await adapter.start()
        await adapter.on_message(Incoming("slack", "C1", "1.0", "U1", False, True, "How many?"))

    asyncio.run(turn())
    assert platform.sent == []
    [args] = started.args
    assert leaves_of(args)["limits.max_turns.query"] == 5
    started.end_all()


def test_a_web_run_is_given_only_the_open_sources_and_refuses_a_closed_one(
    tmp_path: Path, started: Started
) -> None:
    runs, config, store = served_store(tmp_path)
    config = config_of(write_config(tmp_path, SERVERS, ("shop", "other")))
    store.set(ORG, "chat.sources", ["other"], by=BY)
    store.set(ORG, "chat.mcp", ["wiki"], by=BY)
    launcher = Launcher(RunsDir(runs), config_sources(config), started, config, store=store)
    with pytest.raises(Refused) as refused:
        launcher.submit("Count", "query", "shop")
    assert refused.value.status == 400 and "not open" in refused.value.detail
    assert started.args == [] and list(runs.iterdir()) == []
    launcher.submit("Count", "query", "other")
    leaves = leaves_of(started.args[0])
    assert {key.split(".")[1] for key in leaves if key.startswith("sources.")} == {"other"}
    assert {key.split(".")[2] for key in leaves if key.startswith("mcp.servers.")} == {"wiki"}
    started.end_all()


def test_a_stored_network_switch_reaches_web_runs(tmp_path: Path, started: Started) -> None:
    runs, config, store = served_store(tmp_path)
    launcher = Launcher(RunsDir(runs), config_sources(config), started, config, store=store)
    assert launcher.network_for(None, launcher.settings()) is True
    store.set(ORG, "sandbox.network", False, by=BY)
    assert launcher.network_for(None, launcher.settings()) is False
    with pytest.raises(Refused) as refused:
        launcher.network_for(True, launcher.settings())
    assert refused.value.status == 409
    launcher.submit("Count", "query", "shop")
    [args] = started.args
    assert "--network" not in args and leaves_of(args)["sandbox.network"] is False
    started.end_all()
    # On in the store over a file's off: on.
    file_off = config_of(write_config(tmp_path, "[sandbox]\nnetwork = false\n"))
    store.set(ORG, "sandbox.network", True, by=BY)
    on = Launcher(RunsDir(runs), config_sources(file_off), started, file_off, False, store)
    assert (
        on.network_for(None, on.settings()) is True and on.network_for(True, on.settings()) is True
    )
    # Never over `web --no-network` (the command line's) or a policy.
    cli_off = load_effective_config([write_config(tmp_path)], {}, {"sandbox.network": False})
    off = Launcher(RunsDir(runs), config_sources(cli_off), started, cli_off, False, store)
    assert off.settings().source("sandbox.network") == "cli"
    assert off.network_for(None, off.settings()) is False
    with pytest.raises(Refused) as refused:
        off.network_for(True, off.settings())
    assert refused.value.status == 409
    policy_off = config_of(write_config(tmp_path, "[policy]\nnetwork = false\n"))
    locked = Launcher(RunsDir(runs), config_sources(policy_off), started, policy_off, False, store)
    with pytest.raises(Refused) as refused:
        locked.settings()
    assert refused.value.status == 400 and "sandbox.network" in refused.value.detail


def test_a_messages_selection_only_narrows_what_its_scope_opens(tmp_path: Path) -> None:
    config = config_of(write_config(tmp_path, SERVERS, ("public", "private")))
    store = open_store(tmp_path / "s.sqlite", config)
    channel = "channel:slack:T1:C1"
    store.set(channel, "chat.sources", ["public"], by=BY)
    store.set(channel, "chat.mcp", ["acme"], by=BY)
    where = Where(channel=channel)
    for key, wider in (("chat.sources", ["private"]), ("chat.mcp", ["acme", "wiki"])):
        with pytest.raises(SettingsError) as refused:
            resolve(config, store, where, overrides={key: wider})
        assert refused.value.key == key
    narrowed = resolve(config, store, where, overrides={"chat.mcp": []})
    assert narrowed.value("chat.mcp") == [] and narrowed.source("chat.mcp") == "override"
    # Where nothing is chosen, all the deployment's are open to pick from.
    anything = resolve(config, store, Where(), overrides={"chat.sources": ["private"]})
    assert anything.value("chat.sources") == ["private"]


def test_run_checks_the_policy_on_the_settings_not_the_files_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file names a model the policy now disables; the org layer picks an allowed one."""
    db = tmp_path / "settings.sqlite"
    path = write_config(
        tmp_path,
        f'[server]\ndb_path = "{db}"\n\n[roles]\nmain = "deepseek-v4-pro"\n\n'
        '[policy]\ndisabled_models = ["deepseek-v4-pro"]\n',
    )
    seed = write_config(tmp_path / "seed")
    open_store(db, config_of(seed)).set(ORG, "roles.main", "deepseek-flash", by=BY)
    code, [run] = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 0
    assert run["config"].effective.value("roles.main") == "deepseek-flash"
    db.unlink()
    code, _ = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 2


def test_seeding_and_using_the_file_keep_a_value_the_environment_overrides(tmp_path: Path) -> None:
    path = write_config(tmp_path, '[roles]\nmain = "deepseek-v4-pro"\n')
    environ = {"DATA_AGENT_MODEL": "deepseek-flash"}
    config = config_of(path, environ)
    assert config.source("roles.main") == "env:DATA_AGENT_MODEL"
    store = open_store(tmp_path / "s.sqlite", config)
    assert store.get(ORG, "roles.main") == "deepseek-v4-pro"
    store.set(ORG, "roles.main", "model-x", by=BY)
    store.use_file(ORG, ["roles.main"], config, by=BY)
    assert store.get(ORG, "roles.main") == "deepseek-v4-pro"


def test_seeding_and_using_the_file_keep_a_value_the_environment_repeats(tmp_path: Path) -> None:
    """A file's `roles.main` the environment gives again, equal, is still the file's value."""
    path = write_config(tmp_path, '[roles]\nmain = "deepseek-flash"\n')
    config = config_of(path, {"DATA_AGENT_MODEL": "deepseek-flash"})
    assert config.overridden == {}
    store = open_store(tmp_path / "s.sqlite", config)
    assert store.get(ORG, "roles.main") == "deepseek-flash"
    store.set(ORG, "roles.main", "model-x", by=BY)
    store.use_file(ORG, ["roles.main"], config, by=BY)
    assert store.get(ORG, "roles.main") == "deepseek-flash"


def test_the_environments_endpoint_follows_the_main_model_the_settings_pick(
    tmp_path: Path,
) -> None:
    """`DATA_AGENT_BASE_URL` is the main model's endpoint (ticket 143): the main model the store
    or a message picks gets it, as a file's would."""
    environ = {"DATA_AGENT_BASE_URL": "https://proxy.example/anthropic"}
    config = config_of(write_config(tmp_path), environ)
    store = open_store(tmp_path / "s.sqlite", config)
    store.set(ORG, "roles.main", "deepseek-v4-pro", by=BY)
    for settings, model in (
        (resolve(config, store, environ=environ), "deepseek-v4-pro"),
        (
            resolve(config, None, overrides={"roles.main": "deepseek-v4-pro"}, environ=environ),
            "deepseek-v4-pro",
        ),
    ):
        key = f"models.{model}.base_url"
        assert settings.value("roles.main") == model
        assert settings.value(key) == "https://proxy.example/anthropic"
        assert settings.source(key) == "env:DATA_AGENT_BASE_URL"
        main = agent.ModelSettings.from_config(
            settings.config, environ | {"DATA_AGENT_API_KEY": "k"}
        )
        assert main.base_url == "https://proxy.example/anthropic"


def test_a_turn_checks_only_the_sources_its_settings_open(tmp_path: Path, started: Started) -> None:
    """A source `chat.sources` closes is not the turn's: its missing file refuses nothing."""
    runs, _, store = served_store(tmp_path)
    config = config_of(write_config(tmp_path, "", ("shop", "other")))
    (tmp_path / "other.duckdb").unlink()
    store.set(ORG, "chat.sources", ["shop"], by=BY)
    app = create_app(runs, config_sources(config), started, config=config, store=store)
    with TestClient(app) as client:
        conversation = client.post("/api/conversations", json={}).json()["id"]
        response = client.post(f"/api/conversations/{conversation}/messages", json={"text": "q"})
        assert response.status_code == 201, response.text
        started.end_all()


def test_a_stored_role_whose_variable_is_unset_is_refused_naming_it(tmp_path: Path) -> None:
    config = config_of(write_config(tmp_path))
    store = open_store(tmp_path / "s.sqlite", config, environ={"TEAM_MODEL": "deepseek-flash"})
    store.set(ORG, "roles.main", "${TEAM_MODEL}", by=BY)
    with pytest.raises(SettingsError) as refused:
        resolve(config, store, environ={})
    assert refused.value.key == "roles.main" and "TEAM_MODEL" in str(refused.value)


def test_a_stored_value_outside_the_policy_refuses_the_run(
    tmp_path: Path, started: Started
) -> None:
    runs, _, store = served_store(tmp_path)
    config = config_of(write_config(tmp_path, "[policy]\nmax_budget_usd = 2.0\n"))
    store.set(ORG, "limits.max_budget_usd", 5.0, by=BY)
    launcher = Launcher(RunsDir(runs), config_sources(config), started, config, store=store)
    with pytest.raises(Refused) as refused:
        launcher.submit("Count", "query", "shop")
    assert refused.value.status == 400 and "limits.max_budget_usd" in refused.value.detail
    assert started.args == []


# --- data-agent run -------------------------------------------------------------------------------


def cli_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *args: str
) -> tuple[int | str | None, list[dict[str, Any]]]:
    """`data-agent run` with the run itself replaced: its exit code, and what each run got (the
    task, the run config, the data server's config file as read then, the external servers)."""
    seen: list[dict[str, Any]] = []

    async def fake_run(task: Task, config: RunConfig, *_: Any, **kwargs: Any) -> Outcome:
        server_file = Path(config.server_config or "")
        seen.append(
            {
                "task": task,
                "config": config,
                "server": tomllib.loads(server_file.read_text()) if server_file.is_file() else {},
                "external": kwargs.get("external_mcp"),
            }
        )
        return Outcome("", True, False, [], tmp_path / "events.jsonl")

    monkeypatch.setattr(cli, "run", fake_run)
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    with pytest.raises(SystemExit) as exited:
        cli.main(
            [
                *("run", "--task", "q", "--type", "query", "--workspace", str(workspace)),
                *("--events-dir", str(tmp_path / "events"), "--sandbox", "local", *args),
            ]
        )
    return exited.value.code, seen


def test_run_uses_the_org_layer_when_its_store_is_there_and_the_file_alone_when_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "settings.sqlite"
    path = write_config(tmp_path, f'[server]\ndb_path = "{db}"\n\n[limits.max_turns]\nquery = 40\n')
    code, [missing] = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 0 and not db.exists()
    assert missing["config"].max_turns["query"] == 40

    store = open_store(db, config_of(path))
    store.set(ORG, "limits.max_turns.query", 7, by=BY)
    store.set("channel:slack:T1:C1", "limits.max_turns.query", 3, by=BY)
    code, [stored] = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 0
    assert stored["config"].max_turns["query"] == 7
    assert stored["config"].effective.source("limits.max_turns.query") == "org"


def test_run_is_given_only_what_the_settings_open_and_their_instructions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "settings.sqlite"
    path = write_config(tmp_path, f'[server]\ndb_path = "{db}"\n\n{SERVERS}', ("a", "b", "c"))
    store = open_store(db, config_of(path))
    store.set(ORG, "chat.sources", ["a", "c"], by=BY)
    store.set(ORG, "chat.mcp", ["acme"], by=BY)
    store.set(ORG, "instructions.text", "ORG-SAYS-HELLO", by=BY)
    code, [run] = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 0
    task: Task = run["task"]
    assert [source.name for source in task.databases] == ["a", "c"]
    # The data server's file, the dictionaries (built per database) and the prompt follow.
    assert sorted(run["server"]["sources"]) == ["a", "c"]
    assert "b.duckdb" not in str(run["server"])
    assert [server.name for server in run["external"].servers] == ["acme"]
    assert "ORG-SAYS-HELLO" in agent.context_prompt(task, run["config"], docker=False)

    code, _ = cli_run(tmp_path, monkeypatch, "--config", str(path), "--data-source-name", "b")
    assert code == 2


def test_run_opens_only_the_chosen_servers_of_an_mcp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    servers = tmp_path / "mcp.json"
    entries = {
        name: {"type": "http", "url": f"https://mcp.example/{name}", "allowedTools": ["*"]}
        for name in ("acme", "wiki")
    }
    servers.write_text(json.dumps({"mcpServers": entries}))
    path = write_config(tmp_path, f'[mcp]\nfile = "{servers}"\n\n[chat]\nmcp = ["wiki"]\n')
    code, [run] = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 0
    assert [server.name for server in run["external"].servers] == ["wiki"]
    path.write_text(path.read_text().replace('mcp = ["wiki"]', 'mcp = ["nope"]'))
    code, _ = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 2


def test_run_mounts_only_the_claude_code_servers_chat_mcp_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With `[mcp].claude_code_config` (ticket 147) `chat.mcp` closes the user's Claude Code
    servers too: a closed one is not mounted, even when the table that narrows it is left out of
    the config (`opened`); an open one keeps its narrowing; naming one is no unknown server."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "notes": {"type": "http", "url": "https://n.example"},
                    "gh": {"command": "gh-mcp"},
                }
            }
        )
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    path = write_config(
        tmp_path,
        '[mcp]\nclaude_code_config = true\n\n[mcp.servers.gh]\nallowedTools = ["issues"]\n\n'
        '[mcp.servers.notes]\nallowedTools = ["read"]\n\n[chat]\nmcp = ["gh"]\n',
    )
    code, [run] = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 0
    [gh] = run["external"].claude_code
    assert (gh.name, gh.allowed_tools) == ("gh", ("issues",))
    # The CLI loads the whole file unless strict (CLI 2.1.330, ticket 158 return round 2), so the
    # closed `notes` would start with its tools; strict, only the servers passed explicitly do.
    assert session_options(run).strict_mcp_config is True
    path.write_text(path.read_text().replace('mcp = ["gh"]', 'mcp = ["nope"]'))
    code, _ = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 2


def session_options(run: dict[str, Any]) -> Any:
    """The session options `run` (one of `cli_run`'s) builds with its external servers."""
    settings = agent.ModelSettings.from_env({"DATA_AGENT_API_KEY": "k"})
    return agent.build_options(
        run["task"],
        run["config"],
        settings,
        [],
        lambda *_, **__: None,
        external_mcp=run["external"],
    )


def claude_code_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    servers = {"notes": {"type": "http", "url": "https://n.example"}, "gh": {"command": "gh-mcp"}}
    (home / ".claude.json").write_text(json.dumps({"mcpServers": servers}))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)


def test_a_claude_code_server_a_table_allows_nothing_is_not_started_either(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A table allowing no tool leaves the server unmounted (ticket 147); strict, the CLI does
    not start it from the user's file either."""
    claude_code_home(tmp_path, monkeypatch)
    path = write_config(
        tmp_path, "[mcp]\nclaude_code_config = true\n\n[mcp.servers.notes]\nallowedTools = []\n"
    )
    code, [run] = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 0
    assert [server.name for server in run["external"].claude_code] == ["gh"]
    assert session_options(run).strict_mcp_config is True


def test_with_every_claude_code_server_mounted_strict_stays_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 147's rule where nothing is closed: the CLI's own load adds no server."""
    claude_code_home(tmp_path, monkeypatch)
    path = write_config(
        tmp_path, '[mcp]\nclaude_code_config = true\n\n[chat]\nmcp = ["gh", "notes"]\n'
    )
    code, [run] = cli_run(tmp_path, monkeypatch, "--config", str(path))
    assert code == 0
    assert sorted(server.name for server in run["external"].claude_code) == ["gh", "notes"]
    assert session_options(run).strict_mcp_config is False


# --- config show ----------------------------------------------------------------------------------


def test_config_show_flags_where_the_files_and_the_org_layer_disagree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "settings.sqlite"
    path = write_config(tmp_path, f'[server]\ndb_path = "{db}"\n\n[limits]\neffort = "low"\n')
    open_store(db, config_of(path)).set(ORG, "limits.effort", "high", by=BY)
    cli.main(["config", "show", "--config", str(path)])
    out = capsys.readouterr().out
    assert 'limits.effort = "high"  # org\n' in out
    assert '#   limits.effort: the files give "low", the store "high"' in out


def test_config_show_of_a_scope_needs_a_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_config(tmp_path)
    with pytest.raises(SystemExit) as exited:
        cli.main(["config", "show", "--config", str(path), "--channel", "channel:slack:T1:C1"])
    assert exited.value.code == 2
    assert "settings store" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["config", "show", "--config", str(path), "--channel", "workspace:slack:T1"])


def test_a_stored_model_must_be_one_the_deployment_registers(tmp_path: Path) -> None:
    config = config_of(write_config(tmp_path))
    store = open_store(tmp_path / "s.sqlite", config)
    store.set(ORG, "roles.main", "model-nobody-registered", by=BY)
    with pytest.raises(SettingsError) as refused:
        resolve(config, store)
    assert refused.value.key == "roles.main" and "no model" in str(refused.value)
    registered = config_of(
        write_config(
            tmp_path, '[models.model-nobody-registered]\nbase_url = "https://models.example/v1"\n'
        )
    )
    assert resolve(registered, store).value("roles.main") == "model-nobody-registered"


def test_web_starts_with_a_stored_value_the_policy_refuses_and_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import uvicorn

    runs = tmp_path / "runs"
    runs.mkdir()
    config = write_config(tmp_path, "[policy]\nmax_budget_usd = 2.0\n")
    open_store(runs / "settings.sqlite", config_of(config)).set(
        ORG, "limits.max_budget_usd", 5.0, by=BY
    )
    served: list[Any] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **_: served.append(app))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    cli.main(["web", "--runs-dir", str(runs), "--config", str(config)])
    assert len(served) == 1
    err = capsys.readouterr().err
    assert "warning: settings store" in err and "limits.max_budget_usd" in err
    with TestClient(served[0]) as client:
        response = client.post("/api/runs", json=FORM)
    assert response.status_code == 400 and "limits.max_budget_usd" in response.text
