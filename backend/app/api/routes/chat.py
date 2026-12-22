"""Chat endpoints. Each question belongs to a saved conversation.

The server loads earlier turns from its own copy of the conversation, so a
browser can't slip in invented "assistant" turns to steer the model. Tenant
and user always come from the signed token, never from the request body.
"""

import json
import logging
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from app.core.security import get_tenant_user
from app.schemas import ChatRequest, RagResponse
from app.services import attachments, conversations, rag
from app.services.storage import build_object_key, object_exists

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Chat"])


def check_attachments(request: ChatRequest, user: dict) -> list[str] | None:
    """Each attached file must be the caller's own, and its text ready to read.

    Only the caller's own folder is ever looked at (the key comes from the
    token), so naming someone else's document ID simply isn't found.
    """
    if request.attachments is None:
        return None
    tenant_id, user_id = user["tenant_id"], user["user_id"]
    ids = list(dict.fromkeys(str(doc_id) for doc_id in request.attachments))  # dedupe, keep order
    for doc_id in ids:
        if object_exists(attachments.extracted_key(tenant_id, user_id, doc_id)):
            continue
        if object_exists(build_object_key("private", tenant_id, user_id, doc_id)):
            raise HTTPException(status_code=409, detail="An attached file is still being processed")
        raise HTTPException(status_code=404, detail="Attached file not found")
    return ids


def start_turn(request: ChatRequest, user: dict) -> tuple[dict, bool, list[dict]]:
    """Find or create the conversation, load its history, then save the new question.

    Returns (conversation, is_new, history). History is read before the
    question is saved, so it holds only the earlier turns.
    """
    tenant_id, user_id = user["tenant_id"], user["user_id"]
    attached = check_attachments(request, user)  # before anything is created
    if request.conversation_id is None:
        conversation = conversations.create_conversation(
            tenant_id, user_id, title=rag.fallback_title(request.message)
        )
        history: list[dict] = []
        is_new = True
    else:
        conversation = conversations.get_conversation(
            tenant_id, user_id, str(request.conversation_id)
        )
        if conversation is None:
            # The same answer whether it doesn't exist or belongs to someone else.
            raise HTTPException(status_code=404, detail="Conversation not found")
        history = [
            {"role": m["role"], "content": m["content"]}
            for m in conversations.list_messages(tenant_id, user_id, conversation["id"])
        ]
        is_new = False

    if attached is not None and attached != conversation["attachments"]:
        conversations.set_attachments(tenant_id, user_id, conversation["id"], attached)
        conversation = {**conversation, "attachments": attached}

    conversations.add_message(tenant_id, user_id, conversation["id"], "user", request.message)
    return conversation, is_new, history


def narrowing(request: ChatRequest, conversation: dict) -> dict:
    """What to search: the vault or documents picked, plus the chat's attached files."""
    return {
        "vault": request.vault,
        "document_ids": [str(doc_id) for doc_id in request.document_ids] or None,
        "attachment_ids": conversation["attachments"] or None,
    }


def save_answer(user: dict, conversation_id: str, answer: str, sources: list[dict]) -> None:
    if not answer:
        return
    try:
        conversations.add_message(
            user["tenant_id"], user["user_id"], conversation_id, "assistant", answer, sources
        )
    except Exception:
        # The user already has the answer on screen; only the saved copy is missing.
        logger.exception("Could not save the answer")


def finish_title(user: dict, conversation: dict, question: str) -> str:
    """Replace a new conversation's placeholder title with a generated one."""
    title = rag.make_title(question)
    try:
        conversations.rename_conversation(
            user["tenant_id"], user["user_id"], conversation["id"], title
        )
    except Exception:
        logger.exception("Could not save the conversation title")
        return conversation["title"]
    return title


@router.post("/rag/chat", response_model=RagResponse)
def rag_chat(request: ChatRequest, user: dict = Depends(get_tenant_user)) -> dict:
    try:
        conversation, is_new, history = start_turn(request, user)
        result = rag.answer_question(
            request.message,
            tenant_id=user["tenant_id"],
            user_id=user["user_id"],
            history=history,
            **narrowing(request, conversation),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("RAG request failed")
        raise HTTPException(status_code=502, detail="Unable to process document question") from exc

    save_answer(user, conversation["id"], result["answer"], result["sources"])
    title = finish_title(user, conversation, request.message) if is_new else conversation["title"]
    return {**result, "conversation_id": conversation["id"], "title": title}


def sse(event: dict) -> str:
    """One Server-Sent Event: a `data:` line with JSON, then a blank line."""
    return f"data: {json.dumps(event)}\n\n"


@router.post("/rag/chat/stream")
def rag_chat_stream(request: ChatRequest, user: dict = Depends(get_tenant_user)):
    """Stream the answer as Server-Sent Events.

    Events, in order: `conversation` (its ID, so the browser can send
    follow-ups), `sources`, many `delta` (pieces of text), then `title` (new
    conversations only) and `done`; or `error` if generation fails part-way.
    """
    # Everything before the stream starts can still fail with a proper status code.
    try:
        conversation, is_new, history = start_turn(request, user)
        messages, sources = rag.prepare(
            request.message,
            tenant_id=user["tenant_id"],
            user_id=user["user_id"],
            history=history,
            **narrowing(request, conversation),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("RAG retrieval failed")
        raise HTTPException(status_code=502, detail="Unable to process document question") from exc

    def events() -> Iterator[str]:
        yield sse(
            {
                "type": "conversation",
                "conversation_id": conversation["id"],
                "title": conversation["title"],
                "attachments": conversation["attachments"],
            }
        )
        yield sse({"type": "sources", "sources": sources})
        parts: list[str] = []
        try:
            for text in rag.stream_answer(messages):
                parts.append(text)
                yield sse({"type": "delta", "text": text})
        except Exception:
            logger.exception("RAG generation failed mid-stream")
            yield sse({"type": "error", "message": "The answer was interrupted. Please try again."})
            return
        finally:
            # Runs on success, on failure, and when the user presses Stop (the
            # browser closes the connection and the generator is closed), so
            # whatever was shown is also what gets saved.
            save_answer(user, conversation["id"], "".join(parts), sources)
        if is_new:
            yield sse({"type": "title", "title": finish_title(user, conversation, request.message)})
        yield sse({"type": "done"})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        # No caching or proxy buffering: each piece should reach the browser at once.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
