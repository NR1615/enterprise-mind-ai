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


# --- deleting ---------------------------------------------------------------------


@pytest.fixture
def deletions(monkeypatch):
    """Record what a delete touches, with every document present by default."""
    record = {"chunks": [], "files": [], "present": True}
    monkeypatch.setattr(documents_route, "object_exists", lambda key: record["present"])
    monkeypatch.setattr(documents_route, "chunk_count", lambda key: 39)
    record["extracted"] = []
    monkeypatch.setattr(
        documents_route, "delete_extracted", lambda *ids: record["extracted"].append(ids)
    )
    monkeypatch.setattr(
        documents_route,
        "delete_document_chunks",
        lambda tenant_id, document_id, known_count: (
            record["chunks"].append((tenant_id, document_id, known_count)) or known_count
        ),
    )
    monkeypatch.setattr(
        documents_route, "delete_document", lambda key: record["files"].append(key) or True
    )
    return record


def test_a_user_deletes_from_their_own_vault(client, as_user, deletions):
    response = client.delete(f"/api/documents/private/{DOC_A}")

    assert response.status_code == 204
    assert deletions["chunks"] == [("acme", DOC_A, 39)]  # deleted by ID, count from the tag
    assert deletions["files"] == [f"private/acme/user-123/{DOC_A}.pdf"]  # only their own folder
    assert deletions["extracted"] == [("acme", "user-123", DOC_A)]  # its saved text goes too


def test_only_admins_delete_company_documents(client, as_user, deletions):
    assert client.delete(f"/api/documents/company/{DOC_A}").status_code == 403
    assert deletions["chunks"] == [] and deletions["files"] == []

    as_user["groups"] = ["admins"]
    assert client.delete(f"/api/documents/company/{DOC_A}").status_code == 204
    assert deletions["files"] == [f"company/acme/{DOC_A}.pdf"]


def test_deleting_a_missing_document_is_a_404(client, as_user, deletions):
    deletions["present"] = False

    assert client.delete(f"/api/documents/private/{DOC_A}").status_code == 404
    assert deletions["chunks"] == []


def test_malformed_vaults_and_ids_are_rejected(client, as_user, deletions):
    assert client.delete(f"/api/documents/shared/{DOC_A}").status_code == 422
    assert client.delete("/api/documents/private/..%2F..%2Fsecret").status_code in {404, 422}
    assert deletions["files"] == []


class ChunkIndex:
    """Enough of OpenSearch for delete_document_chunks: search by IDs, then bulk delete."""

    def __init__(self, ids):
        self.ids = list(ids)
        self.searches = []

    def search(self, index, body):
        self.searches.append(body["query"])
        return {"hits": {"hits": [{"_id": i} for i in self.ids[: body["size"]]]}}


def test_chunk_deletion_filters_by_tenant_and_repeats_until_empty(monkeypatch):
    from app.services import vector_store

    fake = ChunkIndex([f"{DOC_A}_{i}" for i in range(3)])
    monkeypatch.setattr(vector_store, "get_client", lambda: fake)

    def fake_bulk(client, actions, raise_on_error):
        gone = [a["_id"] for a in actions]
        fake.ids = [i for i in fake.ids if i not in gone]
        return len(gone), []

    monkeypatch.setattr(vector_store.helpers, "bulk", fake_bulk)

    assert vector_store.delete_document_chunks("acme", DOC_A) == 3
    assert fake.ids == []
    filters = fake.searches[0]["bool"]["filter"]
    assert {"term": {"tenant_id": "acme"}} in filters
    assert {"term": {"document_id": DOC_A}} in filters


def test_chunks_are_deleted_by_id_even_before_search_can_see_them(monkeypatch):
    # Serverless: freshly written chunks aren't searchable for a few seconds.
    from app.services import vector_store

    fake = ChunkIndex([])  # the search sees nothing yet
    monkeypatch.setattr(vector_store, "get_client", lambda: fake)
    deleted_ids = []

    def fake_bulk(client, actions, raise_on_error):
        deleted_ids.extend(a["_id"] for a in actions)
        return len(actions), []

    monkeypatch.setattr(vector_store.helpers, "bulk", fake_bulk)

    assert vector_store.delete_document_chunks("acme", DOC_A, known_count=3) == 3
    assert deleted_ids == [f"{DOC_A}_0", f"{DOC_A}_1", f"{DOC_A}_2"]


def test_the_chunk_count_is_read_from_the_status_tag(monkeypatch):
    class TaggedS3:
        def __init__(self, detail):
            self.detail = detail

        def get_object_tagging(self, Bucket, Key):  # noqa: N803
            return {"TagSet": [{"Key": "ingestion-detail", "Value": self.detail}]}

    monkeypatch.setattr(storage, "s3", lambda: TaggedS3("39 chunks"))
    assert storage.chunk_count("k") == 39
    monkeypatch.setattr(storage, "s3", lambda: TaggedS3("No text could be extracted"))
    assert storage.chunk_count("k") is None
