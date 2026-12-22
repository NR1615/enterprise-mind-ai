import json

import pytest
from botocore.exceptions import ClientError
from pypdf.errors import PdfReadError

from app.services import ingestion, vector_store
from app.services.ingestion import PermanentIngestionError, build_records
from app.services.storage import ObjectLocation, build_object_key, parse_object_key
from app.workers import ingestion_worker as worker
from app.workers.ingestion_worker import read_upload_metadata, validate_s3_event

BUCKET = "test-bucket"
DOC_ID = "019e2791-1082-4452-b434-dd5d8f2f4445"
PRIVATE_KEY = f"private/acme/alice/{DOC_ID}.pdf"
COMPANY_KEY = f"company/acme/{DOC_ID}.pdf"


def s3_event(key: str, bucket: str = BUCKET, detail_type: str = "Object Created") -> str:
    return json.dumps(
        {
            "source": "aws.s3",
            "detail-type": detail_type,
            "detail": {"bucket": {"name": bucket}, "object": {"key": key}},
        }
    )


# --- the event ---------------------------------------------------------------


@pytest.mark.parametrize("key", [COMPANY_KEY, PRIVATE_KEY])
def test_accepts_company_and_private_pdfs(key):
    assert validate_s3_event(s3_event(key), BUCKET) == (BUCKET, key)


def test_decodes_the_key_from_the_event():
    _, key = validate_s3_event(s3_event("company/acme/Q3+report.pdf"), BUCKET)
    assert key == "company/acme/Q3 report.pdf"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (s3_event(COMPANY_KEY, bucket="someone-elses-bucket"), "bucket"),
        (s3_event("other/a.pdf"), "path"),
        (s3_event("company/acme/a.exe"), "path"),
        (s3_event(COMPANY_KEY, detail_type="Object Deleted"), "event type"),
    ],
)
def test_rejects_events_that_must_not_be_ingested(body, reason):
    with pytest.raises(ValueError, match=reason):
        validate_s3_event(body, BUCKET)


# --- the key -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("scope", "owner"),
    [("company", None), ("private", "b19b1570-0061-70f7-8804-8c4fd035e0d3")],
)
def test_parse_reads_back_what_build_wrote(scope, owner):
    key = build_object_key(scope, "acme", owner or "uploader", DOC_ID)

    location = parse_object_key(key)

    assert (location.scope, location.tenant_id, location.owner_id, location.document_id) == (
        scope,
        "acme",
        owner,
        DOC_ID,
    )


@pytest.mark.parametrize(
    ("key", "reason"),
    [
        (f"company/{DOC_ID}.pdf", "path"),  # the old layout, without a tenant
        (f"private/acme/{DOC_ID}.pdf", "path"),  # private without an owner
        (f"company/acme/extra/{DOC_ID}.pdf", "path"),
        (f"company/Acme/{DOC_ID}.pdf", "tenant"),
        (f"private/acme/al ice/{DOC_ID}.pdf", "owner"),
        ("company/acme/not-a-uuid.pdf", "document ID"),
        (f"company/acme/{DOC_ID}.txt", "document ID"),
    ],
)
def test_parse_rejects_keys_the_server_never_builds(key, reason):
    with pytest.raises(ValueError, match=reason):
        parse_object_key(key)


# --- the metadata --------------------------------------------------------------


def test_metadata_gives_the_decoded_filename_and_uploader():
    location = parse_object_key(PRIVATE_KEY)
    metadata = {"original-filename": "r%C3%A9sum%C3%A9.pdf", "uploaded-by": "alice"}

    assert read_upload_metadata(metadata, location) == ("résumé.pdf", "alice")


@pytest.mark.parametrize(
    ("metadata", "reason"),
    [
        ({"uploaded-by": "alice"}, "missing"),
        ({"original-filename": "a.pdf"}, "missing"),
        ({"original-filename": "a.pdf", "uploaded-by": "mallory"}, "owner"),
    ],
)
def test_metadata_must_be_complete_and_match_the_private_owner(metadata, reason):
    with pytest.raises(ValueError, match=reason):
        read_upload_metadata(metadata, parse_object_key(PRIVATE_KEY))


# --- the records written to the index ------------------------------------------


