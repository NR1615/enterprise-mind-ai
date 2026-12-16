"""PDF text extraction and chunking."""

from pathlib import Path

from pypdf import PdfReader

MIN_CHUNK_CHARS = 30


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 200) -> list[str]:
    """Split text into fixed-size character windows that overlap.

    The overlap means a sentence cut at one chunk's edge still appears whole
    in the next chunk.
    """
    if overlap >= chunk_size:
        raise ValueError("overlap must be smaller than chunk_size")

    step = chunk_size - overlap
    chunks = []
    for start in range(0, len(text), step):
        piece = text[start : start + chunk_size]
        if len(piece.strip()) >= MIN_CHUNK_CHARS:
            chunks.append(piece)
    return chunks


def extract_and_chunk(pdf_path: Path, chunk_size: int = 1200, overlap: int = 200) -> list[dict]:
    """Return chunks of a PDF, each with its page number. Chunks never span pages."""
    chunks = []
    for page_number, page in enumerate(PdfReader(pdf_path).pages, start=1):
        # Collapse all whitespace: PDF extraction produces erratic line breaks.
        text = " ".join((page.extract_text() or "").split())
        for piece in chunk_text(text, chunk_size, overlap):
            chunks.append({"source": pdf_path.name, "page": page_number, "text": piece})
    return chunks
