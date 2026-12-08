"""The common part of the IM entry (.scratch/im/spec.md "会话映射", "澄清、进度、取消", "权限",
"出错"; contract items 2, 3 and 9 of ticket 130): one `Adapter` per platform.

It drives the chat backend only through `Conversations.create`, `send` and `cancel`, and reads a
turn's progress from its event file through `RunsDir`, as the web UI does. It writes no event and
no `conversation.json`; its own state is the thread map. Nothing it logs, writes or sends carries
a token: it is never given one (`config.PlatformConfig` goes to the platform implementation).

The adapter never sleeps and starts no task of its own: a handler (`on_message`, `on_press`)
returns once every call it makes is done, and `poll` makes one pass over the turns it follows.
`run` is the loop that calls `poll` every `POLL_SECONDS`; the clock it is given (seconds, only
ever read) times the edits.

Conversations (contract item 3):

- The key is platform + chat id + thread id. A message under a key with no conversation yet
  calls `create()` once, then `send()` with that id; under a key with one, only `send()`.
- The map is `<runs-dir>/im/threads.json` (`IM_DIR`, `THREADS_FILE`), replaced whole on every
  change and read back when an adapter starts, so a restart keeps it. It is no `*.jsonl` file,
  so `RunsDir` lists no run for `im/`. Each entry is a key and its conversation; a thread the
  bot is in whose conversation `/new` dropped stays, its conversation null. (A map written
  before ticket 137 has no such entry: each of its thread keys is a thread the bot is in.)
- `Incoming.new_conversation` (`/new`) drops the key's conversation; the next message, or the
  command's own text when not blank, starts another. In a thread the bot stays in the thread,
  as Hermes's thread participation outlives a reset: the next message needs no mention.

Who gets an answer:

- A direct message, always. In a channel or group: a message that mentions the bot, or any
  message in a thread the bot is in (a key whose thread id is not None that has had a
  conversation, `Adapter.joined`). A group without threads (Telegram) needs the mention every
  time; otherwise the bot would answer every message of the group after its first.
- Only the users of the allowed list (`allowed_users`) make the bot do anything: a turn, a steer,
  `stop`, `/new`, a button press. Anyone else, in a direct chat, gets one reply that gives their
  user id, and nothing else happens; in a channel or group, nothing at all (no reply, no call).

A turn:

- `send()` answering `{"kind": "turn", ...}`: on a platform that edits, a status message goes
  into the thread (with a Stop button, when the platform has buttons) and is edited as the turn's
  events come (`progress.status_text`), at most once per `Limits.edit_interval`. When the turn
  ends, its status shows how it ended, with duration and cost, and the Stop button is gone. Not
  fixed: whether that last edit waits out the interval.
- `{"kind": "steer", ...}`: no new status message; the running turn's carries on. Not fixed:
  whether the bot acknowledges the steer.
- A `clarification` event: one message with the question and its options numbered (`1. ...`
  on a line each); with buttons, one per option showing only its number. Pressing button k is
  `send()` of option k's text; a typed reply in the thread is `send()` of what was typed.
- The answer (`answer.text`): sent after the turn ends, as `format.format_answer` splits it.
- A turn that ended without an answer:
  - after a clarification (`result` is `success`, no `answer`): the status shows it waits for
    the answer, and nothing more is sent;
  - a failed `result` (the model call failed, the budget or the turn limit ran out, or another
    error): one reply saying which, taken from `result` (`terminal_reason`, `subtype`,
    `api_error`), with the run's id, where the web UI shows it;
  - no `result`, and `RunsDir.ended` (the record says `cancelled` or `failure`): one reply
    saying it was stopped, or that it failed, with the run's id.
- Without edits there is no status message: the clarification, the answer or the failure reply
  only.

Stopping:

- The Stop button, or a message whose text is `stop` (`STOP`: after taking out the mention and
  the surrounding blanks, in any case; "stop the query" is an ordinary message), calls
  `cancel()` of the key's conversation and never `send()`. With no turn running (`cancel()`
  refused, or no conversation under the key) the bot replies that nothing is running.

Refusals: `send()` refused (`Refused`: 409 while another run goes, one run at a time across the
web UI and every conversation; 400 when no data source is configured, `--im` without
`--data-sources`): one reply in the thread with the refusal's `detail`. A conversation just
created for it stays mapped, so the next message in the thread goes to it and no empty
conversation is left for each try.

The bot writes in English, as the web UI does.

Settings (settings ticket 161; .scratch/settings/spec.md "IM", "临时覆盖"; contracts 3, 4, 7, 8
and 9 of ticket 157), only with the server's effective config (`config`) and, for what is
stored, the settings store (`store`); without them the adapter is as above:

- Scope (S2, S5, S6): a channel's message is in `channel:<platform>:<workspace>:<chat>` (its
  workspace the message's `workspace_id`, else the platform's), a direct chat's in its
  workspace and `user:<platform>:<user>`. Each turn is started with its scope (`Where`), so the
  run's config is that scope's settings (`Conversations.send`, `Launcher.settings`).
- `chat.require_mention = false` on a channel: any message there starts a turn, as a mention
  would; unset (or true), the rule above.
- `!configure` (Slack, the bot mentioned) and `/configure` (Telegram, Discord): the settings
  page of the message's scope, `<[server].public_url>/settings?scope=<scope id>`, sent to the
  person only (`send_private`), nothing in the chat. When the platform cannot write to them
  privately: one reply in the chat saying to message the bot privately first, without the link.
- Overrides (`parse_overrides`, contract 4): `model=`, `effort=`, `source=`, `mcp=a,b` words at
  the start of a message hold for the thread's every turn until set again (`=default` drops
  one). They are checked as the turn's run would be (`[policy]`, the scope's open sources and
  servers, the main model's efforts) before anything is kept or run; refused, the bot says
  which and nothing changes. A message of overrides only is confirmed, no turn. The thread's
  Skills and instructions are pinned at its first turn (S4) and go with every later one; `/new`
  starts the thread over (no overrides, pinned again). Both are kept in the session index
  (`Store.save_thread`), so a restart keeps them.
- Every turn is recorded in the session index (`Store.record_run`, contract 9): the thread
  `<platform>:<chat>:<thread or ''>`, its channel scope, or the person in a direct chat.
- A turn's answer, or what the thread is told of a turn without one, ends with the run's page,
  `<[server].public_url>/runs/<run id>` (S8).
- A change of a channel's setting, wherever it was written (`Store.changes_after`), is announced
  in that channel at the next `poll`: who, which key, before and after (a secret: only that it
  changed).
"""

