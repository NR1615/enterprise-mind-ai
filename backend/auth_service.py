
import os
from functools import lru_cache
import logging
import ssl
import certifi

from settings import load_environment

load_environment()

logger = logging.getLogger(__name__)

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient

REGION = os.environ.get("AWS_REGION", "us-east-1")
USER_POOL_ID = os.environ.get("COGNITO_USER_POOL_ID")
CLIENT_ID = os.environ.get("COGNITO_APP_CLIENT_ID")

ISSUER = (
    f"https://cognito-idp.{REGION}.amazonaws.com/"
    f"{USER_POOL_ID}"
)

JWKS_URL = f"{ISSUER}/.well-known/jwks.json"

bearer_scheme = HTTPBearer(auto_error=False)



@lru_cache(maxsize=1)
def get_jwks_client():
    ssl_context = ssl.create_default_context(
        cafile=certifi.where()
    )

    return PyJWKClient(
        JWKS_URL,
        cache_jwk_set=True,
        lifespan=300,
        timeout=5,
        ssl_context=ssl_context
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(
        bearer_scheme
    )
) -> dict:

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"}
        )

    token = credentials.credentials

    try:
        signing_key = get_jwks_client().get_signing_key_from_jwt(
            token
        )

        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=ISSUER,
            options={
                "require": [
                    "exp",
                    "iat",
                    "iss",
                    "sub",
                    "client_id",
                    "token_use"
                ],
                "verify_aud": False
            },
            leeway=30
        )

        # Cognito API access requires an access token,
        # not an ID token.
        if payload.get("token_use") != "access":
            raise jwt.InvalidTokenError(
                "Expected Cognito access token"
            )

        # Cognito access tokens identify the application
        # using client_id.
        if payload.get("client_id") != CLIENT_ID:
            raise jwt.InvalidTokenError(
                "Invalid Cognito app client"
            )

        groups = payload.get("cognito:groups", [])

        if not isinstance(groups, list):
            raise jwt.InvalidTokenError(
                "Invalid Cognito group claims"
            )

        return {
            "user_id": payload["sub"],
            "username": payload.get("username"),
            "groups": groups
        }

    
    except (jwt.PyJWTError, ValueError) as exc:
        logger.warning(
            "Cognito JWT validation failed: %s: %s",
            type(exc).__name__,
            str(exc)
        )

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"}
        )



def require_admin(
    user: dict = Depends(get_current_user)
) -> dict:

    groups = {str(group).lower() for group in user.get("groups", [])}

    if "admins" not in groups:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required"
        )

    return user
