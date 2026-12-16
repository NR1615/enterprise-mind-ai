"""Cognito JWT validation, tested with real RS256 tokens signed by a test key."""

import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core import security
from app.core.config import get_settings

SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ATTACKER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def fake_jwks(monkeypatch):
    """Serve our test public key in place of Cognito's JWKS endpoint."""
    jwks = SimpleNamespace(
        get_signing_key_from_jwt=lambda token: SimpleNamespace(key=SIGNING_KEY.public_key())
    )
    monkeypatch.setattr(security, "get_jwks_client", lambda: jwks)


def make_token(key=SIGNING_KEY, **overrides) -> str:
    settings = get_settings()
    now = int(time.time())
    claims = {
        "sub": "user-123",
        "iss": settings.cognito_issuer,
        "client_id": settings.cognito_app_client_id,
        "token_use": "access",
        "username": "alice",
        "cognito:groups": ["employees"],
        "tenant_id": "acme",
        "iat": now,
        "exp": now + 3600,
        **overrides,
    }
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm="RS256")


def me(client, token: str):
    return client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})


def test_valid_token_returns_the_user_and_tenant(client):
    response = me(client, make_token())

    assert response.status_code == 200
    assert response.json() == {
        "user_id": "user-123",
        "username": "alice",
        "groups": ["employees"],
        "tenant_id": "acme",
    }


@pytest.mark.parametrize(
    ("description", "token"),
    [
        ("signed by another key", lambda: make_token(key=ATTACKER_KEY)),
        ("expired", lambda: make_token(exp=int(time.time()) - 3600)),
        ("ID token instead of access token", lambda: make_token(token_use="id")),
        ("issued for another app client", lambda: make_token(client_id="someone-else")),
        ("issued by another user pool", lambda: make_token(iss="https://evil.example")),
        ("missing the sub claim", lambda: make_token(sub=None)),
        ("not a JWT at all", lambda: "not-a-token"),
    ],
)
def test_rejects_invalid_tokens_with_401(client, description, token):
    assert me(client, token()).status_code == 401, description


def test_tampered_tenant_claim_is_rejected(client):
    # Swap the payload (tenant -> globex) but keep the original signature.
    header, _, signature = make_token().split(".")
    _, forged_payload, _ = make_token(tenant_id="globex").split(".")

    assert me(client, f"{header}.{forged_payload}.{signature}").status_code == 401


def test_user_without_tenant_can_see_profile_but_not_documents(client):
    token = make_token(tenant_id=None)

    assert me(client, token).json()["tenant_id"] is None

    response = client.post(
        "/rag/chat", json={"message": "hi"}, headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 403
    assert "not assigned to a company" in response.json()["detail"]


@pytest.mark.parametrize("bad_tenant", ["", "ACME", "acme corp", "../globex", "a" * 65, 42])
def test_malformed_tenant_claims_are_refused(client, bad_tenant):
    response = client.post(
        "/rag/chat",
        json={"message": "hi"},
        headers={"Authorization": f"Bearer {make_token(tenant_id=bad_tenant)}"},
    )

    assert response.status_code == 403
