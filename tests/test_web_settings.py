"""The settings page's API (settings ticket 160; data_agent.web.app `add_settings`): what the
acceptance tests (tests/acceptance/test_settings_api.py, test_settings_seed.py) do not reach. A
refusal leaves the store as it was; no response holds a connection, a password or a secret's
value; a value the policy refuses that the store already holds still shows and can be fixed;
who reads which layer; the writer of a change no one person makes; the run form's options by
the person's settings; and the sign-in page's methods."""

from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient

from data_agent.config import EffectiveConfig, load_effective_config, parts_of, resolve_git
from data_agent.settings import login
from data_agent.settings.access import Access, Identity
from data_agent.settings.login import COOKIE, Login, SlackLogin
from data_agent.settings.store import ORG, Store, open_store
from data_agent.web.app import LOCAL_WRITER, create_app
from data_agent.web.sources import config_sources

KEY = "ses-" + "Hn3e" + "-made-up-key"
TOKEN = "adm-" + "Pz6u" + "-made-up-token"
SECRET = "oidc-" + "Kc9a" + "-made-up"
PASSWORD = "pw-" + "Ue4j" + "-made-up"
PG_URL = f"postgresql://agent:{PASSWORD}@db.example:5432/shop"
PG_ENV = "DATA_AGENT_TEST_SETTINGS_PG"
MCP_ENV = "DATA_AGENT_MCP_TEST_SETTINGS"
MCP_VALUE = "mcp-" + "Rw2b" + "-made-up"
TEAM = "T0ACME001"
WS = f"workspace:slack:{TEAM}"
SALES = f"channel:slack:{TEAM}:C0SALES01"
ROOT = "slack:U0ROOT001"
ALICE = Identity("slack:U0ALICE01", WS)
EVE = Identity("slack:U0EVE0099", WS)
ROOT_ID = Identity(ROOT, WS)


class Slack:
    """Slack's answers about the workspace's people (data_agent.settings.access.SlackClient)."""

    async def users_info(self, *, user: str) -> dict[str, Any]:
        return {"ok": True, "user": {"id": user, "team_id": TEAM, "is_admin": False}}

    async def conversations_members(
        self, *, channel: str, cursor: str | None = None
    ) -> dict[str, Any]:
        members = ["U0ALICE01"] if channel == "C0SALES01" else []
        return {"ok": True, "members": members, "response_metadata": {"next_cursor": ""}}


def no_run(args: Any, cwd: Path) -> Any:
    raise AssertionError("no run is started here")


def setup(
    tmp_path: Path, text: str = "", environ: dict[str, str] | None = None
) -> tuple[EffectiveConfig, Store, Path]:
    db = tmp_path / "shop.duckdb"
    duckdb.connect(str(db)).close()
    project = tmp_path / "warehouse_dbt"
    project.mkdir()
    path = tmp_path / "config.toml"
    path.write_text(
        f'[sources.shop]\nkind = "duckdb"\npath = "{db}"\n\n'
        f'[sources.warehouse]\nkind = "postgres"\nenv = "{PG_ENV}"\n'
        f'dbt_project = "{project}"\n\n'
        f'[server]\norg_admins = ["{ROOT}"]\n\n{text}',
        encoding="utf-8",
    )
    config = load_effective_config([path], environ or {}, {})
    runs = tmp_path / "runs"
    runs.mkdir()
    return config, open_store(tmp_path / "settings.sqlite", config), runs


def cloud_app(config: EffectiveConfig, store: Store, runs: Path) -> Any:
    slack = SlackLogin("1.2", SECRET, "https://da.example", frozenset({TEAM}))
    return create_app(
        runs,
        config_sources(config),
        no_run,
        ui_dir=runs / "ui",
        config=config,
        store=store,
        admin_token=TOKEN,
        login=Login(KEY, slack),
        access=Access(config, {WS: Slack()}),
    )


def client_of(app: Any, person: Identity) -> TestClient:
    client = TestClient(app, base_url="https://testserver")
    client.cookies.set(COOKIE, login.sign(person, KEY, TOKEN if person.org_admin else ""))
    return client


def write(client: TestClient, scope: str, key: str, value: Any) -> Any:
    return client.put("/api/settings", params={"scope": scope}, json={"key": key, "value": value})


def snapshot(store: Store, *scopes: str) -> Any:
    return [(store.overrides(scope), store.history(scope)) for scope in scopes]


