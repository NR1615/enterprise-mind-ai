"""The search query: who can read which chunk, and where the filter runs.

These tests don't call OpenSearch. `matches` below evaluates the small subset of
the query language the access filter uses (bool filter/should and term), so we
can check the filter's *meaning* on sample chunks, not just its JSON shape.
"""

import pytest

from app.services import vector_store
from app.services.vector_store import access_filter, knn_query


def matches(query: dict, doc: dict) -> bool:
    if "term" in query:
        ((field, value),) = query["term"].items()
        return doc.get(field) == value
    clause = query["bool"]
    if not all(matches(q, doc) for q in clause.get("filter", [])):
        return False
    should = clause.get("should", [])
    needed = clause.get("minimum_should_match", 0 if not should else 1)
    return sum(matches(q, doc) for q in should) >= needed


CHUNKS = {
    "acme shared doc": {"tenant_id": "acme", "scope": "company", "owner_id": "carol"},
    "alice's private doc": {"tenant_id": "acme", "scope": "private", "owner_id": "alice"},
    "bob's private doc": {"tenant_id": "acme", "scope": "private", "owner_id": "bob"},
    "globex shared doc": {"tenant_id": "globex", "scope": "company", "owner_id": "dave"},
    # Same user ID in another tenant: owner alone must never be enough.
    "alice at globex": {"tenant_id": "globex", "scope": "private", "owner_id": "alice"},
}


def visible_to(tenant_id: str, user_id: str) -> set[str]:
    f = access_filter(tenant_id, user_id)
    return {name for name, doc in CHUNKS.items() if matches(f, doc)}


def test_a_user_sees_shared_docs_and_only_their_own_private_ones():
    assert visible_to("acme", "alice") == {"acme shared doc", "alice's private doc"}
    assert visible_to("acme", "bob") == {"acme shared doc", "bob's private doc"}


def test_another_tenant_sees_nothing_from_acme():
    assert visible_to("globex", "dave") == {"globex shared doc"}


def test_owning_a_private_doc_in_another_tenant_does_not_leak_it():
    assert "alice at globex" not in visible_to("acme", "alice")


@pytest.mark.parametrize("tenant_id, user_id", [("", "alice"), ("acme", ""), (None, "alice")])
def test_missing_ids_are_refused_instead_of_searching_wider(tenant_id, user_id):
    with pytest.raises(ValueError):
        access_filter(tenant_id, user_id)


def test_the_filter_runs_inside_the_knn_search():
    query = knn_query([0.1] * 512, "acme", "alice", top_k=5)

    knn = query["query"]["knn"]["embedding"]
    assert knn["filter"] == access_filter("acme", "alice")
    assert knn["k"] == 5 and query["size"] == 5
    # No bool wrapper next to knn: that would be a filter applied after the search.
    assert set(query["query"]) == {"knn"}


def test_search_returns_filenames_as_the_citation_source(monkeypatch):
    sent = {}

    class FakeClient:
        def search(self, index, body):
            sent.update(index=index, body=body)
            hit = {"document_id": "d1", "filename": "Q3 report.pdf", "page": 4, "text": "..."}
            return {"hits": {"hits": [{"_source": hit, "_score": 0.8}]}}

    monkeypatch.setattr(vector_store, "get_client", lambda: FakeClient())

    [chunk] = vector_store.search([0.1] * 512, tenant_id="acme", user_id="alice", top_k=1)

    assert chunk.source == "Q3 report.pdf" and chunk.page == 4
    assert sent["body"]["query"]["knn"]["embedding"]["filter"] == access_filter("acme", "alice")
