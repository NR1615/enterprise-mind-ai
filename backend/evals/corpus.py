"""The company documents, chunked offline, with an embedding cache.

The live index only holds one chunking (1200 characters, 200 overlap). To
compare other chunk sizes without re-indexing AWS, the lab downloads the same
PDFs, chunks them with the worker's own code, and searches them in memory.

Embeddings are cached on disk by (model, dimensions, text), so a second run
costs nothing and a new chunk size only pays for the chunks it changes.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from app.core.aws import s3
from app.core.config import get_settings
from app.services.embeddings import embed_many
from app.services.pdf import extract_and_chunk
from app.services.storage import FILENAME_METADATA, decode_filename

CACHE = Path(__file__).parent / ".cache"


@dataclass(frozen=True)
class Chunk:
    document: str  # original file name
    page: int
    text: str


def download_company_documents(tenant_id: str) -> list[Path]:
    """Fetch the tenant's company PDFs into the cache, under their original names."""
    folder = CACHE / "documents" / tenant_id
    folder.mkdir(parents=True, exist_ok=True)
    bucket = get_settings().s3_bucket
    client = s3()
    paths = []
    for page in client.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=f"company/{tenant_id}/"
    ):
        for obj in page.get("Contents", []):
            head = client.head_object(Bucket=bucket, Key=obj["Key"])
            metadata_key = FILENAME_METADATA.removeprefix("x-amz-meta-")
            name = decode_filename(head["Metadata"].get(metadata_key, Path(obj["Key"]).name))
            path = folder / name
            if not path.exists() or path.stat().st_size != obj["Size"]:
                client.download_file(bucket, obj["Key"], str(path))
            paths.append(path)
    return sorted(paths)


def load_chunks(paths: list[Path], chunk_size: int = 1200, overlap: int = 200) -> list[Chunk]:
    chunks = []
    for path in paths:
        for piece in extract_and_chunk(path, chunk_size, overlap):
            chunks.append(Chunk(document=path.name, page=piece["page"], text=piece["text"]))
    return chunks


class EmbeddingCache:
    def __init__(self, path: Path = CACHE / "embeddings.jsonl"):
        settings = get_settings()
        self.model = f"{settings.embedding_model_id}|{settings.embedding_dimensions}"
        self.path = path
        self.vectors: dict[str, list[float]] = {}
        if path.exists():
            for line in path.read_text().splitlines():
                key, vector = json.loads(line)
                self.vectors[key] = vector

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self.model}\n{text}".encode()).hexdigest()

    def embed(self, texts: list[str]) -> list[list[float]]:
        missing = list({self._key(t): t for t in texts if self._key(t) not in self.vectors}.items())
        if missing:
            print(f"  embedding {len(missing)} new texts with Bedrock…")
            vectors = embed_many([text for _, text in missing])
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as out:
                for (key, _), vector in zip(missing, vectors, strict=True):
                    self.vectors[key] = vector
                    out.write(json.dumps([key, vector]) + "\n")
        return [self.vectors[self._key(t)] for t in texts]
