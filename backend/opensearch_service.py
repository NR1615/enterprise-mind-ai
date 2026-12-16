import os
from urllib.parse import urlparse

import boto3
from opensearchpy import OpenSearch, RequestsHttpConnection, AWSV4SignerAuth
from settings import load_environment

load_environment()


AWS_REGION = os.getenv("AWS_REGION", "us-east-2")
OPENSEARCH_ENDPOINT = os.getenv("OPENSEARCH_ENDPOINT")
INDEX_NAME = "research-documents"

session=boto3.Session( profile_name=os.getenv("AWS_PROFILE") or None, region_name=AWS_REGION)

credentials = session.get_credentials()

auth = AWSV4SignerAuth(credentials, AWS_REGION, "aoss")

host=urlparse(OPENSEARCH_ENDPOINT).hostname


client= OpenSearch(
    hosts=[{'host': host, 'port': 443}],
    http_auth=auth,
    use_ssl=True,
    verify_certs=True,
    connection_class=RequestsHttpConnection,
    timeout=30
)



def create_vector_index():
    if client.indices.exists(index=INDEX_NAME):
        print("vector index already exists")
        return

    index_config = {
        "settings": {
            "index": {
                "knn": True
            }
        },
        "mappings": {
            "properties": {
                "document_id": {"type": "keyword"},
                "source": {"type": "keyword"},
                "page": {"type": "integer"},
                "text": {"type": "text"},
                "tenant_id": {"type": "keyword"},
                "embedding":{
                    "type": "knn_vector",
                    "dimension": 512,
                    "method":{
                        "name": "hnsw",
                        "space_type": "l2"
                    }

                }
            }
        }
    }
    response=client.indices.create(index=INDEX_NAME, body=index_config)

    print("vector index created:", response)


if __name__ == "__main__":
    create_vector_index()