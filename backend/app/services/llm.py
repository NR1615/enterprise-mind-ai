"""Text generation with the Amazon Bedrock Converse API."""

from app.core.aws import bedrock_runtime
from app.core.config import get_settings


def generate(
    user_message: str,
    system_prompt: str | None = None,
    max_tokens: int = 300,
    temperature: float = 0.3,
) -> str:
    request = {
        "modelId": get_settings().bedrock_model_id,
        "messages": [{"role": "user", "content": [{"text": user_message}]}],
        "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature},
    }
    if system_prompt:
        request["system"] = [{"text": system_prompt}]

    response = bedrock_runtime().converse(**request)

    return "".join(
        block["text"] for block in response["output"]["message"]["content"] if "text" in block
    )
