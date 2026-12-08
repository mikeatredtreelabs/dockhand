"""The knowledge base: store documents as embedded chunks, and search them within a scope.

Two moments:

- Loading (setup, run by a person): split each document into chunks, one per section,
  turn each chunk into a vector with the embedding model, and save it. This writes, so it
  uses the development database user.
- Searching (every run): turn the task into a vector with the same model and find the
  closest chunks, limited in the SQL itself to the run's 3PL and brand. This only reads,
  so it uses the agents' read-only user.
"""

from dataclasses import dataclass
from pathlib import Path

import psycopg

from dockhand.harness.context import Retriever, Snippet
from dockhand.harness.embeddings import Embedder
from dockhand.harness.tools import RunScope

SCHEMA_FILE = Path(__file__).with_name("schema.sql")

# A section longer than this is split further at blank lines, so one chunk stays focused
MAX_CHUNK_CHARS = 1500

# How many chunks a run gets by default
DEFAULT_LIMIT = 5


@dataclass(frozen=True)
class Document:
    threepl_id: str
    brand_id: str | None  # None: a 3PL procedure that applies to every brand
    kind: str  # "procedure" or "brand_rules"
    title: str
    body: str  # Markdown, with "## " headings marking sections


@dataclass(frozen=True)
class Chunk:
    heading: str
    text: str


def reset_knowledge(conn: psycopg.Connection) -> None:
    """Drop and recreate the knowledge tables. Deletes the whole knowledge base."""
    with conn.transaction():
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


def split_into_chunks(body: str) -> list[Chunk]:
    """Split a Markdown document at its "## " headings; split long sections at blank lines.

    Splitting by section keeps each chunk about one thing (shortages, storage, damage), so a
    search for shortages returns the shortage rules and not a whole document.
    """
    chunks: list[Chunk] = []
    heading, lines = "Introduction", []

    def finish() -> None:
        text = "\n".join(lines).strip()
        if not text:
            return
        paragraphs = text.split("\n\n")
        current = ""
        for paragraph in paragraphs:
            if current and len(current) + len(paragraph) > MAX_CHUNK_CHARS:
                chunks.append(Chunk(heading, current.strip()))
                current = ""
            current += paragraph + "\n\n"
        chunks.append(Chunk(heading, current.strip()))

    for line in body.splitlines():
        if line.startswith("## "):
            finish()
            heading, lines = line[3:].strip(), []
        elif not line.startswith("# "):  # the document title is stored separately
            lines.append(line)
    finish()
    return chunks


def to_vector(values: list[float]) -> str:
    """A vector in pgvector's text form, "[0.1,0.2,...]", passed as a normal %s parameter."""
    return "[" + ",".join(f"{value:.7g}" for value in values) + "]"


def add_document(conn: psycopg.Connection, document: Document, embedder: Embedder) -> int:
    """Save one document and its embedded chunks. Returns the number of chunks."""
    chunks = split_into_chunks(document.body)
    # The title and heading go into the embedded text too, so a chunk that only says
    # "Report within one business day" is still found by a search about shortages
    vectors = embedder.embed_documents(
        [f"{document.title}\n{chunk.heading}\n{chunk.text}" for chunk in chunks]
    )
    with conn.transaction():
        row = conn.execute(
            """
            INSERT INTO knowledge.documents (threepl_id, brand_id, kind, title, body)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
            """,
            (document.threepl_id, document.brand_id, document.kind, document.title, document.body),
        ).fetchone()
        document_id = row[0]
        for position, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True)):
            conn.execute(
                """
                INSERT INTO knowledge.chunks (document_id, threepl_id, brand_id, position,
                                              heading, text, embedding_model, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector)
                """,
                (
                    document_id,
                    document.threepl_id,
                    document.brand_id,
                    position,
                    chunk.heading,
                    chunk.text,
                    embedder.name,
                    to_vector(vector),
                ),
            )
    return len(chunks)


@dataclass
class KnowledgeBase:
    """Searches the knowledge base. Give it the agents' read-only connection."""

    conn: psycopg.Connection
    embedder: Embedder

    def search(self, query: str, scope: RunScope, limit: int = DEFAULT_LIMIT) -> list[Snippet]:
        """The chunks closest in meaning to the query, from this scope only.

        Scope rule (the same as the warehouse tools): always this 3PL only. A brand run sees
        the 3PL's procedures and its own brand's rules. A 3PL-wide run (brand_id None) sees
        the procedures and every brand's rules of that 3PL.
        """
        vector = to_vector(self.embedder.embed_query(query))
        rows = self.conn.execute(
            """
            SELECT d.title, c.heading, c.text
            FROM knowledge.chunks c
            JOIN knowledge.documents d ON d.id = c.document_id
            WHERE c.threepl_id = %s
              AND (%s::text IS NULL OR c.brand_id IS NULL OR c.brand_id = %s)
              AND c.embedding_model = %s
            ORDER BY c.embedding <=> %s::vector  -- cosine distance: smaller is closer
            LIMIT %s
            """,
            (scope.threepl_id, scope.brand_id, scope.brand_id, self.embedder.name, vector, limit),
        ).fetchall()
        return [Snippet(f"{title} > {heading}", text) for title, heading, text in rows]

    def retriever(self, scope: RunScope, limit: int = DEFAULT_LIMIT) -> Retriever:
        """A search function locked to one run's scope, for the context manager.

        The scope is fixed here, by the harness, so nothing in the run can widen it.
        """

        def retrieve(query: str) -> list[Snippet]:
            return self.search(query, scope, limit)

        return retrieve
