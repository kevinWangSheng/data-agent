"""Who is asking and what they may change (settings ticket 159): the session cookie's signature,
the admin token's comparison, the permission check's cache and its edges, the sign-in's
startup checks, and what neither a run's environment nor a log line may hold. The acceptance
tests (tests/acceptance/test_settings_permissions.py, test_settings_login.py) hold the
contract; these hold the parts they do not reach."""

import argparse
import asyncio
import base64
import hmac
import json
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from data_agent import cli
from data_agent.config import load_effective_config
from data_agent.settings import login
from data_agent.settings.access import CACHE_SECONDS, Access, Identity
from data_agent.settings.login import COOKIE, Login, SignInFailed, SlackLogin, States
from data_agent.web.app import create_app, identity_of

KEY = "ses-" + "Qa8r" + "-made-up-key"
TOKEN = "adm-" + "Lx4c" + "-made-up-token"
ACCESS_TOKEN = "xoxp-" + "Gm7t" + "-made-up"
SECRET = "oidc-" + "Wy2p" + "-made-up"
TEAM = "T0ACME001"
WS = f"workspace:slack:{TEAM}"
OTHER = "workspace:slack:T0GLOBEX2"


def config(tmp_path: Path, text: str = "") -> Any:
    path = tmp_path / "c.toml"
    path.write_text(text, encoding="utf-8")
    return load_effective_config([path], {}, {})


# --- The session cookie ---------------------------------------------------------------------


def payload_of(value: str) -> dict[str, Any]:
    part = value.split(".")[0]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def test_a_session_comes_back_as_the_person_it_was_signed_for() -> None:
    alice = Identity("slack:U0ALICE01", WS)
    value = login.sign(alice, KEY)
    assert re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", value), value
    assert login.verify(value, KEY) == alice


def test_an_altered_or_foreign_session_is_refused() -> None:
    value = login.sign(Identity("slack:U0ALICE01", WS), KEY)
    payload, mac = value.split(".")
    forged = base64.urlsafe_b64encode(
        json.dumps({"u": "slack:U0ROOT001", "w": WS, "t": int(login.now())}).encode()
    )
    for bad in (
        f"{forged.decode().rstrip('=')}.{mac}",  # another person under the old signature
        f"{payload}.{mac[:-1]}",
        f"{payload}x.{mac}",
        f"{payload}.{mac}.x",
        "",
        ".",
        "no-dot",
    ):
        assert login.verify(bad, KEY) is None, bad
    assert login.verify(value, "another-key") is None
    assert login.verify(value, "") is None


