"""Who may change which settings (.scratch/settings/spec.md "作用域与权限 (S1, S2, S5, S6)";
decisions.md S1, S5, S6, S9; ticket 159).

`Access.can_edit(identity, scope, key)` answers spec S1's table:

- the org layer: the organisation admins;
- a Slack workspace layer, and a Slack channel's access and spend keys: the workspace's admins
  and owners;
- a Slack channel's behaviour keys (`config.is_behaviour_key`): its members and the workspace's
  admins, or with `[policy].behavior_admins_only` the admins only;
- a person's layer: that person, behaviour keys only.

- Discord and Telegram have no roles here yet (S6, "后续"): their workspace layers and their
  channels' access keys are the organisation admins'; their channels' behaviour keys are the
  organisation admins' too, as no channel's members are asked of them.
- The organisation admins (`[server].org_admins`, or `Identity.org_admin`: the admin token and
  local mode) may change every layer but a person's own: they are above every workspace.
- A deployment key (`config.is_settings_key` false) no one changes here; a key or scope that
  names nothing is no one's either.
- A Slack layer is changed only by someone signed in from that workspace; what Slack says
  (`users.info`'s `is_admin`/`is_owner`, `conversations.members`) is asked through the
  workspace's bot client each time and kept `CACHE_SECONDS`, by (workspace, person) and by
  (workspace, channel). Nothing of it is stored (S9). A Slack error, or no client for the
  workspace, is a no.
"""

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from data_agent.config import EffectiveConfig, is_behaviour_key, is_settings_key
from data_agent.settings.store import ORG, Scope, SettingsError, parse_scope

# How long Slack's answer about a person or a channel is kept (S9).
CACHE_SECONDS = 300.0
# Platforms whose roles and members are asked (S1); the others are the org admins' (S6).
ROLE_PLATFORMS = ("slack",)

log = logging.getLogger(__name__)


class SlackClient(Protocol):
    """What `Access` calls of slack_sdk's `AsyncWebClient` (keyword arguments only)."""

    async def users_info(self, *, user: str) -> Any: ...

    async def conversations_members(self, *, channel: str, cursor: str | None = None) -> Any: ...


@dataclass(frozen=True)
class Identity:
    """Who is asking. `user`: a platform user id (`slack:U0ALICE01`); `workspace`: the scope id
    of the workspace they signed in from (`workspace:slack:T0ACME001`); `org_admin`: a session
    of the admin token, or local mode."""

    user: str | None
    workspace: str | None = None
    org_admin: bool = False

    def personal_scope(self) -> str | None:
        """The scope id of this person's own layer (`user:slack:U0ALICE01`)."""
        if self.user is None or ":" not in self.user:
            return None
        return f"user:{self.user}"


# The organisation admin as a session of the admin token, and local mode, see it: no one person.
ADMIN = Identity(None, None, org_admin=True)


def slack_person(user: str, team: str) -> Identity:
    """Someone signed in with Slack: user `user` of the workspace whose team id is `team`."""
    return Identity(f"slack:{user}", slack_workspace(team))


def slack_workspace(team: str) -> str:
    """The scope id of the Slack workspace whose team id is `team` (`workspace:slack:T...`)."""
    return f"workspace:slack:{team}"


