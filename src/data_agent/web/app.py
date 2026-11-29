"""Entry point of the web backend: the FastAPI app behind `data-agent web`.

Signature fixed by ticket 73 (the acceptance tests in tests/acceptance/test_web_api.py build the
app through it); tickets 77 and 78 implement it.
"""

import hmac
import json
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Protocol

import anyio
from anyio import to_thread
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from pydantic import BaseModel, ConfigDict
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Receive, Scope, Send

from data_agent.config import EffectiveConfig, default_config, resolve_git
from data_agent.git_sources import GitSources
from data_agent.settings.access import ADMIN, Access, Identity, slack_person, slack_workspace
from data_agent.settings.login import (
    CALLBACK_PATH,
    COOKIE,
    LOGIN_PATH,
    LOGOUT_PATH,
    MAX_AGE,
    STATE_COOKIE,
    STATE_SECONDS,
    TOKEN_PATH,
    Login,
    SignInFailed,
    States,
    same_token,
    sign,
    slack_identity,
    verify,
)
from data_agent.settings.resolve import Where
from data_agent.settings.store import Store
from data_agent.web.conversations import Conversations
from data_agent.web.launcher import TASK_TYPES, Launcher, Refused, StartRun
from data_agent.web.runs import RunsDir, Viewing, is_chat_platform

# Re-exported: the acceptance tests (ticket 73) import DataSource from this module.
from data_agent.web.sources import DataSource as DataSource
from data_agent.web.sources import config_sources

log = logging.getLogger(__name__)

# The built web UI: a wheel carries it (hatch_build.py); a checkout gets it from
# `pnpm --dir web build:local`.
UI_DIR = Path(__file__).parent / "static"
NOT_BUILT = (
    "The web UI is not built into this install. In a checkout, build it with "
    "`pnpm --dir web install && pnpm --dir web build:local`; a wheel built where pnpm is on PATH "
    "carries it. The API under /api works without it.\n"
)

# How often a stream looks for new events, and how long it stays silent before a keepalive.
POLL_SECONDS = 0.25
KEEPALIVE_SECONDS = 15.0

log = logging.getLogger(__name__)


class Submit(BaseModel):
    """A run from the run form. It picks no config (ticket 144): the run gets the server's, and
    a request still naming one (`config`, or any other field) is refused (422), never quietly
    run with another (decisions.md Q8)."""

    model_config = ConfigDict(extra="forbid")

    task: str
    task_type: str
    data_source: str
    # Unset: as the server's switch is (`data-agent web --no-network`, ticket 140).
    network: bool | None = None


class NewConversation(BaseModel):
    """Empty: a conversation is not made for a task type or a data source."""


class Message(BaseModel):
    text: str
    network: bool | None = None


