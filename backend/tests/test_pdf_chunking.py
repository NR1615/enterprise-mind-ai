import pytest

from app.services.pdf import chunk_text


def test_chunks_overlap_by_the_requested_amount():
    text = "".join(chr(ord("a") + i % 26) for i in range(250))

    chunks = chunk_text(text, chunk_size=100, overlap=20)

    assert [len(c) for c in chunks] == [100, 100, 90]
    # The last 20 chars of each chunk start the next one.
    assert chunks[0][-20:] == chunks[1][:20]


def test_short_trailing_fragments_are_dropped():
    # Step is 80, so the third window holds only 10 chars: too short to keep.
    chunks = chunk_text("x" * 170, chunk_size=100, overlap=20)

    assert len(chunks) == 2


def test_empty_text_gives_no_chunks():
    assert chunk_text("") == []


def test_overlap_must_be_smaller_than_chunk_size():
    with pytest.raises(ValueError):
        chunk_text("anything", chunk_size=100, overlap=100)