class Access:
    """The permission check (module docstring). `slack`: a Slack workspace's scope id to its bot
    client; `clock`: seconds, for the cache."""

    def __init__(
        self,
        config: EffectiveConfig,
        slack: Mapping[str, SlackClient],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.org_admins = frozenset(str(u) for u in config.value("server.org_admins") or ())
        self.behavior_admins_only = config.value("policy.behavior_admins_only") is True
        self.slack = dict(slack)
        self.clock = clock
        # (workspace scope, Slack user id) -> (asked at, admin or owner).
        self.roles: dict[tuple[str, str], tuple[float, bool]] = {}
        # (workspace scope, channel id) -> (asked at, member ids).
        self.members: dict[tuple[str, str], tuple[float, frozenset[str]]] = {}

    def is_org_admin(self, identity: Identity) -> bool:
        return identity.org_admin or (
            identity.user is not None and identity.user in self.org_admins
        )

    async def can_edit(self, identity: Identity, scope: str, key: str) -> bool:
        if not is_settings_key(key):
            return False
        try:
            where = parse_scope(scope)
        except SettingsError:
            return False
        if where.kind == "user":
            return identity.personal_scope() == scope and is_behaviour_key(key)
        if self.is_org_admin(identity):
            return True
        if where.kind == ORG or where.platform not in ROLE_PLATFORMS:
            return False
        workspace = where.workspace_scope()
        if workspace is None or identity.workspace != workspace or identity.user is None:
            return False
        platform, _, person = identity.user.partition(":")
        if platform != where.platform or not person:
            return False
        members_may = (
            where.kind == "channel" and is_behaviour_key(key) and not self.behavior_admins_only
        )
        if members_may and await self.is_member(workspace, where, person):
            return True
        return await self.is_workspace_admin(workspace, person)

    async def is_workspace_admin(self, workspace: str, person: str) -> bool:
        cached = self.roles.get((workspace, person))
        if cached is not None and self.fresh(cached[0]):
            return cached[1]
        client = self.slack.get(workspace)
        if client is None:
            return False
        try:
            response = await client.users_info(user=person)
        except Exception as exc:
            log.warning("users.info for %s in %s failed: %s", person, workspace, type(exc).__name__)
            return False
        profile = answer(response, "user")
        if not isinstance(profile, Mapping):
            log.warning("users.info for %s in %s: %s", person, workspace, error_of(response))
            return False
        team = parse_scope(workspace).workspace
        admin = (
            not profile.get("deleted")
            and profile.get("team_id") in (None, team)
            and bool(profile.get("is_admin") or profile.get("is_owner"))
        )
        self.roles[(workspace, person)] = (self.clock(), admin)
        return admin

    async def is_member(self, workspace: str, where: Scope, person: str) -> bool:
        chat = where.name
        assert chat is not None
        cached = self.members.get((workspace, chat))
        if cached is None or not self.fresh(cached[0]):
            members = await self.channel_members(workspace, chat)
            if members is None:
                return False
            cached = (self.clock(), members)
            self.members[(workspace, chat)] = cached
        return person in cached[1]

    async def channel_members(self, workspace: str, chat: str) -> frozenset[str] | None:
        """Every member of the channel, page by page; None when Slack could not say."""
        client = self.slack.get(workspace)
        if client is None:
            return None
        members: set[str] = set()
        cursor: str | None = None
        while True:
            try:
                if cursor:
                    response = await client.conversations_members(channel=chat, cursor=cursor)
                else:
                    response = await client.conversations_members(channel=chat)
            except Exception as exc:
                log.warning(
                    "conversations.members of %s in %s failed: %s",
                    chat,
                    workspace,
                    type(exc).__name__,
                )
                return None
            page = answer(response, "members")
            if not isinstance(page, list):
                log.warning("conversations.members of %s: %s", chat, error_of(response))
                return None
            members.update(str(member) for member in page)
            metadata = answer(response, "response_metadata")
            cursor = metadata.get("next_cursor") if isinstance(metadata, Mapping) else None
            if not cursor:
                return frozenset(members)

    def fresh(self, asked_at: float) -> bool:
        return self.clock() - asked_at < CACHE_SECONDS


def answer(response: Any, field: str) -> Any:
    """A field of a Slack Web API answer that says `ok`; None otherwise."""
    get = getattr(response, "get", None)
    if get is None or not get("ok"):
        return None
    return get(field)


def error_of(response: Any) -> str:
    get = getattr(response, "get", None)
    return str(get("error") if get is not None else type(response).__name__)
