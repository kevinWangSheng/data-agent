"""Signing in to the web UI in cloud mode (.scratch/settings/spec.md "网页登录 (S5, S6)";
decisions.md S5, S6, Q8 "网页 Cookie", "建 settings 工单时主会话定的细节" 1, 7, 12, 13,
"主会话定" 4; ticket 159).

- A session is a cookie (`COOKIE`) whose value is `<payload>.<signature>`: the payload the
  person (`Identity`) and when it was issued, as base64url JSON; the signature its HMAC-SHA256
  under `DATA_AGENT_SESSION_KEY`, compared in constant time. It holds no token: a session of the
  admin token holds a keyed fingerprint of it, so a new token ends the old token's sessions. A
  session is good for `MAX_AGE` seconds, reckoned by `now()`.
- Sign in with Slack (OpenID Connect, https://docs.slack.dev/authentication/sign-in-with-slack):
  `SlackLogin.authorize_url` sends the browser to Slack with a one-time `state` (`States`);
  `slack_identity` exchanges the callback's code (`openid.connect.token`) and reads who it is
  from `openid.connect.userInfo`, never from the id_token. Through slack_sdk (the `im` extra);
  its clients get `QUIET`, a logger that drops slack_sdk's debug lines, which carry request
  data and response bodies (the code, the access token).
"""

import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from data_agent.settings.access import ADMIN, Identity

COOKIE = "data_agent_session"
# Seven days (decisions.md "主会话定" 4).
MAX_AGE = 7 * 24 * 3600
# How far ahead of `now()` a session's issue time may be (clocks of several hosts).
CLOCK_SKEW = 60
SESSION_KEY_ENV = "DATA_AGENT_SESSION_KEY"
OIDC_CLIENT_ID_ENV = "DATA_AGENT_SLACK_OIDC_CLIENT_ID"
OIDC_CLIENT_SECRET_ENV = "DATA_AGENT_SLACK_OIDC_CLIENT_SECRET"
AUTHORIZE_URL = "https://slack.com/openid/connect/authorize"
LOGIN_PATH = "/auth/slack/login"
CALLBACK_PATH = "/auth/slack/callback"
TOKEN_PATH = "/auth/token"
LOGOUT_PATH = "/auth/logout"
SCOPES = "openid profile"
# How long a sign-in may take between the redirect to Slack and the callback.
STATE_SECONDS = 600
# At most this many sign-ins waiting for their callback; the oldest is dropped beyond it.
STATE_LIMIT = 1000
# What `sign` makes: two base64url parts. Anything else (a cookie is the browser's to send) is
# refused before it is decoded or signed.
SESSION_SHAPE = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
# The cookie binding a sign-in's `state` to the browser that started it (login CSRF): set with
# the redirect to Slack, sent back only to the callback, good as long as the state.
STATE_COOKIE = "data_agent_sign_in"
USER_CLAIM = "https://slack.com/user_id"
TEAM_CLAIM = "https://slack.com/team_id"

QUIET = logging.getLogger("data_agent.settings.login.slack")
QUIET.setLevel(logging.INFO)

log = logging.getLogger(__name__)


def now() -> float:
    """Seconds since the epoch: what a session's age is reckoned by."""
    return time.time()


# --- Sessions ----------------------------------------------------------------------------------


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def signature(payload: str, key: str) -> str:
    return b64(hmac.new(key.encode(), payload.encode("ascii"), hashlib.sha256).digest())


def token_mark(admin_token: str, key: str) -> str:
    """A keyed fingerprint of the admin token: which token a session was issued for, never it."""
    return signature(b64(b"admin-token:" + admin_token.encode()), key)[:22]


def sign(identity: Identity, key: str, admin_token: str = "") -> str:
    """The cookie value of `identity`'s session, issued now. A session of the admin token
    (`identity.org_admin`) needs `admin_token`."""
    body: dict[str, Any] = {"u": identity.user, "w": identity.workspace, "t": int(now())}
    if identity.org_admin:
        assert admin_token, "an admin token's session needs the token"
        body["a"] = token_mark(admin_token, key)
    payload = b64(json.dumps(body, separators=(",", ":")).encode())
    return f"{payload}.{signature(payload, key)}"


