"""Settings in the IM adapter (settings ticket 161; data_agent.im.adapter, data_agent.im.config,
data_agent.im.service), past what tests/acceptance/test_settings_im.py holds: the override words
and how they are told apart from the question, the refusals the run would otherwise make (an
effort the model lacks, a model the environment fixes), the private message that cannot be sent,
the announcements (a secret only as changed, each platform and workspace its own), `/new` and a
button press with the thread's settings, the run's link past the platform's limit, the thread map
of several Slack workspaces, and `[im.slack.workspaces.<name>]`. A platform and conversations in
memory; no process, no network."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from data_agent.config import EffectiveConfig, load_effective_config
from data_agent.im import service
from data_agent.im.adapter import (
    ANSWER_VALUE,
    IM_DIR,
    THREADS_FILE,
    Adapter,
    announcement,
    parse_overrides,
)
from data_agent.im.config import ImConfigError, PlatformConfig, load_section, run_env
from data_agent.im.platform import (
    Capabilities,
    Incoming,
    Limits,
    OnMessage,
    OnPress,
    Outgoing,
    Press,
)
from data_agent.settings.store import Change, Store, open_store
from data_agent.web.launcher import Refused
from data_agent.web.runs import RunsDir

PUBLIC_URL = "https://data-agent.example"
TEAM = "T0ACME001"
SALES = "C0SALES01"
ALICE = "U0ALICE01"
CHANNEL = f"channel:slack:{TEAM}:{SALES}"


class Platform:
    """A platform in memory with `send_private`; `unreachable` users make it raise."""

    def __init__(
        self, name: str = "slack", workspace_id: str | None = None, max_chars: int = 3000
    ) -> None:
        self.name = name
        self.workspace_id = workspace_id
        self.capabilities = Capabilities(edit=False, buttons=True, typing=False)
        self.limits = Limits(max_chars=max_chars, edit_interval=1.0)
        self.sent: list[tuple[str, str | None, str]] = []
        self.private: list[tuple[str, str]] = []
        self.unreachable: set[str] = set()
        self.on_message: OnMessage | None = None
        self.on_press: OnPress | None = None

    async def start(self, on_message: OnMessage, on_press: OnPress) -> None:
        self.on_message, self.on_press = on_message, on_press

    async def stop(self) -> None:
        pass

    async def send(self, chat_id: str, thread_id: str | None, message: Outgoing) -> str:
        self.sent.append((chat_id, thread_id, message.text))
        return f"m{len(self.sent)}"

    async def send_private(
        self, chat_id: str, thread_id: str | None, user_id: str, message: Outgoing
    ) -> str:
        if user_id in self.unreachable:
            raise PermissionError("never wrote to the bot")
        self.private.append((user_id, message.text))
        return f"p{len(self.private)}"

    async def edit(self, chat_id: str, message_id: str, message: Outgoing) -> None:
        pass

    async def typing(self, chat_id: str, thread_id: str | None) -> None:
        pass

    def texts(self) -> list[str]:
        return [text for _, _, text in self.sent]


class Conversations:
    """Each `send` starts a turn (its run directory made), its keyword arguments recorded."""

    def __init__(self, runs: RunsDir) -> None:
        self.runs = runs
        self.created: list[str] = []
        self.sent: list[tuple[str, str, dict[str, Any]]] = []

    def create(self) -> str:
        self.created.append(f"conv{len(self.created) + 1}")
        return self.created[-1]

    def send(self, conversation: str, text: str, **kwargs: Any) -> dict[str, Any]:
        self.sent.append((conversation, text, kwargs))
        run_id = f"20261128T0900{len(self.sent):02d}Z-run{len(self.sent):02d}"
        (self.runs.path / run_id).mkdir()
        record = {"id": run_id, "task": text, "status": "running", "started_at": None}
        self.runs.write_record(run_id, record)
        return {"kind": "turn", "turn": 1, "run_id": run_id}

    def cancel(self, conversation: str) -> dict[str, Any]:
        raise Refused(409, "nothing runs")


def config_of(
    tmp_path: Path, text: str = "", environ: dict[str, str] | None = None
) -> EffectiveConfig:
    path = tmp_path / "config.toml"
    path.write_text(f'[server]\npublic_url = "{PUBLIC_URL}"\n\n' + text, encoding="utf-8")
    return load_effective_config([path], environ or {}, {})


def message(
    text: str,
    *,
    thread: str | None = "T1",
    mentioned: bool = True,
    direct: bool = False,
    chat: str = SALES,
    platform: str = "slack",
    workspace_id: str | None = TEAM,
    new: bool = False,
) -> Incoming:
    return Incoming(
        platform,
        chat,
        thread,
        ALICE,
        direct=direct,
        mentioned=mentioned,
        text=text,
        new_conversation=new,
        workspace_id=workspace_id,
    )


async def bot(
    tmp_path: Path,
    platform: Platform | None = None,
    config: EffectiveConfig | None = None,
    store: Store | None = None,
) -> tuple[Adapter, Platform, Conversations]:
    runs = RunsDir(tmp_path)
    platform = platform or Platform()
    conversations = Conversations(runs)
    if config is None:
        config = config_of(tmp_path)
    if store is None:
        store = open_store(tmp_path / "settings.sqlite", config)
    adapter = Adapter(platform, conversations, runs, {ALICE}, store=store, config=config)
    await adapter.start()
    return adapter, platform, conversations


async def deliver(platform: Platform, incoming: Incoming) -> None:
    assert platform.on_message is not None
    await platform.on_message(incoming)


# --- The override words (contract 4) -------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "asked", "question"),
    [
        ("How many orders?", {}, "How many orders?"),
        (
            "model=deepseek-v4-pro effort=high How many orders?",
            {"roles.main": "deepseek-v4-pro", "limits.effort": "high"},
            "How many orders?",
        ),
        (
            "mcp=acme,wiki source=shop q",
            {"chat.mcp": ["acme", "wiki"], "chat.sources": ["shop"]},
            "q",
        ),
        ("effort=default model=DEFAULT", {"limits.effort": None, "roles.main": None}, ""),
        # The last of one key holds.
        ("effort=low effort=high q", {"limits.effort": "high"}, "q"),
        # Only at the start, and only these keys: the rest is the question as written.
        ("How many with model=x?", {}, "How many with model=x?"),
        ("tone=formal model=x q", {}, "tone=formal model=x q"),
        ("model= q", {}, "model= q"),
        ("model=x,y\nline two", {"roles.main": "x,y"}, "line two"),
    ],
)
def test_overrides_are_the_words_at_the_start(
    text: str, asked: dict[str, Any], question: str
) -> None:
    assert parse_overrides(text) == (asked, question)


# --- What the run would refuse, refused before it starts -----------------------------------------


async def test_an_effort_the_main_model_lacks_is_refused_and_kept_out(tmp_path: Path) -> None:
    _, platform, conversations = await bot(tmp_path)
    await deliver(platform, message("effort=extreme How many orders?"))
    assert conversations.sent == []
    [reply] = platform.texts()
    assert reply.startswith("Not allowed:") and "extreme" in reply
    await deliver(platform, message("How many orders?"))
    assert "limits.effort" not in conversations.sent[-1][2]["overrides"]


async def test_a_model_the_environment_fixes_is_refused(tmp_path: Path) -> None:
    config = config_of(tmp_path, environ={"DATA_AGENT_MODEL": "deepseek-flash"})
    _, platform, conversations = await bot(tmp_path, config=config)
    await deliver(platform, message("model=deepseek-v4-pro q"))
    assert conversations.sent == []
    assert "DATA_AGENT_MODEL" in platform.texts()[-1]
    # The effort is the thread's to change still.
    await deliver(platform, message("effort=high q"))
    assert conversations.sent[-1][2]["overrides"] == {"limits.effort": "high"}


@pytest.mark.parametrize("word", ["source", "model", "mcp", "effort"])
async def test_an_override_holding_a_reference_is_refused_unexpanded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, word: str
) -> None:
    secret = "session-" + "Zq8r" + "-made-up"
    monkeypatch.setenv("DATA_AGENT_SESSION_KEY", secret)
    _, platform, conversations = await bot(tmp_path)
    await deliver(platform, message(f"{word}=${{DATA_AGENT_SESSION_KEY}} q"))
    assert conversations.sent == []
    [reply] = platform.texts()
    assert reply.startswith("Not allowed:")
    assert secret not in reply


async def test_new_without_a_workspace_keeps_the_thread_s_scope(tmp_path: Path) -> None:
    """Discord's `/new` came without the server's id before ticket 161's review."""
    _, platform, conversations = await bot(tmp_path)
    await deliver(platform, message("q"))
    await deliver(platform, message("", new=True, workspace_id=None))
    await deliver(platform, message("q", mentioned=False))
    assert conversations.sent[-1][2]["where"].channel == CHANNEL


