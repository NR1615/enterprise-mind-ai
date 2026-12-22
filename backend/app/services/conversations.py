"""Saved conversations in DynamoDB.

One table holds two kinds of item, all under the user's own partition key:

    pk = USER#{tenant_id}#{user_id}
    sk = CONV#{conversation_id}                        one per conversation: title, timestamps
    sk = MSG#{conversation_id}#{created_at}#{suffix}   one per message

Why this shape:
- Every request starts from the caller's pk, built from their signed token.
  A conversation ID that belongs to someone else is simply not found: there is
  no code path that reads another user's partition.
- "List my conversations" is one Query: pk, sk begins_with "CONV#".
- "Open a conversation" is one Query: pk, sk begins_with "MSG#{id}#". ISO
  timestamps sort as text, so messages come back in the order they were written.

The sidebar sorts conversations by updated_at in Python. That is fine for
hundreds per user; with thousands you would add an index on updated_at.
"""

import json
import uuid
from datetime import UTC, datetime

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from app.core.aws import dynamodb
from app.core.config import get_settings
from app.core.security import TENANT_ID_PATTERN
from app.services.storage import USER_ID_PATTERN

TITLE_MAX_CHARS = 80


def _table():
    return dynamodb().Table(get_settings().conversations_table)


def owner_key(tenant_id: str, user_id: str) -> str:
    """The partition key for a user. Odd IDs are refused, never turned into a key."""
    if not TENANT_ID_PATTERN.fullmatch(tenant_id or ""):
        raise ValueError("A valid tenant ID is required")
    if not USER_ID_PATTERN.fullmatch(user_id or ""):
        raise ValueError("A valid user ID is required")
    return f"USER#{tenant_id}#{user_id}"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _summary(item: dict) -> dict:
    return {
        "id": item["sk"].removeprefix("CONV#"),
        "title": item["title"],
        "created_at": item["created_at"],
        "updated_at": item["updated_at"],
        # IDs of personal files attached to this chat (stored on the conversation item).
        "attachments": list(item.get("attachments", [])),
    }


def _query_all(**kwargs) -> list[dict]:
    """Run a Query to the end. DynamoDB returns at most 1 MB per call."""
    items: list[dict] = []
    while True:
        response = _table().query(**kwargs)
        items.extend(response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            return items
        kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]


def create_conversation(tenant_id: str, user_id: str, title: str) -> dict:
    now = _now()
    item = {
        "pk": owner_key(tenant_id, user_id),
        "sk": f"CONV#{uuid.uuid4()}",
        "title": title[:TITLE_MAX_CHARS],
        "created_at": now,
        "updated_at": now,
    }
    # A random UUID won't collide, but the condition makes "never overwrite" explicit.
    _table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    return _summary(item)


def get_conversation(tenant_id: str, user_id: str, conversation_id: str) -> dict | None:
    item = (
        _table()
        .get_item(Key={"pk": owner_key(tenant_id, user_id), "sk": f"CONV#{conversation_id}"})
        .get("Item")
    )
    return _summary(item) if item else None


def list_conversations(tenant_id: str, user_id: str) -> list[dict]:
    items = _query_all(
        KeyConditionExpression=Key("pk").eq(owner_key(tenant_id, user_id))
        & Key("sk").begins_with("CONV#")
    )
    return sorted(map(_summary, items), key=lambda c: c["updated_at"], reverse=True)


def list_messages(tenant_id: str, user_id: str, conversation_id: str) -> list[dict]:
    items = _query_all(
        KeyConditionExpression=Key("pk").eq(owner_key(tenant_id, user_id))
        & Key("sk").begins_with(f"MSG#{conversation_id}#")
    )
    return [
        {
            "role": item["role"],
            "content": item["content"],
            "sources": json.loads(item.get("sources_json", "[]")),
            "created_at": item["created_at"],
        }
        for item in items
    ]


def add_message(
    tenant_id: str,
    user_id: str,
    conversation_id: str,
    role: str,
    content: str,
    sources: list[dict] | None = None,
) -> None:
    pk = owner_key(tenant_id, user_id)
    now = _now()
    _table().put_item(
        Item={
            "pk": pk,
            # The suffix keeps two messages written in the same microsecond apart.
            "sk": f"MSG#{conversation_id}#{now}#{uuid.uuid4().hex[:8]}",
            "role": role,
            "content": content,
            # Stored as JSON text: DynamoDB would otherwise need Decimal for the scores.
            "sources_json": json.dumps(sources or []),
            "created_at": now,
        }
    )
    _table().update_item(
        Key={"pk": pk, "sk": f"CONV#{conversation_id}"},
        UpdateExpression="SET updated_at = :now",
        ExpressionAttributeValues={":now": now},
    )


def rename_conversation(tenant_id: str, user_id: str, conversation_id: str, title: str) -> bool:
    """Returns False if the user has no such conversation."""
    try:
        _table().update_item(
            Key={"pk": owner_key(tenant_id, user_id), "sk": f"CONV#{conversation_id}"},
            UpdateExpression="SET title = :title",
            # Without this, update_item would create a half-empty conversation.
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeValues={":title": title[:TITLE_MAX_CHARS]},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True


def set_attachments(
    tenant_id: str, user_id: str, conversation_id: str, document_ids: list[str]
) -> None:
    _table().update_item(
        Key={"pk": owner_key(tenant_id, user_id), "sk": f"CONV#{conversation_id}"},
        UpdateExpression="SET attachments = :ids",
        ConditionExpression="attribute_exists(sk)",
        ExpressionAttributeValues={":ids": list(document_ids)},
    )


def delete_conversation(tenant_id: str, user_id: str, conversation_id: str) -> bool:
    """Delete the conversation and all its messages. Returns False if there was none."""
    pk = owner_key(tenant_id, user_id)
    if get_conversation(tenant_id, user_id, conversation_id) is None:
        return False
    message_keys = _query_all(
        KeyConditionExpression=Key("pk").eq(pk) & Key("sk").begins_with(f"MSG#{conversation_id}#"),
        ProjectionExpression="pk, sk",  # only the keys: cheaper than reading the messages
    )
    # batch_writer groups deletes 25 at a time and retries any DynamoDB skips.
    with _table().batch_writer() as batch:
        for key in message_keys:
            batch.delete_item(Key={"pk": key["pk"], "sk": key["sk"]})
        batch.delete_item(Key={"pk": pk, "sk": f"CONV#{conversation_id}"})
    return True
