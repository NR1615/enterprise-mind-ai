import logging
from pathlib import PurePath
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response

from app.core.security import get_tenant_user, is_admin
from app.schemas import DocumentList, UploadRequest, UploadResponse
from app.services.attachments import delete_extracted
from app.services.storage import (
    PDF_CONTENT_TYPE,
    UPLOAD_URL_TTL_SECONDS,
    build_object_key,
    chunk_count,
    create_presigned_upload,
    delete_document,
    list_documents,
    object_exists,
)
from app.services.vector_store import delete_document_chunks

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/documents", tags=["Documents"])


@router.get("", response_model=DocumentList)
def get_documents(user: dict = Depends(get_tenant_user)) -> dict:
    """The caller's company documents plus their own private ones, with ingestion status."""
    try:
        documents = list_documents(user["tenant_id"], user["user_id"])
    except Exception as exc:
        logger.exception("Failed to list documents")
        raise HTTPException(status_code=502, detail="Unable to list documents") from exc
    return {"documents": documents}


@router.delete("/{vault}/{document_id}", status_code=204)
def remove_document(
    vault: Literal["private", "company"],
    document_id: UUID,
    user: dict = Depends(get_tenant_user),
) -> Response:
    """Delete a document from a vault: its search chunks first, then the file.

    Anyone may empty their own vault; only admins may remove company documents.
    The key is built from the token like an upload's, so a private delete can
    only ever reach the caller's own folder.
    """
    if vault == "company" and not is_admin(user):
        raise HTTPException(status_code=403, detail="Only admins can remove company documents")

    key = build_object_key(vault, user["tenant_id"], user["user_id"], str(document_id))
    try:
        if not object_exists(key):
            raise HTTPException(status_code=404, detail="Document not found")
        # Chunks first: if the file delete then fails, the document is already
        # unsearchable, and a retry finishes the job (both steps are idempotent).
        # Personal files have no chunks now, but older uploads were indexed:
        # the sweep cleans those up too.
        removed = delete_document_chunks(
            user["tenant_id"], str(document_id), known_count=chunk_count(key)
        )
        if vault == "private":
            delete_extracted(user["tenant_id"], user["user_id"], str(document_id))
        delete_document(key)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to delete document")
        raise HTTPException(status_code=502, detail="Unable to delete the document") from exc

    logger.info("Deleted document %s (%s, %d chunks)", document_id, vault, removed)
    return Response(status_code=204)


@router.post("/upload-url", response_model=UploadResponse)
def generate_upload_url(request: UploadRequest, user: dict = Depends(get_tenant_user)) -> dict:
    if request.content_type != PDF_CONTENT_TYPE or not request.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF uploads are currently supported")

    if request.scope == "company" and not is_admin(user):
        raise HTTPException(status_code=403, detail="Admin access required")

    # Everything in the key comes from the signed token or the server, never
    # from the request: tenant and owner from the token, the ID from uuid4.
    document_id = str(uuid4())
    key = build_object_key(request.scope, user["tenant_id"], user["user_id"], document_id)
    filename = PurePath(request.filename.replace("\\", "/")).name

    try:
        upload = create_presigned_upload(key, filename=filename, uploaded_by=user["user_id"])
    except Exception as exc:
        logger.exception("Failed to create presigned upload")
        raise HTTPException(
            status_code=502, detail="Unable to create upload authorization"
        ) from exc

    return {
        "document_id": document_id,
        "original_filename": filename,
        "scope": request.scope,
        "object_key": key,
        "upload_url": upload["url"],
        "fields": upload["fields"],
        "expires_in": UPLOAD_URL_TTL_SECONDS,
    }
