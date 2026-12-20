"""S3 document storage.

Object key layout (built by the server, never from user input):
    company/{tenant_id}/{document_id}.pdf
    private/{tenant_id}/{owner_id}/{document_id}.pdf

The presigned POST signs the exact key and metadata, so an uploader can't
choose another tenant's prefix or change who the file is attributed to.
That is what lets the ingestion worker trust the tenant and owner it reads
from the key.
"""

import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote

from app.core.aws import s3
from app.core.config import get_settings
from app.core.security import TENANT_ID_PATTERN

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


@dataclass(frozen=True)
class ObjectLocation:
    """What an object's key says about it. The server built the key, so it can be trusted."""

    key: str
    scope: str
    tenant_id: str
    owner_id: str | None  # only private keys carry the owner
    document_id: str


_USER_ID_PATTERN = re.compile(r"[A-Za-z0-9-]{1,128}")


def parse_object_key(key: str) -> ObjectLocation:
    """Read scope, tenant, owner and document ID back out of a key built by build_object_key."""
    parts = key.split("/")
    if len(parts) == 3 and parts[0] == "company":
        scope, tenant_id, owner_id, filename = "company", parts[1], None, parts[2]
    elif len(parts) == 4 and parts[0] == "private":
        scope, tenant_id, owner_id, filename = "private", parts[1], parts[2], parts[3]
    else:
        raise ValueError("Unexpected object path")

    if not TENANT_ID_PATTERN.fullmatch(tenant_id):
        raise ValueError("Invalid tenant in object path")
    if owner_id is not None and not _USER_ID_PATTERN.fullmatch(owner_id):
        raise ValueError("Invalid owner in object path")

    document_id = filename.removesuffix(".pdf")
    try:
        is_uuid = filename.endswith(".pdf") and str(uuid.UUID(document_id)) == document_id
    except ValueError:
        is_uuid = False
    if not is_uuid:
        raise ValueError("Invalid document ID in object path")

    return ObjectLocation(key, scope, tenant_id, owner_id, document_id)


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