def test_a_session_expires_after_a_week_and_is_never_from_the_future(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = 1_800_000_000.0
    monkeypatch.setattr(login, "now", lambda: start)
    value = login.sign(Identity("slack:U0ALICE01", WS), KEY)
    monkeypatch.setattr(login, "now", lambda: start + login.MAX_AGE - 1)
    assert login.verify(value, KEY) is not None
    monkeypatch.setattr(login, "now", lambda: start + login.MAX_AGE + 1)
    assert login.verify(value, KEY) is None
    monkeypatch.setattr(login, "now", lambda: start - login.CLOCK_SKEW - 10)
    assert login.verify(value, KEY) is None


def test_an_admin_session_holds_no_token_and_ends_with_a_new_token() -> None:
    value = login.sign(Identity(None, None, org_admin=True), KEY, TOKEN)
    assert TOKEN not in value and TOKEN not in json.dumps(payload_of(value))
    assert login.verify(value, KEY, TOKEN) == Identity(None, None, org_admin=True)
    assert login.verify(value, KEY, TOKEN + "-rotated") is None
    assert login.verify(value, KEY, "") is None


def test_a_session_of_a_workspace_the_config_no_longer_lists_is_refused() -> None:
    slack = SlackLogin("1.2", SECRET, "https://da.example", frozenset({TEAM}))
    listed = Login(KEY, slack)
    value = login.sign(Identity("slack:U0ALICE01", OTHER), KEY)
    assert identity_of({"cookie": f"{COOKIE}={value}"}, TOKEN, listed) is None
    value = login.sign(Identity("slack:U0ALICE01", WS), KEY)
    assert identity_of({"cookie": f"{COOKIE}={value}"}, TOKEN, listed) is not None
    # Without Sign in with Slack no Slack session is good.
    assert identity_of({"cookie": f"{COOKIE}={value}"}, TOKEN, Login(KEY)) is None


# --- The admin token --------------------------------------------------------------------------


def test_the_token_is_compared_whole_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    compared: list[tuple[Any, Any]] = []
    real = hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        compared.append((a, b))
        return real(a, b)

    monkeypatch.setattr(login.hmac, "compare_digest", spy)
    assert login.same_token(TOKEN, TOKEN)
    assert compared
    for wrong in (TOKEN[:-1], TOKEN + "x", " " + TOKEN, ""):
        assert not login.same_token(wrong, TOKEN), wrong


@pytest.mark.parametrize("given", ["", " ", "x"])
def test_an_empty_admin_token_lets_no_one_in(given: str) -> None:
    assert not login.same_token(given, "")
    assert identity_of({"authorization": f"Bearer {given}"}, "", Login(KEY)) is None


# --- The permission check ---------------------------------------------------------------------


class Slack:
    """A Slack client stand-in: roles, members (in pages of `page`), and errors on demand."""

    def __init__(self, team: str = TEAM, page: int = 0) -> None:
        self.team = team
        self.admins = {"U0ADMIN01"}
        self.deleted: set[str] = set()
        self.members = {"C0SALES01": ["U0ALICE01", "U0BOB0002"], "C0ENG0002": ["U0EVE0099"]}
        self.page = page
        self.fail = False
        self.calls: list[tuple[str, str]] = []

    async def users_info(self, *, user: str) -> dict[str, Any]:
        self.calls.append(("users.info", user))
        if self.fail:
            raise ConnectionError("slack is down")
        return {
            "ok": True,
            "user": {
                "id": user,
                "team_id": self.team,
                "is_admin": user in self.admins,
                "is_owner": False,
                "deleted": user in self.deleted,
            },
        }

    async def conversations_members(
        self, *, channel: str, cursor: str | None = None
    ) -> dict[str, Any]:
        self.calls.append(("conversations.members", channel))
        if self.fail:
            return {"ok": False, "error": "ratelimited"}
        members = self.members[channel]
        if not self.page:
            return {"ok": True, "members": members, "response_metadata": {"next_cursor": ""}}
        start = int(cursor or 0)
        end = start + self.page
        more = str(end) if end < len(members) else ""
        return {
            "ok": True,
            "members": members[start:end],
            "response_metadata": {"next_cursor": more},
        }


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def access_of(tmp_path: Path, slack: dict[str, Any], clock: Clock | None = None) -> Access:
    return Access(
        config(tmp_path, '[server]\norg_admins = ["slack:U0ROOT001"]\n'),
        slack,
        clock=clock or Clock(),
    )


def can(access: Access, who: Identity, scope: str, key: str) -> bool:
    return asyncio.run(access.can_edit(who, scope, key))


def person(user: str, workspace: str = WS) -> Identity:
    return Identity(f"slack:{user}", workspace)


CHANNEL = f"channel:slack:{TEAM}:C0SALES01"


def test_the_cache_is_kept_apart_by_person_and_by_channel(tmp_path: Path) -> None:
    slack = Slack()
    clock = Clock()
    access = access_of(tmp_path, {WS: slack}, clock)
    assert can(access, person("U0ADMIN01"), WS, "roles.main")
    assert not can(access, person("U0ALICE01"), WS, "roles.main")
    assert can(access, person("U0ALICE01"), CHANNEL, "instructions.text")
    assert can(access, person("U0EVE0099"), f"channel:slack:{TEAM}:C0ENG0002", "limits.effort")
    assert slack.calls == [
        ("users.info", "U0ADMIN01"),
        ("users.info", "U0ALICE01"),
        ("conversations.members", "C0SALES01"),
        ("conversations.members", "C0ENG0002"),
    ]
    # Within the time: no second call, whoever asks about the same person or channel.
    assert can(access, person("U0BOB0002"), CHANNEL, "instructions.text")
    assert can(access, person("U0ADMIN01"), CHANNEL, "roles.main")
    assert len(slack.calls) == 4
    clock.now = CACHE_SECONDS
    assert can(access, person("U0ADMIN01"), CHANNEL, "roles.main")
    assert slack.calls[-1] == ("users.info", "U0ADMIN01")


def test_another_workspace_is_asked_through_its_own_client(tmp_path: Path) -> None:
    acme, globex = Slack(), Slack("T0GLOBEX2")
    access = access_of(tmp_path, {WS: acme, OTHER: globex})
    assert can(access, person("U0ADMIN01"), WS, "roles.main")
    assert can(access, person("U0ADMIN01", OTHER), OTHER, "roles.main")
    assert acme.calls == [("users.info", "U0ADMIN01")]
    assert globex.calls == [("users.info", "U0ADMIN01")]


def test_someone_of_another_workspace_is_refused_without_asking_slack(tmp_path: Path) -> None:
    slack = Slack()
    access = access_of(tmp_path, {WS: slack})
    assert not can(access, person("U0ADMIN01", OTHER), WS, "roles.main")
    assert not can(access, person("U0ALICE01", OTHER), CHANNEL, "instructions.text")
    assert not can(access, Identity("discord:U0ADMIN01", WS), WS, "roles.main")
    # A workspace with no client is no one's but the org admins'.
    assert not can(access, person("U0ADMIN01", OTHER), OTHER, "roles.main")
    assert slack.calls == []


def test_a_slack_error_is_a_no_and_is_asked_again(tmp_path: Path) -> None:
    slack = Slack()
    slack.fail = True
    access = access_of(tmp_path, {WS: slack})
    assert not can(access, person("U0ADMIN01"), WS, "roles.main")
    assert not can(access, person("U0ALICE01"), CHANNEL, "instructions.text")
    slack.fail = False
    assert can(access, person("U0ADMIN01"), WS, "roles.main")
    assert can(access, person("U0ALICE01"), CHANNEL, "instructions.text")


def test_a_deleted_or_foreign_admin_is_no_admin(tmp_path: Path) -> None:
    slack = Slack()
    slack.deleted.add("U0ADMIN01")
    assert not can(access_of(tmp_path, {WS: slack}), person("U0ADMIN01"), WS, "roles.main")
    foreign = Slack("T0GLOBEX2")
    assert not can(access_of(tmp_path, {WS: foreign}), person("U0ADMIN01"), WS, "roles.main")


def test_every_page_of_a_channel_s_members_is_read(tmp_path: Path) -> None:
    slack = Slack(page=1)
    access = access_of(tmp_path, {WS: slack})
    assert can(access, person("U0BOB0002"), CHANNEL, "instructions.text")
    assert slack.calls.count(("conversations.members", "C0SALES01")) == 2


def test_the_org_admins_change_every_layer_but_a_person_s_own(tmp_path: Path) -> None:
    access = access_of(tmp_path, {})
    for who in (person("U0ROOT001"), Identity(None, None, org_admin=True)):
        for scope in ("org", WS, CHANNEL, "workspace:discord:G0GUILD01"):
            assert can(access, who, scope, "roles.main"), (who, scope)
        assert not can(access, who, "user:slack:U0ALICE01", "instructions.text"), who


def test_a_workspace_admin_outside_a_channel_changes_its_behaviour(tmp_path: Path) -> None:
    slack = Slack()
    access = access_of(tmp_path, {WS: slack})
    assert can(access, person("U0ADMIN01"), CHANNEL, "instructions.text")


def test_a_discord_channel_s_behaviour_is_the_org_admins(tmp_path: Path) -> None:
    access = access_of(tmp_path, {})
    member = Identity("discord:990002", "workspace:discord:G0GUILD01")
    scope = "channel:discord:G0GUILD01:D0CHAN001"
    assert not can(access, member, scope, "instructions.text")
    assert can(access, member, "user:discord:990002", "instructions.text")


def test_a_key_or_scope_that_names_nothing_is_no_one_s(tmp_path: Path) -> None:
    access = access_of(tmp_path, {})
    root = person("U0ROOT001")
    for scope, key in (("org", "roles"), ("org", "nonsense.key"), ("nowhere", "roles.main")):
        assert not can(access, root, scope, key), (scope, key)


# --- Signing in -------------------------------------------------------------------------------


def test_a_state_is_used_once_and_lasts_ten_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    moment = [1_800_000_000.0]
    monkeypatch.setattr(login, "now", lambda: moment[0])
    states = States()
    first, second = states.issue(), states.issue()
    assert first != second
    assert states.take(first) and not states.take(first)
    moment[0] += login.STATE_SECONDS + 1
    assert not states.take(second)
    assert not states.take("never-issued")


def test_waiting_sign_ins_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(login, "STATE_LIMIT", 3)
    states = States()
    issued = [states.issue() for _ in range(5)]
    assert len(states.pending) == 3
    assert not states.take(issued[0]) and states.take(issued[-1])


class OpenId:
    """slack_sdk's OpenID calls, answered: a code exchanged or refused, the user info."""

    def __init__(self, exchange: dict[str, Any], info: dict[str, Any]) -> None:
        self.exchange, self.info = exchange, info

    def patch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from slack_sdk.web.async_client import AsyncWebClient

        openid = self

        async def token(self: Any, **kwargs: Any) -> dict[str, Any]:
            return openid.exchange

        async def userinfo(self: Any, **kwargs: Any) -> dict[str, Any]:
            assert self.token == ACCESS_TOKEN
            return openid.info

        monkeypatch.setattr(AsyncWebClient, "openid_connect_token", token)
        monkeypatch.setattr(AsyncWebClient, "openid_connect_userInfo", userinfo)


SLACK_LOGIN = SlackLogin("1.2", SECRET, "https://da.example/", frozenset({TEAM}))


def test_slack_names_the_person_and_their_team(monkeypatch: pytest.MonkeyPatch) -> None:
    info = {"ok": True, login.USER_CLAIM: "U0ALICE01", login.TEAM_CLAIM: TEAM}
    OpenId({"ok": True, "access_token": ACCESS_TOKEN}, info).patch(monkeypatch)
    assert asyncio.run(login.slack_identity(SLACK_LOGIN, "c0de")) == ("U0ALICE01", TEAM)
    assert SLACK_LOGIN.redirect_uri() == "https://da.example/auth/slack/callback"


@pytest.mark.parametrize(
    ("exchange", "info"),
    [
        ({"ok": False, "error": "invalid_code"}, {}),
        ({"ok": True, "access_token": ACCESS_TOKEN}, {"ok": False, "error": "invalid_auth"}),
        ({"ok": True, "access_token": ACCESS_TOKEN}, {"ok": True, login.USER_CLAIM: "U1"}),
    ],
    ids=["exchange", "userinfo", "no-team"],
)
def test_a_failed_sign_in_logs_and_says_no_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    exchange: dict[str, Any],
    info: dict[str, Any],
) -> None:
    caplog.set_level(logging.DEBUG)
    OpenId(exchange, info).patch(monkeypatch)
    with pytest.raises(SignInFailed) as failed:
        asyncio.run(login.slack_identity(SLACK_LOGIN, "c0de"))
    client = TestClient(cloud_app(tmp_path), base_url="https://testserver")
    state = re.search(
        r"state=([^&]+)", client.get(login.LOGIN_PATH, follow_redirects=False).headers["location"]
    )
    assert state is not None
    response = client.get(login.CALLBACK_PATH, params={"code": "c0de", "state": state[1]})
    assert response.status_code == 400 and "set-cookie" not in response.headers
    for text in (str(failed.value), response.text, caplog.text):
        assert ACCESS_TOKEN not in text and SECRET not in text
    # The code is in the callback's URL (an access log has it, as of every OAuth callback; it is
    # good once), never in what the server says or writes of the failure.
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("data_agent")]
    assert ours and not any("c0de" in text for text in [str(failed.value), response.text, *ours])


