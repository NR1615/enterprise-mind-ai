"""Shared test setup.

Tests must never reach real AWS resources. Environment variables take
precedence over backend/.env, so these fake values are what Settings sees.
"""

import os

TEST_ENV = {
    "AWS_PROFILE": "",
    "AWS_REGION": "us-east-2",
    "COGNITO_USER_POOL_ID": "us-east-2_TESTPOOL",
    "COGNITO_APP_CLIENT_ID": "test-client-id",
    "S3_BUCKET": "test-bucket",
    "OPENSEARCH_ENDPOINT": "https://test.us-east-2.aoss.amazonaws.com",
}
os.environ.update(TEST_ENV)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.security import get_current_user  # noqa: E402
from app.main import app  # noqa: E402

get_settings.cache_clear()


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def as_user():
    """Replace Cognito validation with a fixed user. Returns that user so tests can change it."""
    user = {"user_id": "user-123", "username": "alice", "groups": [], "tenant_id": "acme"}
    app.dependency_overrides[get_current_user] = lambda: user
    return user