import asyncio
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from data_agent.config import EffectiveConfig
from data_agent.im.format import format_answer, run_link, settings_link, split_message
from data_agent.im.platform import Button, Incoming, Outgoing, Platform, Press, PrivatePlatform
from data_agent.im.progress import failed, failure_cause, find_result, status_text
from data_agent.settings.resolve import Pinned, Where, resolve
from data_agent.settings.store import Change, SettingsError, Store, parse_scope
from data_agent.web.launcher import Refused
from data_agent.web.runs import RunsDir

log = logging.getLogger(__name__)

# Under the runs directory: the adapter's own files, beside the runs and `conversations/`.
IM_DIR = "im"
THREADS_FILE = "threads.json"
STOP = "stop"
# How often `run` calls `poll`.
POLL_SECONDS = 0.5

Clock = Callable[[], float]
"""Seconds, from any start; only differences count (`time.monotonic`)."""

# The values of the bot's buttons: Stop, and option k of a clarification (`answer:k`).
STOP_VALUE = "stop"
ANSWER_VALUE = "answer:"
# A turn whose events cannot be followed (an error on every pass) is dropped after this many.
FOLLOW_TRIES = 3
# The end-of-turn edit of the status is tried this many times, an interval apart.
FINAL_EDIT_TRIES = 3

NOT_RUNNING = "Nothing is running in this conversation."
NEW_CONVERSATION = "Your next message starts a new conversation."
EMPTY = "Ask me a question about your data."

# Every adapter of the process writes `threads.json` under this lock: each one replaces only its
# own platform's entries, keeping the others'.
MAP_LOCK = threading.Lock()

Key = tuple[str, str, str | None]
"""Platform, chat id, thread id."""

CONFIGURE = ("!configure", "/configure")
# An override's word (contract 4) and the key it sets.
OVERRIDE_KEYS = {
    "model": "roles.main",
    "effort": "limits.effort",
    "source": "chat.sources",
    "mcp": "chat.mcp",
}
# The keys whose value is a list of names (`mcp=a,b`).
LIST_KEYS = ("chat.sources", "chat.mcp")
# An override's value that drops it.
DEFAULT = "default"
OVERRIDE_WORD = re.compile(r"\s*(?P<word>model|effort|source|mcp)=(?P<value>\S+)(?=\s|$)")
# What starts a reference to the environment (`${VAR}`), which no override may hold.
REFERENCE_MARK = "$"
# How much of a value a channel change's announcement shows.
SHOWN_VALUE_CHARS = 200

# When the settings link cannot go to the person only: Telegram's case (detail 14), and any
# other platform's.
PRIVATE_FIRST = (
    "I could not message you privately. Open a private chat with me and send me any message "
    "first, then try again."
)
PRIVATE_FAILED = "I could not send you the settings link privately; try again later."
NO_PUBLIC_URL = (
    "The settings page's address is not configured ([server].public_url); ask whoever runs the bot."
)


class ConversationsLike(Protocol):
    """What the adapter uses of `data_agent.web.conversations.Conversations`."""

    def create(self) -> str: ...

    # No network argument: an IM turn has the network as the server's switch decides
    # (`data-agent web --no-network`, ticket 140).
    def send(self, conversation: str, text: str) -> dict[str, Any]: ...

    def cancel(self, conversation: str) -> dict[str, Any]: ...