def test_a_refused_write_leaves_the_store_and_its_history_as_they_were(tmp_path: Path) -> None:
    config, store, runs = setup(tmp_path, "[policy]\nmax_budget_usd = 2.0\n")
    app = cloud_app(config, store, runs)
    alice, eve, root = (client_of(app, p) for p in (ALICE, EVE, ROOT_ID))
    before = snapshot(store, ORG, WS, SALES)
    refusals = [
        (alice, ORG, "limits.effort", "high", 403),
        (alice, SALES, "roles.main", "deepseek-v4-pro", 403),
        (alice, SALES, "server.port", 9000, 403),
        (alice, SALES, "sources.shop.path", "/elsewhere.duckdb", 403),
        (eve, SALES, "instructions.text", "x", 403),
        (root, SALES, "limits.max_budget_usd", 5.0, 422),
        (root, SALES, "roles.main", "no-such-model", 422),
        (root, SALES, "limits.max_turns.query", "many", 422),
        (root, SALES, "no.such.key", 1, 403),
    ]
    for client, scope, key, value, status in refusals:
        response = write(client, scope, key, value)
        assert response.status_code == status, (key, response.text)
    response = alice.post("/api/settings/use-file", params={"scope": ORG}, json={"keys": ["a"]})
    assert response.status_code == 403
    assert snapshot(store, ORG, WS, SALES) == before


def test_no_response_holds_a_connection_a_password_or_a_secrets_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(PG_ENV, PG_URL)
    monkeypatch.setenv(MCP_ENV, MCP_VALUE)
    text = (
        f'[mcp.servers.acme]\ntype = "http"\nurl = "https://mcp.example"\n'
        f'allowedTools = ["*"]\nheaders = {{ Authorization = "Bearer ${{{MCP_ENV}}}" }}\n'
    )
    config, store, runs = setup(tmp_path, text, {MCP_ENV: MCP_VALUE})
    root = client_of(cloud_app(config, store, runs), ROOT_ID)
    body = root.get("/api/settings", params={"scope": ORG})
    assert body.status_code == 200, body.text
    sources = {row["name"]: row for row in body.json()["sources"]}
    assert sources == {
        "shop": {"name": "shop", "kind": "duckdb", "read_only": True, "open": True},
        "warehouse": {"name": "warehouse", "kind": "postgres", "read_only": False, "open": True},
    }
    keys = {row["key"] for row in body.json()["keys"]}
    assert not [key for key in keys if key.startswith("sources.")]
    assert "mcp.servers.acme.headers.Authorization" not in keys
    assert not [key for key in keys if key.endswith("api_key")]
    options = root.get("/api/options")
    for response in (body, options, root.get("/api/settings/history", params={"scope": ORG})):
        for secret in (PG_URL, PASSWORD, PG_ENV, MCP_VALUE, MCP_ENV, "shop.duckdb"):
            assert secret not in response.text, (response.url, secret)


def test_a_stored_value_the_policy_refuses_shows_and_can_be_fixed(tmp_path: Path) -> None:
    config, store, runs = setup(tmp_path, "[policy]\nmax_budget_usd = 2.0\n")
    store.set(ORG, "limits.max_budget_usd", 5.0, by=ROOT)
    store.set(ORG, "limits.effort", "high", by=ROOT)
    root = client_of(cloud_app(config, store, runs), ROOT_ID)
    body = root.get("/api/settings", params={"scope": ORG}).json()
    assert [e["key"] for e in body["errors"]] == ["limits.max_budget_usd"]
    assert "policy.max_budget_usd" in body["errors"][0]["detail"]
    keys = {row["key"]: row for row in body["keys"]}
    assert keys["limits.effort"]["value"] == "high"
    # The options still answer (the run itself is refused, 400).
    assert root.get("/api/options").status_code == 200
    # Another key's write goes through, and so does the fix.
    assert write(root, ORG, "limits.effort", "low").status_code == 200
    response = write(root, ORG, "limits.max_budget_usd", 1.5)
    assert response.status_code == 200, response.text
    assert response.json()["errors"] == []
    assert store.get(ORG, "limits.max_budget_usd") == 1.5


