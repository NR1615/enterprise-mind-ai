"""Create the OpenSearch vector index. Run from backend/: python -m scripts.create_index"""

from app.core.logging import setup_logging
from app.services.vector_store import create_index

if __name__ == "__main__":
    setup_logging()
    create_index()
