"""Personal files attached to a chat: keyword ranking, ownership, and the chat flow."""

import json
import uuid

import pytest

from app.api.routes import chat as chat_route
from app.services import attachments, ingestion, rag, vector_store
from app.services.storage import parse_object_key
from app.services.vector_store import RetrievedChunk

ME = ("acme", "user-123")  # the as_user fixture
DOC = str(uuid.uuid4())


# --- BM25 ------------------------------------------------------------------------------


def test_a_passage_with_the_rare_query_word_ranks_first():
    passages = [
        "The model is trained on a large dataset of text.",
        "Multi-head attention runs several attention heads in parallel.",
        "The model and the dataset are described in the appendix.",
    ]

    scores = attachments.bm25_scores("why multi-head attention?", passages)

    assert scores.index(max(scores)) == 1
    assert scores[0] == 0 and scores[2] == 0  # no query word at all


def test_stopwords_alone_match_nothing():
    assert attachments.bm25_scores("what is the", ["the cat is here"]) == [0.0]


def test_repeating_a_word_helps_with_diminishing_returns():
    once, twice, ten = attachments.bm25_scores(
        "lease", ["lease deposit rent", "lease lease deposit", " ".join(["lease"] * 10)]
    )
    assert once < twice < ten
    assert ten - twice < (twice - once) * 8  # far less than linear


# --- retrieval from attached files --------------------------------------------------------


def test_attached_passages_come_only_from_the_callers_own_files(monkeypatch):
    asked = []

    def fake_load(tenant_id, owner_id, document_id):
        asked.append((tenant_id, owner_id, document_id))
        if document_id == "gone":
            return None  # deleted after it was attached
        return {
            "filename": f"{document_id}.pdf",
            "passages": [
                {"page": 1, "text": "The security deposit is two months of rent."},
                {"page": 2, "text": "Pets are allowed with written approval."},
            ],
        }

    monkeypatch.setattr(attachments, "load_extracted", fake_load)

    found = attachments.retrieve_attached("How big is the deposit?", *ME, ["lease", "gone"])

    assert asked == [(*ME, "lease"), (*ME, "gone")]  # the token's user, never another
    assert [(c.source, c.page) for c in found] == [("lease.pdf", 1)]


# --- the worker: personal files are never embedded -------------------------------------


def test_a_private_upload_is_extracted_not_embedded(monkeypatch):
    key = f"private/acme/user-123/{DOC}.pdf"
    monkeypatch.setattr(ingestion, "download_document", lambda k, dest: dest)
    monkeypatch.setattr(
        ingestion, "extract_and_chunk", lambda path: [{"text": "Rent is due monthly.", "page": 1}]
    )
    monkeypatch.setattr(ingestion, "object_exists", lambda k: True)
    saved = []
    monkeypatch.setattr(
        attachments,
        "save_extracted",
        lambda loc, name, chunks: saved.append((loc.key, name, chunks)),
    )

    def must_not_run(*args, **kwargs):
        raise AssertionError("personal files must not be embedded or indexed")

    monkeypatch.setattr(ingestion, "embed_many", must_not_run)
    monkeypatch.setattr(vector_store, "bulk_index", must_not_run)

    result = ingestion.ingest_document(parse_object_key(key), "lease.pdf", "user-123")

    assert saved[0][:2] == (key, "lease.pdf")
    assert result["status"] == "extracted"


def test_extracted_text_lives_outside_the_ingestion_prefixes():
    # Writing it must not trigger another ingestion: the rule matches company/ and private/.
    key = attachments.extracted_key("acme", "user-123", DOC)
    assert key.startswith("extracted/")
    assert not key.startswith(("company/", "private/"))


# --- the chat flow -------------------------------------------------------------------------


@pytest.fixture
def files(monkeypatch):
    """Which of the caller's files exist: {doc_id: "ready" | "processing"}."""
    state: dict[str, str] = {}

    def exists(key):
        doc = key.rsplit("/", 1)[-1].split(".")[0]
        if key.startswith("extracted/acme/user-123/"):
            return state.get(doc) == "ready"
        if key.startswith("private/acme/user-123/"):
            return doc in state
        return False

    monkeypatch.setattr(chat_route, "object_exists", exists)
    return state


def fake_prepare(monkeypatch):
    seen = []

    def prepare(question, tenant_id, user_id, history, **kwargs):
        seen.append(kwargs)
        return ["m"], []

    monkeypatch.setattr(rag, "prepare", prepare)
    monkeypatch.setattr(rag, "stream_answer", lambda messages: iter(["ok"]))
    return seen


def events(response) -> list[dict]:
    return [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]


def test_attachments_are_kept_for_the_whole_chat(client, as_user, chat_store, files, monkeypatch):
    seen = fake_prepare(monkeypatch)
    files[DOC] = "ready"

    first = events(
        client.post("/rag/chat/stream", json={"message": "Summarize", "attachments": [DOC]})
    )
    cid = first[0]["conversation_id"]
    assert first[0]["attachments"] == [DOC]

    client.post("/rag/chat/stream", json={"message": "And the deposit?", "conversation_id": cid})
    client.post(
        "/rag/chat/stream",
        json={"message": "Now without it", "conversation_id": cid, "attachments": []},
    )

    assert [s["attachment_ids"] for s in seen] == [[DOC], [DOC], None]
    assert client.get(f"/api/conversations/{cid}").json()["attachments"] == []


def test_attaching_a_file_that_isnt_yours_is_a_404_and_creates_nothing(
    client, as_user, chat_store, files, monkeypatch
):
    fake_prepare(monkeypatch)

    response = client.post("/rag/chat/stream", json={"message": "hi", "attachments": [DOC]})

    assert response.status_code == 404
    assert client.get("/api/conversations").json()["conversations"] == []


def test_attaching_a_file_still_processing_is_a_409(
    client, as_user, chat_store, files, monkeypatch
):
    fake_prepare(monkeypatch)
    files[DOC] = "processing"

    response = client.post("/rag/chat/stream", json={"message": "hi", "attachments": [DOC]})

    assert response.status_code == 409


def test_at_most_five_attachments(client, as_user, chat_store):
    ids = [str(uuid.uuid4()) for _ in range(6)]

    assert (
        client.post("/rag/chat/stream", json={"message": "hi", "attachments": ids}).status_code
        == 422
    )


# --- combining both kinds of source -------------------------------------------------------


def test_attached_passages_come_first_and_company_search_gets_less_room(monkeypatch):
    monkeypatch.setattr(rag, "rewrite_question", lambda q, h: q)
    monkeypatch.setattr(rag, "embed_text", lambda text: [0.0])
    attached = [RetrievedChunk("lease", "lease.pdf", 1, "deposit text", 3.2)]
    monkeypatch.setattr(attachments, "retrieve_attached", lambda *args, **kwargs: attached)
    company_calls = []

    def company_search(vector, **kwargs):
        company_calls.append(kwargs["top_k"])
        return [RetrievedChunk("pol", "policy.pdf", 4, "policy text", 0.8)]

    monkeypatch.setattr(vector_store, "search", company_search)

    _, sources = rag.prepare("deposit?", *ME, [], attachment_ids=["lease"])

    assert [s["source"] for s in sources] == ["lease.pdf", "policy.pdf"]
    assert [s["citation"] for s in sources] == ["[1]", "[2]"]
    assert company_calls == [2]