class ScopedConversations(Protocol):
    """`Conversations.send` with a turn's settings (ticket 161), used only with a config, and the
    platform's name, which decides whether the turn reads Memory (ticket 177: Slack only, C6),
    and the message's sender (`<platform>:<user id>`, ticket 178)."""

    def send(
        self,
        conversation: str,
        text: str,
        *,
        where: Where | None = None,
        overrides: Mapping[str, Any] | None = None,
        pinned: Pinned | None = None,
        platform: str | None = None,
        sender: str | None = None,
    ) -> dict[str, Any]: ...


@dataclass
class ThreadSettings:
    """A thread's scope and what it keeps across its turns (S4): its overrides by dotted key,
    and its Skills and instructions as its first turn had them."""

    where: Where
    overrides: dict[str, Any] = field(default_factory=dict)
    pinned: Pinned | None = None

    def channel(self) -> str | None:
        return self.where.channel

    def owner(self) -> str | None:
        return self.where.user if self.where.channel is None else None

    def workspace(self) -> str | None:
        if self.where.channel is not None:
            return parse_scope(self.where.channel).workspace_scope()
        return self.where.workspace


def parse_overrides(text: str) -> tuple[dict[str, Any], str]:
    """The overrides at the start of `text` (contract 4) by dotted key (None: back to the
    default), and the rest of it, the question. A word that is no override ends them."""
    asked: dict[str, Any] = {}
    rest = text
    while match := OVERRIDE_WORD.match(rest):
        key = OVERRIDE_KEYS[match["word"]]
        value: Any = match["value"]
        if value.lower() == DEFAULT:
            value = None
        elif key in LIST_KEYS:
            value = [name for name in value.split(",") if name]
        asked[key] = value
        rest = rest[match.end() :]
    return asked, rest.strip()


def override_words(asked: Mapping[str, Any]) -> str:
    """The overrides as a message writes them."""
    words = {key: word for word, key in OVERRIDE_KEYS.items()}
    shown: list[str] = []
    for key, value in asked.items():
        if value is None:
            value = DEFAULT
        elif isinstance(value, list):
            value = ",".join(str(name) for name in cast(list[Any], value))
        shown.append(f"{words[key]}={value}")
    return " ".join(shown)


def thread_name(key: Key) -> str:
    """The session index's thread (contract 9): `<platform>:<chat id>:<thread id>`."""
    platform, chat, thread = key
    return f"{platform}:{chat}:{thread or ''}"


@dataclass
class Turn:
    """A turn the adapter follows, from `send()` answering `{"kind": "turn"}` to its end."""

    conversation: str
    chat_id: str
    thread_id: str | None
    run_id: str
    # The status message, when the platform edits; the text it shows and when it was last edited.
    status_id: str | None = None
    shown: str = ""
    edited_at: float = 0.0
    offset: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)
    # Set once the turn has a `result` or its record says it ended; `ended` is that status.
    over: bool = False
    ended: str | None = None
    concluded: bool = False
    final_tries: int = 0
    errors: int = 0
    # The run's page (`<[server].public_url>/runs/<run id>`), None without a public address.
    link: str | None = None


@dataclass(frozen=True)
class Question:
    """A clarification the bot asked with buttons."""

    conversation: str
    thread_id: str | None
    options: tuple[str, ...]
    text: str


