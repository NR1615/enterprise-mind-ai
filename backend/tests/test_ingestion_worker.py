import json

import pytest

from app.services.ingestion import make_document_id
from app.workers.ingestion_worker import validate_s3_event

BUCKET = "test-bucket"


def s3_event(key: str, bucket: str = BUCKET, detail_type: str = "Object Created") -> str:
    return json.dumps(
        {
            "source": "aws.s3",
            "detail-type": detail_type,
            "detail": {"bucket": {"name": bucket}, "object": {"key": key}},
        }
    )


def test_accepts_company_pdf_and_decodes_the_key():
    bucket, key = validate_s3_event(s3_event("company/Q3+report.pdf"), BUCKET)

    assert bucket == BUCKET
    assert key == "company/Q3 report.pdf"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (s3_event("company/a.pdf", bucket="someone-elses-bucket"), "bucket"),
        (s3_event("private/user-1/a.pdf"), "path"),
        (s3_event("company/a.exe"), "path"),
        (s3_event("company/a.pdf", detail_type="Object Deleted"), "event type"),
    ],
)
def test_rejects_events_that_must_not_be_ingested(body, reason):
    with pytest.raises(ValueError, match=reason):
        validate_s3_event(body, BUCKET)


def test_document_id_is_deterministic_and_tenant_scoped():
    assert make_document_id("acme", "company/a.pdf") == make_document_id("acme", "company/a.pdf")
    assert make_document_id("acme", "company/a.pdf") != make_document_id("globex", "company/a.pdf")
