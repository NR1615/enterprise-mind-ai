"""S3 document storage."""

from pathlib import Path

from app.core.aws import s3
from app.core.config import get_settings

PDF_CONTENT_TYPE = "application/pdf"
# The S3 policy allows up to 10 MiB; the API limit is a little lower to leave room
# for the form fields of the presigned POST.
S3_MAX_OBJECT_BYTES = 10 * 1024 * 1024
UPLOAD_URL_TTL_SECONDS = 300


def download_document(object_key: str, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    s3().download_file(get_settings().s3_bucket, object_key, str(destination))
    return destination


def create_presigned_upload(object_key: str) -> dict:
    """Return a presigned POST that only accepts a PDF up to S3_MAX_OBJECT_BYTES."""
    return s3().generate_presigned_post(
        Bucket=get_settings().s3_bucket,
        Key=object_key,
        Fields={"Content-Type": PDF_CONTENT_TYPE},
        Conditions=[
            {"Content-Type": PDF_CONTENT_TYPE},
            ["content-length-range", 1, S3_MAX_OBJECT_BYTES],
        ],
        ExpiresIn=UPLOAD_URL_TTL_SECONDS,
    )
