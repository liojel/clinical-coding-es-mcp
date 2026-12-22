-- Migración 002: Monetización soberana 100% sin PayPal
-- Tablas para llaves API prepagadas (USDT BEP-20 / DePay) y auditoría de pagos (incluye x402 Base)
-- Compatible con komodo-db (postgres:16-alpine)

CREATE TABLE IF NOT EXISTS public.api_keys (
    id            bigserial PRIMARY KEY,
    key_prefix    text NOT NULL,
    key_hash      text NOT NULL UNIQUE CHECK (char_length(key_hash) = 64),
    plan          text NOT NULL CHECK (plan IN ('pro', 'ultra', 'mega', 'custom')),
    monthly_quota integer NOT NULL CHECK (monthly_quota > 0),
    requests_used integer NOT NULL DEFAULT 0 CHECK (requests_used >= 0),
    payer_wallet  text,
    payer_email   text,
    is_active     boolean NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL,
    last_used_at  timestamptz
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
