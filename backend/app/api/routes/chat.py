import logging

from fastapi import APIRouter, Depends, HTTPException

from app.core.security import get_current_user
from app.schemas import ChatRequest, RagResponse
from app.services import rag

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Chat"])


@router.post("/rag/chat", response_model=RagResponse)
def rag_chat(request: ChatRequest, user: dict = Depends(get_current_user)) -> dict:
    try:
        # TODO(phase-1): take the tenant from the user's token instead of "demo".
        return rag.answer_question(request.message, tenant_id="demo")
    except Exception as exc:
        logger.exception("RAG request failed")
        raise HTTPException(status_code=502, detail="Unable to process document question") from exc
