"""S3 document storage.

Object key layout (built by the server, never from user input):
    company/{tenant_id}/{document_id}.pdf
    private/{tenant_id}/{owner_id}/{document_id}.pdf

The presigned POST signs the exact key and metadata, so an uploader can't
choose another tenant's prefix or change who the file is attributed to.
That is what lets the ingestion worker trust the tenant and owner it reads
from the key.
"""

from pathlib import Path
from urllib.parse import quote, unquote

from app.core.aws import s3
from app.core.config import get_settings

PDF_CONTENT_TYPE = "application/pdf"
# The S3 policy allows up to 10 MiB; the API limit is a little lower to leave room
# for the form fields of the presigned POST.
S3_MAX_OBJECT_BYTES = 10 * 1024 * 1024
UPLOAD_URL_TTL_SECONDS = 300

# S3 user metadata travels as x-amz-meta-* headers and must be ASCII.
FILENAME_METADATA = "x-amz-meta-original-filename"
UPLOADER_METADATA = "x-amz-meta-uploaded-by"


def build_object_key(scope: str, tenant_id: str, owner_id: str, document_id: str) -> str:
    if scope == "private":
        return f"private/{tenant_id}/{owner_id}/{document_id}.pdf"
    return f"company/{tenant_id}/{document_id}.pdf"


def encode_filename(filename: str) -> str:
    """Percent-encode a filename so it fits in ASCII-only S3 metadata."""
    return quote(filename, safe=" ._-()")


def decode_filename(value: str) -> str:
    return unquote(value)


def download_document(object_key: str, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    s3().download_file(get_settings().s3_bucket, object_key, str(destination))
    return destination


def create_presigned_upload(object_key: str, filename: str, uploaded_by: str) -> dict:
    """Return a presigned POST that accepts one PDF, at one key, with fixed metadata.

    Every value in `fields` is also an exact-match condition in the signed
    policy: S3 rejects the upload if the browser changes any of them.
    """
    fields = {
        "Content-Type": PDF_CONTENT_TYPE,
        FILENAME_METADATA: encode_filename(filename),
        UPLOADER_METADATA: uploaded_by,
    }
    return s3().generate_presigned_post(
        Bucket=get_settings().s3_bucket,
        Key=object_key,  # boto3 adds the exact-key condition itself
        Fields=fields,
        Conditions=[
            *({name: value} for name, value in fields.items()),
            ["content-length-range", 1, S3_MAX_OBJECT_BYTES],
        ],
        ExpiresIn=UPLOAD_URL_TTL_SECONDS,
    )
