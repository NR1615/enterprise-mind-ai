
import hashlib
import tempfile
from pathlib import Path

from s3_service import download_document
from document_processor import extract_and_chunk
from embedding_service import generate_embedding
from opensearch_service import client, INDEX_NAME


def ingest_document(s3_key: str, tenant_id: str):
    if not s3_key.startswith("company/"):
        raise ValueError("Only company documents are supported.")

    if not tenant_id:
        raise ValueError("Tenant ID is required.")

    document_id = hashlib.sha256(
        f"{tenant_id}:{s3_key}".encode()
    ).hexdigest()

    with tempfile.TemporaryDirectory() as temp_dir:
        local_path = Path(temp_dir) / "document.pdf"

        # Step 1: Download PDF from S3
        download_document(
            object_key=s3_key,
            destination=str(local_path)
        )

        # Step 2: Extract text and create chunks
        chunks = extract_and_chunk(local_path)

        if not chunks:
            raise ValueError("No chunks extracted from document.")

        print(f"Extracted {len(chunks)} chunks.")

        # Step 3: Generate embeddings and index every chunk
        for i, chunk in enumerate(chunks, start=1):
            embedding = generate_embedding(chunk["text"])

            if len(embedding) != 512:
                raise ValueError(
                    f"Invalid embedding length for chunk {i}"
                )

            record = {
                "document_id": document_id,
                "source": s3_key,
                "page": chunk["page"],
                "text": chunk["text"],
                "tenant_id": tenant_id,
                "scope": "company",
                "embedding": embedding,
            }

            client.index(
                index=INDEX_NAME,
                id=f"{document_id}_{i}",
                body=record
            )

            print(
                f"Indexed chunk {i}/{len(chunks)}"
            )

    # This MUST be outside the loop
    return {
        "document_id": document_id,
        "chunks_indexed": len(chunks),
        "status": "indexed"
    }
