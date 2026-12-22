-- Migración 003: Caché persistente AEMPS CIMA + preparación CardioAsist 1B y Tracking de API (Idea #2)
-- 100% idempotente y compatible con komodo-db (postgres:16-alpine)

CREATE TABLE IF NOT EXISTS public.cima_cache (
    cache_key         text PRIMARY KEY,
    operation         text NOT NULL CHECK (operation IN ('search', 'detail', 'ft_sections', 'ft_content')),
    lookup_value      text NOT NULL,
    payload           jsonb NOT NULL,
    source_updated_at timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    expires_at        timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cima_cache_expires
    ON public.cima_cache (expires_at);

CREATE INDEX IF NOT EXISTS idx_cima_cache_op_lookup
    ON public.cima_cache (operation, lookup_value);

-- Columnas retrocompatibles en api_keys para CardioAsist Fase 1B y tracking de clientes
ALTER TABLE public.api_keys
    ADD COLUMN IF NOT EXISTS client_label text,
    ADD COLUMN IF NOT EXISTS client_channel text NOT NULL DEFAULT 'usdt_selfserve',
    ADD COLUMN IF NOT EXISTS scopes jsonb NOT NULL DEFAULT '["clinical", "cima"]'::jsonb;

-- Tabla agregada diaria de uso de API (cero PII: sin queries, sin texto clínico ni IPs en claro)
CREATE TABLE IF NOT EXISTS public.api_usage_daily (
    id               bigserial PRIMARY KEY,
    usage_date       date NOT NULL DEFAULT CURRENT_DATE,
    actor_type       text NOT NULL CHECK (
        actor_type IN ('api_key', 'master', 'rapidapi', 'x402', 'cardioasist_session', 'public')
    ),
    api_key_id       bigint REFERENCES public.api_keys(id) ON DELETE SET NULL,
    endpoint         text NOT NULL,
    status_class     text NOT NULL CHECK (status_class IN ('2xx', '4xx', '5xx')),
    request_count    integer NOT NULL DEFAULT 0 CHECK (request_count >= 0),
    cache_hits       integer NOT NULL DEFAULT 0 CHECK (cache_hits >= 0),
    total_latency_ms bigint NOT NULL DEFAULT 0 CHECK (total_latency_ms >= 0),
    error_count      integer NOT NULL DEFAULT 0 CHECK (error_count >= 0),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_api_usage_daily UNIQUE NULLS NOT DISTINCT (
        usage_date, actor_type, api_key_id, endpoint, status_class
    )
);

CREATE INDEX IF NOT EXISTS idx_api_usage_daily_date
    ON public.api_usage_daily (usage_date DESC);

CREATE INDEX IF NOT EXISTS idx_api_usage_daily_key_date
    ON public.api_usage_daily (api_key_id, usage_date DESC);
