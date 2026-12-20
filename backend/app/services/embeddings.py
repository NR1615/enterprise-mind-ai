"""Text embeddings with Amazon Titan Text Embeddings V2."""

import json
from concurrent.futures import ThreadPoolExecutor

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


def embed_many(texts: list[str], max_workers: int = 4) -> list[list[float]]:
    """Embed several texts at once, returning vectors in the same order as texts.

    Each call waits mostly on the network, so a few threads give a near-linear
    speedup. Keep max_workers small: Bedrock throttles bursts, and botocore
    retries throttled calls on its own.
    """
    bedrock_runtime()  # create the shared client before the threads race to build it
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        return list(pool.map(embed_text, texts))