def test_slack_sdk_s_debug_lines_are_dropped() -> None:
    """slack_sdk logs request data and response bodies (the code, the access token) at debug
    level; the sign-in's clients log through a logger that drops them."""
    assert not login.QUIET.isEnabledFor(logging.DEBUG)
    assert login.bot_client("xoxb-" + "made-up").logger is login.QUIET


def no_run(args: Any, cwd: Path) -> Any:
    raise AssertionError("no run here")


def cloud_app(tmp_path: Path, slack: SlackLogin | None = SLACK_LOGIN) -> Any:
    runs = tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    login_ = Login(KEY, slack)
    return create_app(runs, [], no_run, ui_dir=tmp_path / "ui", admin_token=TOKEN, login=login_)


def test_a_signed_in_admin_s_session_opens_the_api(tmp_path: Path) -> None:
    client = TestClient(cloud_app(tmp_path, None), base_url="https://testserver")
    assert client.get("/api/me").status_code == 401
    response = client.post(login.TOKEN_PATH, json={"token": TOKEN})
    assert response.status_code == 200
    assert client.get("/api/me").json() == {"user": None, "workspace": None, "org_admin": True}
    response = client.post(login.LOGOUT_PATH)
    assert COOKIE in response.headers["set-cookie"]
    assert client.get("/api/me").status_code == 401


