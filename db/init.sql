-- Esquema inicial de Codificación Clínica en Español (MVP 1 — Opción B)
-- 100% compatible con komodo-db (postgres:16-alpine)
-- Extensiones requeridas: unaccent, pg_trgm (pgvector es opcional vía init_pgvector_optional.sql)

CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Wrapper IMMUTABLE de unaccent para habilitar columnas generadas e índices GIN/trigramas
CREATE OR REPLACE FUNCTION public.f_unaccent(input_text text)
RETURNS text
LANGUAGE sql
IMMUTABLE
STRICT
PARALLEL SAFE
AS $$
    SELECT public.unaccent('public.unaccent', input_text);
$$;

-- Configuración de búsqueda de texto completo (FTS) en español sin tildes
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_ts_config c
        JOIN pg_namespace n ON n.oid = c.cfgnamespace
        WHERE n.nspname = 'public' AND c.cfgname = 'es_unaccent'
    ) THEN
        CREATE TEXT SEARCH CONFIGURATION public.es_unaccent (COPY = pg_catalog.spanish);
        ALTER TEXT SEARCH CONFIGURATION public.es_unaccent
            ALTER MAPPING FOR hword, hword_part, word
            WITH public.unaccent, spanish_stem;
    END IF;
END
$$;

-- Metadatos e integridad SHA-256 de cada catálogo cargado
CREATE TABLE IF NOT EXISTS public.catalog_metadata (
    catalog_key   text PRIMARY KEY,
    version       text NOT NULL,
    source        text NOT NULL,
    source_file   text NOT NULL,
    sha256        text NOT NULL CHECK (char_length(sha256) = 64),
    record_count  integer NOT NULL DEFAULT 0 CHECK (record_count >= 0),
    loaded_at     timestamptz NOT NULL DEFAULT now()
);

-- Catálogo unificado CIE-10-ES (Diagnósticos ICD-10-CM y Procedimientos ICD-10-PCS)
CREATE TABLE IF NOT EXISTS public.cie10_codes (
    id                    bigserial PRIMARY KEY,
    code                  text NOT NULL,
    code_compact          text NOT NULL,
    code_type             text NOT NULL CHECK (code_type IN ('diagnostico', 'procedimiento')),
    title                 text NOT NULL,
    parent_code           text,
    chapter               text,
    section               text,
    billable              boolean NOT NULL DEFAULT true,
    requires_seventh_char boolean NOT NULL DEFAULT false,
    seventh_char_notes    jsonb NOT NULL DEFAULT '{}'::jsonb,
    excludes1             jsonb NOT NULL DEFAULT '[]'::jsonb,
    excludes2             jsonb NOT NULL DEFAULT '[]'::jsonb,
    includes_notes        jsonb NOT NULL DEFAULT '[]'::jsonb,
    extra_notes           jsonb NOT NULL DEFAULT '{}'::jsonb,
    edition               text NOT NULL,
    source                text NOT NULL,
    search_text           text NOT NULL,
    search_text_norm      text GENERATED ALWAYS AS (lower(public.f_unaccent(search_text))) STORED,
    search_tsv            tsvector GENERATED ALWAYS AS (to_tsvector('public.es_unaccent', search_text)) STORED,
    updated_at            timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_cie10_type_code UNIQUE (code_type, code)
);

CREATE INDEX IF NOT EXISTS idx_cie10_type_compact
    ON public.cie10_codes (code_type, code_compact);

CREATE INDEX IF NOT EXISTS idx_cie10_type_billable
    ON public.cie10_codes (code_type, billable);

CREATE INDEX IF NOT EXISTS idx_cie10_parent
    ON public.cie10_codes (code_type, parent_code);

CREATE INDEX IF NOT EXISTS idx_cie10_search_tsv
    ON public.cie10_codes USING gin (search_tsv);

CREATE INDEX IF NOT EXISTS idx_cie10_search_trgm
    ON public.cie10_codes USING gin (search_text_norm gin_trgm_ops);