class Adapter:
    def __init__(
        self,
        platform: Platform,
        conversations: ConversationsLike,
        runs: RunsDir,
        allowed_users: Iterable[str],
        clock: Clock = time.monotonic,
        *,
        store: Store | None = None,
        config: EffectiveConfig | None = None,
    ) -> None:
        """Reads the thread map back from `runs`. The conversation calls are synchronous and
        hold the launcher's lock, so the adapter makes them in a worker thread. `store` and
        `config`: the settings store and the server's effective config (contract 7; the
        module's docstring); None, the adapter keeps to what it did before them."""
        self.platform = platform
        self.conversations = conversations
        self.runs = runs
        self.allowed = frozenset(allowed_users)
        self.clock = clock
        self.store = store
        self.config = config
        # A platform bound to one workspace (a Slack workspace's bot) keeps its own entries.
        self.workspace_id: str | None = getattr(platform, "workspace_id", None)
        self.settings: dict[Key, ThreadSettings] = {}
        # The change records announced up to here: those before the adapter started are not.
        self.announced = store.last_change() if store is not None else 0
        self.map_file = runs.path / IM_DIR / THREADS_FILE
        self.threads: dict[Key, str] = {}
        # The threads the bot is in (keys with a thread id), with a conversation or after `/new`.
        self.joined: set[Key] = set()
        self.read_map()
        # By run id.
        self.turns: dict[str, Turn] = {}
        # By chat id and the id of the message with the buttons.
        self.questions: dict[tuple[str, str], Question] = {}
        # The handlers and `poll` take turns: each holds it while it runs.
        self.lock = asyncio.Lock()

    async def start(self) -> None:
        """`platform.start` with this adapter's handlers."""
        await self.platform.start(self.on_message, self.on_press)

    async def on_message(self, message: Incoming) -> None:
        async with self.lock:
            try:
                await self.handle_message(message)
            except Exception:
                log.exception("%s: a message could not be handled", self.platform.name)

    async def on_press(self, press: Press) -> None:
        async with self.lock:
            try:
                await self.handle_press(press)
            except Exception:
                log.exception("%s: a button press could not be handled", self.platform.name)

    async def poll(self) -> None:
        """One pass over the turns the adapter follows: reads each one's new events
        (`RunsDir.read` from where it stopped) and sends or edits what they call for; a turn
        that has ended (a `result`, or `RunsDir.ended`) is followed no more."""
        async with self.lock:
            try:
                await self.announce()
            except Exception:
                log.exception("%s: announcing channel changes failed", self.platform.name)
            for turn in list(self.turns.values()):
                try:
                    await self.advance(turn)
                except Exception:
                    turn.errors += 1
                    log.exception("%s: following run %s failed", self.platform.name, turn.run_id)
                    if turn.errors >= FOLLOW_TRIES:
                        self.turns.pop(turn.run_id, None)

    async def run(self) -> None:
        """`poll` every `POLL_SECONDS`, until cancelled; an error is logged, not raised."""
        while True:
            try:
                await self.poll()
            except Exception:
                log.exception("%s: a poll failed", self.platform.name)
            await asyncio.sleep(POLL_SECONDS)

    # --- messages and presses --------------------------------------------------------------

    async def handle_message(self, message: Incoming) -> None:
        key: Key = (message.platform, message.chat_id, message.thread_id)
        chat, thread = message.chat_id, message.thread_id
        conversation = self.threads.get(key)
        in_bots_thread = thread is not None and key in self.joined
        if not (
            message.direct
            or message.mentioned
            or in_bots_thread
            or await self.answers_unmentioned(message)
        ):
            return
        if message.user_id not in self.allowed:
            if message.direct:
                await self.reply(
                    chat,
                    thread,
                    f"You are not allowed to use this bot. Your user id is {message.user_id}; "
                    "ask whoever runs the bot to add it to the allowed users.",
                )
            return
        text = message.text.strip()
        if message.new_conversation:
            if conversation is not None:
                del self.threads[key]
                await self.write_map()
                conversation = None
            if self.config is not None:
                # A new conversation starts the thread over: no overrides, pinned again; in
                # the scope it had when the message names none (a command without a workspace).
                where = self.where_of(message)
                known = await self.known_settings(key)
                if where == Where() and known is not None:
                    where = known.where
                await self.save_settings(key, ThreadSettings(where))
            if not text:
                await self.reply(chat, thread, NEW_CONVERSATION)
                return
        if text.lower() == STOP:
            await self.stop_turn(conversation, chat, thread)
            return
        if self.config is not None and text.lower() in CONFIGURE:
            await self.configure(message)
            return
        if not text:
            await self.reply(chat, thread, EMPTY)
            return
        question = message.text
        settings: ThreadSettings | None = None
        if self.config is not None:
            settings = await self.thread_settings(key, message)
            asked, question = parse_overrides(text)
            if asked:
                # The thread starts with its first message, overrides only or not (S4).
                if settings.pinned is None and not await self.pin(settings, key, chat, thread):
                    return
                if not await self.take_overrides(settings, key, asked, chat, thread):
                    return
                if not question:
                    if thread is not None and key not in self.joined:
                        # The bot is in the thread now: its next message needs no mention.
                        self.joined.add(key)
                        await self.write_map()
                    await self.reply(chat, thread, f"This thread now uses {override_words(asked)}.")
                    return
        if conversation is None:
            conversation = await asyncio.to_thread(self.conversations.create)
            self.threads[key] = conversation
            if thread is not None:
                self.joined.add(key)
            await self.write_map()
        await self.send_turn(
            conversation, question, chat, thread, key, settings, self.sender(message.user_id)
        )

    async def handle_press(self, press: Press) -> None:
        if press.user_id not in self.allowed:
            return
        chat, thread = press.chat_id, press.thread_id
        if press.value == STOP_VALUE:
            await self.stop_turn(self.threads.get((press.platform, chat, thread)), chat, thread)
            return
        if not press.value.startswith(ANSWER_VALUE):
            log.warning("%s: a press of an unknown button", self.platform.name)
            return
        question = self.questions.get((chat, press.message_id))
        number = press.value[len(ANSWER_VALUE) :]
        if question is None or not number.isdigit() or not 0 < int(number) <= len(question.options):
            await self.reply(
                chat, thread, "This question is no longer open; type your answer in the thread."
            )
            return
        option = question.options[int(number) - 1]
        key: Key = (press.platform, chat, question.thread_id)
        # A press names no workspace: the thread's settings are those its messages gave it.
        settings = await self.known_settings(key) if self.config is not None else None
        # A refused answer (another run going) leaves the question open, its buttons on.
        await self.send_turn(
            question.conversation,
            option,
            chat,
            question.thread_id,
            key,
            settings,
            self.sender(press.user_id),
        )

    def sender(self, user_id: str) -> str:
        """A message's sender as a turn records it (M10, M14): `<platform>:<user id>`."""
        return f"{self.platform.name}:{user_id}"

    async def send_turn(
        self,
        conversation: str,
        text: str,
        chat: str,
        thread: str | None,
        key: Key | None = None,
        settings: ThreadSettings | None = None,
        sender: str | None = None,
    ) -> bool:
        """Whether `send()` took the message (a turn or a steer); a refusal is told. A taken
        message, pressed or typed, answers the conversation's open questions, so they close.
        With the thread's `settings` (a config given), the turn is started at its scope with its
        overrides and what it pinned, its first turn pinning them; a new turn is recorded in the
        session index. `sender` (the platform user who sent it) goes with it when a config is
        given and it is known; the unscoped `send` takes none."""
        known: dict[str, Any] = {} if sender is None else {"sender": sender}
        try:
            if settings is not None and key is not None:
                if settings.pinned is None and not await self.pin(settings, key, chat, thread):
                    return False
                scoped = cast(ScopedConversations, self.conversations)
                sent = await asyncio.to_thread(
                    scoped.send,
                    conversation,
                    text,
                    where=settings.where,
                    overrides=dict(settings.overrides),
                    pinned=settings.pinned,
                    platform=self.platform.name,
                    **known,
                )
            elif self.config is not None:
                # A thread with no settings (a press the adapter has none for): the platform
                # still decides Memory (C6).
                scoped = cast(ScopedConversations, self.conversations)
                sent = await asyncio.to_thread(
                    scoped.send, conversation, text, platform=self.platform.name, **known
                )
            else:
                sent = await asyncio.to_thread(self.conversations.send, conversation, text)
        except Refused as exc:
            await self.reply(chat, thread, exc.detail)
            return False
        await self.close_questions(conversation)
        if sent.get("kind") != "turn":
            return True
        turn = Turn(conversation, chat, thread, str(sent["run_id"]), edited_at=self.clock())
        turn.link = self.run_link(turn.run_id)
        if settings is not None and key is not None:
            await self.record_run(turn.run_id, key, settings)
        if self.platform.capabilities.edit:
            turn.shown = status_text([])
            turn.status_id = await self.send(
                chat, thread, Outgoing(turn.shown, self.stop_buttons())
            )
        self.turns[turn.run_id] = turn
        return True

    # --- settings (ticket 161) -------------------------------------------------------------

    def where_of(self, message: Incoming) -> Where:
        """The scope of a message (S2, S5, S6): a channel's (in its workspace), or the person's
        in their workspace in a direct chat. A channel whose workspace is not known has the
        organisation's settings."""
        platform = message.platform
        team = message.workspace_id or self.workspace_id
        workspace = f"workspace:{platform}:{team}" if team else None
        if message.direct:
            return Where(workspace=workspace, user=f"user:{platform}:{message.user_id}")
        if team is None:
            log.warning("%s: a channel message without a workspace id", self.platform.name)
            return Where()
        return Where(channel=f"channel:{platform}:{team}:{message.chat_id}")

    async def answers_unmentioned(self, message: Incoming) -> bool:
        """Whether the message's channel sets `chat.require_mention = false` (detail 8)."""
        if self.config is None or message.direct:
            return False
        where = self.where_of(message)
        if where.channel is None:
            return False
        try:
            settings = await asyncio.to_thread(resolve, self.config, self.store, where)
        except SettingsError:
            return False
        return settings.value("chat.require_mention") is False

    async def thread_settings(self, key: Key, message: Incoming) -> ThreadSettings:
        """The thread's settings: kept, or new at the message's scope."""
        known = await self.known_settings(key)
        if known is not None:
            return known
        settings = ThreadSettings(self.where_of(message))
        self.settings[key] = settings
        return settings

    async def known_settings(self, key: Key) -> ThreadSettings | None:
        """The thread's settings this adapter keeps, else the session index's (a restart);
        None when the thread has none."""
        if key in self.settings:
            return self.settings[key]
        if self.store is None:
            return None
        session = await asyncio.to_thread(self.store.session, thread_name(key))
        if session is None:
            return None
        if session.scope is not None and parse_scope(session.scope).kind == "channel":
            where = Where(channel=session.scope)
        else:
            where = Where(workspace=session.workspace, user=session.scope)
        pinned = None if session.pinned is None else Pinned.from_json(session.pinned)
        settings = ThreadSettings(where, dict(session.overrides), pinned)
        self.settings[key] = settings
        return settings

    async def save_settings(self, key: Key, settings: ThreadSettings) -> None:
        self.settings[key] = settings
        if self.store is None:
            return
        await asyncio.to_thread(
            self.store.save_thread,
            thread_name(key),
            scope=settings.channel() or settings.where.user,
            workspace=settings.workspace(),
            owner=settings.owner(),
            pinned=None if settings.pinned is None else settings.pinned.to_json(),
            overrides=settings.overrides,
        )

    async def take_overrides(
        self,
        settings: ThreadSettings,
        key: Key,
        asked: Mapping[str, Any],
        chat: str,
        thread: str | None,
    ) -> bool:
        """The thread's overrides with `asked` over them, when the turn's run would take them;
        else the bot says why, and nothing changes."""
        referenced = [
            override_words({name: value})
            for name, value in asked.items()
            if REFERENCE_MARK in json.dumps(value)
        ]
        if referenced:
            # A message's value is a name; a `${VAR}` would be expanded against the server's
            # environment, and a refusal would show what it holds.
            await self.reply(
                chat,
                thread,
                f"Not allowed: {', '.join(referenced)}: an override names a model, an effort, a "
                "data source or an MCP server; it holds no `$`. Nothing was run, and this "
                "thread's settings stay as they were.",
            )
            return False
        overrides = dict(settings.overrides)
        for name, value in asked.items():
            if value is None:
                overrides.pop(name, None)
            else:
                overrides[name] = value
        error = await asyncio.to_thread(self.override_error, settings, overrides, asked)
        if error is not None:
            await self.reply(
                chat,
                thread,
                f"Not allowed: {error}. Nothing was run, and this thread's settings stay as "
                "they were.",
            )
            return False
        settings.overrides = overrides
        await self.save_settings(key, settings)
        return True

    def override_error(
        self, settings: ThreadSettings, overrides: Mapping[str, Any], asked: Mapping[str, Any]
    ) -> str | None:
        """Why a turn's run would not take the thread's `overrides` (`asked` the message's
        own): the policy, the scope's open sources and servers, the main model's efforts, or a
        model the server's environment fixes. None when it would."""
        assert self.config is not None
        source = self.config.source("roles.main") or ""
        if asked.get("roles.main") is not None and source.startswith("env:"):
            return (
                f"model={asked['roles.main']}: the deployment fixes the model through "
                f"{source.removeprefix('env:')}"
            )
        try:
            resolved = resolve(self.config, self.store, settings.where, overrides, settings.pinned)
        except SettingsError as exc:
            return str(exc)
        effort = resolved.value("limits.effort")
        if effort is None or not {"roles.main", "limits.effort"} & set(asked):
            return None
        # Imported here: the agent module is the run's, not the bot's.
        from data_agent.agent import ConfigError, ModelSettings

        try:
            models = ModelSettings.from_config(resolved.config, os.environ, require_key=False)
        except ConfigError:
            # The run says what is wrong with the models' config.
            return None
        error = models.effort_error(str(effort))
        return None if error is None else f"limits.effort: {error}"

    async def pin(self, settings: ThreadSettings, key: Key, chat: str, thread: str | None) -> bool:
        """The thread's Skills and instructions as they are now, kept for its every turn (S4);
        False when the settings are refused (the bot says why)."""
        assert self.config is not None
        try:
            resolved = await asyncio.to_thread(
                resolve, self.config, self.store, settings.where, settings.overrides
            )
        except SettingsError as exc:
            await self.reply(chat, thread, f"The settings of this run: {exc}")
            return False
        settings.pinned = resolved.pin()
        await self.save_settings(key, settings)
        return True

    async def record_run(self, run_id: str, key: Key, settings: ThreadSettings) -> None:
        """The turn in the session index (contract 9); a failure is logged, the turn goes on."""
        if self.store is None:
            return
        try:
            await asyncio.to_thread(
                self.store.record_run,
                run_id,
                thread=thread_name(key),
                channel=settings.channel(),
                owner=settings.owner(),
                workspace=settings.workspace(),
            )
        except Exception:
            log.exception("%s: run %s is not in the session index", self.platform.name, run_id)

    def public_url(self) -> str | None:
        value = self.config.value("server.public_url") if self.config is not None else None
        if value is None:
            return None
        return str(value).strip() or None

    def run_link(self, run_id: str) -> str | None:
        base = self.public_url()
        return None if base is None else run_link(base, run_id)

    async def configure(self, message: Incoming) -> None:
        """`!configure` / `/configure`: the scope's settings page, to the person only."""
        chat, thread = message.chat_id, message.thread_id
        where = self.where_of(message)
        scope = where.channel or where.user
        base = self.public_url()
        if scope is None:
            text = "I cannot tell which workspace this channel is in, so it has no settings page."
        elif base is None:
            text = NO_PUBLIC_URL
        else:
            text = f"This {'channel' if where.channel else 'chat'}'s settings: " + settings_link(
                base, scope
            )
        failed = PRIVATE_FIRST if message.platform == "telegram" else PRIVATE_FAILED
        if not hasattr(self.platform, "send_private"):
            await self.reply(chat, thread, failed)
            return
        private = cast(PrivatePlatform, self.platform)
        try:
            await private.send_private(chat, thread, message.user_id, Outgoing(text))
        except Exception as exc:
            log.warning(
                "%s: a private message could not be sent (%s)",
                self.platform.name,
                type(exc).__name__,
            )
            await self.reply(chat, thread, failed)

    async def announce(self) -> None:
        """Each channel change since the last one announced, in its channel (S1)."""
        if self.store is None:
            return
        prefix = f"channel:{self.platform.name}:"
        if self.workspace_id is not None:
            prefix += f"{self.workspace_id}:"
        changes = await asyncio.to_thread(self.store.changes_after, self.announced, prefix)
        for number, change in changes:
            # Never announced twice, whether or not it could be sent.
            self.announced = number
            chat = parse_scope(change.scope).name
            if chat is not None:
                await self.reply(chat, None, announcement(change, self.platform.name))

    async def close_questions(self, conversation: str) -> None:
        """Forgets the conversation's open questions and, where the platform edits, takes
        their buttons off, so none of them is answered a second time."""
        for key, question in list(self.questions.items()):
            if question.conversation != conversation:
                continue
            del self.questions[key]
            if self.platform.capabilities.edit:
                await self.edit(key[0], key[1], Outgoing(question.text))

    async def stop_turn(self, conversation: str | None, chat: str, thread: str | None) -> None:
        if conversation is None:
            await self.reply(chat, thread, NOT_RUNNING)
            return
        try:
            await asyncio.to_thread(self.conversations.cancel, conversation)
        except Refused as exc:
            await self.reply(chat, thread, NOT_RUNNING if exc.status == 409 else exc.detail)

    def stop_buttons(self) -> tuple[Button, ...]:
        return (Button("Stop", STOP_VALUE),) if self.platform.capabilities.buttons else ()

    # --- following a turn ------------------------------------------------------------------

    async def advance(self, turn: Turn) -> None:
        if not turn.over:
            # The record first: once it says the run ended, the event file is complete.
            record = await asyncio.to_thread(self.runs.record, turn.run_id)
            chunk = await asyncio.to_thread(self.runs.read, turn.run_id, turn.offset)
            new = chunk.events if chunk is not None else []
            if chunk is not None:
                turn.offset = chunk.offset
            turn.events += new
            for event in new:
                if event.get("type") == "clarification":
                    await self.ask(turn, event)
            status = record.get("status") if record is not None else None
            if find_result(turn.events) is not None:
                turn.over = True
            elif status is not None and status != "running":
                turn.over, turn.ended = True, str(status)
        await self.show_status(turn)
        if turn.over and not turn.concluded:
            turn.concluded = True
            await self.conclude(turn)
        if turn.over and (
            turn.status_id is None
            or turn.shown == status_text(turn.events, turn.ended)
            or turn.final_tries >= FINAL_EDIT_TRIES
        ):
            del self.turns[turn.run_id]

    async def show_status(self, turn: Turn) -> None:
        """Edits the status message to the turn's step, at most once an interval; the end
        right away, its retries an interval apart."""
        if turn.status_id is None:
            return
        text = status_text(turn.events, turn.ended)
        if text == turn.shown:
            return
        now = self.clock()
        due = now - turn.edited_at >= self.platform.limits.edit_interval
        if not (due or (turn.over and turn.final_tries == 0)):
            return
        buttons = () if turn.over else self.stop_buttons()
        turn.edited_at = now
        if await self.edit(turn.chat_id, turn.status_id, Outgoing(text, buttons)):
            turn.shown = text
        elif turn.over:
            turn.final_tries += 1

    async def ask(self, turn: Turn, event: dict[str, Any]) -> None:
        """The clarification as one message, its options numbered; a button per number."""
        question = str(event.get("question", ""))
        options = tuple(str(option) for option in event.get("options") or ())
        numbered = [f"{number}. {option}" for number, option in enumerate(options, start=1)]
        text = "\n".join([question, "", *numbered]) if numbered else question
        buttons = ()
        if self.platform.capabilities.buttons:
            buttons = tuple(
                Button(str(number), f"{ANSWER_VALUE}{number}")
                for number in range(1, len(options) + 1)
            )
        parts = split_message(text, self.platform.limits.max_chars) or [question]
        for part in parts[:-1]:
            await self.send(turn.chat_id, turn.thread_id, Outgoing(part))
        message_id = await self.send(turn.chat_id, turn.thread_id, Outgoing(parts[-1], buttons))
        if message_id is not None and buttons:
            self.questions[(turn.chat_id, message_id)] = Question(
                turn.conversation, turn.thread_id, options, parts[-1]
            )

    async def conclude(self, turn: Turn) -> None:
        """The answer, or what the thread is told of a turn that ended without one."""
        result = find_result(turn.events)
        if turn.link is not None:
            where = f"Run `{turn.run_id}`: {turn.link}"
        else:
            where = f"Run `{turn.run_id}` in the web UI."
        if result is None:
            if turn.ended == "cancelled":
                text = f"Stopped. {where}"
            else:
                text = f"The run failed before it finished; it wrote no result. {where}"
        elif failed(result):
            text = f"{failure_cause(result)} {where}"
        else:
            answers = [event for event in turn.events if event.get("type") == "answer"]
            if answers:
                text = str(answers[-1].get("text", ""))
                limit = self.platform.limits.max_chars
                parts = format_answer(text, turn.events, limit)
                if turn.link is not None:
                    line = f"Open in the web UI: {turn.link}"
                    if parts and len(parts[-1]) + 2 + len(line) <= limit:
                        parts[-1] += "\n\n" + line
                    else:
                        parts.append(line)
                for part in parts:
                    await self.send(turn.chat_id, turn.thread_id, Outgoing(part))
                return
            if any(event.get("type") == "clarification" for event in turn.events):
                return
            text = f"The run ended without an answer. {where}"
        await self.reply(turn.chat_id, turn.thread_id, text)

    # --- talking to the platform -----------------------------------------------------------

    async def reply(self, chat: str, thread: str | None, text: str) -> None:
        for part in split_message(text, self.platform.limits.max_chars):
            await self.send(chat, thread, Outgoing(part))

    async def send(self, chat: str, thread: str | None, message: Outgoing) -> str | None:
        """The message's id; None when it could not be sent, twice (and the log says so)."""
        for attempt in (1, 2):
            try:
                return await self.platform.send(chat, thread, message)
            except Exception as exc:
                if attempt == 1:
                    log.warning(
                        "%s: sending failed (%s); trying once more",
                        self.platform.name,
                        type(exc).__name__,
                    )
                else:
                    log.exception("%s: sending failed again; given up", self.platform.name)
        return None

    async def edit(self, chat: str, message_id: str, message: Outgoing) -> bool:
        """Whether the edit went through. One that fails (a platform's rate limit, say) is
        skipped and logged; the status catches up at a later poll."""
        try:
            await self.platform.edit(chat, message_id, message)
        except Exception as exc:
            log.warning(
                "%s: an edit was skipped (%s: %s)", self.platform.name, type(exc).__name__, exc
            )
            return False
        return True

    # --- the thread map --------------------------------------------------------------------

    def read_map(self) -> None:
        """This platform's entries of `threads.json` into `threads` and `joined`."""
        for entry in read_entries(self.map_file):
            if not owns(entry, self.platform.name, self.workspace_id):
                continue
            key: Key = (entry["platform"], entry["chat_id"], entry["thread_id"])
            if entry.get("conversation") is not None:
                self.threads[key] = entry["conversation"]
            if key[2] is not None:
                self.joined.add(key)

    async def write_map(self) -> None:
        keys = [*self.threads, *(key for key in self.joined if key not in self.threads)]
        mine = [
            {
                "platform": platform,
                "chat_id": chat,
                "thread_id": thread,
                "conversation": self.threads.get((platform, chat, thread)),
                # A workspace's bot's own entries (several Slack bots share the file).
                **({"workspace_id": self.workspace_id} if self.workspace_id else {}),
            }
            for platform, chat, thread in keys
        ]
        await asyncio.to_thread(
            write_entries, self.map_file, self.platform.name, mine, self.workspace_id
        )


