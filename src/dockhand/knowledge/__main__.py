"""Load the demo knowledge base.

    uv run python -m dockhand.knowledge --reset

Reset the warehouse first (python -m dockhand.warehouse --reset); it creates the read-only
database user the agents search with. The first run downloads the embedding model.
"""

import argparse
import time

from dockhand.harness.embeddings import FastEmbedEmbedder
from dockhand.knowledge.demo import demo_documents
from dockhand.knowledge.store import add_document, reset_knowledge
from dockhand.warehouse.db import connect


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the demo knowledge base.")
    parser.add_argument(
        "--reset", action="store_true", required=True, help="delete and reload the knowledge base"
    )
    parser.parse_args()

    started = time.perf_counter()
    embedder = FastEmbedEmbedder()
    # Loading writes, so it uses the development user (setup is the one place that may)
    with connect() as conn:
        reset_knowledge(conn)
        total = 0
        for document in demo_documents():
            count = add_document(conn, document, embedder)
            total += count
            scope = document.brand_id or "all brands"
            print(f"{count:2} chunks  {document.title}  ({scope})")
    seconds = time.perf_counter() - started
    print(f"Loaded {total} chunks with {embedder.name} in {seconds:.1f}s.")


if __name__ == "__main__":
    main()
