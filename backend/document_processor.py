import json
import os
from pathlib import Path
from s3_service import download_document
from pypdf import PdfReader
from embedding_service import generate_embedding



document_path=Path("data/s3-downloads/research.pdf")
index_path=Path("data/document_index.json")



def extract_and_chunk(pdf_path: Path, chunk_size=1200, overlap=200) -> list[str]:
    reader=PdfReader(pdf_path)
    chunks=[]

    for page_number, page in enumerate(reader.pages, start=1):
        text=" ".join((page.extract_text() or "").split())

        if not text:
            continue

        step=chunk_size-overlap

        for start in range(0,len(text),step):
            chunk_text=text[start:start+chunk_size]

            if len(chunk_text.strip())<30:
                continue

            chunks.append({
                "source": pdf_path.name,
                "page": page_number,
                "text": chunk_text
            })

    return chunks


def build_document_index():
    download_document(
        object_key="documents/research.pdf",
        destination=str(document_path)
    )
    chunks=extract_and_chunk(document_path)

    if not chunks:
        raise ValueError("No chunks extracted from the document.")

    records=[]

    for i, chunk in enumerate(chunks, start=1):
        print(f"embedding chunk {i}/{len(chunks)}")

        records.append({
            **chunk,
            "id": i,
            "embedding": generate_embedding(chunk["text"])
        })

    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(records), encoding="utf-8")

    print(f"index written to {index_path}")


if __name__ == "__main__":
    build_document_index()