# --- !configure ----------------------------------------------------------------------------------


async def test_configure_without_a_private_way_says_so_without_the_link(tmp_path: Path) -> None:
    platform = Platform("telegram")
    platform.unreachable.add(ALICE)
    _, platform, conversations = await bot(tmp_path, platform)
    await deliver(
        platform,
        message("/configure", thread=None, chat="-100777", platform="telegram", workspace_id="7"),
    )
    [(chat, thread, text)] = platform.sent
    assert (chat, thread) == ("-100777", None)
    assert "privately" in text and PUBLIC_URL not in text
    assert conversations.created == []


async def test_configure_in_a_direct_chat_links_the_person_s_own_settings(tmp_path: Path) -> None:
    _, platform, _ = await bot(tmp_path)
    await deliver(platform, message("!configure", chat="D0ALICE", thread=None, direct=True))
    [(person, text)] = platform.private
    assert person == ALICE
    assert text.endswith(f"{PUBLIC_URL}/settings?scope=user%3Aslack%3A{ALICE}")
    assert platform.sent == []


# --- Announcements -------------------------------------------------------------------------------


def test_a_secret_s_announcement_says_only_that_it_changed() -> None:
    at = datetime(2026, 11, 28, tzinfo=UTC)
    secret = Change(
        "slack:U0BOB0002", at, CHANNEL, "mcp.servers.acme.headers.Authorization", None, None, True
    )
    text = announcement(secret, "slack")
    assert text == "U0BOB0002 changed this channel's `mcp.servers.acme.headers.Authorization`."
    plain = Change("config:files", at, CHANNEL, "limits.effort", "low", "high", False)
    assert announcement(plain, "slack") == (
        'config:files changed this channel\'s `limits.effort` from "low" to "high".'
    )
    long = Change("slack:U1", at, CHANNEL, "instructions.text", None, "x" * 500, False)
    assert len(announcement(long, "slack")) < 300