def test_a_stored_value_a_later_lock_refuses_can_be_taken_away(tmp_path: Path) -> None:
    config, store, runs = setup(tmp_path, "[policy]\nnetwork = false\n")
    store.set(ORG, "sandbox.network", True, by=ROOT)
    app = cloud_app(config, store, runs)
    root, alice = client_of(app, ROOT_ID), client_of(app, ALICE)
    body = root.get("/api/settings", params={"scope": ORG}).json()
    assert [e["key"] for e in body["errors"]] == ["sandbox.network"]
    network = next(r for r in body["keys"] if r["key"] == "sandbox.network")
    assert (network["locked"], network["editable"], network["resettable"]) == (True, False, True)
    # Alice may not change the org layer, so has nothing to take away there.
    row = next(
        r
        for r in alice.get("/api/settings", params={"scope": ORG}).json()["keys"]
        if r["key"] == "sandbox.network"
    )
    assert row["resettable"] is False
    response = write(root, ORG, "sandbox.network", None)
    assert response.status_code == 200, response.text
    assert response.json()["errors"] == []
    assert store.get(ORG, "sandbox.network") is None


def test_the_files_values_go_only_where_the_admin_may_write(tmp_path: Path) -> None:
    config, store, runs = setup(tmp_path, '[limits]\neffort = "low"\n')
    bob = "user:slack:U0BOB0002"
    store.set(bob, "limits.effort", "high", by="slack:U0BOB0002")
    root = client_of(cloud_app(config, store, runs), ROOT_ID)
    before = snapshot(store, bob)
    response = root.post(
        "/api/settings/use-file", params={"scope": bob}, json={"keys": ["limits.effort"]}
    )
    assert response.status_code == 403, response.text
    assert snapshot(store, bob) == before


def test_a_null_value_takes_the_layers_override_away(tmp_path: Path) -> None:
    config, store, runs = setup(tmp_path)
    alice = client_of(cloud_app(config, store, runs), ALICE)
    assert write(alice, SALES, "instructions.text", "Euros.").status_code == 200
    response = write(alice, SALES, "instructions.text", None)
    assert response.status_code == 200, response.text
    assert store.get(SALES, "instructions.text") is None
    row = next(r for r in response.json()["keys"] if r["key"] == "instructions.text")
    assert (row["value"], row["source"]) == (None, None)
    assert [c.after for c in store.history(SALES)] == ["Euros.", None]


def test_who_reads_which_layer(tmp_path: Path) -> None:
    config, store, runs = setup(tmp_path)
    app = cloud_app(config, store, runs)
    alice, root = client_of(app, ALICE), client_of(app, ROOT_ID)
    other = "channel:slack:T0GLOBEX2:C0X"
    for scope, status in (
        (ORG, 200),
        (WS, 200),
        (SALES, 200),
        ("user:slack:U0ALICE01", 200),
        ("user:slack:U0BOB0002", 403),
        (other, 403),
        ("nowhere", 422),
    ):
        for path in ("/api/settings", "/api/settings/history"):
            response = alice.get(path, params={"scope": scope})
            assert response.status_code == status, (path, scope, response.text)
    assert root.get("/api/settings", params={"scope": "user:slack:U0BOB0002"}).status_code == 200
    # A person's own layer: behaviour keys only, theirs to change.
    keys = {
        row["key"]: row
        for row in alice.get("/api/settings", params={"scope": "user:slack:U0ALICE01"}).json()[
            "keys"
        ]
    }
    assert keys["limits.effort"]["editable"] is True
    assert keys["roles.main"]["editable"] is False


def test_local_mode_writes_as_the_local_admin(tmp_path: Path) -> None:
    config, store, runs = setup(tmp_path)
    app = create_app(runs, config_sources(config), no_run, config=config, store=store)
    client = TestClient(app)
    body = client.get("/api/settings", params={"scope": ORG}).json()
    keys = {row["key"]: row for row in body["keys"]}
    assert keys["roles.main"]["editable"] is True
    assert keys["roles.main"]["choices"] == ["deepseek-flash", "deepseek-v4-pro"]
    assert keys["server.port"]["kind"] == "deployment"
    assert write(client, ORG, "roles.main", "deepseek-v4-pro").status_code == 200
    assert store.history(ORG)[-1].user == LOCAL_WRITER
    assert client.post(
        "/api/settings/use-file", params={"scope": ORG}, json={"keys": ["roles.main"]}
    ).json()["keys"]
    assert store.get(ORG, "roles.main") is None


def test_without_a_store_the_settings_are_not_found(tmp_path: Path) -> None:
    config, _, runs = setup(tmp_path)
    client = TestClient(create_app(runs, config_sources(config), no_run, config=config))
    assert client.get("/api/settings", params={"scope": ORG}).status_code == 404
    assert client.get("/api/options").json()["network_default"] is True


