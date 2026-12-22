"""OpenSearch Serverless vector index: create, write and search."""

import logging
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlparse

from opensearchpy import AWSV4SignerAuth, OpenSearch, RequestsHttpConnection, helpers

from app.core.aws import get_session
from app.core.config import get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetrievedChunk:
    document_id: str
    source: str
    page: int
    text: str
    score: float


@lru_cache
def get_client() -> OpenSearch:
    settings = get_settings()
    auth = AWSV4SignerAuth(get_session().get_credentials(), settings.aws_region, "aoss")
    return OpenSearch(
        hosts=[{"host": urlparse(settings.opensearch_endpoint).hostname, "port": 443}],
        http_auth=auth,
        use_ssl=True,
        verify_certs=True,
        connection_class=RequestsHttpConnection,
        timeout=30,
    )


def index_body(embedding_dimensions: int) -> dict:
    """Settings and mapping for a chunk index.

    A field's type can never change once it exists, so every field is declared
    up front, and "dynamic": "strict" rejects any document with an undeclared
    field instead of letting OpenSearch guess its type.
    """
    return {
        "settings": {"index": {"knn": True}},
        "mappings": {
            "dynamic": "strict",
            "properties": {
                # Access control. These are keyword (exact value, not split into
                # words) because security filters must match exactly.
                "tenant_id": {"type": "keyword"},
                "scope": {"type": "keyword"},  # "company" or "private"
                "owner_id": {"type": "keyword"},  # Cognito sub; absent for company docs
                # Identity and citations.
                "document_id": {"type": "keyword"},
                "filename": {"type": "keyword"},  # original name shown to users
                "source_key": {"type": "keyword"},  # S3 object key
                "page": {"type": "integer"},
                "chunk_index": {"type": "integer"},
                # Content: text is analyzed for full-text (BM25) search later.
                "text": {"type": "text"},
                "embedding": {
                    "type": "knn_vector",
                    "dimension": embedding_dimensions,
                    # No "engine": OpenSearch Serverless chooses it (faiss) and
                    # rejects the parameter with a 400. faiss is what allows
                    # filtering during the kNN search, so create_index checks it.
                    # Serverless also defaults to mode "on_disk" with 32x
                    # quantization (1-bit vectors in memory, re-scored with full
                    # precision from disk), the same as the previous index.
                    # Phase 2's evaluation decides whether in_memory is worth it.
                    "method": {"name": "hnsw", "space_type": "l2"},
                },
                "indexed_at": {"type": "date"},
            },
        },
    }


def create_index(index_name: str) -> bool:
    """Create index_name if it doesn't exist. Return True if it was created."""
    client = get_client()

    if client.indices.exists(index=index_name):
        logger.info("Index %s already exists; nothing changed", index_name)
        return False

    client.indices.create(index=index_name, body=index_body(get_settings().embedding_dimensions))
    logger.info("Created index %s", index_name)

    # We can't request an engine on Serverless, so verify the one it chose.
    engine = describe_index(index_name)["properties"]["embedding"]["method"].get("engine")
    if engine != "faiss":
        raise RuntimeError(
            f"Index {index_name} uses vector engine {engine!r}, not faiss, so kNN "
            "filtering won't work. Delete the index and investigate before using it."
        )
    logger.info("Vector engine is faiss: filtering during kNN search is supported")
    return True


def describe_index(index_name: str) -> dict:
    """Return the live mapping of index_name, as OpenSearch stores it."""
    mapping = get_client().indices.get_mapping(index=index_name)
    return next(iter(mapping.values()))["mappings"]


def bulk_index(records: list[tuple[str, dict]]) -> int:
    """Write (chunk_id, record) pairs with the bulk API: one request per 100 chunks, not one each.

    Raises if any chunk fails, so the worker keeps the message and retries.
    Chunk IDs are deterministic, so a retry overwrites instead of duplicating.
    """
    index = get_settings().opensearch_index
    actions = [
        {"_index": index, "_id": chunk_id, "_source": record} for chunk_id, record in records
    ]
    indexed, _ = helpers.bulk(get_client(), actions, chunk_size=100)
    return indexed


def access_filter(tenant_id: str, user_id: str) -> dict:
    """Chunks this user may read: their company's shared documents plus their own private ones.

    Both IDs come from the verified access token. An empty value would widen or
    break the filter, so refuse it rather than search with it.
    """
    if not tenant_id or not user_id:
        raise ValueError("tenant_id and user_id are required to search")
    return {
        "bool": {
            "filter": [{"term": {"tenant_id": tenant_id}}],
            "should": [
                {"term": {"scope": "company"}},
                {
                    "bool": {
                        "filter": [
                            {"term": {"scope": "private"}},
                            {"term": {"owner_id": user_id}},
                        ]
                    }
                },
            ],
            "minimum_should_match": 1,
        }
    }


