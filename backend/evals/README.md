# Evaluation lab

Measures how well EnterpriseMind finds the right passages (retrieval), and,
in later parts, how good its answers are. Every number comes with a 95%
confidence interval, and system comparisons are paired, so a reported
improvement is one that is unlikely to be noise.

## Run it

```bash
cd backend
aws sso login --profile dev-profile
AWS_PROFILE=dev-profile .venv/bin/python -m evals.run_retrieval --retrievers live vector bm25 hybrid
```

| Option | Default | Meaning |
|---|---|---|
| `--retrievers` | `live` | The first one is the baseline the others are compared against |
| `--split` | `dev` | `dev` for tuning, `test` only to report a final decision, or `all` |
| `--chunk-size`, `--overlap` | 1200, 200 | Chunking for the offline retrievers |
| `--k` | 5 | How many passages are retrieved |

The first run downloads the company PDFs and embeds them once (about one
cent of Bedrock). Embeddings are cached in `evals/.cache/`, so repeat runs
only pay for new text.

## Method

**Golden set** (`golden_set.jsonl`). Questions about the three company
papers, each labelled with the document and page(s) holding the answer
(checked against the extracted page text, not from memory), plus a reference
answer for grading answers later. Some questions are *unanswerable* on
purpose, to test whether the system refuses rather than guesses. `dataset.py`
rejects malformed cases, and a test loads the set on every commit.

**Dev/test split.** Each question is assigned by a hash of its id (about 30%
test). Settings are tuned on dev; test is run only once a decision is made,
so the reported score isn't overfitted to the questions it was tuned on.

**Retrievers.** `live` is the production path (Titan embedding, then
filtered kNN on OpenSearch Serverless). `vector` repeats it in memory, so
chunking can be varied without re-indexing. `bm25` is keyword ranking.
`hybrid` merges `vector` and `bm25` with reciprocal rank fusion.

**Metrics.** A retrieved chunk is relevant when its document and page match
a label.

| Metric | Question it answers |
|---|---|
| hit@k | Is a right page anywhere in the top k? |
| MRR | How high is the first right page? (1, 1/2, 1/3, ...) |
| recall@k | What share of the right pages was found? |
| nDCG@k | Standard ranking quality; each right page counts once |
| p50 latency | Search time per question (query embeddings cached) |

**Statistics.** 95% intervals come from bootstrap resampling of questions
(2,000 samples, fixed seed). Systems are compared with a paired bootstrap
over per-question differences: `*` means the interval excludes zero.

**Provenance.** Each run saves to `results/` its git commit (and whether the
tree was dirty), the golden set's hash, the embedding model, the index name
and every setting, so any number can be reproduced or explained.

## Results so far (dev split, 22 answerable questions, k = 5)

| Retriever | hit@5 | MRR [95% CI] | nDCG@5 |
|---|---|---|---|
| live (production) | 0.77 | 0.44 [0.30, 0.58] | 0.49 |
| vector (offline copy) | 0.77 | 0.44 [0.30, 0.58] | 0.49 |
| bm25 | 0.77 | 0.53 [0.37, 0.70] | 0.54 |
| hybrid (RRF) | 0.91 | 0.55 [0.41, 0.69] | 0.60 |

What this shows:

- **The offline copy matches production exactly** on every question, so
  offline experiments predict the live system.
- **Hybrid improves MRR by +0.11 [+0.01, +0.21] over live** (paired, p = 0.01).
  Its hit@5 gain of +0.14 is not yet significant: the interval includes zero
  at this sample size. More questions are needed before claiming it.
- **Keyword and vector search fail on different questions.** BM25 is
  strongest on exact facts (fact MRR 0.64 vs 0.44); vectors do better on
  paraphrased questions. That is why fusing them helps.
- **Tables are a weak spot.** The GPT-3 batch-size question misses
  everywhere: the numbers sit in a table that loses its structure when the
  PDF is turned into text.

The test split has not been run yet, on purpose.

## Label changelog

Labels are changed only when the source text shows they are wrong, never to
improve a score, and every change is logged here.

| Date | Case | Change | Evidence |
|---|---|---|---|
| 2026-12-22 | att-07 | pages [6] → [5, 6] | "3.5 Positional Encoding" starts on page 5 and states the answer |
