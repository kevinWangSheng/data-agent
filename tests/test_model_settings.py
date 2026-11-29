"""The run's models from `[models.*]` and `[roles]` (ticket 145; spec Q2, decisions.md Q8):
`agent.ModelSettings`, and the `--effort` / `[limits].effort` check of `data-agent run`. What the
acceptance tests (tests/acceptance/test_config_models.py) do not pin."""

import json
import subprocess
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb
import pytest
from claude_agent_sdk import ResultMessage
from run_configs import load_config

from data_agent import agent, cli
from data_agent.agent import ConfigError, ModelSettings, Price, Task
from data_agent.config import default_config, load_effective_config
from data_agent.web.launcher import Launcher
from data_agent.web.runs import RunsDir

KEY_ENV = "DATA_AGENT_TEST_MODEL_KEY"
KEY = "model-key-" + "Wd40"
PRICED = "input_price = 2.0\ncache_read_price = 0.2\noutput_price = 8.0\n"


def settings(tmp_path: Path, text: str, environ: Mapping[str, str] | None = None) -> ModelSettings:
    path = tmp_path / "config.toml"
    path.write_text(text)
    env = {KEY_ENV: KEY, **(environ or {})}
    return ModelSettings.from_config(load_effective_config([path], env, {}), env)


def model(name: str, extra: str = "", url: str = "https://llm.example/a") -> str:
    return f'[models.{name}]\nbase_url = "{url}"\napi_key = "${{{KEY_ENV}}}"\n{extra}\n'


def test_the_code_defaults_give_the_settings_runs_had_before() -> None:
    """No config file: what `from_env` gave before ticket 145, `sdk_env` key for key."""
    env = {"DATA_AGENT_API_KEY": "k"}
    defaults = ModelSettings.from_env(env)
    assert defaults == ModelSettings.from_config(default_config(), env)
    assert (defaults.base_url, defaults.api_key, defaults.model) == (
        agent.DEFAULT_BASE_URL,
        "k",
        agent.DEFAULT_MODEL,
    )
    sdk_env = defaults.sdk_env()
    slots = (
        "ANTHROPIC_MODEL",
        "ANTHROPIC_SMALL_FAST_MODEL",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL",
        "ANTHROPIC_DEFAULT_SONNET_MODEL",
        "ANTHROPIC_DEFAULT_OPUS_MODEL",
        "CLAUDE_CODE_SUBAGENT_MODEL",
    )
    assert {sdk_env[slot] for slot in slots} == {agent.DEFAULT_MODEL}
    assert sdk_env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "1000000"
    assert sdk_env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "400000"
    assert defaults.price() == agent.PRICES[agent.DEFAULT_MODEL]
    assert defaults.efforts == agent.EFFORTS
    assert defaults.tool_env() == {
        "DATA_AGENT_BASE_URL": agent.DEFAULT_BASE_URL,
        "DATA_AGENT_API_KEY": "k",
        "DATA_AGENT_MODEL": agent.DEFAULT_MODEL,
    }


def test_data_agent_model_overrides_the_main_role(tmp_path: Path) -> None:
    text = model("acme-large", PRICED) + model("acme-other", PRICED, "https://llm.example/b")
    text += '[roles]\nmain = "acme-large"\n'
    overridden = settings(tmp_path, text, {"DATA_AGENT_MODEL": "acme-other"})
    assert overridden.model == "acme-other"
    assert overridden.base_url == "https://llm.example/b"
    assert overridden.sdk_env()["ANTHROPIC_MODEL"] == "acme-other"
    # With `DATA_AGENT_BASE_URL` too: the overriding model's endpoint.
    both = settings(
        tmp_path,
        text,
        {"DATA_AGENT_MODEL": "acme-other", "DATA_AGENT_BASE_URL": "https://llm.example/c"},
    )
    assert (both.model, both.base_url) == ("acme-other", "https://llm.example/c")


