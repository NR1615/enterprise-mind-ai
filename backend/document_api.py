
import os
from uuid import uuid4
from pathlib import PurePath
from typing import Literal

import boto3
from botocore.config import Config
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from settings import load_environment

load_environment()

from fastapi import APIRouter

router = APIRouter(
    prefix="/api/documents",
    tags=["Documents"]
)
from auth_service import get_current_user


AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
S3_BUCKET = os.environ["S3_BUCKET"]

# Initial supported file type: PDF
ALLOWED_CONTENT_TYPE = "application/pdf"

# Keep below the 10 MiB S3 POST limit to allow form overhead
MAX_FILE_SIZE = 9 * 1024 * 1024

session = boto3.Session(
    profile_name=os.getenv("AWS_PROFILE") or None,
    region_name=AWS_REGION
)

s3_client = session.client(
    "s3",
    config=Config(signature_version="s3v4")
)


class UploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str
    size_bytes: int = Field(gt=0, le=MAX_FILE_SIZE)
    scope: Literal["private", "company"] = "private"


@router.post("/upload-url")
def generate_upload_url(
    request: UploadRequest,
    user: dict = Depends(get_current_user)
):
    # Check claimed file type and filename
    if (
        request.content_type != ALLOWED_CONTENT_TYPE
        or not request.filename.lower().endswith(".pdf")
    ):
        raise HTTPException(
            status_code=400,
            detail="Only PDF uploads are currently supported"
        )

    groups = {str(group).lower() for group in user.get("groups", [])}

    # Only admins can upload company-wide knowledge
    if request.scope == "company" and "admins" not in groups:
        raise HTTPException(
            status_code=403,
            detail="Admin access required"
        )

    document_id = str(uuid4())

    # Never trust a filename as an S3 path
    if request.scope == "private":
        key = (
            f"private/{user['user_id']}/"
            f"{document_id}.pdf"
        )
    else:
        key = f"company/{document_id}.pdf"

    try:
        upload = s3_client.generate_presigned_post(
            Bucket=S3_BUCKET,
            Key=key,
            Fields={
                "Content-Type": ALLOWED_CONTENT_TYPE
            },
            Conditions=[
                {"Content-Type": ALLOWED_CONTENT_TYPE},
                ["content-length-range", 1, 10 * 1024 * 1024]
            ],
            ExpiresIn=300
        )
    except Exception:
        raise HTTPException(
            status_code=502,
            detail="Unable to create upload authorization"
        )

    return {
        "document_id": document_id,
        "original_filename": PurePath(
            request.filename.replace("\\", "/")
        ).name,
        "scope": request.scope,
        "object_key": key,
        "upload_url": upload["url"],
        "fields": upload["fields"],
        "expires_in": 300
    }
