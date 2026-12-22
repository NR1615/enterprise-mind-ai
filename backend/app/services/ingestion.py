"""Ingestion pipeline: S3 PDF -> chunks -> embeddings -> vector index."""

import logging
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from pypdf.errors import PyPdfError

from app.services import attachments, vector_store
from app.services.embeddings import embed_many
from app.services.pdf import extract_and_chunk
from app.services.storage import ObjectLocation, download_document, object_exists

logger = logging.getLogger(__name__)


class PermanentIngestionError(ValueError):
    """Retrying can never succeed (bad event, wrong path, not a readable PDF).

    The worker deletes these messages instead of retrying them. Anything else
    is treated as temporary and retried, then moved to the dead-letter queue.
    """


def build_records(
    location: ObjectLocation,
    filename: str,
    uploaded_by: str,
    chunks: list[dict],
    vectors: list[list[float]],
    indexed_at: str,
) -> list[tuple[str, dict]]:
    """One (chunk_id, record) per chunk, with exactly the fields of the documents-v1 mapping."""
    return [
        (
            f"{location.document_id}_{i}",
            {
                "tenant_id": location.tenant_id,
                "scope": location.scope,
                # Private: the owner in the key. Company: the uploader, for the audit trail.
                "owner_id": location.owner_id or uploaded_by,
                "document_id": location.document_id,
                "filename": filename,
                "source_key": location.key,
                "page": chunk["page"],
                "chunk_index": i,
                "text": chunk["text"],
                "embedding": vector,
                "indexed_at": indexed_at,
            },
        )
        for i, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
    ]


def ingest_document(location: ObjectLocation, filename: str, uploaded_by: str) -> dict:
    with tempfile.TemporaryDirectory() as temp_dir:
        local_path = download_document(location.key, Path(temp_dir) / "document.pdf")
        try:
            chunks = extract_and_chunk(local_path)
        except PyPdfError as exc:
            raise PermanentIngestionError("Unreadable PDF") from exc

    if not chunks:
        raise PermanentIngestionError("No text could be extracted from the PDF")
    logger.info("Extracted %d chunks from %s", len(chunks), location.key)

    if location.scope == "private":
        # Personal files are never embedded or put in the shared index: save
        # the text so the owner can attach the file to a chat.
        attachments.save_extracted(location, filename, chunks)
        if not object_exists(location.key):  # deleted while we were working
            attachments.delete_extracted(
                location.tenant_id, location.owner_id, location.document_id
            )
        return {
            "document_id": location.document_id,
            "chunks_indexed": len(chunks),
            "status": "extracted",
        }

    vectors = embed_many([chunk["text"] for chunk in chunks])
    records = build_records(
        location, filename, uploaded_by, chunks, vectors, datetime.now(UTC).isoformat()
    )
    indexed = vector_store.bulk_index(records)
    logger.info("Indexed %d chunks", indexed)

    # If the user deleted the file while it was being processed, the delete
    # found no chunks yet. Remove what was just written, so nothing is left behind.
    if not object_exists(location.key):
        vector_store.delete_chunks_by_id(location.document_id, len(records))
        logger.info("File was deleted during ingestion; removed its chunks again")
        return {"document_id": location.document_id, "chunks_indexed": 0, "status": "deleted"}

    return {"document_id": location.document_id, "chunks_indexed": indexed, "status": "indexed"}