def test_the_options_follow_the_persons_settings(tmp_path: Path) -> None:
    config, store, runs = setup(tmp_path)
    store.set(WS, "chat.sources", ["warehouse"], by=ROOT)
    store.set(WS, "sandbox.network", False, by=ROOT)
    app = cloud_app(config, store, runs)
    options = client_of(app, ALICE).get("/api/options").json()
    assert options["data_sources"] == ["warehouse"]
    assert options["network_default"] is False
    # The admin token's session has the org's settings.
    admin = client_of(app, Identity(None, None, org_admin=True))
    assert admin.get("/api/options").json()["data_sources"] == ["shop", "warehouse"]


def test_the_sign_in_page_learns_the_servers_ways_in(tmp_path: Path) -> None:
    config, store, runs = setup(tmp_path)
    cloud = TestClient(cloud_app(config, store, runs), base_url="https://testserver")
    assert cloud.get("/auth/methods").json() == {"slack": True, "token": True}
    tokens = create_app(
        runs,
        [],
        no_run,
        ui_dir=runs / "ui",
        admin_token=TOKEN,
        login=Login(KEY),
    )
    assert TestClient(tokens).get("/auth/methods").json() == {"slack": False, "token": True}
    bearer = create_app(runs, [], no_run, ui_dir=runs / "ui", admin_token=TOKEN)
    assert TestClient(bearer).get("/auth/methods").json() == {"slack": False, "token": False}


def test_a_key_through_a_name_with_a_dot_is_written_as_the_page_got_it(tmp_path: Path) -> None:
    """`[mcp.servers."gh.mirror"]`: the page gets the key with the name quoted as TOML writes
    it, and sends it back as it got it (a write, a reset, "use the file's value")."""
    text = '[mcp.servers."gh.mirror"]\ntype = "stdio"\ncommand = "gh-mcp"\nallowedTools = ["a"]\n'
    config, store, runs = setup(tmp_path, text)
    root = client_of(cloud_app(config, store, runs), ROOT_ID)
    key = 'mcp.servers."gh.mirror".allowedTools'
    rows = {
        row["key"]: row for row in root.get("/api/settings", params={"scope": ORG}).json()["keys"]
    }
    assert rows[key]["editable"] is True
    assert rows[key]["value"] == ["a"]
    response = write(root, ORG, key, ["b"])
    assert response.status_code == 200, response.text
    stored = {parts_of(k): v for k, v in store.overrides(ORG).items()}
    assert stored[("mcp", "servers", "gh.mirror", "allowedTools")] == ["b"]
    body = response.json()
    assert {"key": key, "file": ["a"], "db": ["b"]} in body["mismatches"]
    response = root.post("/api/settings/use-file", params={"scope": ORG}, json={"keys": [key]})
    assert response.status_code == 200, response.text
    assert response.json()["mismatches"] == []
    write(root, ORG, key, ["c"])
    response = write(root, ORG, key, None)
    assert response.status_code == 200, response.text
    assert ("mcp", "servers", "gh.mirror", "allowedTools") not in {
        parts_of(k) for k in store.overrides(ORG)
    }
    # A key the page did not send as it got it names no key.
    assert write(root, ORG, "mcp.servers.gh.mirror.allowedTools", ["d"]).status_code == 403
    assert write(root, ORG, 'mcp.servers."gh.mirror', ["d"]).status_code == 422


def test_a_git_value_shows_as_written_and_is_not_saved_as_its_pull(tmp_path: Path) -> None:
    """`data-agent web` gives the app its config with the git values pulled (`resolve_git`):
    the page shows the files' git value as written, not the pull's path, so saving it as shown
    puts no pull's path (which a later pull may remove) into the store."""
    pulled = tmp_path / "pull" / "skills"
    pulled.mkdir(parents=True)
    git = "git+https://github.com/acme/context.git@main#skills"
    config, store, runs = setup(tmp_path, f'[skills]\ndirs = ["{git}"]\n')
    config = resolve_git(config, lambda _: str(pulled))
    root = client_of(cloud_app(config, store, runs), ROOT_ID)
    rows = {r["key"]: r for r in root.get("/api/settings", params={"scope": ORG}).json()["keys"]}
    assert rows["skills.dirs"]["value"] == [git]
    assert write(root, ORG, "skills.dirs", rows["skills.dirs"]["value"]).status_code == 422
    assert store.get(ORG, "skills.dirs") == [git]
    # A local path a layer sets shows as it is.
    local = tmp_path / "mine"
    local.mkdir()
    response = write(root, ORG, "skills.dirs", [str(local)])
    assert response.status_code == 200, response.text
    rows = {r["key"]: r for r in response.json()["keys"]}
    assert rows["skills.dirs"]["value"] == [str(local)]