@pytest.mark.parametrize("body", ['{"token": 1}', "[]", "not json", '{"token": null}'])
def test_a_token_login_of_another_shape_is_a_401_echoing_nothing(tmp_path: Path, body: str) -> None:
    client = TestClient(cloud_app(tmp_path, None), base_url="https://testserver")
    response = client.post(login.TOKEN_PATH, content=body)
    assert response.status_code == 401 and "set-cookie" not in response.headers
    assert body not in response.text


# --- Local mode and the guarded local server ------------------------------------------------


def local_app(tmp_path: Path, admin_token: str | None = None) -> Any:
    runs = tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    return create_app(runs, [], no_run, ui_dir=tmp_path / "ui", admin_token=admin_token)


def test_local_mode_is_the_org_admin_and_has_no_sign_in(tmp_path: Path) -> None:
    client = TestClient(local_app(tmp_path))
    assert client.get("/api/me").json() == {"user": None, "workspace": None, "org_admin": True}
    for response in (
        client.post(login.TOKEN_PATH, json={"token": "x"}),
        client.post(login.LOGOUT_PATH),
        client.get(login.CALLBACK_PATH, params={"code": "c", "state": "s"}),
    ):
        assert response.status_code != 200 or "set-cookie" not in response.headers
        assert "set-cookie" not in response.headers


