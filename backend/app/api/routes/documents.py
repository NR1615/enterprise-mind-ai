import logging
from pathlib import PurePath
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException

from app.core.security import get_current_user, is_admin
from app.schemas import UploadRequest, UploadResponse
from app.services.storage import PDF_CONTENT_TYPE, UPLOAD_URL_TTL_SECONDS, create_presigned_upload

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/documents", tags=["Documents"])


def build_object_key(scope: str, user_id: str, document_id: str) -> str:
    # The key is built on the server from trusted values. Never from the filename.
    if scope == "private":
        return f"private/{user_id}/{document_id}.pdf"
    return f"company/{document_id}.pdf"


@router.post("/upload-url", response_model=UploadResponse)
def generate_upload_url(request: UploadRequest, user: dict = Depends(get_current_user)) -> dict:
    if request.content_type != PDF_CONTENT_TYPE or not request.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF uploads are currently supported")

    if request.scope == "company" and not is_admin(user):
        raise HTTPException(status_code=403, detail="Admin access required")

    document_id = str(uuid4())
    key = build_object_key(request.scope, user["user_id"], document_id)

    try:
        upload = create_presigned_upload(key)
    except Exception as exc:
        logger.exception("Failed to create presigned upload")
        raise HTTPException(
            status_code=502, detail="Unable to create upload authorization"
        ) from exc

    return {
        "document_id": document_id,
        "original_filename": PurePath(request.filename.replace("\\", "/")).name,
        "scope": request.scope,
        "object_key": key,
        "upload_url": upload["url"],
        "fields": upload["fields"],
        "expires_in": UPLOAD_URL_TTL_SECONDS,
    }
