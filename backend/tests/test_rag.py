from app.services import rag
from app.services.vector_store import RetrievedChunk

CHUNKS = [
    RetrievedChunk("doc-1", "policy.pdf", 2, "Remote work is allowed three days a week.", 0.91),
    RetrievedChunk("doc-2", "handbook.pdf", 7, "Vacation is 15 days per year.", 0.74),
]


def test_build_prompt_numbers_each_chunk_as_a_citation():
    message, sources = rag.build_prompt("How often can I work remotely?", CHUNKS)

    assert "How often can I work remotely?" in message
    assert "[1]\nDocument: policy.pdf\nPage: 2" in message
    assert "[2]\nDocument: handbook.pdf\nPage: 7" in message
    assert [s["citation"] for s in sources] == ["[1]", "[2]"]
    assert sources[0] == {
        "citation": "[1]",
        "document_id": "doc-1",
        "source": "policy.pdf",
        "document": "policy.pdf",
        "page": 2,
        "score": 0.91,
    }


def test_answer_question_skips_the_llm_when_nothing_is_retrieved(monkeypatch):
    monkeypatch.setattr(rag, "embed_text", lambda text: [0.0] * 512)
    monkeypatch.setattr(rag.vector_store, "search", lambda *args, **kwargs: [])

    def fail_if_called(*args, **kwargs):
        raise AssertionError("the LLM must not be called without context")

    monkeypatch.setattr(rag, "generate", fail_if_called)

    result = rag.answer_question("anything", tenant_id="demo")

    assert result == {"answer": rag.NO_MATCHES_ANSWER, "sources": []}


def test_answer_question_sends_retrieved_context_to_the_llm(monkeypatch):
    seen = {}
    monkeypatch.setattr(rag, "embed_text", lambda text: [0.0] * 512)
    monkeypatch.setattr(rag.vector_store, "search", lambda *args, **kwargs: CHUNKS)

    def fake_generate(user_message, system_prompt, **kwargs):
        seen["user_message"] = user_message
        seen["system_prompt"] = system_prompt
        return "Three days a week [1]."

    monkeypatch.setattr(rag, "generate", fake_generate)

    result = rag.answer_question("How often can I work remotely?", tenant_id="demo")

    assert result["answer"] == "Three days a week [1]."
    assert len(result["sources"]) == 2
    assert "Remote work is allowed" in seen["user_message"]
    assert seen["system_prompt"] == rag.SYSTEM_PROMPT