def test_a_guarded_local_server_takes_the_bearer_only(tmp_path: Path) -> None:
    client = TestClient(local_app(tmp_path, TOKEN), base_url="https://testserver")
    response = client.post(login.TOKEN_PATH, json={"token": TOKEN})
    assert "set-cookie" not in response.headers
    cookie = login.sign(Identity(None, None, org_admin=True), KEY, TOKEN)
    assert client.get("/api/me", headers={"Cookie": f"{COOKIE}={cookie}"}).status_code == 401
    me = client.get("/api/me", headers={"Authorization": f"Bearer {TOKEN}"})
    assert me.json()["org_admin"] is True


# --- Start-up and a run's environment ---------------------------------------------------------


def test_a_run_environment_holds_no_sign_in_secret() -> None:
    environ = {
        "DATA_AGENT_SESSION_KEY": KEY,
        "DATA_AGENT_SLACK_OIDC_CLIENT_ID": "1.2",
        "DATA_AGENT_SLACK_OIDC_CLIENT_SECRET": SECRET,
        "DATA_AGENT_ADMIN_TOKEN": TOKEN,
        "PATH": "/bin",
    }
    assert cli.run_env(environ, None) == {"PATH": "/bin"}


def test_the_bot_reads_im_slack_without_the_sign_in_s_team() -> None:
    section = {"slack": {"team_id": TEAM, "bot_token_env": "B"}, "telegram": {"x": 1}}
    assert cli.bot_section(section) == {"slack": {"bot_token_env": "B"}, "telegram": {"x": 1}}
    assert cli.slack_team(section) == TEAM
    assert cli.slack_team({"slack": {"team_id": " "}}) is None
    assert cli.slack_team(None) is None


SLACK_BOT = {"slack": SimpleNamespace(tokens={"bot_token_env": "xoxb-" + "made-up"})}


