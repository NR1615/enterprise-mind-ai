"""Score retrieval against the golden set.

    python -m evals.run_retrieval                                  # live search, dev split
    python -m evals.run_retrieval --retrievers live vector bm25 hybrid
    python -m evals.run_retrieval --retrievers vector --chunk-size 600 --overlap 100
    python -m evals.run_retrieval --split test                     # the final report only

Tune on the dev split; look at test only to report a decision you already made.

The first retriever listed is the baseline: every other one is compared with
it question by question (paired bootstrap), so the report says whether a gap
is real or could be noise. Results, with everything needed to reproduce
them, are saved to evals/results/.
"""

import argparse
import json
import logging
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from app.core.config import get_settings
from evals.corpus import EmbeddingCache, download_company_documents, load_chunks
from evals.dataset import Case, dataset_hash, load_cases
from evals.metrics import (
    bootstrap_ci,
    hit_at_k,
    ndcg_at_k,
    paired_bootstrap,
    percentile,
    recall_at_k,
    reciprocal_rank,
    summarize,
)
from evals.retrievers import (
    BM25Retriever,
    HybridRetriever,
    LiveRetriever,
    Retriever,
    VectorRetriever,
)

RESULTS = Path(__file__).parent / "results"
K = 5
# The metrics shown with intervals and used in paired comparisons.
HEADLINE = ("mrr", "ndcg", "hit@k")


def score_case(case: Case, hits: list, k: int) -> dict:
    relevant = [case.is_relevant(h.document, h.page) for h in hits]
    expected = {(e.document, p) for e in case.expected for p in e.pages}
    found = [(h.document, h.page) if r else None for h, r in zip(hits, relevant, strict=True)]
    return {
        "hit@1": hit_at_k(relevant, 1),
        "hit@3": hit_at_k(relevant, 3),
        "hit@k": hit_at_k(relevant, k),
        "mrr": reciprocal_rank(relevant),
        "recall": recall_at_k(found, expected, k),
        "ndcg": ndcg_at_k(found, expected, k),
    }


def evaluate(retriever: Retriever, cases: list[Case], k: int) -> dict:
    rows = []
    for case in cases:
        started = time.perf_counter()
        hits = retriever.search(case.question, k)
        latency_ms = (time.perf_counter() - started) * 1000
        rows.append(
            {
                "id": case.id,
                "type": case.type,
                "documents": sorted({e.document for e in case.expected}),
                "answerable": case.answerable,
                "latency_ms": round(latency_ms, 1),
                "top_score": round(hits[0].score, 4) if hits else None,
                "retrieved": [[h.document, h.page, round(h.score, 4)] for h in hits],
                **(score_case(case, hits, k) if case.answerable else {}),
            }
        )

    scored = [r for r in rows if r["answerable"]]
    summary = {m: summarize([r[m] for r in scored]) for m in score_case_keys()}
    intervals = {m: bootstrap_ci([r[m] for r in scored]) for m in HEADLINE}

    # Slices: a good average can hide a question type or a document that fails.
    slices = {}
    for name, keep in [
        *[(f"type={t}", lambda r, t=t: r["type"] == t) for t in ("fact", "explain")],
        *[
            (f"doc={d.removesuffix('.pdf')}", lambda r, d=d: d in r["documents"])
            for d in sorted({d for r in scored for d in r["documents"]})
        ],
    ]:
        part = [r for r in scored if keep(r)]
        slices[name] = {"n": len(part), "mrr": summarize([r["mrr"] for r in part])}

    latencies = sorted(r["latency_ms"] for r in rows)

    # Is the best score lower when the answer isn't there? If so, a score
    # cut-off could let the app say "not in the documents" instead of guessing.
    def top(answerable: bool) -> float | None:
        values = [r["top_score"] for r in rows if r["answerable"] is answerable and r["top_score"]]
        return round(mean(values), 4) if values else None

    return {
        "retriever": retriever.name,
        "questions": len(scored),
        "summary": summary,
        "ci95": intervals,
        "slices": slices,
        "latency_ms": {"p50": percentile(latencies, 0.5), "p95": percentile(latencies, 0.95)},
        "mean_top_score": {"answerable": top(True), "unanswerable": top(False)},
        "rows": rows,
    }


def score_case_keys() -> list[str]:
    return ["hit@1", "hit@3", "hit@k", "mrr", "recall", "ndcg"]


def compare(baseline: dict, candidate: dict) -> dict:
    """Paired comparison on the same answerable questions, in the same order."""
    a = [r for r in baseline["rows"] if r["answerable"]]
    b = [r for r in candidate["rows"] if r["answerable"]]
    assert [r["id"] for r in a] == [r["id"] for r in b]
    return {m: paired_bootstrap([r[m] for r in a], [r[m] for r in b]) for m in HEADLINE}


