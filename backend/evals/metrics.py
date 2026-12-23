"""Retrieval metrics and the statistics to trust them.

Per question, `relevant` is one flag per retrieved chunk, best match first:
True when the chunk comes from a page the golden set says holds the answer.

- hit@k:    did any of the first k chunks come from a right page? (1 or 0)
- RR:       1 / rank of the first right chunk (1, 0.5, 0.33, ... or 0).
            Averaged over questions it is MRR: it rewards ranking the right
            page first, not just somewhere in the list.
- recall@k: what share of the right pages showed up in the first k?
- nDCG@k:   the standard ranking metric in search. Each right page found
            earns 1 / log2(rank + 1), so finds near the top count more, and
            the sum is divided by the best possible score (1.0 = perfect).

Across questions:

- bootstrap_ci: resample the questions with replacement many times and take
  the middle 95% of the averages. With ~30 questions one question moves a
  metric by ~3 points, so a number without its interval can mislead.
- paired_bootstrap: is system B really better than A *on the same
  questions*? Resamples the per-question differences. If the interval of
  the difference excludes 0, the gap is unlikely to be noise.
"""

import math
import random
from statistics import mean

BOOTSTRAP_SAMPLES = 2000
SEED = 7  # fixed, so the same results always give the same intervals


def hit_at_k(relevant: list[bool], k: int) -> float:
    return 1.0 if any(relevant[:k]) else 0.0


def reciprocal_rank(relevant: list[bool]) -> float:
    for rank, is_relevant in enumerate(relevant, start=1):
        if is_relevant:
            return 1.0 / rank
    return 0.0


def recall_at_k(found_pages: list[tuple[str, int] | None], expected_pages: set, k: int) -> float:
    """found_pages: (document, page) for each relevant chunk in rank order, None for the rest."""
    if not expected_pages:
        return 0.0
    hits = {p for p in found_pages[:k] if p is not None}
    return len(hits & expected_pages) / len(expected_pages)


def ndcg_at_k(found_pages: list[tuple[str, int] | None], expected_pages: set, k: int) -> float:
    """Binary-relevance nDCG over pages: a page earns credit only the first time it appears.

    Without that rule, five chunks from one right page would beat finding all
    the right pages, which is not what a reader wants.
    """
    if not expected_pages:
        return 0.0
    credited: set = set()
    dcg = 0.0
    for rank, page in enumerate(found_pages[:k], start=1):
        if page is not None and page in expected_pages and page not in credited:
            credited.add(page)
            dcg += 1.0 / math.log2(rank + 1)
    ideal = sum(1.0 / math.log2(rank + 1) for rank in range(1, min(len(expected_pages), k) + 1))
    return dcg / ideal


def summarize(values: list[float]) -> float:
    return round(mean(values), 3) if values else 0.0


def percentile(sorted_values: list[float], q: float) -> float:
    index = min(len(sorted_values) - 1, max(0, round(q * (len(sorted_values) - 1))))
    return sorted_values[index]


def bootstrap_ci(values: list[float], samples: int = BOOTSTRAP_SAMPLES) -> tuple[float, float]:
    if not values:
        return (0.0, 0.0)
    rng = random.Random(SEED)
    n = len(values)
    means = sorted(mean(rng.choices(values, k=n)) for _ in range(samples))
    return (round(percentile(means, 0.025), 3), round(percentile(means, 0.975), 3))


def paired_bootstrap(
    baseline: list[float], candidate: list[float], samples: int = BOOTSTRAP_SAMPLES
) -> dict:
    """Difference candidate - baseline, with a 95% interval and a one-sided p-value.

    p is the share of resamples where the candidate is not better: small p
    (say < 0.05) means the improvement is unlikely to be luck.
    """
    if len(baseline) != len(candidate):
        raise ValueError("paired comparison needs the same questions in the same order")
    diffs = [c - b for b, c in zip(baseline, candidate, strict=True)]
    if not diffs:
        return {"diff": 0.0, "ci": (0.0, 0.0), "p": 1.0}
    rng = random.Random(SEED)
    n = len(diffs)
    means = sorted(mean(rng.choices(diffs, k=n)) for _ in range(samples))
    not_better = sum(1 for m in means if m <= 0) / samples
    return {
        "diff": round(mean(diffs), 3),
        "ci": (round(percentile(means, 0.025), 3), round(percentile(means, 0.975), 3)),
        "p": round(not_better, 3),
    }