def test_a_model_without_a_key_takes_data_agent_api_key(tmp_path: Path) -> None:
    text = '[models.acme]\nbase_url = "https://llm.example/a"\n\n[roles]\nmain = "acme"\n'
    assert settings(tmp_path, text, {"DATA_AGENT_API_KEY": "env-key"}).api_key == "env-key"
    with pytest.raises(ConfigError, match=r"\[models\.acme\]\.api_key"):
        settings(tmp_path, text)


def test_a_model_with_only_some_prices_is_refused(tmp_path: Path) -> None:
    text = model("acme", "input_price = 1.0\n") + '[roles]\nmain = "acme"\n'
    with pytest.raises(ConfigError) as caught:
        settings(tmp_path, text)
    message = str(caught.value)
    assert "[models.acme]" in message
    assert "cache_read_price, output_price" in message


def test_the_spend_is_counted_at_each_rates_highest_price_among_the_roles(
    tmp_path: Path,
) -> None:
    text = (
        model("acme-large", "input_price = 2.0\ncache_read_price = 0.1\noutput_price = 8.0\n")
        + model("acme-small", "input_price = 1.0\ncache_read_price = 0.5\noutput_price = 4.0\n")
        + '[roles]\nmain = "acme-large"\nsmall = "acme-small"\n'
    )
    run = settings(tmp_path, text)
    assert run.price() == Price(input=2.0, cached_input=0.5, output=8.0)
    cap = agent.spend_cap(run, 1.0)
    assert cap is not None and cap.price == run.price()


def test_any_role_without_a_price_leaves_the_run_unpriced(tmp_path: Path) -> None:
    text = (
        model("acme-large", PRICED)
        + model("acme-check")
        + '[roles]\nmain = "acme-large"\nverifier = "acme-check"\n'
    )
    run = settings(tmp_path, text)
    assert run.unpriced() == ["acme-check"]
    assert run.price() is None
    assert agent.spend_cap(run, 1.0) is None
    # A role naming a model with no table at all: a model name, without a price.
    bare = settings(
        tmp_path,
        model("acme-large", PRICED) + '[roles]\nmain = "acme-large"\nsmall = "acme-tiny"\n',
    )
    assert bare.small == "acme-tiny"


def test_the_classify_role_has_its_own_endpoint_and_key(tmp_path: Path) -> None:
    text = (
        model("acme-large", PRICED)
        + model("acme-label", PRICED, "https://labels.example/v1")
        + '[roles]\nmain = "acme-large"\nclassify = "acme-label"\n'
    )
    run = settings(tmp_path, text)
    assert run.tool_env() == {
        "DATA_AGENT_BASE_URL": "https://labels.example/v1",
        "DATA_AGENT_API_KEY": KEY,
        "DATA_AGENT_MODEL": "acme-label",
    }
    # The CLI's slots stay the main model's.
    assert run.sdk_env()["ANTHROPIC_BASE_URL"] == "https://llm.example/a"
    assert run.sdk_env()["ANTHROPIC_SMALL_FAST_MODEL"] == "acme-large"


def test_a_free_rate_leaves_no_backstop() -> None:
    """No factor bounds the SDK's charge for tokens that are free at our price: the price-table
    cap (`Spend`) is the only one."""
    assert agent.backstop_usd(1.0, Price(input=0.0, cached_input=0.5, output=25.0)) is None
    assert agent.backstop_usd(1.0, Price(input=0.0, cached_input=0.0, output=0.0)) is None
    # At the fallback's own rates: the input's cache-write factor alone (a looser backstop).
    assert agent.backstop_usd(1.0, Price(input=6.25, cached_input=0.5, output=25.0)) == 1.25