VAULTS = {"private", "company"}
MAX_PICKED_DOCUMENTS = 10


def search_filter(
    tenant_id: str,
    user_id: str,
    vault: str | None = None,
    document_ids: list[str] | None = None,
) -> dict:
    """The access filter, optionally narrowed to one vault or a few documents.

    The user's choices are added *next to* the access filter, never in place of
    it: they can only make the search smaller. Picking another company's
    document ID therefore finds nothing, because the access filter still applies.
    """
    access = access_filter(tenant_id, user_id)
    narrowing = []
    if vault is not None:
        if vault not in VAULTS:
            raise ValueError(f"Unknown vault: {vault}")
        narrowing.append({"term": {"scope": vault}})
    if document_ids:
        if len(document_ids) > MAX_PICKED_DOCUMENTS:
            raise ValueError("Too many documents picked")
        narrowing.append({"terms": {"document_id": list(document_ids)}})
    if not narrowing:
        return access
    return {"bool": {"filter": [access, *narrowing]}}


def knn_query(
    vector: list[float],
    tenant_id: str,
    user_id: str,
    top_k: int,
    vault: str | None = None,
    document_ids: list[str] | None = None,
) -> dict:
    """A kNN search that filters *during* the search, not after it.

    With the filter inside the knn clause, the faiss engine only considers
    chunks the user may read, so all top_k results are usable. A filter placed
    next to the knn clause would run afterwards: the top_k nearest chunks are
    picked across every tenant first, and the filter can then leave fewer
    results, or none.
    """
    return {
        "size": top_k,
        "_source": ["document_id", "filename", "page", "text"],
        "query": {
            "knn": {
                "embedding": {
                    "vector": vector,
                    "k": top_k,
                    "filter": search_filter(tenant_id, user_id, vault, document_ids),
                }
            }
        },
    }


def search(
    vector: list[float],
    tenant_id: str,
    user_id: str,
    top_k: int = 3,
    vault: str | None = None,
    document_ids: list[str] | None = None,
) -> list[RetrievedChunk]:
    response = get_client().search(
        index=get_settings().opensearch_index,
        body=knn_query(vector, tenant_id, user_id, top_k, vault, document_ids),
    )

    return [
        RetrievedChunk(
            document_id=str(hit["_source"]["document_id"]),
            source=hit["_source"]["filename"],
            page=hit["_source"]["page"],
            text=hit["_source"]["text"],
            score=hit["_score"],
        )
        for hit in response["hits"]["hits"]
    ]


def delete_chunks_by_id(document_id: str, count: int) -> int:
    """Delete chunks {document_id}_0 … _{count-1}. Works the moment they're written."""
    index = get_settings().opensearch_index
    actions = [
        {"_op_type": "delete", "_index": index, "_id": f"{document_id}_{i}"} for i in range(count)
    ]
    ok, _ = helpers.bulk(get_client(), actions, raise_on_error=False)  # missing IDs are fine
    return ok


def delete_document_chunks(tenant_id: str, document_id: str, known_count: int | None = None) -> int:
    """Remove every chunk of one document. Returns how many were deleted.

    Serverless collections make new writes searchable only after a few
    seconds, so a search can miss chunks that were just indexed. Chunk IDs are
    predictable ({document_id}_{n}) and the worker records the count, so delete
    by ID first: that works immediately. Then sweep with a search, for chunks
    the count didn't cover. Serverless has no delete-by-query, hence the loop;
    repeating it is also what makes a retry after a failure safe.
    """
    if not tenant_id or not document_id:
        raise ValueError("tenant_id and document_id are required")
    deleted = delete_chunks_by_id(document_id, known_count) if known_count else 0
    client = get_client()
    index = get_settings().opensearch_index
    while True:
        hits = client.search(
            index=index,
            body={
                "size": 500,
                "_source": False,
                "query": {
                    "bool": {
                        "filter": [
                            {"term": {"tenant_id": tenant_id}},
                            {"term": {"document_id": document_id}},
                        ]
                    }
                },
            },
        )["hits"]["hits"]
        if not hits:
            return deleted
        actions = [{"_op_type": "delete", "_index": index, "_id": hit["_id"]} for hit in hits]
        # A chunk already gone (404) is fine: someone else's retry got there first.
        ok, _ = helpers.bulk(client, actions, raise_on_error=False)
        if ok == 0:
            return deleted  # nothing could be deleted: stop rather than loop forever
        deleted += ok
