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
    Response,
    StreamingResponse,
)
from pydantic import BaseModel, ConfigDict
from starlette.types import ASGIApp, Receive, Scope, Send

from data_agent.config import EffectiveConfig, default_config, resolve_git
from data_agent.git_sources import GitSources
from data_agent.settings.store import Store
from data_agent.web.conversations import Conversations
from data_agent.web.launcher import TASK_TYPES, Launcher, Refused, StartRun
from data_agent.web.runs import RunsDir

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


def authorized(headers: Mapping[str, str], admin_token: str) -> bool:
    """Whether a request's headers carry the admin token: `Authorization: Bearer <token>`, the
    scheme in any case, the token compared whole in constant time. An empty token lets no one
    in. The one place a request's credential is checked: settings ticket 159 adds the session
    cookie here."""
    if not admin_token:
        return False
    scheme, _, given = headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not given:
        return False
    return hmac.compare_digest(given.encode(), admin_token.encode())


def is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


class RequireToken:
    """ASGI middleware: every `/api` request without the admin token (`authorized`) is answered
    401 before any route, body or id is looked at. `/healthz`, the UI's page and `/assets/*`
    are served without a credential (the sign-in page must open, settings 159 and 160)."""

    def __init__(self, app: ASGIApp, admin_token: str) -> None:
        self.app = app
        self.admin_token = admin_token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and is_api(scope["path"]):
            headers = {
                name.decode("latin-1").lower(): value.decode("latin-1")
                for name, value in scope["headers"]
            }
            if not authorized(headers, self.admin_token):
                response = JSONResponse(
                    {"detail": UNAUTHORIZED},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(
    runs_dir: Path,
    data_sources: Sequence[DataSource],
    start_run: StartRun,
    ui_dir: Path = UI_DIR,
    config: EffectiveConfig | None = None,
    network: bool | None = None,
    store: Store | None = None,
    admin_token: str | None = None,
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
    (`RequireToken`); an empty one lets no request in. None: no credential is asked.
    `GET /healthz` answers `{"ready": true}` either way. With `git` (the puller of `config`'s git
    values, already pulled, ticket 154) and `refresh_seconds` (`[server].refresh`), the app
    pulls them again at that interval while it serves (`refresh_git`); a run gets the store's
    layers over the config of the latest pull."""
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
    if admin_token is not None:
        app.add_middleware(RequireToken, admin_token=admin_token)
    app.state.runs = runs
    app.state.conversations = conversations
    app.state.services = services

    summary = config_summary(config, network)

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
    async def list_runs() -> list[dict[str, Any]]:
        return await to_thread.run_sync(runs.summaries)

    @app.get("/api/runs/{run_id}/events", response_model=None)
    async def read_events(
        run_id: str,
        request: Request,
        after: int = -1,
        last_event_id: Annotated[int | None, Header()] = None,
    ) -> Response:
        """The run's events after the cursor: as JSON, or as an SSE stream when the client asks
        for `text/event-stream` (the cursor is then its `Last-Event-ID`, when it sends one)."""
        if runs.run_dir(run_id) is None:
            raise HTTPException(404, f"no run {run_id}")
        if "text/event-stream" in request.headers.get("accept", ""):
            cursor = after if last_event_id is None else last_event_id
            return StreamingResponse(
                stream(runs, run_id, cursor, request), media_type="text/event-stream"
            )
        chunk = await to_thread.run_sync(runs.read, run_id)
        events = chunk.events if chunk is not None else []
        return JSONResponse({"events": [event for event in events if event["seq"] > after]})

    @app.post("/api/runs", status_code=201)
    async def submit(body: Submit) -> dict[str, str]:
        """Starts a run; the data source is named, never given as a connection."""
        try:
            run_id = await to_thread.run_sync(
                partial(launcher.submit, network=body.network),
                body.task,
                body.task_type,
                body.data_source,
            )
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        return {"id": run_id}

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel(run_id: str) -> dict[str, Any]:
        """Stops the run; answers with its row as it ended."""
        try:
            return await to_thread.run_sync(launcher.cancel, run_id)
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    @app.get("/api/conversations")
    async def list_conversations() -> list[dict[str, Any]]:
        """Every conversation, and every run in none as a conversation of one turn."""
        return await to_thread.run_sync(conversations.rows)

    @app.get("/api/conversations/{conversation}")
    async def conversation_row(conversation: str) -> dict[str, Any]:
        row = await to_thread.run_sync(conversations.row, conversation)
        if row is None:
            raise HTTPException(404, f"no conversation {conversation}")
        return row

    @app.post("/api/conversations", status_code=201)
    async def new_conversation(_: NewConversation) -> dict[str, str]:
        """Takes no task type and no data source: a turn gets every configured source."""
        return {"id": await to_thread.run_sync(conversations.create)}

    @app.post("/api/conversations/{conversation}/messages")
    async def send(conversation: str, body: Message) -> JSONResponse:
        """A new turn (201) when none is running, else a steer into the running one (202)."""
        try:
            sent = await to_thread.run_sync(
                conversations.send, conversation, body.text, body.network
            )
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        return JSONResponse(sent, status_code=201 if sent["kind"] == "turn" else 202)

    @app.post("/api/conversations/{conversation}/cancel")
    async def cancel_turn(conversation: str) -> dict[str, Any]:
        """Stops the running turn; answers with the conversation's row."""
        try:
            return await to_thread.run_sync(conversations.cancel, conversation)
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        """For a load balancer or `docker compose`: no credential, only whether it serves.
        Before `serve_ui`, whose catch-all route would take it."""
        return {"ready": True}

    serve_ui(app, ui_dir)
    return app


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