class Service(Protocol):
    """Something running beside the app for as long as it serves (the IM bot); neither method
    raises."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...


def config_summary(config: EffectiveConfig, network: bool) -> dict[str, Any]:
    """What the run form shows of the server's config: its name, layers, main model, effort,
    limits and the network switch. Names and numbers only: no path, URL or variable."""

    def value(key: str) -> Any:
        return config.value(key)

    return {
        "name": config.name(),
        "layers": {
            name: bool(value(f"layers.{name}")) for name in ("skill", "verifiers", "context")
        },
        "model": value("roles.main"),
        "effort": value("limits.effort"),
        "max_budget_usd": value("limits.max_budget_usd"),
        "max_turns": {
            kind: value(f"limits.max_turns.{kind}") for kind in ("query", "dbt", "large")
        },
        "agent_timeout_sec": value("limits.agent_timeout_sec"),
        "network": network,
    }


def refresh_git(git: GitSources, launcher: Launcher, conversations: Conversations) -> None:
    """Pulls the server's git values again (`GitSources.refresh`: a failed pull keeps the
    previous one and logs an error) and switches the runs started from now on to the new paths:
    the config every run gets a file of and the sources' `docs`. A run going on keeps the paths
    its file names. The pulls no value points to any more are removed only while no run goes."""
    git.refresh()
    try:
        config = resolve_git(launcher.config, git.resolve)
        sources = config_sources(config)
    except ValueError as exc:
        log.error("git values pulled again but not taken: %s", exc)
        return
    with launcher.lock:
        launcher.config = config
        launcher.sources = {source.name: source for source in sources}
        conversations.sources = list(sources)
        if launcher.active() is None:
            git.prune()


# What a refused `/api` request gets (cloud-deploy ticket 153). Never the token, nor what was sent.
UNAUTHORIZED = (
    "this server needs Authorization: Bearer <DATA_AGENT_ADMIN_TOKEN> on every /api request"
)


SIGN_IN = "sign in (a session cookie) or send Authorization: Bearer <DATA_AGENT_ADMIN_TOKEN>"
# Who a request is without a credential to check (local mode, settings detail 12).
LOCAL = ADMIN

# What a request about a run the person may not see gets (S8, contract 9 of ticket 157): 403,
# nothing of the run.
NOT_SHOWN = "you may not see this run"
# A chat platform's conversation on the web (S8): looked at, never added to or stopped there.
READ_ONLY = "this conversation is a chat platform's: the web only shows it; reply in its thread"


def authorized(headers: Mapping[str, str], admin_token: str) -> bool:
    """Whether a request's headers carry the admin token: `Authorization: Bearer <token>`, the
    scheme in any case, the token compared whole in constant time. An empty token lets no one
    in."""
    scheme, _, given = headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        return False
    return same_token(given, admin_token)


def identity_of(
    headers: Mapping[str, str], admin_token: str, login: Login | None = None
) -> Identity | None:
    """Who a request is; None when it carries no good credential. The one place a request's
    credential is checked: the admin token as a bearer (`authorized`), the organisation admin;
    with `login` (cloud mode, settings ticket 159), else the session cookie (`login.verify`), of
    a Slack workspace the config still lists."""
    if authorized(headers, admin_token):
        return ADMIN
    if login is None:
        return None
    value = cookie_parser(headers.get("cookie", "")).get(COOKIE)
    if not value:
        return None
    identity = verify(value, login.session_key, admin_token)
    if identity is None or identity.org_admin:
        return identity
    teams = login.slack.teams if login.slack is not None else frozenset[str]()
    if identity.workspace not in {slack_workspace(team) for team in teams}:
        return None
    return identity


def is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


class RequireToken:
    """ASGI middleware: every `/api` request without a credential (`identity_of`) is answered
    401 before any route, body or id is looked at; one with it carries its `Identity` as
    `request.state.identity`. `/healthz`, `/auth/*`, the UI's page and `/assets/*` are served
    without a credential (the sign-in page must open, settings 159 and 160)."""

    def __init__(self, app: ASGIApp, admin_token: str, login: Login | None = None) -> None:
        self.app = app
        self.admin_token = admin_token
        self.login = login

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and is_api(scope["path"]):
            headers = {
                name.decode("latin-1").lower(): value.decode("latin-1")
                for name, value in scope["headers"]
            }
            identity = identity_of(headers, self.admin_token, self.login)
            if identity is None:
                response = JSONResponse(
                    {"detail": UNAUTHORIZED if self.login is None else SIGN_IN},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
                await response(scope, receive, send)
                return
            scope.setdefault("state", {})["identity"] = identity
        await self.app(scope, receive, send)


def identity(request: Request) -> Identity:
    """The request's `Identity` (`RequireToken`); `LOCAL` when no credential is asked."""
    found = getattr(request.state, "identity", None)
    return found if isinstance(found, Identity) else LOCAL


def who(person: Identity, access: Access | None = None) -> dict[str, Any]:
    """`GET /api/me`'s answer: `{"user", "workspace", "org_admin"}`; without `access`, only
    `person.org_admin` makes an admin."""
    admin = access.is_org_admin(person) if access is not None else person.org_admin
    return {"user": person.user, "workspace": person.workspace, "org_admin": admin}


def where_of(person: Identity) -> Where | None:
    """Where a web run of `person` is (settings detail 5): org < their workspace < their own
    layer; None (the org layer) for the admin token and local mode."""
    if person.user is None:
        return None
    return Where(workspace=person.workspace, user=person.personal_scope())


