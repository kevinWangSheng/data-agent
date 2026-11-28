"""The final-answer rules of query tasks. Ticket 68 wrote one rule for the product query prompt and
the DAB task prompt; ticket 148 (decisions.md Q2, Q8) keeps that rule, word for word, for every
evaluation (their base configs' `[prompts].answer_rule`) and gives the product its own
(`agent.PRODUCT_ANSWER_RULE`). Both rules are generic (ADR-0005)."""

import re
import tomllib
from pathlib import Path

import pytest
from run_configs import load_config

from data_agent import agent
from data_agent.config import ConfigFileError, load_effective_config
from data_agent.run_config import BENCHMARKS, PROFILES_DIR, profile_config
from evals import dab

# `agent.ANSWER_RULE` before ticket 148 (main fee8e83, agent.py:223-229), copied: every
# evaluation's config file must keep it byte for byte.
EVAL_ANSWER_RULE = """\
End with a final message that gives the answer first. The answer holds only what the task asks \
for: no rows, columns or entities it did not ask about. Put each value right after its name, with \
no other column between them. Write names and text exactly as they appear in the data; do not \
shorten them or add an ellipsis. After the answer, state your assumptions in short sentences: no \
tables, no alternative answers or alternative methods.
"""
# The dbt prompt's `DB_TYPE` sentence before ticket 148 (agent.py:305-306), data-eng-bench's now.
DB_TYPE_SENTENCE = (
    "When the task asks you to print `DB_TYPE`, run `echo $DB_TYPE` as a sandbox_exec call of its "
    "own."
)


def final_paragraph(prompt: str) -> str:
    """The prompt's last paragraph, whitespace-normalized: where the answer rule sits."""
    return " ".join(prompt.strip().split("\n\n")[-1].split())


@pytest.mark.parametrize("benchmark", BENCHMARKS)
def test_every_evaluation_config_keeps_the_answer_rule_word_for_word(benchmark: str) -> None:
    text = (PROFILES_DIR / f"{benchmark}.toml").read_text()
    assert tomllib.loads(text)["prompts"]["answer_rule"] == EVAL_ANSWER_RULE
    assert agent.answer_rule(load_config(profile_config(benchmark, "full"))) == EVAL_ANSWER_RULE


def test_only_data_eng_bench_has_the_db_type_sentence_and_the_old_task_file_rule() -> None:
    for benchmark in BENCHMARKS:
        prompts = tomllib.loads((PROFILES_DIR / f"{benchmark}.toml").read_text())["prompts"]
        if benchmark == "data-eng-bench":
            assert prompts["dbt_rule"] == DB_TYPE_SENTENCE
            assert prompts["task_file_note"] == "with_verifiers"
        else:
            assert "dbt_rule" not in prompts and "task_file_note" not in prompts


def test_the_dab_task_prompt_ends_with_its_configs_rule(tmp_path: Path) -> None:
    query = dab.DabQuery(
        dataset="d",
        query_id="q1",
        question="Q?",
        description="",
        hints=False,
        db_config=tmp_path / "db_config.yaml",
        databases={"db": "duckdb"},
        data_bytes=0,
    )
    rule = agent.answer_rule(load_config(profile_config("dab", "full")))
    prompt = dab.task_prompt(query, tmp_path, 50, rule)
    assert prompt.endswith("</database_description>\n\n" + EVAL_ANSWER_RULE)


def test_the_product_query_prompt_ends_with_the_product_rule() -> None:
    rule = agent.answer_rule(load_config("full"))
    assert rule == agent.PRODUCT_ANSWER_RULE
    assert EVAL_ANSWER_RULE not in rule
    lower = " ".join(rule.lower().split())
    assert "answer first" in lower
    assert "exactly as they appear in the data" in lower
    assert "table" in lower and "no tables" not in lower
    assert "assumptions" in lower


def test_a_configs_answer_rule_replaces_the_products(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    path.write_text('[prompts]\nanswer_rule = "Answer in {braces} and one word."\n')
    rule = agent.answer_rule(load_config(load_effective_config([path], {}, {})))
    assert rule == "Answer in {braces} and one word.\n"
    prompt = agent.QUERY_PROMPT.format(
        server="data",
        database="DuckDB",
        workspace="/w",
        docker_paths_note="",
        turn_limit="",
        task="t",
        answer_rule=rule,
    )
    assert prompt.endswith("</task>\n\nAnswer in {braces} and one word.\n")


def test_an_unknown_prompt_fragment_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    path.write_text('[prompts]\nsystem_rule = "x"\n')
    with pytest.raises(ConfigFileError, match=r"prompts\.system_rule: unknown key") as caught:
        load_effective_config([path], {}, {})
    assert caught.value.path == path and caught.value.key == "prompts.system_rule"


def test_the_answer_rules_name_no_benchmark() -> None:
    for rule in (agent.PRODUCT_ANSWER_RULE, EVAL_ANSWER_RULE):
        for word in ("DAB", "DataAgentBench", "benchmark", "validate", "grader", "ground truth"):
            assert not re.search(re.escape(word), rule, re.IGNORECASE), word


def test_the_dbt_prompt_keeps_its_own_ending() -> None:
    assert "{answer_rule}" not in agent.DBT_PROMPT
    assert "answer first" not in agent.DBT_PROMPT
    assert "End with a final message that lists the models" in final_paragraph(agent.DBT_PROMPT)
