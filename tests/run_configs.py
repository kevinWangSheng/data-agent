"""The run configs the unit tests build runs with, by the ablation's name (ticket 146).

`data_agent.run_config` no longer reads a run config by name (`src/data_agent/configs/` is gone);
an ablation is its layer file, `evals/profiles/layers/<name>.toml`. Read alone, as here, a layer
file gives what the old run config of that name gave: its layers and Skill directory, the code
defaults' caps and the product's Skill default: the Skill tool on, only the task type's workflow
Skill preloaded (ticket 147). `tool_off_config` adds the evaluations' `[skills].tool = false`,
under which the task type's Skills are all preloaded, as before ticket 147.
"""

from pathlib import Path

from data_agent.config import EffectiveConfig, load_effective_config
from data_agent.run_config import LAYER_NAMES, LAYERS_DIR, RunConfig
from data_agent.run_config import load_config as from_effective

# The six ablations, sorted (the old `run_config.CONFIG_NAMES`).
CONFIG_NAMES = LAYER_NAMES


def load_config(config: str | EffectiveConfig) -> RunConfig:
    """The run config of the ablation `config` (its layer file alone, no environment), or of an
    effective config."""
    if isinstance(config, EffectiveConfig):
        return from_effective(config)
    if config not in LAYER_NAMES:
        raise ValueError(f"unknown run config {config!r}; choose from {', '.join(LAYER_NAMES)}")
    return from_effective(load_effective_config([LAYERS_DIR / f"{config}.toml"], {}, {}))


TOOL_OFF = Path(__file__).parent / "fixtures" / "skill_tool_off.toml"


def tool_off_config(config: str) -> RunConfig:
    """`load_config(config)` with the Skill tool off, as every evaluation's config has it."""
    if config not in LAYER_NAMES:
        raise ValueError(f"unknown run config {config!r}; choose from {', '.join(LAYER_NAMES)}")
    # First: a config is named after its last file, the layer file (`run_config.from_effective`).
    return from_effective(load_effective_config([TOOL_OFF, LAYERS_DIR / f"{config}.toml"], {}, {}))


def layer_path(name: str) -> str:
    """The layer file of the ablation `name`, as `data-agent run`/`mcp-server --config` takes it
    (an ablation's name is the evaluation entries' only, ticket 146)."""
    if name not in LAYER_NAMES:
        raise ValueError(f"unknown run config {name!r}")
    return str(LAYERS_DIR / f"{name}.toml")
