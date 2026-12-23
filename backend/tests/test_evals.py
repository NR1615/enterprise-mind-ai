"""The eval lab's own tests: the golden set is well-formed and the metrics are right."""

import math
from statistics import mean

import pytest

from evals.dataset import load_cases, parse_case
from evals.metrics import (
    bootstrap_ci,
    hit_at_k,
    ndcg_at_k,
    paired_bootstrap,
    recall_at_k,
    reciprocal_rank,
)
from evals.retrievers import Hit, HybridRetriever


def test_golden_set_loads_and_is_balanced():
    cases = load_cases()
    assert len(cases) >= 30
    assert len({c.id for c in cases}) == len(cases)
    assert any(not c.answerable for c in cases), "keep some unanswerable questions"
    documents = {e.document for c in cases for e in c.expected}
    assert len(documents) == 3, "every company document should be covered"


@pytest.mark.parametrize(
    "raw, problem",
    [
        ({"id": "x", "type": "fact", "question": "q", "expected": [], "answer": "a"}, "needs"),
        (
            {
                "id": "x",
                "type": "unanswerable",
                "question": "q",
                "answer": "",
                "expected": [{"document": "d.pdf", "pages": [1]}],
            },
            "no pages",
        ),
        (
            {
                "id": "x",
                "type": "fact",
                "question": "q",
                "answer": "a",
                "expected": [{"document": "d.pdf", "pages": [0]}],
            },
            "positive",
        ),
        ({"id": "x", "type": "trivia", "question": "q", "expected": [], "answer": ""}, "type"),
    ],
)
def test_bad_cases_are_rejected(raw, problem):
    with pytest.raises(ValueError, match=problem):
        parse_case(raw, "test")


def test_relevance_needs_document_and_page():
    case = parse_case(
        {
            "id": "x",
            "type": "fact",
            "question": "q",
            "answer": "a",
            "expected": [{"document": "a.pdf", "pages": [3, 4]}],
        },
        "test",
    )
    assert case.is_relevant("a.pdf", 4)
    assert not case.is_relevant("a.pdf", 5)
    assert not case.is_relevant("b.pdf", 3)  # same page, other document


def test_hit_at_k():
    assert hit_at_k([False, False, True], 3) == 1.0
    assert hit_at_k([False, False, True], 2) == 0.0
    assert hit_at_k([], 5) == 0.0


def test_reciprocal_rank_uses_the_first_right_chunk():
    assert reciprocal_rank([True, True]) == 1.0
    assert reciprocal_rank([False, True, True]) == 0.5
    assert reciprocal_rank([False, False, False]) == 0.0


def test_recall_counts_distinct_pages():
    expected = {("a.pdf", 1), ("a.pdf", 2)}
    found = [("a.pdf", 1), ("a.pdf", 1), None]  # two chunks of the same page
    assert recall_at_k(found, expected, 3) == 0.5
    assert recall_at_k([("a.pdf", 2), ("a.pdf", 1)], expected, 2) == 1.0


class Fixed:
    def __init__(self, hits):
        self.hits = hits

    def search(self, question, k):
        return self.hits[:k]


def test_hybrid_rewards_agreement_between_retrievers():
    a, b, c = (Hit("d.pdf", page, 0.0, f"t{page}") for page in (1, 2, 3))
    # Page 2 is second in both lists; 1 and 3 are each first in only one.
    hybrid = HybridRetriever(Fixed([a, b]), Fixed([c, b]))
    assert [h.page for h in hybrid.search("q", 3)][0] == 2


def test_ndcg_rewards_rank_and_counts_each_page_once():
    expected = {("a.pdf", 1)}
    assert ndcg_at_k([("a.pdf", 1), None], expected, 5) == 1.0
    assert ndcg_at_k([None, ("a.pdf", 1)], expected, 5) == pytest.approx(1 / math.log2(3))
    # Two right pages, but the same one found twice: half credit at best.
    two = {("a.pdf", 1), ("a.pdf", 2)}
    once = ndcg_at_k([("a.pdf", 1), ("a.pdf", 1)], two, 5)
    both = ndcg_at_k([("a.pdf", 1), ("a.pdf", 2)], two, 5)
    assert once < both == 1.0


def test_bootstrap_interval_contains_the_mean_and_is_reproducible():
    values = [1.0] * 20 + [0.0] * 10
    low, high = bootstrap_ci(values)
    assert low < mean(values) < high
    assert bootstrap_ci(values) == (low, high)  # fixed seed
    assert bootstrap_ci([1.0] * 10) == (1.0, 1.0)  # no spread, no uncertainty


def test_paired_bootstrap_separates_real_gains_from_noise():
    baseline = [0.0, 1.0] * 15
    clearly_better = [1.0] * 30
    result = paired_bootstrap(baseline, clearly_better)
    assert result["diff"] == 0.5 and result["ci"][0] > 0 and result["p"] < 0.05

    noisy = [1.0, 0.0] * 15  # same average, different questions
    result = paired_bootstrap(baseline, noisy)
    assert result["ci"][0] < 0 < result["ci"][1]

    with pytest.raises(ValueError):
        paired_bootstrap([1.0], [1.0, 0.0])


def test_split_is_stable_and_holds_out_some_of_each_kind():
    cases = load_cases()
    first = {c.id: c.split for c in cases}
    assert first == {c.id: c.split for c in load_cases()}
    test = [c for c in cases if c.split == "test"]
    assert 0.15 < len(test) / len(cases) < 0.45
    assert any(c.answerable for c in test)