def provenance(args: argparse.Namespace, cases: list[Case]) -> dict:
    """Everything needed to explain or reproduce this run later."""

    def git(*command: str) -> str:
        try:
            return subprocess.run(
                ["git", *command], capture_output=True, text=True, check=True
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return "unknown"

    settings = get_settings()
    return {
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": git("rev-parse", "--short", "HEAD"),
        "git_dirty": git("status", "--porcelain") not in ("", "unknown"),
        "dataset_hash": dataset_hash(),
        "questions": len(cases),
        "split": args.split,
        "k": args.k,
        "chunk_size": args.chunk_size,
        "overlap": args.overlap,
        "embedding_model": f"{settings.embedding_model_id} ({settings.embedding_dimensions}d)",
        "index": settings.opensearch_index,
        "tenant": args.tenant,
    }


def print_report(results: list[dict], comparisons: dict, k: int) -> None:
    header = (
        f"{'retriever':<9} {'hit@1':>6} {'hit@3':>6} {f'hit@{k}':>6} {f'recall@{k}':>9} "
        f"{f'nDCG@{k}':>7} {'MRR':>6}  {'MRR 95% CI':<13} {'p50 ms':>7}"
    )
    print("\n" + header + "\n" + "-" * len(header))
    for r in results:
        s, ci = r["summary"], r["ci95"]["mrr"]
        print(
            f"{r['retriever']:<9} {s['hit@1']:>6.2f} {s['hit@3']:>6.2f} {s['hit@k']:>6.2f} "
            f"{s['recall']:>9.2f} {s['ndcg']:>7.2f} {s['mrr']:>6.2f}  "
            f"[{ci[0]:.2f}, {ci[1]:.2f}]  {r['latency_ms']['p50']:>7.0f}"
        )

    if comparisons:
        base = results[0]["retriever"]
        print(f"\nCompared with {base} on the same questions (difference, 95% CI, p):")
        for name, by_metric in comparisons.items():
            parts = []
            for metric, c in by_metric.items():
                real = c["ci"][0] > 0 or c["ci"][1] < 0
                parts.append(
                    f"{metric} {c['diff']:+.2f} [{c['ci'][0]:+.2f}, {c['ci'][1]:+.2f}] "
                    f"p={c['p']:.2f}{' *' if real else ''}"
                )
            print(f"  {name:<8} " + " | ".join(parts))
        print("  * the interval excludes 0: unlikely to be noise")

    for r in results:
        top = r["mean_top_score"]
        slices = ", ".join(f"{name} {v['mrr']:.2f} (n={v['n']})" for name, v in r["slices"].items())
        print(f"\n{r['retriever']}: MRR by slice: {slices}")
        print(
            f"  mean top score: answerable {top['answerable']} vs unanswerable "
            f"{top['unanswerable']}"
        )
        for row in r["rows"]:
            if row["answerable"] and not row["hit@k"]:
                got = ", ".join(
                    f"{d.removesuffix('.pdf')[:12]} p{p}" for d, p, _ in row["retrieved"][:3]
                )
                print(f"  missed {row['id']:<8} got: {got}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--retrievers", nargs="+", default=["live"], choices=["live", "vector", "bm25", "hybrid"]
    )
    parser.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    parser.add_argument("--tenant", default="demo")
    parser.add_argument("--k", type=int, default=K)
    parser.add_argument("--chunk-size", type=int, default=1200)
    parser.add_argument("--overlap", type=int, default=200)
    parser.add_argument("--label", default="", help="a name for this run, e.g. chunk600")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    cases = [c for c in load_cases() if args.split == "all" or c.split == args.split]
    cache = EmbeddingCache()
    cache.embed([c.question for c in cases])  # one batch, so per-question timing is search only

    chunks = []
    if {"vector", "bm25", "hybrid"} & set(args.retrievers):
        paths = download_company_documents(args.tenant)
        chunks = load_chunks(paths, args.chunk_size, args.overlap)
        print(
            f"{len(paths)} documents, {len(chunks)} chunks "
            f"(size {args.chunk_size}, overlap {args.overlap})"
        )

    built: dict[str, Retriever] = {}

    def get(name: str) -> Retriever:
        if name not in built:
            if name == "live":
                built[name] = LiveRetriever(args.tenant, cache)
            elif name == "vector":
                built[name] = VectorRetriever(chunks, cache)
            elif name == "bm25":
                built[name] = BM25Retriever(chunks)
            else:
                built[name] = HybridRetriever(get("vector"), get("bm25"))  # type: ignore[arg-type]
        return built[name]

    answerable = sum(c.answerable for c in cases)
    print(f"{args.split} split: {len(cases)} questions ({answerable} answerable)")
    results = [evaluate(get(name), cases, args.k) for name in args.retrievers]
    comparisons = {r["retriever"]: compare(results[0], r) for r in results[1:]}
    print_report(results, comparisons, args.k)

    RESULTS.mkdir(exist_ok=True)
    meta = provenance(args, cases)
    label = args.label or f"c{args.chunk_size}-o{args.overlap}"
    stamp = meta["timestamp"].replace(":", "").replace("-", "")[:15]
    out = RESULTS / f"retrieval-{stamp}-{args.split}-{label}.json"
    out.write_text(
        json.dumps({"provenance": meta, "results": results, "paired": comparisons}, indent=1)
    )
    print(f"\nSaved {out.relative_to(Path(__file__).parent.parent)}")


if __name__ == "__main__":
    main()