def test_records_have_exactly_the_fields_of_the_strict_mapping():
    location = parse_object_key(COMPANY_KEY)
    chunks = [{"page": 1, "text": "a"}, {"page": 2, "text": "b"}]

    records = build_records(
        location, "Q3 report.pdf", "carol", chunks, [[0.1], [0.2]], "2026-12-20T00:00:00+00:00"
    )

    mapping_fields = set(vector_store.index_body(512)["mappings"]["properties"])
    assert [chunk_id for chunk_id, _ in records] == [f"{DOC_ID}_0", f"{DOC_ID}_1"]
    for _, record in records:
        assert set(record) == mapping_fields  # strict mode would reject anything else
    first = records[0][1]
    assert (first["scope"], first["owner_id"], first["filename"]) == (
        "company",
        "carol",
        "Q3 report.pdf",
    )


def test_private_records_are_owned_by_the_key_owner():
    [(_, record)] = build_records(
        parse_object_key(PRIVATE_KEY), "a.pdf", "alice", [{"page": 1, "text": "x"}], [[0.1]], "t"
    )
    assert (record["scope"], record["owner_id"], record["tenant_id"]) == (
        "private",
        "alice",
        "acme",
    )


@pytest.mark.parametrize(
    ("chunks", "error"), [([], "No text"), (PdfReadError("broken"), "Unreadable")]
)
def test_unusable_pdfs_are_permanent_failures(monkeypatch, tmp_path, chunks, error):
    def fake_extract(path):
        if isinstance(chunks, Exception):
            raise chunks
        return chunks

    monkeypatch.setattr(ingestion, "download_document", lambda key, dest: dest)
    monkeypatch.setattr(ingestion, "extract_and_chunk", fake_extract)

    with pytest.raises(PermanentIngestionError, match=error):
        ingestion.ingest_document(parse_object_key(COMPANY_KEY), "a.pdf", "carol")


def test_a_file_deleted_during_ingestion_leaves_no_chunks(monkeypatch):
    monkeypatch.setattr(ingestion, "download_document", lambda key, dest: dest)
    monkeypatch.setattr(
        ingestion,
        "extract_and_chunk",
        lambda path: [{"text": "a", "page": 1}, {"text": "b", "page": 1}],
    )
    monkeypatch.setattr(ingestion, "embed_many", lambda texts: [[0.0]] * len(texts))
    monkeypatch.setattr(vector_store, "bulk_index", lambda records: len(records))
    monkeypatch.setattr(ingestion, "object_exists", lambda key: False)  # the user deleted it
    removed = []
    monkeypatch.setattr(
        vector_store, "delete_chunks_by_id", lambda doc_id, count: removed.append((doc_id, count))
    )

    result = ingestion.ingest_document(parse_object_key(COMPANY_KEY), "a.pdf", "carol")

    assert removed == [(DOC_ID, 2)]
    assert result["status"] == "deleted" and result["chunks_indexed"] == 0


# --- what happens to the SQS message -------------------------------------------


class FakeSqs:
    def __init__(self):
        self.deleted = []

    def delete_message(self, QueueUrl, ReceiptHandle):  # noqa: N803 (boto3's argument names)
        self.deleted.append(ReceiptHandle)


@pytest.fixture
def fake_sqs(monkeypatch):
    fake = FakeSqs()
    fake.statuses = []  # (key, status, detail) the worker tagged
    monkeypatch.setattr(worker, "sqs", lambda: fake)
    monkeypatch.setattr(worker, "set_ingestion_status", lambda *args: fake.statuses.append(args))
    return fake


def message(key: str) -> dict:
    return {"Body": s3_event(key), "ReceiptHandle": "rh-1"}


def test_a_message_is_deleted_after_indexing(monkeypatch, fake_sqs):
    monkeypatch.setattr(
        worker,
        "inspect_document",
        lambda b, k: {"original-filename": "a.pdf", "uploaded-by": "carol"},
    )
    monkeypatch.setattr(worker, "ingest_document", lambda loc, f, u: {"chunks_indexed": 3})

    assert worker.handle_message(message(COMPANY_KEY), "q", BUCKET) == "indexed"
    assert fake_sqs.deleted == ["rh-1"]


def test_a_message_that_can_never_succeed_is_deleted_not_retried(fake_sqs):
    # The old key layout: no retry will ever give it a tenant.
    assert worker.handle_message(message(f"company/{DOC_ID}.pdf"), "q", BUCKET) == "dropped"
    assert fake_sqs.deleted == ["rh-1"]


def test_malformed_json_is_dropped(fake_sqs):
    assert (
        worker.handle_message({"Body": "not json", "ReceiptHandle": "rh-1"}, "q", BUCKET)
        == "dropped"
    )


