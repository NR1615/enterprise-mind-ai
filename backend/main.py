from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
import logging
from bedrock_service import ask_bedrock
from fastapi import Depends
from auth_service import get_current_user, require_admin
from botocore.exceptions import ClientError
from rag_service import answer_from_documents
from fastapi.middleware.cors import CORSMiddleware
from document_api import router as document_router

app=FastAPI(title="Enterprise Mind AI API", description="API for Enterprise Mind AI", version="1.0.0")

class chatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)



app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173"
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

@app.get("/auth/me")
def get_my_profile(
    user: dict = Depends(get_current_user)
):
    return {
        "user_id": user["user_id"],
        "username": user["username"],
        "groups": user["groups"]
    }


@app.get("/admin/health")
def admin_health(
    admin: dict = Depends(require_admin)
):
    return {
        "status": "healthy",
        "message": "Admin access granted",
        "user_id": admin["user_id"]
    }


@app.get("/")
def root():
    return {"message": "Welcome to the Enterprise Mind AI API"}


@app.post("/chat")
def chat(request: chatRequest):
    try:
        answer=ask_bedrock(request.message)
        return { "answer": answer,
            "status": "success"}
    except ClientError as e:
        logging.error(f"Error occurred: {e}")
        raise HTTPException(status_code=500, detail="An error occurred while processing your request.")
    except Exception as e:
        logging.error(f"Unexpected error occurred: {e}")
        raise HTTPException(status_code=502, detail="An unexpected error occurred while processing your request.")


@app.post("/rag/chat")
def rag_chat(
    request: chatRequest,
    user: dict = Depends(get_current_user)
):
    try:
        return answer_from_documents(request.message)

    except Exception:
        logging.exception("RAG request failed")
        raise HTTPException(
            status_code=502,
            detail="Unable to process document question"
        )

@app.get("/health")
def health():
    return {"status": "healthy"}

app.include_router(document_router)