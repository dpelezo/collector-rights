"""The BM25 retriever both eval arms share."""

from __future__ import annotations

import pytest

from app.retrieve import BM25, Doc, tokens

pytestmark = pytest.mark.unit

DOCS = [
    Doc("calls", "A debt collector must not call before 8 a.m. or after 9 p.m."),
    Doc("work", "A debt collector must not call you at work if your employer forbids it."),
    Doc("fees", "A debt collector must not collect fees the agreement does not allow."),
]


def test_tokens_drop_stop_words_and_stem() -> None:
    assert tokens("The collectors CALL me at work") == ["collector", "call", "work"]
    assert tokens("arrested arrests arresting") == ["arrest"] * 3
    assert tokens("business bus") == ["business", "bus"]


def test_times_match_however_they_are_written() -> None:
    assert tokens("They called at 7am") == tokens("they called at 7 a.m.") == ["call", "7", "am"]


def test_the_best_match_comes_first() -> None:
    assert [d.id for d in BM25(DOCS).search("Can they call me at work?", 2)] == ["work", "calls"]


def test_only_documents_with_a_match_come_back() -> None:
    assert [d.id for d in BM25(DOCS).search("extra fees", 5)] == ["fees"]
    assert BM25(DOCS).search("weather in Dallas", 5) == []


def test_ties_keep_corpus_order_and_k_limits() -> None:
    same = [Doc(str(i), "debt collector") for i in range(4)]
    assert [d.id for d in BM25(same).search("collector", 3)] == ["0", "1", "2"]


def test_an_empty_corpus_finds_nothing() -> None:
    assert BM25([]).search("anything", 3) == []