def owns(entry: Mapping[str, Any], platform: str, workspace_id: str | None) -> bool:
    """Whether a map entry is the adapter's: its platform's, and its workspace's when the
    adapter's platform is bound to one (an entry of no workspace is the platform's one bot's)."""
    return entry.get("platform") == platform and entry.get("workspace_id") == workspace_id


def announcement(change: Change, platform: str) -> str:
    """A channel's change as its channel is told it: who, which key, before and after; a secret
    only that it changed (S9)."""
    who = change.user.removeprefix(f"{platform}:")
    key = f"`{change.key}`"
    if change.secret:
        return f"{who} changed this channel's {key}."
    if change.after is None:
        return f"{who} removed this channel's {key} (it was {shown(change.before)})."
    if change.before is None:
        return f"{who} set this channel's {key} to {shown(change.after)}."
    return (
        f"{who} changed this channel's {key} from {shown(change.before)} to {shown(change.after)}."
    )


def shown(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    if len(text) > SHOWN_VALUE_CHARS:
        text = text[: SHOWN_VALUE_CHARS - 1] + "…"
    return text


def read_entries(path: os.PathLike[str]) -> list[dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        log.warning("the thread map %s is unreadable (%s); starting without it", path, exc)
        return []
    threads = data.get("threads") if isinstance(data, dict) else None
    return [entry for entry in threads or [] if isinstance(entry, dict)]


def write_entries(
    path: os.PathLike[str],
    platform: str,
    mine: list[dict[str, Any]],
    workspace_id: str | None = None,
) -> None:
    """Replaces `platform`'s entries of the map (those of `workspace_id`'s bot, when it is one
    workspace's) with `mine`, whole, keeping the others'."""
    with MAP_LOCK:
        others = [entry for entry in read_entries(path) if not owns(entry, platform, workspace_id)]
        target = os.fspath(path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as file:
            json.dump({"threads": [*others, *mine]}, file, indent=1)
        os.replace(tmp, target)
