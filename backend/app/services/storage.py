"""S3 document storage.

Object key layout (built by the server, never from user input):
    company/{tenant_id}/{document_id}.pdf
    private/{tenant_id}/{owner_id}/{document_id}.pdf

The presigned POST signs the exact key and metadata, so an uploader can't
choose another tenant's prefix or change who the file is attributed to.
That is what lets the ingestion worker trust the tenant and owner it reads
from the key.

Ingestion status lives on the object itself, as S3 object tags the worker
sets when it finishes: no tag yet means "processing". Tagging an object sends
an "Object Tags Added" event, not "Object Created", so it never re-triggers
ingestion.
"""

import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote

from botocore.exceptions import ClientError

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

STATUS_TAG = "ingestion-status"  # "ready" or "failed"; absent while processing
DETAIL_TAG = "ingestion-detail"  # e.g. "39 chunks", or why it failed
# S3 tag values allow letters, digits, spaces and _ . : / = + - @, up to 256 characters.
_TAG_UNSAFE = re.compile(r"[^\w .:/=+\-@]")
MAX_LISTED_DOCUMENTS = 200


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


USER_ID_PATTERN = re.compile(r"[A-Za-z0-9-]{1,128}")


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
    if owner_id is not None and not USER_ID_PATTERN.fullmatch(owner_id):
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


def set_ingestion_status(object_key: str, status: str, detail: str) -> None:
    """Record the worker's outcome on the object. Replaces any earlier status."""
    tags = [
        {"Key": STATUS_TAG, "Value": status},
        {"Key": DETAIL_TAG, "Value": _TAG_UNSAFE.sub("", detail)[:256]},
    ]
    s3().put_object_tagging(
        Bucket=get_settings().s3_bucket, Key=object_key, Tagging={"TagSet": tags}
    )


def delete_document(object_key: str) -> bool:
    """Delete one uploaded file. Returns False if it wasn't there.

    The bucket keeps versions, so this adds a delete marker: the file vanishes
    for the app at once, and the old version is removed by the bucket's
    lifecycle rule for noncurrent versions (or can be restored before then).
    """
    bucket = get_settings().s3_bucket
    try:
        s3().head_object(Bucket=bucket, Key=object_key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise
    s3().delete_object(Bucket=bucket, Key=object_key)
    return True


def chunk_count(object_key: str) -> int | None:
    """How many chunks the worker indexed for this file, from its status tag, if known."""
    tag_set = s3().get_object_tagging(Bucket=get_settings().s3_bucket, Key=object_key)["TagSet"]
    detail = {tag["Key"]: tag["Value"] for tag in tag_set}.get(DETAIL_TAG, "")
    match = re.fullmatch(r"(\d+) chunks", detail)
    return int(match.group(1)) if match else None


def object_exists(object_key: str) -> bool:
    try:
        s3().head_object(Bucket=get_settings().s3_bucket, Key=object_key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise
    return True


def document_prefixes(tenant_id: str, user_id: str) -> list[str]:
    """The only two folders a user may list: their company's and their own private one.

    The IDs come from the signed token, but they become S3 prefixes, so they are
    checked again: an empty or odd value must never widen the listing.
    """
    if not TENANT_ID_PATTERN.fullmatch(tenant_id or ""):
        raise ValueError("A valid tenant ID is required")
    if not USER_ID_PATTERN.fullmatch(user_id or ""):
        raise ValueError("A valid user ID is required")
    return [f"company/{tenant_id}/", f"private/{tenant_id}/{user_id}/"]


def _describe(obj: dict) -> dict | None:
    """Combine an object's key, metadata and tags into one document summary."""
    try:
        location = parse_object_key(obj["Key"])
    except ValueError:
        return None  # not a document this app wrote

    bucket = get_settings().s3_bucket
    try:
        head = s3().head_object(Bucket=bucket, Key=obj["Key"])
        tag_set = s3().get_object_tagging(Bucket=bucket, Key=obj["Key"])["TagSet"]
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
            return None  # deleted between listing and reading it
        raise

    tags = {tag["Key"]: tag["Value"] for tag in tag_set}
    status = tags.get(STATUS_TAG)
    filename = head.get("Metadata", {}).get("original-filename")
    return {
        "document_id": location.document_id,
        "filename": decode_filename(filename) if filename else f"{location.document_id}.pdf",
        "scope": location.scope,
        "size_bytes": obj["Size"],
        "uploaded_at": obj["LastModified"],
        "status": status if status in {"ready", "failed"} else "processing",
        "detail": tags.get(DETAIL_TAG),
    }


def list_documents(tenant_id: str, user_id: str) -> list[dict]:
    """The user's company documents and their own private ones, newest first."""
    client = s3()  # create the shared client once, before the threads use it
    objects: list[dict] = []
    for prefix in document_prefixes(tenant_id, user_id):
        pages = client.get_paginator("list_objects_v2").paginate(
            Bucket=get_settings().s3_bucket, Prefix=prefix
        )
        for page in pages:
            objects.extend(page.get("Contents", []))

    objects.sort(key=lambda obj: obj["LastModified"], reverse=True)
    objects = objects[:MAX_LISTED_DOCUMENTS]

    # Two small S3 calls per document (metadata and tags), run side by side.
    with ThreadPoolExecutor(max_workers=8) as pool:
        documents = list(pool.map(_describe, objects))
    return [doc for doc in documents if doc is not None]