def test_a_temporary_failure_keeps_the_message_for_retry(monkeypatch, fake_sqs):
    monkeypatch.setattr(
        worker,
        "inspect_document",
        lambda b, k: {"original-filename": "a.pdf", "uploaded-by": "carol"},
    )

    def throttled(*args):
        raise RuntimeError("ThrottlingException from Bedrock")

    monkeypatch.setattr(worker, "ingest_document", throttled)

    assert worker.handle_message(message(COMPANY_KEY), "q", BUCKET) == "retry"
    assert fake_sqs.deleted == []


def test_a_deleted_object_is_permanent_but_an_s3_outage_is_not(monkeypatch):
    class FakeS3:
        def __init__(self, code):
            self.code = code

        def head_object(self, **kwargs):
            raise ClientError({"Error": {"Code": self.code}}, "HeadObject")

    monkeypatch.setattr(worker, "s3", lambda: FakeS3("404"))
    with pytest.raises(ValueError, match="no longer exists"):
        worker.inspect_document(BUCKET, COMPANY_KEY)

    monkeypatch.setattr(worker, "s3", lambda: FakeS3("SlowDown"))
    with pytest.raises(ClientError):
        worker.inspect_document(BUCKET, COMPANY_KEY)


# --- the status the user sees -------------------------------------------------


def good_metadata(monkeypatch):
    monkeypatch.setattr(
        worker,
        "inspect_document",
        lambda b, k: {"original-filename": "a.pdf", "uploaded-by": "carol"},
    )


def test_an_indexed_document_is_tagged_ready(monkeypatch, fake_sqs):
    good_metadata(monkeypatch)
    monkeypatch.setattr(worker, "ingest_document", lambda loc, f, u: {"chunks_indexed": 3})

    worker.handle_message(message(COMPANY_KEY), "q", BUCKET)

    assert fake_sqs.statuses == [(COMPANY_KEY, "ready", "3 chunks")]


def test_a_permanent_failure_is_tagged_with_the_reason(monkeypatch, fake_sqs):
    def not_a_pdf(bucket, key):
        raise ValueError("File is not a valid PDF candidate")

    monkeypatch.setattr(worker, "inspect_document", not_a_pdf)

    assert worker.handle_message(message(PRIVATE_KEY), "q", BUCKET) == "dropped"
    assert fake_sqs.statuses == [(PRIVATE_KEY, "failed", "File is not a valid PDF candidate")]


def test_keys_that_are_not_our_documents_get_no_status(fake_sqs):
    worker.handle_message(message(f"company/{DOC_ID}.pdf"), "q", BUCKET)  # old layout
    worker.handle_message({"Body": "not json", "ReceiptHandle": "rh-2"}, "q", BUCKET)

    assert fake_sqs.statuses == []


def test_a_retry_leaves_the_status_at_processing(monkeypatch, fake_sqs):
    good_metadata(monkeypatch)

    def throttled(*args):
        raise RuntimeError("ThrottlingException")

    monkeypatch.setattr(worker, "ingest_document", throttled)

    worker.handle_message(message(COMPANY_KEY), "q", BUCKET)

    assert fake_sqs.statuses == []


def test_a_tagging_failure_does_not_block_the_message(monkeypatch, fake_sqs):
    good_metadata(monkeypatch)
    monkeypatch.setattr(worker, "ingest_document", lambda loc, f, u: {"chunks_indexed": 3})

    def tagging_down(*args):
        raise RuntimeError("S3 tagging unavailable")

    monkeypatch.setattr(worker, "set_ingestion_status", tagging_down)

    assert worker.handle_message(message(COMPANY_KEY), "q", BUCKET) == "indexed"
    assert fake_sqs.deleted == ["rh-1"]


def test_object_location_is_immutable():
    location = ObjectLocation(COMPANY_KEY, "company", "acme", None, DOC_ID)
    with pytest.raises(AttributeError):
        location.tenant_id = "globex"


def test_embed_many_keeps_the_input_order(monkeypatch):
    from app.services import embeddings

    monkeypatch.setattr(embeddings, "bedrock_runtime", lambda: None)
    monkeypatch.setattr(embeddings, "embed_text", lambda text: [float(len(text))])

    assert embeddings.embed_many(["a", "bbb", "cc"]) == [[1.0], [3.0], [2.0]]
