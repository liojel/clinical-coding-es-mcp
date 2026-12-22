-- Migración opcional aditiva para nodo dedicado con pgvector (dimensión 384 — fastembed ONNX)
-- NO ejecutar en komodo-db (postgres:16-alpine sin pgvector).

CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE public.cie10_codes
    ADD COLUMN IF NOT EXISTS embedding vector(384);

ALTER TABLE public.loinc_terms
    ADD COLUMN IF NOT EXISTS embedding vector(384);

CREATE INDEX IF NOT EXISTS idx_cie10_embedding_hnsw
    ON public.cie10_codes USING hnsw (embedding vector_cosine_ops)
    WHERE embedding IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_loinc_embedding_hnsw
    ON public.loinc_terms USING hnsw (embedding vector_cosine_ops)
    WHERE embedding IS NOT NULL;
