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


def test_embedding_is_a_512_dimension_hnsw_vector():
    embedding = FIELDS["embedding"]

    assert embedding["type"] == "knn_vector"
    assert embedding["dimension"] == 512
    assert embedding["method"]["name"] == "hnsw"


def test_engine_is_not_requested_because_serverless_rejects_it():
    # Found by running against the real service: Serverless answers 400
    # "Field parameter 'engine' is not supported". create_index checks the
    # engine Serverless chose instead.
    assert "engine" not in FIELDS["embedding"]["method"]


def test_index_has_knn_enabled():
    assert index_body(512)["settings"]["index"]["knn"] is True
