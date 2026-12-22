"""Request and response models for the HTTP API."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

MAX_UPLOAD_BYTES = 9 * 1024 * 1024


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    # Omit to start a new conversation. Earlier turns are loaded from the
    # server's copy, never taken from the browser.
    conversation_id: UUID | None = None
    # Optional narrowing, chosen in the composer: one vault, or a few documents.
    # It can only shrink what the token already allows.
    vault: Literal["private", "company"] | None = None
    document_ids: list[UUID] = Field(default_factory=list, max_length=10)
    # Personal files to attach to this chat. None keeps the chat's current
    # attachments; a list replaces them ([] removes all).
    attachments: list[UUID] | None = Field(default=None, max_length=5)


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
    conversation_id: str
    title: str


class ConversationSummary(BaseModel):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime
    attachments: list[str] = []


class StoredMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    sources: list[Source]
    created_at: datetime


class ConversationDetail(ConversationSummary):
    messages: list[StoredMessage]


class ConversationList(BaseModel):
    conversations: list[ConversationSummary]


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=80)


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