async def test_each_bot_announces_its_own_platform_s_and_workspace_s_channels(
    tmp_path: Path,
) -> None:
    config = config_of(tmp_path)
    store = open_store(tmp_path / "settings.sqlite", config)
    acme = Platform("slack", workspace_id=TEAM)
    globex = Platform("slack", workspace_id="T0GLOBEX2")
    telegram = Platform("telegram")
    bots = [
        (await bot(tmp_path, platform, config, store))[0] for platform in (acme, globex, telegram)
    ]
    store.set(CHANNEL, "limits.effort", "high", by="slack:U0BOB0002")
    store.set("channel:slack:T0GLOBEX2:C0OTHER", "limits.effort", "low", by="slack:U0BOB0002")
    store.set("channel:telegram:7:-100777", "instructions.text", "Hi", by="telegram:42")
    for adapter in bots:
        await adapter.poll()
    assert [(chat, text.split()[0]) for chat, _, text in acme.sent] == [(SALES, "U0BOB0002")]
    assert [chat for chat, _, _ in globex.sent] == ["C0OTHER"]
    assert [chat for chat, _, _ in telegram.sent] == ["-100777"]


# --- A thread's settings across its turns --------------------------------------------------------


async def test_new_starts_the_thread_s_settings_over(tmp_path: Path) -> None:
    config = config_of(tmp_path)
    store = open_store(tmp_path / "settings.sqlite", config)
    store.set(CHANNEL, "instructions.text", "OLD", by="slack:U1")
    _, platform, conversations = await bot(tmp_path, config=config, store=store)
    await deliver(platform, message("effort=high q"))
    first = conversations.sent[-1][2]
    assert first["overrides"] == {"limits.effort": "high"}
    store.set(CHANNEL, "instructions.text", "NEW", by="slack:U1")
    await deliver(platform, message("q", new=True, mentioned=False))
    again = conversations.sent[-1][2]
    assert again["overrides"] == {}
    pinned = {tuple(parts): value for parts, value, _ in again["pinned"].entries}
    assert pinned[("instructions", "text")] == "NEW"
    assert conversations.created == ["conv1", "conv2"]


