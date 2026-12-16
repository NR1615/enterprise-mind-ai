"""Text embeddings with Amazon Titan Text Embeddings V2."""

import json

from app.core.aws import bedrock_runtime
from app.core.config import get_settings


def embed_text(text: str) -> list[float]:
    """Return a normalized embedding vector for text."""
    if not text.strip():
        raise ValueError("Text cannot be empty")

    settings = get_settings()
    response = bedrock_runtime().invoke_model(
        modelId=settings.embedding_model_id,
        body=json.dumps(
            {
                "inputText": text,
                "dimensions": settings.embedding_dimensions,
                "normalize": True,
            }
        ),
    )
    embedding = json.loads(response["body"].read())["embedding"]

    if len(embedding) != settings.embedding_dimensions:
        raise ValueError(
            f"Expected {settings.embedding_dimensions} dimensions, got {len(embedding)}"
        )

    return embedding
