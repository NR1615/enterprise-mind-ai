import json
import logging
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from app.core.security import get_tenant_user
from app.schemas import ChatRequest, RagResponse
from app.services import rag

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Chat"])


def _history(request: ChatRequest) -> list[dict]:
    return [turn.model_dump() for turn in request.history]


@router.post("/rag/chat", response_model=RagResponse)
def rag_chat(request: ChatRequest, user: dict = Depends(get_tenant_user)) -> dict:
    try:
        # Tenant and user come from the signed token, never from the request body.
        return rag.answer_question(
            request.message,
            tenant_id=user["tenant_id"],
            user_id=user["user_id"],
            history=_history(request),
        )
    except Exception as exc:
        logger.exception("RAG request failed")
        raise HTTPException(status_code=502, detail="Unable to process document question") from exc


def sse(event: dict) -> str:
    """One Server-Sent Event: a `data:` line with JSON, then a blank line."""
    return f"data: {json.dumps(event)}\n\n"


@router.post("/rag/chat/stream")
def rag_chat_stream(request: ChatRequest, user: dict = Depends(get_tenant_user)):
    """Stream the answer as Server-Sent Events.

    Events, in order: one `sources`, many `delta` (pieces of text), then
    `done`, or `error` if generation fails part-way.
    """
    # Retrieval runs before the response starts, so its failures still get a
    # proper 502. Once streaming has begun, the status code is already sent.
    try:
        messages, sources = rag.prepare(
            request.message,
            tenant_id=user["tenant_id"],
            user_id=user["user_id"],
            history=_history(request),
        )
    except Exception as exc:
        logger.exception("RAG retrieval failed")
        raise HTTPException(status_code=502, detail="Unable to process document question") from exc

    def events() -> Iterator[str]:
        yield sse({"type": "sources", "sources": sources})
        try:
            for text in rag.stream_answer(messages):
                yield sse({"type": "delta", "text": text})
        except Exception:
            logger.exception("RAG generation failed mid-stream")
            yield sse({"type": "error", "message": "The answer was interrupted. Please try again."})
            return
        yield sse({"type": "done"})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        # No caching or proxy buffering: each piece should reach the browser at once.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
