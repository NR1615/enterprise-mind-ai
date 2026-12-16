"""Cognito JWT validation as FastAPI dependencies."""

import logging
import re
import ssl
from functools import lru_cache

import certifi
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient

from app.core.config import get_settings

logger = logging.getLogger(__name__)

bearer_scheme = HTTPBearer(auto_error=False)

TENANT_CLAIM = "tenant_id"
# Lowercase slug. The tenant ends up in OpenSearch filters and S3 keys, so its
# format is strict even though it comes from a signed token.
TENANT_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


@lru_cache(maxsize=1)
def get_jwks_client() -> PyJWKClient:
    jwks_url = f"{get_settings().cognito_issuer}/.well-known/jwks.json"
    return PyJWKClient(
        jwks_url,
        cache_jwk_set=True,
        lifespan=300,
        timeout=5,
        ssl_context=ssl.create_default_context(cafile=certifi.where()),
    )


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict:
    if credentials is None:
        raise _unauthorized("Authentication required")

    settings = get_settings()
    token = credentials.credentials

    try:
        signing_key = get_jwks_client().get_signing_key_from_jwt(token)
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=settings.cognito_issuer,
            options={
                "require": ["exp", "iat", "iss", "sub", "client_id", "token_use"],
                # Cognito access tokens carry client_id instead of aud.
                "verify_aud": False,
            },
            leeway=30,
        )

        # The API accepts access tokens only, never ID tokens.
        if payload.get("token_use") != "access":
            raise jwt.InvalidTokenError("Expected Cognito access token")

        if payload.get("client_id") != settings.cognito_app_client_id:
            raise jwt.InvalidTokenError("Invalid Cognito app client")

        groups = payload.get("cognito:groups", [])
        if not isinstance(groups, list):
            raise jwt.InvalidTokenError("Invalid Cognito group claims")

    except (jwt.PyJWTError, ValueError) as exc:
        logger.warning("Cognito JWT validation failed: %s: %s", type(exc).__name__, exc)
        raise _unauthorized("Invalid or expired access token") from exc

    return {
        "user_id": payload["sub"],
        "username": payload.get("username"),
        "groups": groups,
        # Added by the Pre Token Generation Lambda (infrastructure/cognito) and
        # signed by Cognito, so the user can't change it. None if unassigned.
        "tenant_id": payload.get(TENANT_CLAIM),
    }


def get_tenant_user(user: dict = Depends(get_current_user)) -> dict:
    """Like get_current_user, but the user must belong to a tenant.

    Fails closed: a valid token without a usable tenant gets 403, never a default.
    """
    tenant_id = user.get("tenant_id")

    if not isinstance(tenant_id, str) or not TENANT_ID_PATTERN.fullmatch(tenant_id):
        logger.warning("User %s has no valid tenant claim", user["user_id"])
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is not assigned to a company yet. Contact your administrator.",
        )

    return user


def is_admin(user: dict) -> bool:
    return "admins" in {str(group).lower() for group in user.get("groups", [])}


def require_admin(user: dict = Depends(get_tenant_user)) -> dict:
    if not is_admin(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return user