async def test_a_thread_begun_with_overrides_only_pins_its_instructions_then(
    tmp_path: Path,
) -> None:
    config = config_of(tmp_path)
    store = open_store(tmp_path / "settings.sqlite", config)
    store.set(CHANNEL, "instructions.text", "OLD", by="slack:U1")
    _, platform, conversations = await bot(tmp_path, config=config, store=store)
    await deliver(platform, message("effort=high"))
    store.set(CHANNEL, "instructions.text", "NEW", by="slack:U1")
    await deliver(platform, message("q", mentioned=False))
    pinned = conversations.sent[-1][2]["pinned"]
    assert {tuple(p): v for p, v, _ in pinned.entries}[("instructions", "text")] == "OLD"


async def test_a_restarted_bot_keeps_the_thread_s_overrides(tmp_path: Path) -> None:
    config = config_of(tmp_path)
    store = open_store(tmp_path / "settings.sqlite", config)
    _, platform, _ = await bot(tmp_path, config=config, store=store)
    await deliver(platform, message("effort=high"))
    # Another adapter on the same runs directory and store: a restart.
    _, platform, conversations = await bot(tmp_path, config=config, store=store)
    await deliver(platform, message("q", mentioned=False))
    assert conversations.sent[-1][2]["overrides"] == {"limits.effort": "high"}


async def test_a_pressed_answer_starts_its_turn_with_the_thread_s_settings(tmp_path: Path) -> None:
    adapter, platform, conversations = await bot(tmp_path)
    await deliver(platform, message("effort=high q"))
    run_id = conversations.sent[-1][0]
    from data_agent.im.adapter import Question

    adapter.questions[(SALES, "m9")] = Question(run_id, "T1", ("Last month", "This year"), "When?")
    assert platform.on_press is not None
    await platform.on_press(
        Press("slack", SALES, "T1", ALICE, direct=False, message_id="m9", value=ANSWER_VALUE + "2")
    )
    text, kwargs = conversations.sent[-1][1:]
    assert text == "This year"
    assert kwargs["overrides"] == {"limits.effort": "high"}
    assert kwargs["where"].channel == CHANNEL


async def test_the_run_s_link_past_the_platform_s_limit_is_a_message_of_its_own(
    tmp_path: Path,
) -> None:
    adapter, platform, conversations = await bot(tmp_path, Platform(max_chars=60))
    await deliver(platform, message("q"))
    [summary] = conversations.runs.summaries()
    run_id = str(summary["id"])
    events = [
        {"type": "answer", "text": "a" * 55},
        {"type": "result", "subtype": "success", "is_error": False},
    ]
    path = conversations.runs.path / run_id / f"{run_id}.jsonl"
    path.write_text("".join(json.dumps({"seq": i, **e}) + "\n" for i, e in enumerate(events)))
    await adapter.poll()
    assert platform.texts()[-2:] == ["a" * 55, f"Open in the web UI: {PUBLIC_URL}/runs/{run_id}"]


# --- The thread map of several Slack workspaces --------------------------------------------------


async def test_two_workspaces_bots_keep_each_other_s_threads(tmp_path: Path) -> None:
    config = config_of(tmp_path)
    store = open_store(tmp_path / "settings.sqlite", config)
    acme, globex = Platform("slack", TEAM), Platform("slack", "T0GLOBEX2")
    await bot(tmp_path, acme, config, store)
    await bot(tmp_path, globex, config, store)
    await deliver(acme, message("q"))
    await deliver(globex, message("q", chat="C0OTHER", workspace_id="T0GLOBEX2"))
    data = json.loads((tmp_path / IM_DIR / THREADS_FILE).read_text(encoding="utf-8"))
    assert sorted((e["chat_id"], e["workspace_id"]) for e in data["threads"]) == [
        ("C0OTHER", "T0GLOBEX2"),
        (SALES, TEAM),
    ]
    again, _, _ = await bot(tmp_path, Platform("slack", TEAM), config, store)
    assert list(again.threads) == [("slack", SALES, "T1")]


# --- [im.slack.workspaces.<name>] ----------------------------------------------------------------

ENV = {
    "DATA_AGENT_SLACK_ACME_BOT": "acme-bot-made-up",
    "DATA_AGENT_SLACK_ACME_APP": "acme-app-made-up",
    "DATA_AGENT_SLACK_GLOBEX_BOT": "globex-bot-made-up",
    "DATA_AGENT_SLACK_GLOBEX_APP": "globex-app-made-up",
}


