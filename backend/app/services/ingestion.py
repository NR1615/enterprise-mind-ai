"""Ingestion pipeline: S3 PDF -> chunks -> embeddings -> vector index."""

import hashlib
import logging
import tempfile
from pathlib import Path

from app.services import vector_store
from app.services.embeddings import embed_text
from app.services.pdf import extract_and_chunk
from app.services.storage import download_document

logger = logging.getLogger(__name__)


def make_document_id(tenant_id: str, s3_key: str) -> str:
    """Deterministic ID: re-ingesting the same object overwrites it instead of duplicating it."""
    return hashlib.sha256(f"{tenant_id}:{s3_key}".encode()).hexdigest()


def ingest_document(s3_key: str, tenant_id: str) -> dict:
    if not s3_key.startswith("company/"):
        raise ValueError("Only company documents are supported.")
    if not tenant_id:
        raise ValueError("Tenant ID is required.")

    document_id = make_document_id(tenant_id, s3_key)

    with tempfile.TemporaryDirectory() as temp_dir:
        local_path = download_document(s3_key, Path(temp_dir) / "document.pdf")
        chunks = extract_and_chunk(local_path)

    if not chunks:
        raise ValueError("No chunks extracted from document.")

    logger.info("Extracted %d chunks from %s", len(chunks), s3_key)

    # TODO(phase-1): embed in parallel and write with the bulk API.
    for i, chunk in enumerate(chunks, start=1):
        vector_store.index_chunk(
            chunk_id=f"{document_id}_{i}",
            record={
                "document_id": document_id,
                "source": s3_key,
                "page": chunk["page"],
                "text": chunk["text"],
                "tenant_id": tenant_id,
                "scope": "company",
                "embedding": embed_text(chunk["text"]),
            },
        )
        logger.info("Indexed chunk %d/%d", i, len(chunks))

    return {"document_id": document_id, "chunks_indexed": len(chunks), "status": "indexed"}
