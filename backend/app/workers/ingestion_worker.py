"""SQS worker that indexes uploaded PDFs, company-wide and private.

Flow: S3 upload -> EventBridge "Object Created" -> SQS -> this worker.
Run with: python -m app.workers.ingestion_worker

Who a document belongs to comes from its S3 key, which only the server can
choose (see app/services/storage.py), never from anything in the file.
"""

import json
import logging
from urllib.parse import unquote_plus

from botocore.exceptions import ClientError

from app.core.aws import s3, sqs
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.services.ingestion import PermanentIngestionError, ingest_document
from app.services.storage import (
    S3_MAX_OBJECT_BYTES,
    ObjectLocation,
    decode_filename,
    parse_object_key,
    set_ingestion_status,
)

logger = logging.getLogger(__name__)

PDF_MAGIC_BYTES = b"%PDF-"
MISSING_OBJECT_CODES = {"404", "NoSuchKey", "NotFound"}


def validate_s3_event(body: str, expected_bucket: str) -> tuple[str, str]:
    """Parse an EventBridge S3 event and return (bucket, key) if it may be ingested."""
    event = json.loads(body)

    if event.get("source") != "aws.s3" or event.get("detail-type") != "Object Created":
        raise ValueError("Unexpected event type")

    detail = event.get("detail", {})
    bucket = detail.get("bucket", {}).get("name")
    key = detail.get("object", {}).get("key")

    if bucket != expected_bucket:
        raise ValueError("Unexpected S3 bucket")
    if not isinstance(key, str):
        raise ValueError("Missing S3 object key")

    # S3 URL-encodes keys in events (spaces arrive as "+").
    key = unquote_plus(key)

    if not key.startswith(("company/", "private/")) or not key.lower().endswith(".pdf"):
        raise ValueError("Unexpected object path")

    return bucket, key


def inspect_document(bucket: str, key: str) -> dict:
    """Check size and PDF signature without downloading the file; return its S3 metadata."""
    try:
        head = s3().head_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in MISSING_OBJECT_CODES:
            raise ValueError("Object no longer exists") from exc
        raise  # anything else (throttling, network) is worth a retry

    if not (0 < head["ContentLength"] <= S3_MAX_OBJECT_BYTES):
        raise ValueError("Invalid PDF file size")

    # A first check only, not malware scanning.
    signature = s3().get_object(Bucket=bucket, Key=key, Range="bytes=0-4")["Body"].read()
    if signature != PDF_MAGIC_BYTES:
        raise ValueError("File is not a valid PDF candidate")

    return head.get("Metadata", {})


def read_upload_metadata(metadata: dict, location: ObjectLocation) -> tuple[str, str]:
    """Return (filename, uploaded_by) from the metadata the upload policy signed.

    boto3 returns metadata keys lowercased and without the "x-amz-meta-" prefix.
    """
    filename = metadata.get("original-filename")
    uploaded_by = metadata.get("uploaded-by")
    if not filename or not uploaded_by:
        raise ValueError("Upload metadata is missing")
    # The signed policy already guarantees this; checking again costs nothing.
    if location.scope == "private" and uploaded_by != location.owner_id:
        raise ValueError("Uploader does not match the private owner")
    return decode_filename(filename), uploaded_by


def process_message(message: dict, expected_bucket: str) -> dict:
    """Ingest one message. Raises PermanentIngestionError if retrying can never help."""
    try:
        bucket, key = validate_s3_event(message["Body"], expected_bucket)
        location = parse_object_key(key)
        metadata = inspect_document(bucket, key)
        filename, uploaded_by = read_upload_metadata(metadata, location)
    except ValueError as exc:  # includes malformed JSON
        raise PermanentIngestionError(str(exc)) from exc

    logger.info("Processing %s (%s, tenant %s)", key, location.scope, location.tenant_id)
    return ingest_document(location, filename, uploaded_by)


def event_key(message: dict, expected_bucket: str) -> str | None:
    """The object key a message is about, or None if the message isn't a valid event."""
    try:
        return validate_s3_event(message["Body"], expected_bucket)[1]
    except (ValueError, KeyError):
        return None


def record_status(key: str | None, status: str, detail: str) -> None:
    """Tag the object with the outcome, so the user can see it. Best effort only."""
    if key is None:
        return
    try:
        parse_object_key(key)
    except ValueError:
        return  # not one of our documents: nothing to show a user
    try:
        set_ingestion_status(key, status, detail)
    except Exception:
        # The document itself is fine; only its status badge will lag behind.
        logger.warning("Could not record ingestion status for %s", key, exc_info=True)


def handle_message(message: dict, queue_url: str, expected_bucket: str) -> str:
    """Process a message and decide its fate: "indexed", "dropped" or "retry"."""
    key = event_key(message, expected_bucket)
    try:
        result = process_message(message, expected_bucket)
    except PermanentIngestionError as exc:
        # A retry would fail the same way, five times, then sit in the DLQ.
        logger.warning("Dropping message that can never succeed: %s", exc)
        record_status(key, "failed", str(exc))
        outcome = "dropped"
    except Exception:
        # Temporary (throttling, network, OpenSearch). Leave the message: it
        # becomes visible again after the visibility timeout, and after
        # maxReceiveCount attempts SQS moves it to the dead-letter queue.
        logger.exception("Ingestion failed; message kept for retry")
        return "retry"
    else:
        logger.info("Ingestion result: %s", result)
        record_status(key, "ready", f"{result['chunks_indexed']} chunks")
        outcome = "indexed"

    # Delete only after success or a permanent failure. If the worker crashes
    # before this line, SQS delivers the message again.
    sqs().delete_message(QueueUrl=queue_url, ReceiptHandle=message["ReceiptHandle"])
    return outcome


def main() -> None:
    setup_logging()
    settings = get_settings()
    queue_url = sqs().get_queue_url(QueueName=settings.sqs_queue_name)["QueueUrl"]
    logger.info(
        "Ingestion worker listening on %s, indexing into %s",
        settings.sqs_queue_name,
        settings.opensearch_index,
    )

    while True:
        response = sqs().receive_message(
            QueueUrl=queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=20,  # long polling: fewer empty, billable receives
            VisibilityTimeout=300,
        )
        for message in response.get("Messages", []):
            handle_message(message, queue_url, settings.s3_bucket)


if __name__ == "__main__":
    main()
