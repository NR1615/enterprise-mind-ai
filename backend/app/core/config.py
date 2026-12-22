"""Application configuration.

Every setting comes from an environment variable (in local dev, from
backend/.env). Modules call get_settings() instead of os.getenv(), so names,
types and defaults are defined in exactly one place, and a missing required
value fails at startup with a clear message.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # AWS
    aws_profile: str | None = None
    aws_region: str = "us-east-2"

    # Cognito
    cognito_user_pool_id: str
    cognito_app_client_id: str

    # Storage and queues
    s3_bucket: str
    sqs_queue_name: str = "enterprise-mind-ingestion-dev"

    # Vector search
    opensearch_endpoint: str
    opensearch_index: str = "documents-v1"

    # Saved conversations
    conversations_table: str = "enterprise-mind-conversations-dev"

    # Models
    bedrock_model_id: str = "us.amazon.nova-micro-v1:0"
    embedding_model_id: str = "amazon.titan-embed-text-v2:0"
    embedding_dimensions: int = 512

    # HTTP
    cors_origins: list[str] = ["http://localhost:5173"]

    @property
    def cognito_issuer(self) -> str:
        return f"https://cognito-idp.{self.aws_region}.amazonaws.com/{self.cognito_user_pool_id}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
