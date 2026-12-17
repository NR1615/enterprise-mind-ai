from app.api.routes import documents
from app.services import rag


def test_health(client):
    assert client.get("/health").json() == {"status": "healthy"}


def test_rag_chat_requires_a_token(client):
    response = client.post("/rag/chat", json={"message": "hi"})

    assert response.status_code == 401


def test_rag_chat_rejects_an_empty_message(client, as_user):
    response = client.post("/rag/chat", json={"message": ""})

    assert response.status_code == 422


def test_rag_chat_returns_answer_and_sources(client, as_user, monkeypatch):
    monkeypatch.setattr(
        rag,
        "answer_question",
        lambda question, tenant_id: {
            "answer": "Yes [1].",
            "sources": [
                {
                    "citation": "[1]",
                    "document_id": "doc-1",
                    "source": "policy.pdf",
                    "page": 1,
                    "score": 0.9,
                }
            ],
        },
    )

    response = client.post("/rag/chat", json={"message": "Can I work remotely?"})

    assert response.status_code == 200
    assert response.json()["answer"] == "Yes [1]."
    assert response.json()["sources"][0]["source"] == "policy.pdf"


def test_rag_chat_hides_internal_errors(client, as_user, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(rag, "answer_question", boom)

    response = client.post("/rag/chat", json={"message": "hi"})

    assert response.status_code == 502
    assert "secret" not in response.text


def upload_body(**overrides):
    body = {
        "filename": "report.pdf",
        "content_type": "application/pdf",
        "size_bytes": 1024,
        "scope": "private",
    }
    return {**body, **overrides}


def fake_presign(monkeypatch):
    monkeypatch.setattr(
        documents,
        "create_presigned_upload",
        lambda key: {"url": "https://s3.example", "fields": {"key": key}},
    )


def test_upload_rejects_non_pdf(client, as_user):
    response = client.post(
        "/api/documents/upload-url",
        json=upload_body(filename="evil.exe", content_type="application/octet-stream"),
    )

    assert response.status_code == 400


def test_only_admins_can_upload_company_documents(client, as_user):
    response = client.post("/api/documents/upload-url", json=upload_body(scope="company"))

    assert response.status_code == 403


def test_private_upload_key_is_built_from_the_user_id_not_the_filename(
    client, as_user, monkeypatch
):
    fake_presign(monkeypatch)

    response = client.post(
        "/api/documents/upload-url", json=upload_body(filename="../../company/hack.pdf")
    )

    data = response.json()
    assert response.status_code == 200
    assert data["object_key"] == f"private/user-123/{data['document_id']}.pdf"
    assert data["original_filename"] == "hack.pdf"


def test_admin_can_upload_company_documents(client, as_user, monkeypatch):
    as_user["groups"] = ["Admins"]
    fake_presign(monkeypatch)

    response = client.post("/api/documents/upload-url", json=upload_body(scope="company"))

    assert response.status_code == 200
    assert response.json()["object_key"].startswith("company/")


def test_unauthenticated_chat_endpoint_is_gone(client):
    # /chat used to call Bedrock with no authentication. It must not come back.
    assert client.post("/chat", json={"message": "hi"}).status_code == 404


def test_rag_chat_uses_the_token_tenant_and_ignores_one_in_the_body(client, as_user, monkeypatch):
    seen = {}

    def fake_answer(question, tenant_id):
        seen["tenant_id"] = tenant_id
        return {"answer": "ok", "sources": []}

    monkeypatch.setattr(rag, "answer_question", fake_answer)

    # The attack from the design discussion: ask for another company's data.
    client.post("/rag/chat", json={"message": "hi", "tenant_id": "globex"})

    assert seen["tenant_id"] == "acme"
