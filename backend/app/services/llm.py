"""Text generation with the Amazon Bedrock Converse API."""

from collections.abc import Iterator

from app.core.aws import bedrock_runtime
from app.core.config import get_settings


def _request(
    messages: list[dict], system_prompt: str | None, max_tokens: int, temperature: float
) -> dict:
    request = {
        "modelId": get_settings().bedrock_model_id,
        "messages": messages,
        "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature},
    }
    if system_prompt:
        request["system"] = [{"text": system_prompt}]
    return request


def generate(
    user_message: str,
    system_prompt: str | None = None,
    max_tokens: int = 300,
    temperature: float = 0.3,
) -> str:
    messages = [{"role": "user", "content": [{"text": user_message}]}]
    response = bedrock_runtime().converse(
        **_request(messages, system_prompt, max_tokens, temperature)
    )
    return "".join(
        block["text"] for block in response["output"]["message"]["content"] if "text" in block
    )


def generate_stream(
    messages: list[dict],
    system_prompt: str | None = None,
    max_tokens: int = 300,
    temperature: float = 0.3,
) -> Iterator[str]:
    """Yield the answer piece by piece as Bedrock produces it (ConverseStream)."""
    response = bedrock_runtime().converse_stream(
        **_request(messages, system_prompt, max_tokens, temperature)
    )
    for event in response["stream"]:
        delta = event.get("contentBlockDelta", {}).get("delta", {})
        if "text" in delta:
            yield delta["text"]
