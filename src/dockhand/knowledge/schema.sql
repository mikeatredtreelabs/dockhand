-- Dockhand's knowledge base: each 3PL's written procedures and each brand's rules, split
-- into chunks with an embedding (a vector of numbers) per chunk for retrieval (RAG).
--
-- It lives in its own schema, "knowledge", because it belongs to Dockhand, not to the 3PL's
-- warehouse system: the 3PL writes it in Dockhand's console (Phase 5). That is also why
-- threepl_id and brand_id are plain text here rather than references to warehouse tables;
-- they will reference Dockhand's own tenant tables when those exist (Phase 5).
--
-- Every row carries threepl_id, and brand rows carry brand_id. brand_id NULL means the
-- document applies to all of the 3PL's brands (a procedure). Retrieval always filters on
-- both in the query itself, so one brand's run can never read another brand's rules.
--
-- Running this file deletes the knowledge base. Reset the warehouse first: it creates the
-- dockhand_agent role this file grants read access to.

-- pgvector adds the "vector" column type and distance operators such as <=>
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dockhand_agent') THEN
        RAISE EXCEPTION 'Reset the warehouse first: it creates the dockhand_agent role.';
    END IF;
END
$$;

DROP SCHEMA IF EXISTS knowledge CASCADE;
CREATE SCHEMA knowledge;

-- One document as the 3PL wrote it.
CREATE TABLE knowledge.documents (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    threepl_id TEXT NOT NULL,
    brand_id   TEXT,  -- NULL: applies to every brand of this 3PL
    kind       TEXT NOT NULL CHECK (kind IN ('procedure', 'brand_rules')),
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    -- A brand's rules must name the brand; a 3PL procedure must not
    CHECK ((kind = 'brand_rules') = (brand_id IS NOT NULL))
);

-- One searchable section of a document, with its embedding.
CREATE TABLE knowledge.chunks (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id     BIGINT NOT NULL REFERENCES knowledge.documents (id) ON DELETE CASCADE,
    -- Copied from the document so the scope filter needs no join
    threepl_id      TEXT NOT NULL,
    brand_id        TEXT,
    position        INTEGER NOT NULL,  -- order within the document
    heading         TEXT NOT NULL,
    text            TEXT NOT NULL,
    -- Which model made the vector. Vectors from different models cannot be compared, so
    -- searches only look at vectors from the model they use.
    embedding_model TEXT NOT NULL,
    -- 384 numbers: the size of BAAI/bge-small-en-v1.5's vectors (decision 0004)
    embedding       public.vector(384) NOT NULL,
    UNIQUE (document_id, position)
);

-- No vector index yet. With a few hundred chunks, comparing the query with every chunk
-- takes under a millisecond; an index (HNSW) is worth adding at tens of thousands.

-- The agents' read-only user can search the knowledge base but not change it
GRANT USAGE ON SCHEMA knowledge TO dockhand_agent;
GRANT SELECT ON knowledge.documents, knowledge.chunks TO dockhand_agent;