def workspaces(**extra: Any) -> dict[str, Any]:
    acme = {
        "team_id": TEAM,
        "bot_token_env": "DATA_AGENT_SLACK_ACME_BOT",
        "app_token_env": "DATA_AGENT_SLACK_ACME_APP",
    }
    globex = {
        "team_id": "T0GLOBEX2",
        "bot_token_env": "DATA_AGENT_SLACK_GLOBEX_BOT",
        "app_token_env": "DATA_AGENT_SLACK_GLOBEX_APP",
    }
    slack = {"allowed_users": [ALICE], "workspaces": {"acme": acme, "globex": globex}}
    slack |= extra
    return {"slack": slack}


def test_each_slack_workspace_is_a_bot_of_its_own() -> None:
    [slack] = load_section(workspaces(), ENV).values()
    bots = slack.bots()
    assert [bot.workspace_id for bot in bots] == [TEAM, "T0GLOBEX2"]
    assert bots[1].tokens["app_token_env"] == "globex-app-made-up"
    assert all(bot.allowed_users == {ALICE} for bot in bots)
    # No run gets any workspace's token.
    assert run_env({**ENV, "HOME": "/h"}, [slack]) == {"HOME": "/h"}
    assert "made-up" not in repr(slack)


@pytest.mark.parametrize(
    ("change", "named"),
    [
        (lambda s: s["workspaces"]["globex"].pop("team_id"), "team_id"),
        (lambda s: s["workspaces"]["globex"].update(team_id=TEAM), TEAM),
        (lambda s: s.update(bot_token_env="DATA_AGENT_SLACK_BOT"), "bot_token_env"),
        (
            lambda s: s["workspaces"]["globex"].update(app_token_env="DATA_AGENT_API_KEY"),
            "DATA_AGENT_SLACK_",
        ),
        (lambda s: s["workspaces"]["globex"].update(colour="red"), "colour"),
        (lambda s: s.update(workspaces={}), "workspaces"),
    ],
)
def test_a_wrong_workspace_is_refused_naming_it(change: Any, named: str) -> None:
    section = workspaces()
    change(section["slack"])
    with pytest.raises(ImConfigError) as raised:
        load_section(section, ENV)
    assert named in str(raised.value)
    assert "made-up" not in str(raised.value)


def test_a_workspace_s_variable_not_set_is_named() -> None:
    environ = {k: v for k, v in ENV.items() if k != "DATA_AGENT_SLACK_GLOBEX_APP"}
    with pytest.raises(ImConfigError, match=r"workspaces\.globex\].*DATA_AGENT_SLACK_GLOBEX_APP"):
        load_section(workspaces(), environ)


def test_the_config_takes_the_workspaces_tables(tmp_path: Path) -> None:
    text = (
        f'[im.slack]\nallowed_users = ["{ALICE}"]\n\n'
        f'[im.slack.workspaces.acme]\nteam_id = "{TEAM}"\n'
        'bot_token_env = "DATA_AGENT_SLACK_ACME_BOT"\napp_token_env = "DATA_AGENT_SLACK_ACME_APP"\n'
    )
    config = config_of(tmp_path, text)
    assert config.value("im.slack.workspaces.acme.team_id") == TEAM


def test_service_starts_a_bot_per_workspace_with_the_launcher_s_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from data_agent.web.app import create_app

    config = config_of(tmp_path)
    store = open_store(tmp_path / "settings.sqlite", config)
    app = create_app(tmp_path, [], lambda *_: None, config=config, store=store)  # pyright: ignore[reportArgumentType]
    made: list[PlatformConfig] = []

    def make_platform(bot: PlatformConfig) -> Platform:
        made.append(bot)
        return Platform("slack", bot.workspace_id)

    monkeypatch.setattr(service, "make_platform", make_platform)
    service.start(app, load_section(workspaces(), ENV))
    assert [bot.workspace_id for bot in made] == [TEAM, "T0GLOBEX2"]
    adapters = [bot.adapter for bot in app.state.services]
    assert all(a.store is store and a.config is config for a in adapters)
    assert [a.workspace_id for a in adapters] == [TEAM, "T0GLOBEX2"]
