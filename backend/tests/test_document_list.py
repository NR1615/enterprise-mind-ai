"""The document library: which files a user may list, and what status each shows."""

from datetime import UTC, datetime

import pytest
from botocore.exceptions import ClientError

from app.api.routes import documents as documents_route
from app.services import storage

DOC_A = "019e2791-1082-4452-b434-dd5d8f2f4445"
DOC_B = "187c447f-5d14-421d-9c78-e82574c2a967"
DOC_GONE = "61da0528-5806-49e8-b89e-467ac8382d67"


# --- which folders can be listed ---------------------------------------------------


def test_a_user_lists_only_their_company_and_their_own_private_folder():
    assert storage.document_prefixes("acme", "user-123") == [
        "company/acme/",
        "private/acme/user-123/",
    ]


@pytest.mark.parametrize(
    ("tenant_id", "user_id"),
    [
        ("", "user-123"),  # "company//" would list nothing useful, "private//" worse
        ("acme", ""),  # "private/acme//" would match every user's folder prefix
        ("acme/../globex", "user-123"),
        ("acme", "user-123/../bob"),
    ],
)
def test_odd_ids_never_widen_the_listing(tenant_id, user_id):
    with pytest.raises(ValueError):
        storage.document_prefixes(tenant_id, user_id)


# --- the status tag ------------------------------------------------------------


class RecordingS3:
    def __init__(self):
        self.tagged = None

    def put_object_tagging(self, Bucket, Key, Tagging):  # noqa: N803 (boto3's names)
        self.tagged = (Key, {t["Key"]: t["Value"] for t in Tagging["TagSet"]})


def test_the_status_detail_is_cleaned_to_what_s3_tags_allow(monkeypatch):
    fake = RecordingS3()
    monkeypatch.setattr(storage, "s3", lambda: fake)

    storage.set_ingestion_status(
        "company/acme/x.pdf", "failed", "Bad PDF: 'quote' & <b>!" + "x" * 300
    )

    key, tags = fake.tagged
    assert key == "company/acme/x.pdf"
    assert tags["ingestion-status"] == "failed"
    assert tags["ingestion-detail"].startswith("Bad PDF: quote  b")
    assert len(tags["ingestion-detail"]) == 256


# --- listing -------------------------------------------------------------------


class FakeS3:
    """Two company files (one untagged, one deleted mid-listing), one private, one stray key."""

    def __init__(self):
        self.listed_prefixes = []
        self.objects = {
            "company/acme/": [
                self._obj(f"company/acme/{DOC_A}.pdf", day=1),
                self._obj(f"company/acme/{DOC_GONE}.pdf", day=2),
                self._obj("company/acme/notes.txt", day=3),  # not ours
            ],
            "private/acme/user-123/": [self._obj(f"private/acme/user-123/{DOC_B}.pdf", day=4)],
        }
        self.tags = {
            f"private/acme/user-123/{DOC_B}.pdf": {
                "ingestion-status": "ready",
                "ingestion-detail": "39 chunks",
            }
        }

    @staticmethod
    def _obj(key, day):
        return {"Key": key, "Size": 100, "LastModified": datetime(2026, 12, day, tzinfo=UTC)}

    def get_paginator(self, name):
        fake = self

        class Paginator:
            def paginate(self, Bucket, Prefix):  # noqa: N803
                fake.listed_prefixes.append(Prefix)
                return [{"Contents": fake.objects.get(Prefix, [])}]

        return Paginator()

    def head_object(self, Bucket, Key):  # noqa: N803
        if DOC_GONE in Key:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {"Metadata": {"original-filename": "Q3%20report.pdf"}}

    def get_object_tagging(self, Bucket, Key):  # noqa: N803
        return {"TagSet": [{"Key": k, "Value": v} for k, v in self.tags.get(Key, {}).items()]}


def test_listing_combines_both_folders_newest_first(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(storage, "s3", lambda: fake)

    docs = storage.list_documents("acme", "user-123")

    assert fake.listed_prefixes == ["company/acme/", "private/acme/user-123/"]
    assert [(d["document_id"], d["scope"], d["status"]) for d in docs] == [
        (DOC_B, "private", "ready"),  # newest
        (DOC_A, "company", "processing"),  # no tag yet
    ]
    assert docs[0]["detail"] == "39 chunks"
    assert docs[1]["filename"] == "Q3 report.pdf"  # decoded from the metadata


# --- the endpoint ---------------------------------------------------------------


def test_the_endpoint_needs_a_token(client):
    assert client.get("/api/documents").status_code == 401


def test_the_endpoint_lists_for_the_token_user(client, as_user, monkeypatch):
    calls = []

    def fake_list(tenant_id, user_id):
        calls.append((tenant_id, user_id))
        return [
            {
                "document_id": DOC_A,
                "filename": "a.pdf",
                "scope": "company",
                "size_bytes": 100,
                "uploaded_at": datetime(2026, 12, 1, tzinfo=UTC),
                "status": "processing",
                "detail": None,
            }
        ]

    monkeypatch.setattr(documents_route, "list_documents", fake_list)

    response = client.get("/api/documents")

    assert response.status_code == 200
    assert calls == [("acme", "user-123")]
    assert response.json()["documents"][0]["status"] == "processing"


def test_a_user_without_a_company_cannot_list(client, as_user):
    as_user["tenant_id"] = None

    assert client.get("/api/documents").status_code == 403


def test_listing_errors_are_hidden(client, as_user, monkeypatch):
    def boom(*args):
        raise RuntimeError("secret bucket detail")

    monkeypatch.setattr(documents_route, "list_documents", boom)

    response = client.get("/api/documents")

    assert response.status_code == 502
    assert "secret" not in response.text