def create_app(
    runs_dir: Path,
    data_sources: Sequence[DataSource],
    start_run: StartRun,
    ui_dir: Path = UI_DIR,
    config: EffectiveConfig | None = None,
    network: bool | None = None,
    store: Store | None = None,
    admin_token: str | None = None,
    login: Login | None = None,
    access: Access | None = None,
    git: GitSources | None = None,
    refresh_seconds: float | None = None,
) -> FastAPI:
    """The app serving the runs under `runs_dir` (one subdirectory per run, named by run id, holding
    its event file), starting new runs through `start_run`, and serving the built web UI from
    `ui_dir`. ValueError when a dbt run could not copy a source's project into its own working
    directory (`check_layout`). `config` is the server's effective config (data_agent.config;
    None: the code defaults, no file read): every run, of the run form or a conversation, gets a
    file of it in its directory as `--config` (`Launcher.config_args`), so its `[mcp]` servers
    too (ticket 116), its `${VAR}` references as written. With `network` off (`data-agent web
    --no-network`, ticket 140) no run has the network, and a request asking for it is refused
    (409); on, a run has it unless its request turns it off. None: the config's
    `[sandbox].network`, on when it says nothing (ADR-0010); ValueError when it is on against
    the config's `policy.network = false`. `store`: the settings store (data_agent.settings,
    ticket 158), whose layers over `config` each run gets as they are when it starts (None: the
    config alone). With `admin_token` (`data-agent web` in cloud mode or off the loopback
    address, cloud-deploy ticket 153), every `/api` request must carry it as a bearer
    (`RequireToken`); an empty one lets no request in. None: no credential is asked, and every
    request is the organisation admin (`LOCAL`). With `login` too (cloud mode, settings ticket
    159), people sign in (`add_login`) and a session cookie stands for the bearer; a run from the
    web gets the settings of the person who asks (`where_of`). `access`: the permission check
    `GET /api/me` and the settings page (ticket 160) ask (None: no Slack client, `[server]
    .org_admins` only). `GET /healthz` answers `{"ready": true}` either way. With `git` (the
    puller of `config`'s git values, already pulled, ticket 154) and `refresh_seconds`
    (`[server].refresh`), the app pulls them again at that interval while it serves
    (`refresh_git`); a run gets the store's layers over the config of the latest pull."""
    config = default_config() if config is None else config
    if network is None:
        network = config.value("sandbox.network") is not False
    elif network and config.value("policy.network") is False:
        raise ValueError("policy.network: the config's policy turns the network off")
    runs = RunsDir(runs_dir)
    launcher = Launcher(runs, data_sources, start_run, config, network, store)
    conversations = Conversations(runs, launcher, data_sources)
    # What `data-agent web --im` attaches (data_agent.im.service.start): started once the app
    # serves, stopped before the launcher stops the run that is left.
    services: list[Service] = []

    async def refresh_loop(every: float) -> None:
        assert git is not None
        while True:
            await anyio.sleep(every)
            # Abandoned on shutdown: a pull may take up to its timeout, the server need not.
            try:
                await to_thread.run_sync(
                    refresh_git, git, launcher, conversations, abandon_on_cancel=True
                )
            except Exception:
                # The server goes on serving its previous pulls.
                log.exception("pulling the git values again failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        for service in services:
            await service.start()
        async with anyio.create_task_group() as tasks:
            if git is not None and refresh_seconds is not None:
                tasks.start_soon(refresh_loop, refresh_seconds)
            yield
            tasks.cancel_scope.cancel()
        for service in reversed(services):
            await service.stop()
        # The server leaves no run it started behind.
        await to_thread.run_sync(launcher.shutdown)

    app = FastAPI(title="data-agent", lifespan=lifespan)
    access = Access(config, {}) if access is None else access
    if admin_token is not None:
        app.add_middleware(RequireToken, admin_token=admin_token, login=login)
        if login is not None:
            add_login(app, login, admin_token)
    app.state.runs = runs
    app.state.conversations = conversations
    app.state.services = services
    app.state.access = access
    viewing = Viewing(store, access)

    async def shown(request: Request, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The conversation rows with only the turns the person may see (`Viewing`); a row left
        with none is left out, but a web conversation of no turn yet its owner sees."""
        person = identity(request)
        if access.is_org_admin(person):
            return rows
        seen = await viewing.visible(
            person, [turn["run_id"] for row in rows for turn in row["turns"]]
        )
        empty = [row["id"] for row in rows if not row["turns"] and not row["single_run"]]
        made = await to_thread.run_sync(viewing.conversation_entries, empty)
        kept: list[dict[str, Any]] = []
        for row in rows:
            turns = [turn for turn in row["turns"] if turn["run_id"] in seen]
            if turns:
                kept.append({**row, "turns": turns})
            elif row["id"] in made and await viewing.allows(person, made[row["id"]]):
                kept.append(row)
        return kept

    async def check_run(request: Request, run_id: str) -> None:
        """403 unless the person may see the run."""
        if not await viewing.visible(identity(request), [run_id]):
            raise HTTPException(403, NOT_SHOWN)

    async def check_conversation(request: Request, conversation: str, *, sending: bool) -> None:
        """403 on a conversation the person may not see; `sending` (a message), also on a chat
        platform's (S8: the web only shows it). With people signing in (`login`) and a store, a
        conversation that was not made on the web is a chat platform's too, whether its turns are
        in the index or not yet (its thread's first message was refused, a turn the adapter has
        not recorded yet, one from before the index); without sign-in (local mode) a web
        conversation from before the index takes messages as it did. An id that is no
        conversation is left to the route (404, 400)."""
        row = await to_thread.run_sync(conversations.row, conversation)
        if row is None:
            return
        if sending:
            turns = [turn["run_id"] for turn in row["turns"]]
            entries = await to_thread.run_sync(viewing.entries, turns)
            if any(is_chat_platform(entry) for entry in entries.values()):
                raise HTTPException(403, READ_ONLY)
            elsewhere = login is not None and store is not None and not row["single_run"]
            if elsewhere and not await to_thread.run_sync(viewing.made_on_web, conversation):
                raise HTTPException(403, READ_ONLY)
        if not await shown(request, [row]):
            raise HTTPException(403, NOT_SHOWN)

    summary = config_summary(config, network)

    @app.get("/api/me")
    def me(request: Request) -> dict[str, Any]:
        """Who the request is: `{"user", "workspace", "org_admin"}`."""
        return who(identity(request), access)

    @app.get("/api/options")
    def options() -> dict[str, Any]:
        """What the run form offers: data sources by name only, never their connections; and
        the summary of the server's config every run gets (`config_summary`), which the form
        shows in place of a config to pick (ticket 144)."""
        return {
            "data_sources": [source.name for source in data_sources],
            "task_types": list(TASK_TYPES),
            "config": summary,
        }

    @app.get("/api/runs")
    async def list_runs(request: Request) -> list[dict[str, Any]]:
        """Every run the person may see (`Viewing`), newest first."""
        rows = await to_thread.run_sync(runs.summaries)
        seen = await viewing.visible(identity(request), [row["id"] for row in rows])
        return [row for row in rows if row["id"] in seen]

    @app.get("/api/runs/{run_id}/events", response_model=None)
    async def read_events(
        run_id: str,
        request: Request,
        after: int = -1,
        last_event_id: Annotated[int | None, Header()] = None,
    ) -> Response:
        """The run's events after the cursor: as JSON, or as an SSE stream when the client asks
        for `text/event-stream` (the cursor is then its `Last-Event-ID`, when it sends one). 403
        for a run the person may not see, checked once before a stream opens."""
        if runs.run_dir(run_id) is None:
            raise HTTPException(404, f"no run {run_id}")
        await check_run(request, run_id)
        if "text/event-stream" in request.headers.get("accept", ""):
            cursor = after if last_event_id is None else last_event_id
            return StreamingResponse(
                stream(runs, run_id, cursor, request), media_type="text/event-stream"
            )
        chunk = await to_thread.run_sync(runs.read, run_id)
        events = chunk.events if chunk is not None else []
        return JSONResponse({"events": [event for event in events if event["seq"] > after]})

    @app.post("/api/runs", status_code=201)
    async def submit(body: Submit, request: Request) -> dict[str, str]:
        """Starts a run, with the settings of the person who asks (`where_of`); the data source
        is named, never given as a connection."""
        person = identity(request)
        start = partial(launcher.submit, network=body.network, where=where_of(person), owner=person)
        try:
            run_id = await to_thread.run_sync(
                start,
                body.task,
                body.task_type,
                body.data_source,
            )
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        return {"id": run_id}

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel(run_id: str, request: Request) -> dict[str, Any]:
        """Stops the run; answers with its row as it ended. 403 for a run the person may not
        see (a chat platform's run too may be stopped here by whoever sees it, as in its
        thread)."""
        if runs.run_dir(run_id) is not None:
            await check_run(request, run_id)
        try:
            return await to_thread.run_sync(launcher.cancel, run_id)
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    @app.get("/api/conversations")
    async def list_conversations(request: Request) -> list[dict[str, Any]]:
        """Every conversation, and every run in none as a conversation of one turn, with only
        what the person may see (`shown`)."""
        return await shown(request, await to_thread.run_sync(conversations.rows))

    @app.get("/api/conversations/{conversation}")
    async def conversation_row(conversation: str, request: Request) -> dict[str, Any]:
        """The conversation's row with the turns the person may see; 403 when that is none."""
        row = await to_thread.run_sync(conversations.row, conversation)
        if row is None:
            raise HTTPException(404, f"no conversation {conversation}")
        kept = await shown(request, [row])
        if not kept:
            raise HTTPException(403, NOT_SHOWN)
        return kept[0]

    @app.post("/api/conversations", status_code=201)
    async def new_conversation(_: NewConversation, request: Request) -> dict[str, str]:
        """Takes no task type and no data source: a turn gets every configured source. The
        conversation is the person's who makes it."""
        made = partial(conversations.create, identity(request))
        return {"id": await to_thread.run_sync(made)}

    @app.post("/api/conversations/{conversation}/messages")
    async def send(conversation: str, body: Message, request: Request) -> JSONResponse:
        """A new turn (201) when none is running, else a steer into the running one (202). A new
        turn has the settings of the person who sends it (`where_of`). 403 on a chat platform's
        conversation (S8: reply in its thread) and on one the person may not see."""
        await check_conversation(request, conversation, sending=True)
        person = identity(request)
        send_turn = partial(conversations.send, owner=person)
        try:
            sent = await to_thread.run_sync(
                send_turn, conversation, body.text, body.network, where_of(person)
            )
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        return JSONResponse(sent, status_code=201 if sent["kind"] == "turn" else 202)

    @app.post("/api/conversations/{conversation}/cancel")
    async def cancel_turn(conversation: str, request: Request) -> dict[str, Any]:
        """Stops the running turn; answers with the conversation's row, only the turns the
        person may see (`shown`). 403 on a conversation the person may not see."""
        await check_conversation(request, conversation, sending=False)
        try:
            row = await to_thread.run_sync(conversations.cancel, conversation)
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        kept = await shown(request, [row])
        return kept[0] if kept else {**row, "turns": []}

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        """For a load balancer or `docker compose`: no credential, only whether it serves.
        Before `serve_ui`, whose catch-all route would take it."""
        return {"ready": True}

    serve_ui(app, ui_dir)
    return app


def add_login(app: FastAPI, login: Login, admin_token: str) -> None:
    """The sign-in routes (settings ticket 159; data_agent.settings.login), registered before
    `serve_ui`, whose catch-all route would take them:

    - `POST /auth/token` `{"token": ...}`: the admin token gives an organisation admin's session
      (200); anything else 401. The body is read here, never echoed back.
    - `POST /auth/logout`: the session cookie cleared.
    - With Sign in with Slack (`login.slack`): `GET /auth/slack/login` redirects to Slack with
      a fresh one-time `state`; `GET /auth/slack/callback` checks the state (400), has Slack
      complete the sign-in, refuses a workspace the config does not list (403) and otherwise
      sets the session and redirects to `/`. Only a sign-in that succeeds sets a cookie."""
    states = States()

    def signed_in(person: Identity, response: Response) -> Response:
        response.set_cookie(
            COOKIE,
            sign(person, login.session_key, admin_token),
            max_age=MAX_AGE,
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    @app.post(TOKEN_PATH, include_in_schema=False)
    async def token_login(request: Request) -> Response:
        try:
            body = await request.json()
        except ValueError:
            body = None
        given = body.get("token") if isinstance(body, dict) else None
        if not isinstance(given, str) or not same_token(given, admin_token):
            return JSONResponse({"detail": "wrong token"}, status_code=401)
        return signed_in(ADMIN, JSONResponse(who(ADMIN)))

    @app.post(LOGOUT_PATH, include_in_schema=False)
    def logout() -> Response:
        response = JSONResponse({"signed_out": True})
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return response

    slack = login.slack
    if slack is None:
        return

    @app.get(LOGIN_PATH, include_in_schema=False)
    def slack_login() -> Response:
        state = states.issue()
        response = RedirectResponse(slack.authorize_url(state), status_code=302)
        # Binds the state to this browser (login CSRF); left to expire, as the state is used
        # once on the server, so the callback sets nothing but the session.
        response.set_cookie(
            STATE_COOKIE,
            state,
            max_age=STATE_SECONDS,
            path=CALLBACK_PATH,
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    @app.get(CALLBACK_PATH, include_in_schema=False)
    async def slack_callback(request: Request, code: str = "", state: str = "") -> Response:
        started = request.cookies.get(STATE_COOKIE, "")
        # This browser's own state first: another's callback URL does not use the state up.
        same_browser = bool(state) and hmac.compare_digest(started.encode(), state.encode())
        if not same_browser or not states.take(state):
            raise HTTPException(400, "this sign-in was not started here, or took too long")
        if not code:
            raise HTTPException(400, "Slack sent no code")
        try:
            user, team = await slack_identity(slack, code)
        except SignInFailed as exc:
            log.warning("Sign in with Slack failed: %s", exc)
            raise HTTPException(400, "Slack did not complete the sign-in") from None
        if team not in slack.teams:
            log.info("Sign in with Slack refused: workspace %s is not this server's", team)
            raise HTTPException(403, "this Slack workspace is not one this server serves")
        person = slack_person(user, team)
        return signed_in(person, RedirectResponse("/", status_code=303))


def serve_ui(app: FastAPI, ui_dir: Path) -> None:
    """The UI's bundle under `/assets/`, and its page at every other address outside `/api/`: the
    app routes in the browser, so a reload of `/runs/<id>` gets the page too. Registered after the
    API, so it never shadows an API route."""
    root = ui_dir.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        if path.startswith("assets/"):
            file = (root / path).resolve()
            if file.is_relative_to(root) and file.is_file():
                # Vite names each bundle file by its content hash.
                return FileResponse(file, headers={"Cache-Control": "max-age=31536000, immutable"})
            raise HTTPException(404, "Not Found")
        index = root / "index.html"
        if not index.is_file():
            return PlainTextResponse(NOT_BUILT, status_code=503)
        # Revalidated each time, so a new install's page names its new bundle.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


async def stream(runs: RunsDir, run_id: str, cursor: int, request: Request) -> AsyncIterator[str]:
    """SSE after SignalPilot's run stream (docs/research/2026-11-01-upstream-web-ui.md "后端"):
    the backlog after the cursor, then each new event as the run appends it, one frame per event
    with its `seq` as the frame id; the stream closes once the `result` event is sent, or once a run
    this server saw exit without one has nothing more to send. While nothing arrives it sends a
    comment line now and then, so proxies and browsers keep the connection."""
    offset = 0
    idle = 0.0
    while not await request.is_disconnected():
        # Checked before the read: the record says a run ended only after its process exited.
        ended = await to_thread.run_sync(runs.ended, run_id)
        chunk = await to_thread.run_sync(runs.read, run_id, offset)
        if chunk is None or not chunk.events:
            if ended:
                return
            await anyio.sleep(POLL_SECONDS)
            idle += POLL_SECONDS
            if idle >= KEEPALIVE_SECONDS:
                idle = 0.0
                yield ": keepalive\n\n"
            continue
        offset, idle = chunk.offset, 0.0
        for event in chunk.events:
            if event["seq"] > cursor:
                yield f"id: {event['seq']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
        if any(event["type"] == "result" for event in chunk.events):
            return
