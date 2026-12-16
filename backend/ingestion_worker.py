
import json
import os
from urllib.parse import unquote_plus
from document_ingestion_service import ingest_document
import boto3
from dotenv import load_dotenv

load_dotenv()

REGION = os.getenv("AWS_REGION", "us-east-2")
PROFILE = os.getenv("AWS_PROFILE")
QUEUE_NAME = os.getenv(
    "SQS_QUEUE_NAME",
    "enterprise-mind-ingestion-dev"
)

EXPECTED_BUCKET = os.environ["S3_BUCKET"]

session = boto3.Session(
    profile_name=PROFILE or None,
    region_name=REGION,
)

sqs = session.client("sqs")
s3 = session.client("s3")


def validate_s3_event(body: str):
    event = json.loads(body)

    if (
        event.get("source") != "aws.s3"
        or event.get("detail-type") != "Object Created"
    ):
        raise ValueError("Unexpected event type")

    detail = event.get("detail", {})
    bucket = detail.get("bucket", {}).get("name")
    key = detail.get("object", {}).get("key")

    if bucket != EXPECTED_BUCKET:
        raise ValueError("Unexpected S3 bucket")

    if not isinstance(key, str):
        raise ValueError("Missing S3 object key")

    key = unquote_plus(key)

    if (
        not key.startswith("company/")
        or not key.lower().endswith(".pdf")
    ):
        raise ValueError("Unexpected object path")

    return bucket, key


def inspect_document(bucket: str, key: str):
    # HEAD checks object existence without downloading it.
    result = s3.head_object(
        Bucket=bucket,
        Key=key
    )

    size = result["ContentLength"]

    if not (0 < size <= 10 * 1024 * 1024):
        raise ValueError("Invalid PDF file size")

    # Confirm the content begins with a PDF signature.
    # This is an initial check, not malware scanning.
    response = s3.get_object(
        Bucket=bucket,
        Key=key,
        Range="bytes=0-4"
    )

    signature = response["Body"].read()

    if signature != b"%PDF-":
        raise ValueError("File is not a valid PDF candidate")

    return size



def main():
    queue_url = sqs.get_queue_url(
        QueueName=QUEUE_NAME
    )["QueueUrl"]

    print("EnterpriseMind ingestion worker started.")
    print("Listening for company document uploads...")

    while True:
        response = sqs.receive_message(
            QueueUrl=queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=20,
            VisibilityTimeout=300,
        )

        for message in response.get("Messages", []):
            try:
                bucket, key = validate_s3_event(
                    message["Body"]
                )

                print(f"Processing: s3://{bucket}/{key}")

                size = inspect_document(bucket, key)
                print(f"Validated PDF: {size} bytes")

                result = ingest_document(
                    s3_key=key,
                    tenant_id="demo"
                )

                print("Ingestion result:", result)

                # Delete only after all chunks are indexed.
                sqs.delete_message(
                    QueueUrl=queue_url,
                    ReceiptHandle=message["ReceiptHandle"]
                )

                print("SQS message acknowledged.")

            except Exception as error:
                print(
                    "Ingestion failed:",
                    type(error).__name__,
                    str(error)
                )
                print(
                    "Message retained for retry or DLQ."
                )


if __name__ == "__main__":
    main()