def verify(value: str, key: str, admin_token: str = "") -> Identity | None:
    """The person a cookie value is the session of; None when it is forged, altered, expired, or
    of an admin token other than `admin_token`."""
    if not key or not SESSION_SHAPE.fullmatch(value):
        return None
    payload, given = value.split(".")
    if not hmac.compare_digest(given.encode(), signature(payload, key).encode()):
        return None
    try:
        body = json.loads(unb64(payload))
    except (ValueError, binascii.Error):
        return None
    if not isinstance(body, dict):
        return None
    issued, user, workspace, mark = body.get("t"), body.get("u"), body.get("w"), body.get("a")
    if not isinstance(issued, int) or not (now() - MAX_AGE <= issued <= now() + CLOCK_SKEW):
        return None
    if not all(v is None or isinstance(v, str) for v in (user, workspace, mark)):
        return None
    if mark is not None:
        if not admin_token or not hmac.compare_digest(mark, token_mark(admin_token, key)):
            return None
        return ADMIN
    if user is None:
        return None
    return Identity(user, workspace)


def same_token(given: str, admin_token: str) -> bool:
    """Whether `given` is the admin token, whole, compared in constant time; an empty token is
    never it."""
    if not admin_token or not given:
        return False
    return hmac.compare_digest(given.encode(), admin_token.encode())


# --- Sign in with Slack ------------------------------------------------------------------------


@dataclass(frozen=True)
class SlackLogin:
    """Sign in with Slack: the app's OpenID client, the server's public address, and the Slack
    workspaces (team ids) whose people may sign in."""

    client_id: str
    client_secret: str = field(repr=False)
    public_url: str
    teams: frozenset[str]

    def redirect_uri(self) -> str:
        return self.public_url.rstrip("/") + CALLBACK_PATH

    def authorize_url(self, state: str) -> str:
        query = {
            "response_type": "code",
            "scope": SCOPES,
            "client_id": self.client_id,
            "state": state,
            "redirect_uri": self.redirect_uri(),
        }
        return f"{AUTHORIZE_URL}?{urlencode(query)}"


@dataclass(frozen=True)
class Login:
    """How people sign in: sessions signed with `session_key`, the admin token (`POST
    /auth/token`), and with `slack` Sign in with Slack."""

    session_key: str = field(repr=False)
    slack: SlackLogin | None = None


class States:
    """The `state` of each sign-in sent to Slack and not yet back: one use each, good for
    `STATE_SECONDS`. In the server's memory: a restart drops the sign-ins under way."""

    def __init__(self) -> None:
        self.pending: dict[str, float] = {}

    def issue(self) -> str:
        self.expire()
        while len(self.pending) >= STATE_LIMIT:
            del self.pending[next(iter(self.pending))]
        state = secrets.token_urlsafe(24)
        self.pending[state] = now() + STATE_SECONDS
        return state

    def take(self, state: str) -> bool:
        """Whether `state` was handed out and is still good; it is used up either way."""
        self.expire()
        return self.pending.pop(state, None) is not None

    def expire(self) -> None:
        moment = now()
        for state in [s for s, until in self.pending.items() if until < moment]:
            del self.pending[state]


class SignInFailed(Exception):
    """Slack did not complete a sign-in. The message names the step, never a code or token."""


async def slack_identity(login: SlackLogin, code: str) -> tuple[str, str]:
    """(Slack user id, team id) of the person whose sign-in `code` completes."""
    from slack_sdk.errors import SlackApiError
    from slack_sdk.web.async_client import AsyncWebClient

    try:
        exchanged = await AsyncWebClient(logger=QUIET).openid_connect_token(
            client_id=login.client_id,
            client_secret=login.client_secret,
            code=code,
            redirect_uri=login.redirect_uri(),
        )
        access_token = exchanged.get("access_token") if exchanged.get("ok") else None
        if not isinstance(access_token, str) or not access_token:
            raise SignInFailed(f"openid.connect.token: {exchanged.get('error') or 'no token'}")
        info = await AsyncWebClient(token=access_token, logger=QUIET).openid_connect_userInfo()
    except SignInFailed:
        raise
    except SlackApiError as exc:
        raise SignInFailed(f"Slack refused the sign-in: {exc.response.get('error')}") from None
    except Exception as exc:
        # Slack out of reach (a timeout, a connection error): its text may hold the request.
        raise SignInFailed(f"Slack could not be reached: {type(exc).__name__}") from None
    if not info.get("ok"):
        raise SignInFailed(f"openid.connect.userInfo: {info.get('error')}")
    user, team = info.get(USER_CLAIM), info.get(TEAM_CLAIM)
    if not isinstance(user, str) or not user or not isinstance(team, str) or not team:
        raise SignInFailed("openid.connect.userInfo: no user or team id")
    return user, team


def bot_client(token: str) -> Any:
    """The bot's client of a Slack workspace, for `Access` (`users.info`,
    `conversations.members`)."""
    from slack_sdk.web.async_client import AsyncWebClient

    return AsyncWebClient(token=token, logger=QUIET)
