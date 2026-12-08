# 0004: Embeddings from a small local model (fastembed)

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Phase 2's context manager (component 4) retrieves the procedures and brand rules relevant to each run (RAG). Searching by meaning needs an embedding model, which turns text into a vector of numbers. PostgreSQL with pgvector is already in place (decision 0001).

Anthropic does not offer an embedding model, so this cannot come from the Claude subscription used for development (decision 0003). Anthropic's documentation points to Voyage AI. AGENTS.md makes any new library an owner decision.

## Options considered

| Option | For | Against |
|---|---|---|
| Local model through the `fastembed` library (`BAAI/bge-small-en-v1.5`) | Free; no account or key; text never leaves the machine; small and fast on a CPU; MIT licence | A new library and its dependencies (ONNX Runtime, NumPy, Hugging Face downloader); about 130 MB downloaded on first use; good but not top-of-class quality |
| Voyage AI (hosted) | Higher quality; 200 million free tokens, then about $0.02 per million tokens (voyage-4-lite) | A second account and API key; demo data sent to an outside service; against keeping development key-free |
| PostgreSQL full-text search, no embeddings | No new library | Matches words, not meaning ("fewer units arrived" does not find "shortage"); skips the RAG Phase 2 is meant to show |

## Decision

Use `fastembed` with `BAAI/bge-small-en-v1.5` (384 numbers per vector). Approved by Mike on 2026-12-08.

## Consequences

- The rest of the code depends on a small `Embedder` interface (`harness/embeddings.py`), so moving to a hosted provider for the public demo means one new class and reloading the knowledge base.
- Each chunk stores the name of the model that made its vector, and searches only compare vectors from the same model.
- Tests use a fake embedder (words hashed into a vector), so CI downloads no model and needs no network beyond installing packages.
- Supply chain: `fastembed` brought 18 new packages, pinned in `uv.lock`. The model files are downloaded from Hugging Face on first use into fastembed's cache folder (in the system temp folder by default, so it may be downloaded again after a cleanup).
- The schema's `vector(384)` column is tied to this model's size. A model with a different size needs a schema change and a reload.
