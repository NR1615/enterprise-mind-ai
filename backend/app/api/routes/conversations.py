"""The chat history sidebar: list, open, rename and delete saved conversations."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from app.core.security import get_tenant_user
from app.schemas import ConversationDetail, ConversationList, ConversationSummary, RenameRequest
from app.services import conversations

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/conversations", tags=["Conversations"])

NOT_FOUND = HTTPException(status_code=404, detail="Conversation not found")


def _unavailable(exc: Exception) -> HTTPException:
    logger.exception("Conversation store request failed")
    return HTTPException(status_code=502, detail="Unable to reach saved conversations")


@router.get("", response_model=ConversationList)
def list_conversations(user: dict = Depends(get_tenant_user)) -> dict:
    try:
        items = conversations.list_conversations(user["tenant_id"], user["user_id"])
    except Exception as exc:
        raise _unavailable(exc) from exc
    return {"conversations": items}


# The UUID type rejects malformed IDs with a 422 before any lookup happens.
@router.get("/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: UUID, user: dict = Depends(get_tenant_user)) -> dict:
    tenant_id, user_id, cid = user["tenant_id"], user["user_id"], str(conversation_id)
    try:
        conversation = conversations.get_conversation(tenant_id, user_id, cid)
        if conversation is None:
            raise NOT_FOUND
        messages = conversations.list_messages(tenant_id, user_id, cid)
    except HTTPException:
        raise
    except Exception as exc:
        raise _unavailable(exc) from exc
    return {**conversation, "messages": messages}


@router.patch("/{conversation_id}", response_model=ConversationSummary)
def rename_conversation(
    conversation_id: UUID, request: RenameRequest, user: dict = Depends(get_tenant_user)
) -> dict:
    tenant_id, user_id, cid = user["tenant_id"], user["user_id"], str(conversation_id)
    try:
        if not conversations.rename_conversation(tenant_id, user_id, cid, request.title.strip()):
            raise NOT_FOUND
        return conversations.get_conversation(tenant_id, user_id, cid)
    except HTTPException:
        raise
    except Exception as exc:
        raise _unavailable(exc) from exc


@router.delete("/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: UUID, user: dict = Depends(get_tenant_user)) -> Response:
    try:
        deleted = conversations.delete_conversation(
            user["tenant_id"], user["user_id"], str(conversation_id)
        )
    except Exception as exc:
        raise _unavailable(exc) from exc
    if not deleted:
        raise NOT_FOUND
    return Response(status_code=204)
