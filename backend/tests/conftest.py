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


@pytest.fixture
def conversation_table(monkeypatch):
    """An in-memory DynamoDB table (moto) with the real table's key schema."""
    import boto3
    from moto import mock_aws

    from app.services import conversations

    monkeypatch.delenv("AWS_PROFILE", raising=False)  # boto3 would look for a profile named ""
    with mock_aws():
        table = boto3.resource(
            "dynamodb",
            region_name="us-east-2",
            aws_access_key_id="testing",
            aws_secret_access_key="testing",
        ).create_table(
            TableName="conversations-test",
            KeySchema=[
                {"AttributeName": "pk", "KeyType": "HASH"},
                {"AttributeName": "sk", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "pk", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        monkeypatch.setattr(conversations, "_table", lambda: table)
        yield table


@pytest.fixture
def chat_store(conversation_table, monkeypatch):
    """Saved conversations in memory, and titles without a model call."""
    from app.services import rag

    monkeypatch.setattr(rag, "make_title", lambda question: "Generated title")
    return conversation_table
