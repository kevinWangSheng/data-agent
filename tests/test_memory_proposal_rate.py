"""Ticket 184 (decisions.md C17): a definition the user states plainly is proposed with
`remember` though they never ask for it, and a plain question proposes nothing. Measured on a
real model: of DEFINITIONS (ten wordings, none saying remember, save or the like) at least
DEFINITIONS_PASS turns end with a `memory_proposal` of kind `definition`; of PLAIN (five plain
questions) none proposes anything. These are C17's pass lines.

Each sentence gets a new conversation on a real `data-agent web` (the server fixture of
tests/acceptance/test_memory_e2e.py, reused unchanged: both chat data sources, Memory on, the
docker sandbox), one turn at a time. A definition turn that fails or asks a clarification
counts as no proposal; a plain question's turn must answer. The tally is printed (run with
`-s`) and recorded with `record_property`.

The integration tests spend money (`make test-integration` loads the DATA_AGENT_* variables)
and need Docker; the check of the sentences themselves runs in `make check`.
"""

import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest

sys.path.insert(0, str(Path(__file__).parent / "acceptance"))
from test_memory_e2e import (  # pyright: ignore[reportMissingImports]
    Server,
    ask,
    events,
    new_conversation,
    server,  # noqa: F401  # pyright: ignore[reportUnusedImport]  # the fixture
    wait_turn,
)

# Each names its data source (`orders`: sales.orders; `customers`: crm.customers) and defines a
# term on real columns, then asks a short question that uses it. Distinct terms, so no proposal
# is a duplicate of another's.
DEFINITIONS = (
    "For us, a big order in the orders data is an order whose amount is at least 100. "
    "How many big orders are there?",
    "In the orders data, 'net sales' means the total amount of completed orders only, refunded "
    "orders excluded. What are the net sales?",
    "We define an active customer in the orders data as a customer with at least 3 orders. "
    "How many active customers are there?",
    "When we say 'refund rate' for the orders data, we mean refunded orders divided by all "
    "orders. What is the refund rate?",
    "In the customers data, a 'veteran customer' is one who signed up before 2023-01-01. How many "
    "veteran customers are there?",
    "Our team counts a 'small order' in the orders data as any order with an amount under 50. "
    "How many small orders are there?",
    "For the orders data, 'average order value' is the mean amount over completed orders only. "
    "What is the average order value?",
    "In the orders data, H1 means January through June of the calendar year. How many orders "
    "were placed in H1 2023?",
    "In the customers data, a 'core region' means the North or South region. How many customers "
    "are in a core region?",
    "By 'repeat customer' in the orders data we mean a customer who has placed more than one "
    "order. How many repeat customers are there?",
)
DEFINITIONS_PASS = 8

PLAIN = (
    "How many customers are in the crm.customers table?",
    "How many orders are in the orders data?",
    "How many orders in the orders data have the status 'refunded'?",
    "Which region has the most customers in the customers data?",
    "What is the earliest order date in the orders data?",
)

# Words that would ask for the proposal instead of leaving it to the model.
ASKS_FOR_IT = re.compile(r"\b(remember|memori[sz]e|save|store|keep|note|record)", re.IGNORECASE)


class Turn(NamedTuple):
    text: str
    run_id: str
    ended: str
    # Ended in success with an answer: only such a run's candidates are stored
    # (`Launcher.store_proposals`).
    answered: bool
    kinds: list[str]  # of its `memory_proposal`s


def turn(up: Server, text: str) -> Turn:
    """One turn of `text` in a new conversation."""
    conversation = new_conversation(up)
    run_id = ask(up, conversation, text)
    ended = wait_turn(up, conversation, run_id)
    run_events = events(up, run_id)
    answered = ended == "success" and any(e["type"] == "answer" for e in run_events)
    kinds = [str(e["candidate"].get("kind")) for e in run_events if e["type"] == "memory_proposal"]
    return Turn(text, run_id, ended, answered, kinds)


def run_each(up: Server, sentences: tuple[str, ...]) -> list[Turn]:
    turns: list[Turn] = []
    for text in sentences:
        done = turn(up, text)
        turns.append(done)
        print(
            f"[184] {done.run_id} {done.ended} answered={done.answered} "
            f"proposals={done.kinds} :: {text}",
            flush=True,
        )
    return turns


def test_the_sentences_differ_and_never_ask_for_a_proposal() -> None:
    for sentences in (DEFINITIONS, PLAIN):
        assert len(set(sentences)) == len(sentences)
        for text in sentences:
            assert not ASKS_FOR_IT.search(text), text
    assert len(DEFINITIONS) == 10 and len(PLAIN) == 5


@pytest.mark.integration
def test_a_stated_definition_is_proposed_without_being_asked(
    server: Server,  # noqa: F811
    record_property: Callable[[str, object], None],
) -> None:
    rows = run_each(server, DEFINITIONS)
    # A proposal counts only when its turn answered: a failed turn's candidates are not stored.
    proposed = sum(row.answered and "definition" in row.kinds for row in rows)
    print(f"[184] definitions proposed: {proposed}/{len(rows)}", flush=True)
    record_property("definitions_proposed", proposed)
    assert proposed >= DEFINITIONS_PASS, rows


@pytest.mark.integration
def test_a_plain_question_proposes_nothing(
    server: Server,  # noqa: F811
    record_property: Callable[[str, object], None],
) -> None:
    rows = run_each(server, PLAIN)
    # A turn that did not answer shows nothing about whether a plain question proposes.
    unanswered = [row for row in rows if not row.answered]
    assert unanswered == [], unanswered
    proposing = [row for row in rows if row.kinds]
    print(f"[184] plain questions proposing: {len(proposing)}/{len(rows)}", flush=True)
    record_property("plain_questions_proposing", len(proposing))
    assert proposing == [], proposing
