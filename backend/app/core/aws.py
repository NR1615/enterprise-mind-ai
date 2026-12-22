"""Shared AWS session and clients.

boto3 clients are thread-safe and slow to create, so each one is built once
and reused. They are created on first use rather than at import time, so
importing a module never contacts AWS. That keeps tests and tooling offline.
"""

from functools import lru_cache

import boto3
from botocore.config import Config

from app.core.config import get_settings


@lru_cache
def get_session() -> boto3.Session:
    settings = get_settings()
    return boto3.Session(
        profile_name=settings.aws_profile or None,
        region_name=settings.aws_region,
    )


@lru_cache
def bedrock_runtime():
    return get_session().client("bedrock-runtime")


@lru_cache
def s3():
    # SigV4 is required for presigned POSTs in newer regions.
    return get_session().client("s3", config=Config(signature_version="s3v4"))


@lru_cache
def sqs():
    return get_session().client("sqs")


@lru_cache
def dynamodb():
    # The resource API converts Python values to DynamoDB types and back.
    return get_session().resource("dynamodb")