-- Catálogo LOINC en español con variantes lingüísticas oficiales (es, ar, mx)
CREATE TABLE IF NOT EXISTS public.loinc_terms (
    id                 bigserial PRIMARY KEY,
    loinc_num          text NOT NULL,
    region             text NOT NULL CHECK (region IN ('es', 'ar', 'mx')),
    linguistic_variant text NOT NULL,
    long_common_name   text NOT NULL,
    short_name         text,
    component          text,
    property           text,
    time_aspect        text,
    system_specimen    text,
    scale_type         text,
    method_type        text,
    loinc_class        text,
    related_names      text,
    status             text,
    version            text NOT NULL,
    source             text NOT NULL,
    search_text        text NOT NULL,
    search_text_norm   text GENERATED ALWAYS AS (lower(public.f_unaccent(search_text))) STORED,
    search_tsv         tsvector GENERATED ALWAYS AS (to_tsvector('public.es_unaccent', search_text)) STORED,
    updated_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_loinc_num_region UNIQUE (loinc_num, region)
);

CREATE INDEX IF NOT EXISTS idx_loinc_num
    ON public.loinc_terms (loinc_num);

CREATE INDEX IF NOT EXISTS idx_loinc_region
    ON public.loinc_terms (region);

CREATE INDEX IF NOT EXISTS idx_loinc_search_tsv
    ON public.loinc_terms USING gin (search_tsv);

CREATE INDEX IF NOT EXISTS idx_loinc_search_trgm
    ON public.loinc_terms USING gin (search_text_norm gin_trgm_ops);

-- Caché persistente de consultas WHO ICD-API (CIE-11) para operar sin contenedor local pesado
CREATE TABLE IF NOT EXISTS public.icd11_cache (
    cache_key    text PRIMARY KEY,
    operation    text NOT NULL CHECK (operation IN ('search', 'validate', 'entity')),
    release      text NOT NULL,
    lookup_value text NOT NULL,
    payload      jsonb NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_icd11_cache_expires
    ON public.icd11_cache (expires_at);

-- Monetización soberana 100% sin PayPal (USDT BEP-20 / DePay / x402 Base)
CREATE TABLE IF NOT EXISTS public.api_keys (
    id            bigserial PRIMARY KEY,
    key_prefix    text NOT NULL,
    key_hash      text NOT NULL UNIQUE CHECK (char_length(key_hash) = 64),
    plan          text NOT NULL CHECK (plan IN ('pro', 'ultra', 'mega', 'custom')),
    monthly_quota integer NOT NULL CHECK (monthly_quota > 0),
    requests_used integer NOT NULL DEFAULT 0 CHECK (requests_used >= 0),
    payer_wallet  text,
    payer_email   text,
    is_active      boolean NOT NULL DEFAULT true,
    client_label   text,
    client_channel text NOT NULL DEFAULT 'usdt_selfserve',
    scopes         jsonb NOT NULL DEFAULT '["clinical", "cima"]'::jsonb,
    created_at     timestamptz NOT NULL DEFAULT now(),
    expires_at     timestamptz NOT NULL,
    last_used_at   timestamptz
);

CREATE INDEX IF NOT EXISTS idx_api_keys_active_expires
    ON public.api_keys (is_active, expires_at);

CREATE TABLE IF NOT EXISTS public.payment_orders (
    id               bigserial PRIMARY KEY,
    tx_hash          text NOT NULL UNIQUE,
    network          text NOT NULL CHECK (network IN ('bsc-usdt', 'base-x402', 'depay')),
    plan             text NOT NULL,
    amount_usd       numeric(12, 6) NOT NULL CHECK (amount_usd > 0),
    payer_wallet     text,
    recipient_wallet text NOT NULL,
    api_key_id       bigint REFERENCES public.api_keys(id) ON DELETE SET NULL,
    raw_metadata     jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_payment_orders_created
    ON public.payment_orders (created_at DESC);

-- Caché persistente AEMPS CIMA (Fase 1A) con soporte stale-while-error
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
