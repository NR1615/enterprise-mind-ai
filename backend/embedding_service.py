import json
import os 
import boto3
from settings import load_environment

load_environment()

AWS_REGION=os.getenv("AWS_REGION", "us-east-2")
MODEL_ID="amazon.titan-embed-text-v2:0"

session=boto3.Session(profile_name=os.getenv("AWS_PROFILE", "default") or None, region_name=AWS_REGION)

bedrock=session.client("bedrock-runtime")


def generate_embedding(text:str)->list[float]:
    if not text.strip():
        raise ValueError("Input text cannot be empty")
    """
    Takes a human sentence string and translates it into a 
    512-dimensional mathematical vector (list of numbers).
    """
    if not text.strip():
        raise ValueError("Text cannot be empty")
        
    # Build the exact request packet payload that Titan Embeddings V2 expects
    native_request = {
        "inputText": text,
        "dimensions": 512,
        "normalize": True
    }
    
    # Ship the envelope to the Bedrock runtime
    response = bedrock.invoke_model(
        modelId=MODEL_ID,
        body=json.dumps(native_request)
    )
    
    # Read and unbox the raw binary response bytes back into clean Python data
    result = json.loads(response["body"].read())
    return result["embedding"]


if __name__=="__main__":
    text="employees may work remotely three days per week"

    vector=generate_embedding(text)
    print(vector)
    print("vector dimensions", len(vector))
    print("first few elements of the vector", vector[:5])