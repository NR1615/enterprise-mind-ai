"""The streaming chat endpoint: event order, auth, and failures before and during the stream."""

import json

from app.services import rag

SOURCES = [
    {
        "citation": "[1]",
        "document_id": "d1",
        "source": "a.pdf",
        "page": 1,
        "score": 0.9,
        "excerpt": "x",
    }
]


def events(response) -> list[dict]:
    return [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]


def test_stream_needs_a_token(client):
    assert client.post("/rag/chat/stream", json={"message": "hi"}).status_code == 401


def test_stream_sends_sources_then_text_then_done(client, as_user, monkeypatch):
    seen = {}

    def fake_prepare(question, tenant_id, user_id, history):
        seen.update(tenant_id=tenant_id, user_id=user_id, history=history)
        return ["messages"], SOURCES

    monkeypatch.setattr(rag, "prepare", fake_prepare)
    monkeypatch.setattr(rag, "stream_answer", lambda messages: iter(["Hel", "lo [1]."]))

    response = client.post(
        "/rag/chat/stream",
        json={
            "message": "hi",
            "tenant_id": "globex",  # ignored: the token decides
            "history": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}],
        },
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert [e["type"] for e in events(response)] == ["sources", "delta", "delta", "done"]
    assert "".join(e["text"] for e in events(response) if e["type"] == "delta") == "Hello [1]."
    assert seen["tenant_id"] == "acme" and seen["user_id"] == "user-123"
    assert seen["history"][1] == {"role": "assistant", "content": "b"}


def test_a_retrieval_failure_is_a_normal_502(client, as_user, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(rag, "prepare", boom)

    response = client.post("/rag/chat/stream", json={"message": "hi"})

    assert response.status_code == 502
    assert "secret" not in response.text


def test_a_failure_mid_stream_ends_with_an_error_event(client, as_user, monkeypatch):
    monkeypatch.setattr(rag, "prepare", lambda *args, **kwargs: (["m"], SOURCES))

    def breaks_halfway(messages):
        yield "Partial"
        raise RuntimeError("secret Bedrock detail")

    monkeypatch.setattr(rag, "stream_answer", breaks_halfway)

    response = client.post("/rag/chat/stream", json={"message": "hi"})

    assert [e["type"] for e in events(response)] == ["sources", "delta", "error"]
    assert "secret" not in response.text


def test_history_is_limited(client, as_user):
    turns = [{"role": "user", "content": "x"}] * 21

    assert (
        client.post("/rag/chat/stream", json={"message": "hi", "history": turns}).status_code == 422
    )