def test_a_price_above_the_clis_fallback_keeps_the_backstop_at_or_above_the_budget() -> None:
    """A Claude model the bundled CLI has its own price for (Opus 4.1: $15 / $1.50 / $75) is
    charged there at that price, above the fallback: scaled by fallback / ours, the backstop
    ($1 * 0.42) would stop the run at under half its budget. Each rate is scaled by the larger of
    the fallback and ours; input at ours times the CLI's cache-write factor (1.25), as our input
    rate covers cache writes the CLI charges at 1.25 times input."""
    opus = Price(input=15.0, cached_input=1.5, output=75.0)
    assert agent.backstop_usd(1.0, opus) == pytest.approx(1.25)
    # One rate under the fallback still scales the backstop by that rate's ratio.
    mixed = Price(input=15.0, cached_input=0.25, output=75.0)
    assert agent.backstop_usd(1.0, mixed) == pytest.approx(2.0)


def run_cli(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, str]:
    with pytest.raises(SystemExit) as caught:
        cli.main(argv)
    return int(caught.value.code or 0), capsys.readouterr().err


def test_an_effort_outside_the_models_efforts_names_the_model_and_the_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refused before anything else is checked (no workspace, no database needed)."""
    monkeypatch.setenv(KEY_ENV, KEY)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DATA_AGENT_API_KEY", KEY)
    for name in ("DATA_AGENT_MODEL", "DATA_AGENT_BASE_URL", "DATA_AGENT_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "config.toml"
    path.write_text(
        model("acme-large", PRICED + 'efforts = ["low", "medium"]\n')
        + '[roles]\nmain = "acme-large"\n'
    )
    run = ["run", "--type", "query", "--events-dir", str(tmp_path / "events"), "--task", "x"]
    base = [*run, "--config", str(path), "--workspace", str(tmp_path / "none")]
    code, err = run_cli(capsys, [*base, "--effort", "max"])
    assert code == 2
    assert "--effort" in err and "'max'" in err and "acme-large" in err
    assert "low, medium" in err
    # The default model takes today's values only.
    code, err = run_cli(capsys, [*run, "--workspace", str(tmp_path), "--effort", "medium"])
    assert code == 2
    assert "'medium'" in err and agent.DEFAULT_MODEL in err


def test_the_configured_endpoints_and_their_hosts_are_secrets(tmp_path: Path) -> None:
    """Like `DATA_AGENT_BASE_URL` (`events.known_secrets`): an endpoint from `[models.*]` and its
    host are masked too, the `classify` role's among them; the code default's is public."""
    text = (
        model("acme-large", PRICED, "https://llm.example/a")
        + model("acme-label", PRICED, "https://labels.example/v1")
        + '[roles]\nmain = "acme-large"\nclassify = "acme-label"\n'
    )
    secrets = settings(tmp_path, text).secrets()
    for value in (KEY, "https://llm.example/a", "llm.example", "https://labels.example/v1"):
        assert value in secrets
    assert "labels.example" in secrets
    defaults = ModelSettings.from_env({"DATA_AGENT_API_KEY": "k"})
    assert defaults.secrets() == ["k"]


@pytest.mark.parametrize("value", ["-1.0", "nan", "inf"])
def test_a_price_that_is_negative_or_not_finite_is_refused(tmp_path: Path, value: str) -> None:
    prices = f"input_price = {value}\ncache_read_price = 0.2\noutput_price = 8.0\n"
    text = model("acme", prices) + '[roles]\nmain = "acme"\n'
    with pytest.raises(ConfigError) as caught:
        settings(tmp_path, text)
    assert "[models.acme].input_price" in str(caught.value)


@pytest.mark.parametrize("role", ["small", "verifier"])
def test_a_small_or_verifier_model_with_another_endpoint_is_refused(
    tmp_path: Path, role: str
) -> None:
    """The CLI would send its calls to the main model's endpoint: refused, not ignored."""
    other = model("acme-other", PRICED, "https://elsewhere.example/a")
    text = (
        model("acme-large", PRICED)
        + other
        + f'[roles]\nmain = "acme-large"\n{role} = "acme-other"\n'
    )
    with pytest.raises(ConfigError) as caught:
        settings(tmp_path, text)
    assert f"[roles].{role}" in str(caught.value) and "acme-other" in str(caught.value)
    # The same endpoint and key, or none given: the model name alone.
    same = model("acme-large", PRICED) + model("acme-other", PRICED)
    same += f'[roles]\nmain = "acme-large"\n{role} = "acme-other"\n'
    assert getattr(settings(tmp_path, same), role) == "acme-other"


