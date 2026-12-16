import logging

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException

from app.core.security import get_current_user
from app.schemas import ChatRequest, ChatResponse, RagResponse
from app.services import llm, rag

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Chat"])


# TODO(phase-1): this endpoint has no authentication, so anyone can spend
# Bedrock credits through it. Protect it or remove it.
@router.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    try:
        return ChatResponse(answer=llm.generate(request.message))
    except ClientError as exc:
        logger.exception("Bedrock request failed")
        raise HTTPException(
            status_code=500, detail="An error occurred while processing your request."
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected chat error")
        raise HTTPException(
            status_code=502, detail="An unexpected error occurred while processing your request."
        ) from exc


@router.post("/rag/chat", response_model=RagResponse)
def rag_chat(request: ChatRequest, user: dict = Depends(get_current_user)) -> dict:
    try:
        # TODO(phase-1): take the tenant from the user's token instead of "demo".
        return rag.answer_question(request.message, tenant_id="demo")
    except Exception as exc:
        logger.exception("RAG request failed")
        raise HTTPException(status_code=502, detail="Unable to process document question") from exc