@pytest.mark.parametrize(
    ("text", "team", "named"),
    [
        ('[server]\npublic_url = "https://da.example"\n', None, "[im.slack].team_id"),
        ("", TEAM, "[server].public_url"),
        ('[server]\npublic_url = "http://da.example"\n', TEAM, "[server].public_url"),
    ],
    ids=["no-team", "no-url", "plain-http"],
)
def test_sign_in_with_slack_refuses_to_start_without_its_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    text: str,
    team: str | None,
    named: str,
) -> None:
    monkeypatch.setenv("DATA_AGENT_SESSION_KEY", KEY)
    monkeypatch.setenv("DATA_AGENT_SLACK_OIDC_CLIENT_ID", "1.2")
    monkeypatch.setenv("DATA_AGENT_SLACK_OIDC_CLIENT_SECRET", SECRET)
    with pytest.raises(SystemExit) as stopped:
        cli.web_login(argparse.ArgumentParser(), config(tmp_path, text), team, SLACK_BOT)
    assert stopped.value.code == 2
    err = capsys.readouterr().err
    assert named in err and SECRET not in err and KEY not in err


def test_without_slack_only_the_session_key_is_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATA_AGENT_SESSION_KEY", KEY)
    for name in ("DATA_AGENT_SLACK_OIDC_CLIENT_ID", "DATA_AGENT_SLACK_OIDC_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    made, _ = cli.web_login(argparse.ArgumentParser(), config(tmp_path), None, None)
    assert made.slack is None and made.session_key == KEY
    assert KEY not in repr(made)


# --- Review round 1 (Codex) -------------------------------------------------------------------


@pytest.mark.parametrize("value", ["é.invalid", "a.é", "ab\x00.cd", "a b.cd"])
def test_a_cookie_beyond_base64url_is_refused_not_an_error(value: str) -> None:
    assert login.verify(value, KEY) is None
    assert identity_of({"cookie": f'{COOKIE}="{value}"'}, TOKEN, Login(KEY)) is None


def test_a_non_ascii_cookie_on_the_api_is_a_401(tmp_path: Path) -> None:
    client = TestClient(cloud_app(tmp_path), base_url="https://testserver")
    response = client.get("/api/me", headers={"Cookie": f'{COOKIE}="\\351.invalid"'})
    assert response.status_code == 401


def test_a_callback_from_another_browser_signs_no_one_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Login CSRF: someone's callback URL (their own state and code) opened in another browser
    signs that browser in as no one."""
    info = {"ok": True, login.USER_CLAIM: "U0ATTACK1", login.TEAM_CLAIM: TEAM}
    OpenId({"ok": True, "access_token": ACCESS_TOKEN}, info).patch(monkeypatch)
    app = cloud_app(tmp_path)
    attacker = TestClient(app, base_url="https://testserver")
    location = attacker.get(login.LOGIN_PATH, follow_redirects=False).headers["location"]
    state = re.search(r"state=([^&]+)", location)
    assert state is not None
    victim = TestClient(app, base_url="https://testserver")
    params = {"code": "c0de", "state": state[1]}
    response = victim.get(login.CALLBACK_PATH, params=params, follow_redirects=False)
    assert response.status_code == 400 and "set-cookie" not in response.headers
    # The browser that started it still signs in.
    response = attacker.get(login.CALLBACK_PATH, params=params, follow_redirects=False)
    assert response.status_code == 303 and attacker.cookies.get(COOKIE)


# --- Review round 2 (eng:code-review) ----------------------------------------------------------


def test_slack_out_of_reach_is_a_failed_sign_in_not_an_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from slack_sdk.web.async_client import AsyncWebClient

    async def down(self: Any, **kwargs: Any) -> Any:
        raise TimeoutError(f"slow while sending {kwargs.get('code')} {SECRET}")

    monkeypatch.setattr(AsyncWebClient, "openid_connect_token", down)
    with pytest.raises(SignInFailed) as failed:
        asyncio.run(login.slack_identity(SLACK_LOGIN, "c0de"))
    assert "TimeoutError" in str(failed.value)
    assert "c0de" not in str(failed.value) and SECRET not in str(failed.value)
