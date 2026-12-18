"""Create a chunk index in OpenSearch Serverless.

Run from backend/:
    python -m scripts.create_index documents-v1            # show the mapping only
    python -m scripts.create_index documents-v1 --apply    # create the index

Creating an index is safe to repeat: an index that already exists is left alone.
"""

import argparse
import json

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.services.vector_store import create_index, describe_index, index_body


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index_name", help="for example documents-v1")
    parser.add_argument("--apply", action="store_true", help="create it (default: show only)")
    args = parser.parse_args()

    if not args.apply:
        print(f"PLAN only: index {args.index_name!r} would be created with:")
        print(json.dumps(index_body(get_settings().embedding_dimensions), indent=2))
        print("Run again with --apply to create it.")
        return

    setup_logging()
    create_index(args.index_name)
    print(json.dumps(describe_index(args.index_name), indent=2))


if __name__ == "__main__":
    main()
