"""Run configs (spec "运行配置", ADR-0004): layer switches, Skill version, turn and spend caps.

A `RunConfig` comes from the effective product config (`data_agent.config`, ticket 143). The
evaluations' configs are files too (ticket 146, spec "评测配置文件"): a base config per
benchmark, `evals/profiles/<benchmark>.toml`, and a layer file per ablation,
`evals/profiles/layers/<name>.toml` (`profile_files`), whose name the results, reports and
`evals compare` keep calling the run by. A layer that is off leaves no trace in the run: its Skill
text, tools and events are all left out.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from data_agent.config import EffectiveConfig, load_effective_config

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parents[1]


def skills_path(name: str) -> Path:
    """A wheel ships Skill directories inside the package (pyproject force-include); a checkout has
    them at the repo root."""
    packaged = PACKAGE_DIR / name
    return packaged if packaged.is_dir() else REPO_ROOT / name


# The evaluations' config files. A wheel has them at `data_agent/evals/profiles` (pyproject
# force-include), the checkout's layout under the package, so a path in them that counts from the
# file (`layers/full-old-skill.toml`'s Skill directory) means the same in both.
PROFILES_DIR = skills_path("evals/profiles")
LAYERS_DIR = PROFILES_DIR / "layers"
# The ablations (spec Q4: the names of the old run configs), as the evaluation entries take them.
LAYER_NAMES = tuple(sorted(path.stem for path in LAYERS_DIR.glob("*.toml")))
BENCHMARKS = ("data-eng-bench", "dab", "livesqlbench")


def profile_files(benchmark: str, layer: str) -> tuple[Path, Path]:
    """The base config of `benchmark` and the layer file of `layer`, in the order they are merged
    (`data-agent run --config BASE --config LAYER`). ValueError naming the choices otherwise."""
    if benchmark not in BENCHMARKS:
        raise ValueError(f"no evaluation config for {benchmark!r}; choose from {BENCHMARKS}")
    if layer not in LAYER_NAMES:
        raise ValueError(f"unknown run config {layer!r}; choose from {', '.join(LAYER_NAMES)}")
    return PROFILES_DIR / f"{benchmark}.toml", LAYERS_DIR / f"{layer}.toml"


def profile_config(benchmark: str, layer: str) -> EffectiveConfig:
    """The effective config of an evaluation's two files, read as on a host with no environment
    (the files hold no `${VAR}`): what the run is given, before the run's own environment
    (`DATA_AGENT_MODEL`, `DATA_AGENT_BASE_URL`) and command line fold in."""
    return load_effective_config(list(profile_files(benchmark, layer)), {}, {})


@dataclass(frozen=True)
class RunConfig:
    name: str
    skill: bool
    verifiers: bool
    context: bool
    # The Skill version this config loads; old and new versions are separate directories.
    skills_dir: Path
    # Per task type, as in SignalPilot (dbt 200, query 50).
    max_turns: Mapping[str, int]
    max_budget_usd: float
    # What our own MCP server's `--config` is given (`agent.build_options`): the config's name when
    # empty, else the file the run wrote the effective config to (`data-agent run`).
    server_config: str = ""
    # `[skills].preload`: the Skills whose whole text goes into the system prompt, in order; a
    # dialect Skill among them stands for those of the run's databases (`agent.injected_skills`).
    # None: the task type's Skills, as before the config files.
    preload: tuple[str, ...] | None = None
    # The effective config the run config was read from, recorded in the run's `config` event
    # (`agent.config_event`); None for one built in code (the code defaults are recorded).
    effective: EffectiveConfig | None = field(default=None, compare=False, repr=False)

    def server_arg(self) -> str:
        return self.server_config or self.name

    def server_args(self) -> list[str]:
        """Our MCP server's `--config` arguments (`agent.build_options`): the file `data-agent
        run` wrote the effective config to; else (a run started in-process) the files the run
        config was read from, in merge order, each `--config FILE`; else the name."""
        if self.server_config or self.effective is None or not self.effective.files:
            return ["--config", self.server_arg()]
        return [arg for path in self.effective.files for arg in ("--config", str(path))]

    def layers(self) -> dict[str, bool]:
        return {"skill": self.skill, "verifiers": self.verifiers, "context": self.context}


def load_config(config: EffectiveConfig) -> RunConfig:
    """The run config of an effective config (`from_effective`)."""
    return from_effective(config)


def from_effective(config: EffectiveConfig) -> RunConfig:
    """Named after the config's last file (`default` without one): an evaluation's layer file, so
    the `version` event's `config` is the ablation (decisions.md Q8). Layers, turn and spend caps
    from `[layers]` and `[limits]`. The Skill directory is the built-in `skills/`; with the Skill
    tool off (`[skills].tool = false`, an evaluation's configs) the one directory `[skills].dirs`
    names takes its place (`layers/full-old-skill.toml`: `skills-frozen/<version>/`). With the
    Skill tool on, `[skills].dirs` is ticket 147's (each a plugin of the run) and changes nothing
    here. ValueError on a Skill directory or a preloaded Skill that is not there."""
    skills_dir = skills_path("skills")
    dirs: list[Path] = config.value("skills.dirs") or []
    if config.value("skills.tool") is False and dirs:
        if len(dirs) > 1:
            raise ValueError(
                f"{config.source('skills.dirs')}: skills.dirs: with skills.tool = false the Skills "
                "come from one directory; it names several"
            )
        skills_dir = Path(dirs[0]).resolve()
        if not skills_dir.is_dir():
            raise ValueError(
                f"{config.source('skills.dirs')}: skills.dirs: no Skill directory {skills_dir}"
            )
    preload: list[str] | None = config.value("skills.preload")
    skill = bool(config.value("layers.skill"))
    if skill:
        for name in preload or ():
            if not (skills_dir / name / "SKILL.md").is_file():
                raise ValueError(
                    f"{config.source('skills.preload')}: skills.preload: no Skill {name!r} in "
                    f"{skills_dir}"
                )
    return RunConfig(
        name=config.name(),
        skill=skill,
        verifiers=bool(config.value("layers.verifiers")),
        context=bool(config.value("layers.context")),
        skills_dir=skills_dir,
        max_turns={
            kind: int(number(config, f"limits.max_turns.{kind}"))
            for kind in ("dbt", "query", "large")
        },
        max_budget_usd=float(number(config, "limits.max_budget_usd")),
        preload=None if preload is None else tuple(preload),
        effective=config,
    )


def number(config: EffectiveConfig, key: str) -> float:
    """A `[limits]` number; every one has a code default (`config.SCHEMA`), so it is set."""
    found = config.value(key)
    if not isinstance(found, int | float):
        raise ValueError(f"{key}: no number in the effective config")
    return found
