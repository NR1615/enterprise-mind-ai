"""SQS worker that indexes company PDFs uploaded to S3.

Flow: S3 upload -> EventBridge "Object Created" -> SQS -> this worker.
Run with: python -m app.workers.ingestion_worker
"""

import json
import logging
from urllib.parse import unquote_plus

from app.core.aws import s3, sqs
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.services.ingestion import ingest_document
from app.services.storage import S3_MAX_OBJECT_BYTES

logger = logging.getLogger(__name__)

PDF_MAGIC_BYTES = b"%PDF-"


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

    if not key.startswith("company/") or not key.lower().endswith(".pdf"):
        raise ValueError("Unexpected object path")

    return bucket, key


def inspect_document(bucket: str, key: str) -> int:
    """Check the size and PDF signature without downloading the whole file."""
    size = s3().head_object(Bucket=bucket, Key=key)["ContentLength"]
    if not (0 < size <= S3_MAX_OBJECT_BYTES):
        raise ValueError("Invalid PDF file size")

    # A first check only, not malware scanning.
    signature = s3().get_object(Bucket=bucket, Key=key, Range="bytes=0-4")["Body"].read()
    if signature != PDF_MAGIC_BYTES:
        raise ValueError("File is not a valid PDF candidate")

    return size


def process_message(message: dict, queue_url: str, expected_bucket: str) -> None:
    bucket, key = validate_s3_event(message["Body"], expected_bucket)
    logger.info("Processing s3://%s/%s", bucket, key)

    size = inspect_document(bucket, key)
    logger.info("Validated PDF: %d bytes", size)

    # TODO(phase-1): take the tenant from the object metadata instead of "demo".
    result = ingest_document(s3_key=key, tenant_id="demo")
    logger.info("Ingestion result: %s", result)

    # Acknowledge only after every chunk is indexed. If the worker crashes
    # before this line, SQS delivers the message again.
    sqs().delete_message(QueueUrl=queue_url, ReceiptHandle=message["ReceiptHandle"])
    logger.info("SQS message acknowledged")


def main() -> None:
    setup_logging()
    settings = get_settings()
    queue_url = sqs().get_queue_url(QueueName=settings.sqs_queue_name)["QueueUrl"]
    logger.info("Ingestion worker listening on %s", settings.sqs_queue_name)

    while True:
        response = sqs().receive_message(
            QueueUrl=queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=20,  # long polling: fewer empty, billable receives
            VisibilityTimeout=300,
        )
        for message in response.get("Messages", []):
            try:
                process_message(message, queue_url, settings.s3_bucket)
            except Exception:
                # TODO(phase-1): delete messages that fail validation, since a
                # retry can never succeed; leave only transient failures for retry.
                logger.exception("Ingestion failed; message kept for retry or DLQ")


if __name__ == "__main__":
    main()
