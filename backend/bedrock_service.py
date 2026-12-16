import os
import boto3
from settings import load_environment

load_environment()

AWS_REGION = os.getenv("AWS_REGION", "us-east-1")

MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "us.amazon.nova-micro-v1:0")

session=boto3.Session(profile_name=os.getenv("AWS_PROFILE", "default") or None, region_name=AWS_REGION)

bedrock=session.client("bedrock-runtime")


def ask_bedrock(prompt:str)->str:
    response=bedrock.converse(modelId=MODEL_ID,
                              messages=[{"role":"user", "content": [{"text": prompt}]}],
                              inferenceConfig={"maxTokens":300,"temperature": 0.3})

    return "".join(block["text"] for block in response["output"]["message"]["content"] if "text" in block)