DEFAULT_TABLE = f'[models.deepseek-flash]\nbase_url = "{agent.DEFAULT_BASE_URL}"\n'


@pytest.mark.parametrize("role", ["small", "verifier"])
def test_a_written_default_endpoint_of_a_small_or_verifier_model_is_refused(
    tmp_path: Path, role: str
) -> None:
    """With `main` on its own endpoint, a `small` or `verifier` table that writes the code
    default's endpoint out is still another endpoint than main's: refused, naming the key
    (decisions.md "145 实测后定" 3; ticket 165). What the user wrote counts, whatever its value."""
    text = model("acme-large", PRICED) + DEFAULT_TABLE
    text += f'[roles]\nmain = "acme-large"\n{role} = "deepseek-flash"\n'
    with pytest.raises(ConfigError) as caught:
        settings(tmp_path, text)
    assert f"[roles].{role}" in str(caught.value)
    assert "[models.deepseek-flash].base_url" in str(caught.value)
    # A web run's file has it too (`Launcher.config_args`): refused there the same.
    with pytest.raises(ConfigError):
        launched_settings(tmp_path / "launched", text, {KEY_ENV: KEY})


@pytest.mark.parametrize("role", ["small", "verifier"])
def test_a_default_small_or_verifier_model_without_a_table_is_not_refused(
    tmp_path: Path, role: str
) -> None:
    """The same roles with `[models.deepseek-flash]` left out: its code default does not count."""
    text = (
        model("acme-large", PRICED) + f'[roles]\nmain = "acme-large"\n{role} = "deepseek-flash"\n'
    )
    assert getattr(settings(tmp_path, text), role) == "deepseek-flash"
    assert getattr(launched_settings(tmp_path / "launched", text, {KEY_ENV: KEY}), role) == (
        "deepseek-flash"
    )


def test_a_code_default_endpoint_of_the_small_model_is_not_refused(tmp_path: Path) -> None:
    """Only a `base_url` or `api_key` the user wrote is compared: `DATA_AGENT_BASE_URL` moves the
    main model's endpoint, and the other default model's code-default one does not count."""
    text = '[roles]\nmain = "deepseek-v4-pro"\nsmall = "deepseek-flash"\n'
    proxy = {"DATA_AGENT_BASE_URL": "https://proxy.example/anthropic", "DATA_AGENT_API_KEY": KEY}
    run = settings(tmp_path, text, proxy)
    assert (run.base_url, run.small) == ("https://proxy.example/anthropic", "deepseek-flash")
    custom = (
        model("acme-large", PRICED) + '[roles]\nmain = "acme-large"\nsmall = "deepseek-flash"\n'
    )
    assert settings(tmp_path, custom).small == "deepseek-flash"


