"""Personal files attached to a chat: stored and read, never put in the vector index.

Company documents are embedded once and searched by many people, so a shared
vector index pays off. A personal file is used by one person in a few chats,
and keeping it out of the shared index means even a bug in the search filter
can't expose it.

So for a private upload the worker only extracts the text and saves it here:

    extracted/{tenant_id}/{owner_id}/{document_id}.json

(outside the company/ and private/ prefixes, so writing it doesn't trigger
another ingestion). At question time the attached files' passages are ranked
with BM25, a keyword-scoring formula, in plain Python.
"""

import json
import math
import re
from collections import Counter

from botocore.exceptions import ClientError

from app.core.aws import s3
from app.core.config import get_settings
from app.services.storage import ObjectLocation
from app.services.vector_store import RetrievedChunk

MAX_ATTACHMENTS = 5


def extracted_key(tenant_id: str, owner_id: str, document_id: str) -> str:
    return f"extracted/{tenant_id}/{owner_id}/{document_id}.json"


def save_extracted(location: ObjectLocation, filename: str, chunks: list[dict]) -> None:
    body = {
        "document_id": location.document_id,
        "filename": filename,
        "passages": [{"page": c["page"], "text": c["text"]} for c in chunks],
    }
    s3().put_object(
        Bucket=get_settings().s3_bucket,
        Key=extracted_key(location.tenant_id, location.owner_id, location.document_id),
        Body=json.dumps(body).encode(),
        ContentType="application/json",
    )


def load_extracted(tenant_id: str, owner_id: str, document_id: str) -> dict | None:
    """The saved text of a user's own file, or None if it isn't there (yet)."""
    try:
        response = s3().get_object(
            Bucket=get_settings().s3_bucket, Key=extracted_key(tenant_id, owner_id, document_id)
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise
    return json.loads(response["Body"].read())


def delete_extracted(tenant_id: str, owner_id: str, document_id: str) -> None:
    s3().delete_object(
        Bucket=get_settings().s3_bucket, Key=extracted_key(tenant_id, owner_id, document_id)
    )


# --- BM25 ------------------------------------------------------------------------------
# For each query word, a passage scores more when:
#   - the word appears in it more often (but with diminishing returns: k1),
#   - the word is rare across the passages (IDF: "attention" beats "the"),
#   - the passage is short (a match in a short passage means more: b).
# Vector search matches meaning; BM25 matches words. It misses paraphrases,
# but it's exact on names and numbers and needs no model or index.

K1 = 1.5
B = 0.75
_WORD = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by does do for from has have how i in is it its of on or "
    "that the this to was what when where which who why will with you your".split()
)


def tokenize(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS and len(w) > 1]


def bm25_scores(query: str, passages: list[str]) -> list[float]:
    docs = [tokenize(p) for p in passages]
    if not docs:
        return []
    avg_len = sum(len(d) for d in docs) / len(docs) or 1.0
    containing = Counter(word for d in docs for word in set(d))
    n = len(docs)

    scores = []
    for doc in docs:
        counts = Counter(doc)
        score = 0.0
        for word in set(tokenize(query)):
            tf = counts.get(word, 0)
            if not tf:
                continue
            idf = math.log(1 + (n - containing[word] + 0.5) / (containing[word] + 0.5))
            score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * len(doc) / avg_len))
        scores.append(score)
    return scores


def retrieve_attached(
    query: str, tenant_id: str, user_id: str, document_ids: list[str], top_k: int = 4
) -> list[RetrievedChunk]:
    """The best-matching passages across the user's attached files."""
    candidates: list[RetrievedChunk] = []
    for document_id in document_ids[:MAX_ATTACHMENTS]:
        extracted = load_extracted(tenant_id, user_id, document_id)
        if extracted is None:
            continue  # deleted since it was attached
        passages = extracted["passages"]
        for passage, score in zip(
            passages, bm25_scores(query, [p["text"] for p in passages]), strict=True
        ):
            if score > 0:
                candidates.append(
                    RetrievedChunk(
                        document_id=document_id,
                        source=extracted["filename"],
                        page=passage["page"],
                        text=passage["text"],
                        score=score,
                    )
                )
    # Scores from different files aren't on the same scale, but each file was
    # ranked against itself; taking the overall best is a fair simple merge.
    candidates.sort(key=lambda c: c.score, reverse=True)
    return candidates[:top_k]
