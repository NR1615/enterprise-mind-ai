"""Four ways to find passages for a question, behind one interface.

- live:   the app's real search: Titan embedding, then a filtered kNN query on
          OpenSearch. This is what users get.
- vector: the same idea in memory, so chunk sizes can be changed freely.
- bm25:   keyword ranking, the same code that ranks attached personal files.
- hybrid: vector and bm25 merged with reciprocal rank fusion (RRF).

Each returns Hits, best first.
"""

from dataclasses import dataclass
from typing import Protocol

from app.services import vector_store
from app.services.attachments import bm25_scores
from evals.corpus import Chunk, EmbeddingCache

# The eval runs as a member of the tenant who owns no private files, so the
# live search sees exactly the company vault.
EVAL_USER_ID = "eval-runner"


@dataclass(frozen=True)
class Hit:
    document: str
    page: int
    score: float
    text: str


class Retriever(Protocol):
    name: str

    def search(self, question: str, k: int) -> list[Hit]: ...


class LiveRetriever:
    name = "live"

    def __init__(self, tenant_id: str, cache: EmbeddingCache):
        self.tenant_id = tenant_id
        self.cache = cache

    def search(self, question: str, k: int) -> list[Hit]:
        [vector] = self.cache.embed([question])
        chunks = vector_store.search(vector, self.tenant_id, EVAL_USER_ID, top_k=k, vault="company")
        return [Hit(c.source, c.page, c.score, c.text) for c in chunks]


class VectorRetriever:
    name = "vector"

    def __init__(self, chunks: list[Chunk], cache: EmbeddingCache):
        self.chunks = chunks
        self.cache = cache
        self.vectors = cache.embed([c.text for c in chunks])

    def search(self, question: str, k: int) -> list[Hit]:
        [query] = self.cache.embed([question])
        # Titan returns unit-length vectors, so the dot product is the cosine
        # similarity, and it ranks the same way as the index's L2 distance.
        scored = [
            (sum(q * v for q, v in zip(query, vector, strict=True)), chunk)
            for vector, chunk in zip(self.vectors, self.chunks, strict=True)
        ]
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [Hit(c.document, c.page, s, c.text) for s, c in scored[:k]]


class BM25Retriever:
    name = "bm25"

    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks

    def search(self, question: str, k: int) -> list[Hit]:
        scores = bm25_scores(question, [c.text for c in self.chunks])
        ranked = sorted(zip(scores, self.chunks, strict=True), key=lambda p: p[0], reverse=True)
        return [Hit(c.document, c.page, s, c.text) for s, c in ranked[:k] if s > 0]


class HybridRetriever:
    """Reciprocal rank fusion: score = sum of 1 / (RRF_K + rank) over both lists.

    Vector and BM25 scores are on different scales, so adding them directly
    lets one dominate. RRF only uses ranks, which are comparable. RRF_K = 60
    is the usual constant: it stops the very top rank from counting too much.
    """

    name = "hybrid"
    RRF_K = 60
    CANDIDATES = 20

    def __init__(self, vector: VectorRetriever, bm25: BM25Retriever):
        self.vector = vector
        self.bm25 = bm25

    def search(self, question: str, k: int) -> list[Hit]:
        fused: dict[tuple[str, int, str], float] = {}
        hits: dict[tuple[str, int, str], Hit] = {}
        for retriever in (self.vector, self.bm25):
            for rank, hit in enumerate(retriever.search(question, self.CANDIDATES), start=1):
                key = (hit.document, hit.page, hit.text)
                fused[key] = fused.get(key, 0.0) + 1.0 / (self.RRF_K + rank)
                hits[key] = hit
        best = sorted(fused, key=fused.get, reverse=True)[:k]
        return [Hit(hits[key].document, hits[key].page, fused[key], hits[key].text) for key in best]
