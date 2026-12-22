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
        "page": 2,
        "score": 0.91,
        "excerpt": "Remote work is allowed three days a week.",
    }


def test_answer_question_skips_the_llm_when_nothing_is_retrieved(monkeypatch):
    monkeypatch.setattr(rag, "embed_text", lambda text: [0.0] * 512)
    monkeypatch.setattr(rag.vector_store, "search", lambda *args, **kwargs: [])

    def fail_if_called(*args, **kwargs):
        raise AssertionError("the LLM must not be called without context")

    monkeypatch.setattr(rag, "generate_stream", fail_if_called)

    result = rag.answer_question("anything", tenant_id="demo", user_id="u1")

    assert result == {"answer": rag.NO_MATCHES_ANSWER, "sources": []}


def test_answer_question_sends_retrieved_context_to_the_llm(monkeypatch):
    seen = {}
    monkeypatch.setattr(rag, "embed_text", lambda text: [0.0] * 512)
    monkeypatch.setattr(rag.vector_store, "search", lambda *args, **kwargs: CHUNKS)

    def fake_stream(messages, system_prompt, **kwargs):
        seen["user_message"] = messages[-1]["content"][0]["text"]
        seen["system_prompt"] = system_prompt
        yield from ["Three days ", "a week [1]."]

    monkeypatch.setattr(rag, "generate_stream", fake_stream)

    result = rag.answer_question("How often can I work remotely?", tenant_id="demo", user_id="u1")

    assert result["answer"] == "Three days a week [1]."
    assert len(result["sources"]) == 2
    assert "Remote work is allowed" in seen["user_message"]
    assert seen["system_prompt"] == rag.SYSTEM_PROMPT


# --- follow-up questions ---------------------------------------------------------


def test_history_is_trimmed_to_alternating_turns_that_start_with_the_user():
    history = [
        {"role": "assistant", "content": "Hello!"},  # can't start with the assistant
        {"role": "user", "content": "What is DeepSeek-R1?"},
        {"role": "user", "content": "What is GPT-3?"},  # two user turns: keep the later
        {"role": "assistant", "content": "A language model [1]."},
        {"role": "user", "content": "   "},  # empty
    ]

    assert rag.recent_history(history) == [
        {"role": "user", "content": "What is GPT-3?"},
        {"role": "assistant", "content": "A language model [1]."},
    ]


def test_history_ends_with_the_assistant_so_the_new_question_comes_next():
    history = [
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b"},
        {"role": "user", "content": "c"},  # unanswered (stopped): dropped
    ]

    assert [t["content"] for t in rag.recent_history(history)] == ["a", "b"]


def test_a_follow_up_is_searched_together_with_the_previous_question():
    history = [
        {"role": "user", "content": "What is DeepSeek-R1?"},
        {"role": "assistant", "content": "A reasoning model."},
    ]

    assert rag.retrieval_query("What are its limitations?", history) == (
        "What is DeepSeek-R1?\nWhat are its limitations?"
    )
    assert rag.retrieval_query("Hi", []) == "Hi"


def test_prepare_sends_earlier_turns_before_the_new_question(monkeypatch):
    searched = {}
    monkeypatch.setattr(rag, "embed_text", lambda text: searched.setdefault("q", text) and [0.0])
    monkeypatch.setattr(rag.vector_store, "search", lambda *args, **kwargs: CHUNKS)
    monkeypatch.setattr(rag, "rewrite_question", rag.retrieval_query)  # no model call
    history = [
        {"role": "user", "content": "What is the remote policy?"},
        {"role": "assistant", "content": "Three days [1]."},
    ]

    messages, sources = rag.prepare("And vacation?", "demo", "u1", history)

    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert messages[1]["content"][0]["text"] == "Three days [1]."
    assert "And vacation?" in messages[2]["content"][0]["text"]
    assert searched["q"] == "What is the remote policy?\nAnd vacation?"


def test_excerpts_are_short_and_end_on_a_word():
    text = "word " * 200

    short = rag.excerpt(text)

    assert len(short) <= rag.EXCERPT_CHARS + 1
    assert short.endswith("word…")


# --- query rewriting and titles ----------------------------------------------------------

HISTORY = [
    {"role": "user", "content": "What is multi-head attention?"},
    {"role": "assistant", "content": "It runs several attention heads in parallel [1]."},
]


def test_a_first_question_is_searched_as_is_without_a_model_call(monkeypatch):
    def no_call(*args, **kwargs):
        raise AssertionError("no rewrite needed")

    monkeypatch.setattr(rag, "generate", no_call)

    assert rag.rewrite_question("What is attention?", []) == "What is attention?"


def test_a_follow_up_is_rewritten_with_the_conversation(monkeypatch):
    sent = {}

    def fake_generate(user_message, **kwargs):
        sent["prompt"] = user_message
        return "  Why does multi-head attention\n use 8 heads?  "

    monkeypatch.setattr(rag, "generate", fake_generate)

    assert rag.rewrite_question("Why 8 of them?", HISTORY) == (
        "Why does multi-head attention use 8 heads?"
    )
    assert "What is multi-head attention?" in sent["prompt"]
    assert "Why 8 of them?" in sent["prompt"]


def test_if_rewriting_fails_the_previous_question_is_searched_too(monkeypatch):
    def down(*args, **kwargs):
        raise RuntimeError("Bedrock throttled")

    monkeypatch.setattr(rag, "generate", down)

    assert rag.rewrite_question("Why 8 of them?", HISTORY) == (
        "What is multi-head attention?\nWhy 8 of them?"
    )


def test_generated_titles_are_cleaned(monkeypatch):
    monkeypatch.setattr(
        rag, "generate", lambda *args, **kwargs: '"Multi-Head Attention Explained."'
    )

    assert rag.make_title("What is multi-head attention?") == "Multi-Head Attention Explained"


def test_without_a_model_the_title_is_the_question_cut_at_a_word(monkeypatch):
    def down(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(rag, "generate", down)
    question = "How does the transformer architecture handle very long input sequences in practice?"

    title = rag.make_title(question)

    assert title.endswith("…") and len(title) <= rag.FALLBACK_TITLE_CHARS + 1
    assert question.startswith(title[:-1])