def test_a_limits_effort_outside_the_models_efforts_names_the_file_and_the_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`[limits].effort` is checked like `--effort` (144 left the values to this ticket)."""
    monkeypatch.setenv(KEY_ENV, KEY)
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("DATA_AGENT_MODEL", "DATA_AGENT_BASE_URL", "DATA_AGENT_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "config.toml"
    path.write_text(
        model("acme-large", PRICED + 'efforts = ["low", "medium"]\n')
        + '[roles]\nmain = "acme-large"\n\n[limits]\neffort = "max"\n'
    )
    argv = ["run", "--type", "query", "--events-dir", str(tmp_path / "events"), "--task", "x"]
    code, err = run_cli(capsys, [*argv, "--config", str(path), "--workspace", str(tmp_path)])
    assert code == 2
    assert "limits.effort" in err and str(path) in err
    assert "'max'" in err and "acme-large" in err and "low, medium" in err


def dbt_options(run: ModelSettings, tmp_path: Path) -> Any:
    task = Task(text="t", type="dbt", workspace=tmp_path, duckdb=tmp_path / "x.duckdb")  # pyright: ignore[reportArgumentType]
    return agent.build_options(task, load_config("full"), run, [], lambda *_, **__: None)


def test_every_verifier_runs_on_the_verifier_roles_model(tmp_path: Path) -> None:
    """The returned run (145, round 1): the CLI lets no variable override a definition's
    `inherit`, so the verifier role's model is in each definition."""
    text = (
        model("acme-large", PRICED)
        + model("acme-check", PRICED)
        + '[roles]\nmain = "acme-large"\nverifier = "acme-check"\n'
    )
    checked = dbt_options(settings(tmp_path, text), tmp_path)
    assert checked.agents and {d.model for d in checked.agents.values()} == {"acme-check"}
    # Without `[roles].verifier`: the main model's.
    plain = settings(tmp_path, model("acme-large", PRICED) + '[roles]\nmain = "acme-large"\n')
    unset = dbt_options(plain, tmp_path)
    assert unset.agents and {d.model for d in unset.agents.values()} == {"acme-large"}


def shown_main_role(capsys: pytest.CaptureFixture[str], path: Path) -> str:
    """`config show`'s `roles.main` line."""
    capsys.readouterr()
    cli.main(["config", "show", "--config", str(path)])
    (line,) = [x for x in capsys.readouterr().out.splitlines() if x.startswith("roles.main")]
    return line


def main_role_file(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(
        model("acme-large", PRICED) + model("acme-other", PRICED) + '[roles]\nmain = "acme-large"\n'
    )
    return path


async def run_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: ModelSettings
) -> list[dict[str, Any]]:
    async def fake_query(**_: Any) -> AsyncIterator[Any]:
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s",
            usage={"input_tokens": 1, "output_tokens": 1},
            total_cost_usd=0.0,
            result="42",
        )

    monkeypatch.setattr(agent, "query", fake_query)
    db = tmp_path / "x.duckdb"
    duckdb.connect(str(db)).close()
    task = Task(text="q", type="query", workspace=tmp_path, duckdb=db)
    outcome = await agent.run(
        task, load_config("full"), tmp_path / "events", {KEY_ENV: KEY}, models=run
    )
    return [json.loads(line) for line in outcome.events_path.read_text().splitlines()]


async def test_data_agent_model_over_the_files_main_role_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """decisions.md "145 实测后定" 4: the override still wins, and the run says so."""
    path = main_role_file(tmp_path)
    env = {KEY_ENV: KEY, "DATA_AGENT_MODEL": "acme-other"}
    run = ModelSettings.from_config(load_effective_config([path], env, {}), env)
    assert run.model == "acme-other"
    capsys.readouterr()
    events = await run_query(tmp_path, monkeypatch, run)
    err = capsys.readouterr().err
    (line,) = [line for line in err.splitlines() if "DATA_AGENT_MODEL" in line]
    assert line.startswith("warning:")
    assert "acme-other" in line and "acme-large" in line and str(path) in line
    warned = [event for event in events if event["type"] == "warning"]
    assert [event.get("variable") for event in warned] == ["DATA_AGENT_MODEL"]
    assert warned[0]["model"] == "acme-other" and warned[0]["overridden"] == "acme-large"
    assert warned[0]["file"] == str(path)


async def test_the_override_warning_leaves_config_the_second_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 146's `config` event stays second (after `version`, decisions.md Q8) when the run
    warns that `DATA_AGENT_MODEL` overrides the file's `[roles].main`."""
    path = main_role_file(tmp_path)
    env = {KEY_ENV: KEY, "DATA_AGENT_MODEL": "acme-other"}
    run = ModelSettings.from_config(load_effective_config([path], env, {}), env)
    events = await run_query(tmp_path, monkeypatch, run)
    types = [event["type"] for event in events]
    assert types[:2] == ["version", "config"]
    assert "warning" in types[2:]


