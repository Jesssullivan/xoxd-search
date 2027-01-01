-- 0005: the stored local index (TIN-8889).
--
-- local_docs holds what the readers of xoxd_search/sources/ bring in: tools,
-- events, notices and news of Lewiston-Auburn, Maine. local_source_state holds
-- one row of run state per source. Only `python -m xoxd_search.ingest` writes
-- either table. Both are new, so an image without this migration's code runs
-- unchanged.
--
-- The embedding is the bge-m3 space of migration 0002 with its tag in
-- embed_model. Neighbours never cross two tags.
--
-- pg_trgm gives the typing-mistake leg. It is a trusted extension since
-- PostgreSQL 13, so a role with CREATE on the database can add it. When it
-- cannot be added this migration raises the WARNING below and goes on: the
-- code checks pg_extension and answers by full text and neighbours alone. Once
-- an administrator runs CREATE EXTENSION pg_trgm the leg works with no new
-- migration. Its index is then optional:
--   CREATE INDEX idx_local_docs_title_trgm ON local_docs USING gin (title gin_trgm_ops);
CREATE TABLE local_docs (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('tool', 'event', 'business', 'news', 'page', 'notice')),
    title TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    -- Words a visitor may type for the item, such as the jobs a tool does.
    -- Matched, never shown.
    match_terms TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    place TEXT NOT NULL DEFAULT '',
    starts_at TIMESTAMPTZ,
    ends_at TIMESTAMPTZ,
    published_at TIMESTAMPTZ,
    fetched_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    licence_note TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    tsv TSVECTOR GENERATED ALWAYS AS (
        setweight(to_tsvector('english'::regconfig, title), 'A')
        -- Every tool, notice and headline of a source names the same place,
        -- which ties no single one of them to a query.
        || setweight(to_tsvector('english'::regconfig, match_terms || ' '
            || CASE WHEN kind IN ('tool', 'notice', 'news') THEN '' ELSE place END), 'B')
        || setweight(to_tsvector('english'::regconfig, text), 'D')
    ) STORED,
    embedding halfvec(1024),
    embed_model TEXT,
    UNIQUE (source, url)
);

CREATE INDEX idx_local_docs_tsv ON local_docs USING gin (tsv);
CREATE INDEX idx_local_docs_expires ON local_docs (expires_at);
CREATE INDEX idx_local_docs_kind_starts ON local_docs (kind, starts_at);
CREATE INDEX idx_local_docs_embedding_hnsw ON local_docs
    USING hnsw (embedding halfvec_cosine_ops) WITH (m = 16, ef_construction = 64);

CREATE TABLE local_source_state (
    source TEXT PRIMARY KEY,
    last_attempt_at TIMESTAMPTZ NOT NULL,
    last_success_at TIMESTAMPTZ,
    items INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);

DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS pg_trgm;
    CREATE INDEX idx_local_docs_title_trgm ON local_docs USING gin (title gin_trgm_ops);
EXCEPTION WHEN OTHERS THEN
    RAISE WARNING 'pg_trgm is NOT available (%): local search runs without typing-mistake matching, by full text and neighbours only. An administrator can run CREATE EXTENSION pg_trgm in this database.', SQLERRM;
END
$$;
