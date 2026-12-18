from app.services.vector_store import index_body

MAPPING = index_body(512)["mappings"]
FIELDS = MAPPING["properties"]


def test_unknown_fields_are_rejected_not_guessed():
    assert MAPPING["dynamic"] == "strict"


def test_access_control_fields_are_exact_match_keywords():
    # A `term` filter on a `text` field matches individual words, not the
    # whole value, so security filters must use keyword fields.
    for field in ("tenant_id", "scope", "owner_id", "document_id"):
        assert FIELDS[field]["type"] == "keyword", field


def test_embedding_supports_filtering_during_knn_search():
    embedding = FIELDS["embedding"]

    assert embedding["type"] == "knn_vector"
    assert embedding["dimension"] == 512
    assert embedding["method"]["engine"] == "faiss"


def test_index_has_knn_enabled():
    assert index_body(512)["settings"]["index"]["knn"] is True
