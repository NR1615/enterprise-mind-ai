"""Request and response models for the HTTP API."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

MAX_UPLOAD_BYTES = 9 * 1024 * 1024


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    # Earlier turns, for follow-up questions. Only the last few are used.
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)


class Source(BaseModel):
    citation: str
    document_id: str
    source: str
    page: int
    score: float
    excerpt: str = ""


class RagResponse(BaseModel):
    answer: str
    sources: list[Source]


class Profile(BaseModel):
    user_id: str
    username: str | None
    groups: list[str]
    tenant_id: str | None


class UploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str
    size_bytes: int = Field(gt=0, le=MAX_UPLOAD_BYTES)
    scope: Literal["private", "company"] = "private"


class UploadResponse(BaseModel):
    document_id: str
    original_filename: str
    scope: Literal["private", "company"]
    object_key: str
    upload_url: str
    fields: dict[str, str]
    expires_in: int


class DocumentSummary(BaseModel):
    document_id: str
    filename: str
    scope: Literal["private", "company"]
    size_bytes: int
    uploaded_at: datetime
    status: Literal["processing", "ready", "failed"]
    detail: str | None


class DocumentList(BaseModel):
    documents: list[DocumentSummary]
