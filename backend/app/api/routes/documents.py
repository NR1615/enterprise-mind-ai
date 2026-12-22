import logging
from pathlib import PurePath
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException

from app.core.security import get_tenant_user, is_admin
from app.schemas import DocumentList, UploadRequest, UploadResponse
from app.services.storage import (
    PDF_CONTENT_TYPE,
    UPLOAD_URL_TTL_SECONDS,
    build_object_key,
    create_presigned_upload,
    list_documents,
)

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
