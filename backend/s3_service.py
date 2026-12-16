import os
from pathlib import Path
import boto3
from settings import load_environment

load_environment()

AWS_REGION=os.getenv("AWS_REGION", "us-east-1")

S3_BUCKET=os.getenv("S3_BUCKET", "enterprise-mind-ai-documents-dev")

session=boto3.Session(profile_name=os.getenv("AWS_PROFILE") or None, region_name=AWS_REGION)


s3=session.client("s3")

def download_document(
        object_key:str,
        destination:str
)->Path:

    if not S3_BUCKET:
        raise ValueError("s3_bucket is not configured")

    destination_path=Path(destination)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    s3.download_file(S3_BUCKET, object_key, str(destination_path))

    print(f"Document downloaded to {destination_path}")

    return destination_path




# The Workbench Test Button!
if __name__ == "__main__":
    print("=" * 60)
    print("LAUNCHING CLOUD DELIVERY TRUCK TEST...")
    print("=" * 60)
    
    try:
        # This calls your worker with the exact paths you typed!
        download_document(
            object_key="documents/research.pdf",
            destination="data/s3-downloads/research.pdf"
        )
        print("SUCCESS! The file was retrieved from the S3 Cloud box.")
        print("=" * 60)
    except Exception as e:
        print(" Cloud Error:", str(e))
        print("Tip: Make sure your 'dev-profile' is logged in!")
        print("=" * 60)