async def test_data_agent_model_without_a_files_main_role_does_not_warn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(model("acme-other", PRICED))
    env = {KEY_ENV: KEY, "DATA_AGENT_MODEL": "acme-other"}
    run = ModelSettings.from_config(load_effective_config([path], env, {}), env)
    capsys.readouterr()
    events = await run_query(tmp_path, monkeypatch, run)
    assert "DATA_AGENT_MODEL" not in capsys.readouterr().err
    assert not [event for event in events if event["type"] == "warning"]


def test_config_show_marks_the_main_role_the_environment_overrides(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = main_role_file(tmp_path)
    monkeypatch.setenv(KEY_ENV, KEY)
    monkeypatch.setenv("DATA_AGENT_MODEL", "acme-other")
    line = shown_main_role(capsys, path)
    assert line.startswith('roles.main = "acme-other"  # env:DATA_AGENT_MODEL')
    assert "overrides" in line and '"acme-large"' in line and str(path) in line
    monkeypatch.delenv("DATA_AGENT_MODEL")
    assert shown_main_role(capsys, path) == f'roles.main = "acme-large"  # {path}'


def launched_settings(tmp_path: Path, text: str, env: Mapping[str, str]) -> ModelSettings:
    """The model settings a web, conversation or IM run gets: the server's config written into
    the run's directory (`Launcher.config_args`), read again with the same environment."""

    def start_run(args: Sequence[str], cwd: Path) -> "subprocess.Popen[bytes]":
        raise AssertionError("not started")

    tmp_path.mkdir(exist_ok=True)
    server = tmp_path / "server.toml"
    server.write_text(text)
    runs = tmp_path / "runs"
    runs.mkdir()
    loaded = load_effective_config([server], env, {})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    [_, path] = Launcher(RunsDir(runs), [], start_run, loaded).config_args(run_dir, True)
    return ModelSettings.from_config(load_effective_config([Path(path)], env, {}), env)


def test_a_launched_run_keeps_a_default_models_code_default_endpoint_unwritten(
    tmp_path: Path,
) -> None:
    """The run's file leaves the code defaults out (ticket 165): a default model's own endpoint
    is still not one the user wrote there (da-review, 145 round 1)."""
    proxy = {"DATA_AGENT_BASE_URL": "https://proxy.example/anthropic", "DATA_AGENT_API_KEY": KEY}
    text = '[roles]\nmain = "deepseek-v4-pro"\nsmall = "deepseek-flash"\n'
    run = launched_settings(tmp_path / "proxy", text, proxy)
    assert (run.base_url, run.small) == ("https://proxy.example/anthropic", "deepseek-flash")
    custom = (
        model("acme-large", PRICED) + '[roles]\nmain = "acme-large"\nsmall = "deepseek-flash"\n'
    )
    run = launched_settings(tmp_path / "custom", custom, {KEY_ENV: KEY})
    assert (run.model, run.small) == ("acme-large", "deepseek-flash")


def test_a_launched_run_still_sees_data_agent_model_override_the_files_main_role(
    tmp_path: Path,
) -> None:
    """The run inherits the server's environment (`serve_web`'s `start_run`), so its file keeps
    the server file's `[roles].main` and the run itself sees the override and warns."""
    env = {KEY_ENV: KEY, "DATA_AGENT_MODEL": "acme-other"}
    text = (
        model("acme-large", PRICED) + model("acme-other", PRICED) + '[roles]\nmain = "acme-large"\n'
    )
    run = launched_settings(tmp_path, text, env)
    assert run.model == "acme-other"
    assert run.main_overridden is not None and run.main_overridden[0] == "acme-large"
