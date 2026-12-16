import json
from pathlib import Path

from opensearch_service import client, INDEX_NAME

INDEX_FILE = Path("data/document_index.json")


def index_documents():
    if not INDEX_FILE.exists():
        raise FileNotFoundError(f"Index file not found: {INDEX_FILE}")

    records=json.loads(INDEX_FILE.read_text(encoding="utf-8"))


    if not records:
        raise ValueError("No records found in the index file")

    print(f"Found {len(records)} records in the index file")

    for number, record in enumerate(records, start=1):
        vector=record["embedding"]

        if len(vector) !=512:
            raise ValueError(f"Record {number} has an invalid embedding length: {len(vector)}")

        document={
            "document_id": record["id"],
            "source": record["source"],
            "page": record["page"],
            "text": record["text"],
            "tenant_id": "demo",
            "embedding": vector
        }

        document_id=(f"demp-{record['source']}-{record['id']}")


        repsonse=client.index(
            index=INDEX_NAME,
            id=document_id,
            body=document
        )
        print(f"Indexed document {number} with ID {document_id}")
        print(f"Response: {repsonse}")
        print(f"Document {number} indexed successfully")

if __name__ == "__main__":
    index_documents()
        