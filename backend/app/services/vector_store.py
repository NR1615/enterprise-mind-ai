"""OpenSearch Serverless vector index: create, write and search."""

import logging
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlparse

from opensearchpy import AWSV4SignerAuth, OpenSearch, RequestsHttpConnection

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


def create_index() -> None:
    settings = get_settings()
    client = get_client()

    if client.indices.exists(index=settings.opensearch_index):
        logger.info("Vector index %s already exists", settings.opensearch_index)
        return

    client.indices.create(
        index=settings.opensearch_index,
        body={
            "settings": {"index": {"knn": True}},
            "mappings": {
                "properties": {
                    "document_id": {"type": "keyword"},
                    "source": {"type": "keyword"},
                    "page": {"type": "integer"},
                    "text": {"type": "text"},
                    "tenant_id": {"type": "keyword"},
                    "embedding": {
                        "type": "knn_vector",
                        "dimension": settings.embedding_dimensions,
                        "method": {"name": "hnsw", "space_type": "l2"},
                    },
                }
            },
        },
    )
    logger.info("Created vector index %s", settings.opensearch_index)


def index_chunk(chunk_id: str, record: dict) -> None:
    get_client().index(index=get_settings().opensearch_index, id=chunk_id, body=record)


def search(vector: list[float], tenant_id: str, top_k: int = 3) -> list[RetrievedChunk]:
    # TODO(phase-1): this filters after the kNN search, so top_k is taken
    # across all tenants before the tenant filter drops results. Move the
    # filter inside the knn clause to filter during the search instead.
    response = get_client().search(
        index=get_settings().opensearch_index,
        body={
            "size": top_k,
            "_source": ["document_id", "source", "page", "text"],
            "query": {
                "bool": {
                    "must": [{"knn": {"embedding": {"vector": vector, "k": top_k}}}],
                    "filter": [{"term": {"tenant_id": tenant_id}}],
                }
            },
        },
    )

    return [
        RetrievedChunk(
            document_id=str(hit["_source"]["document_id"]),
            source=hit["_source"]["source"],
            page=hit["_source"]["page"],
            text=hit["_source"]["text"],
            score=hit["_score"],
        )
        for hit in response["hits"]["hits"]
    ]
