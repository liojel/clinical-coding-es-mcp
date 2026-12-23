-- Migración 005: CardioAsist v2 — Monetización (Bloques 1 y 2), Registro Multi-Médico,
-- Recuperación de Contraseña (Mailjet/Ops) y Vínculo SSO Komodo
-- 100% idempotente y compatible con komodo-db (postgres:16-alpine)

-- 1. Ampliar constraint de role para incluir superadmin
DO $$
DECLARE
    con_name text;
BEGIN
    FOR con_name IN
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_attribute a
          ON a.attrelid = c.conrelid
         AND a.attnum = ANY (c.conkey)
        WHERE c.conrelid = 'public.cardioasist_users'::regclass
          AND c.contype = 'c'
          AND a.attname = 'role'
    LOOP
        EXECUTE format('ALTER TABLE public.cardioasist_users DROP CONSTRAINT %I', con_name);
    END LOOP;
    ALTER TABLE public.cardioasist_users
        ADD CONSTRAINT cardioasist_users_role_check
        CHECK (role IN ('surgeon', 'researcher', 'admin', 'superadmin'));
END $$;

-- 2. Columnas de perfil profesional, auditoría, planes y vínculo SSO Komodo
ALTER TABLE public.cardioasist_users
    ADD COLUMN IF NOT EXISTS email text,
    ADD COLUMN IF NOT EXISTS country text NOT NULL DEFAULT 'VE',
    ADD COLUMN IF NOT EXISTS specialty text NOT NULL DEFAULT 'Cirugía Cardiovascular',
    ADD COLUMN IF NOT EXISTS license_number text,
    ADD COLUMN IF NOT EXISTS audit_status text NOT NULL DEFAULT 'pending_audit',
    ADD COLUMN IF NOT EXISTS plan_tier text NOT NULL DEFAULT 'trial',
    ADD COLUMN IF NOT EXISTS billing_cycle text,
    ADD COLUMN IF NOT EXISTS is_early_adopter boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS trial_case_limit integer NOT NULL DEFAULT 5,
    ADD COLUMN IF NOT EXISTS trial_ends_at timestamptz,
    ADD COLUMN IF NOT EXISTS subscription_expires_at timestamptz,
    ADD COLUMN IF NOT EXISTS audit_notes text,
    ADD COLUMN IF NOT EXISTS komodo_username text,
    ADD COLUMN IF NOT EXISTS komodo_phone text;

-- Asegurar constraints idempotentes para las columnas nuevas
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.cardioasist_users'::regclass
          AND conname = 'cardioasist_users_audit_status_check'
    ) THEN
        ALTER TABLE public.cardioasist_users
            ADD CONSTRAINT cardioasist_users_audit_status_check
            CHECK (audit_status IN ('pending_audit', 'approved', 'resident_verified', 'suspended'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.cardioasist_users'::regclass
          AND conname = 'cardioasist_users_plan_tier_check'
    ) THEN
        ALTER TABLE public.cardioasist_users
            ADD CONSTRAINT cardioasist_users_plan_tier_check
            CHECK (plan_tier IN ('founder_courtesy', 'trial', 'resident', 'early_adopter', 'pro'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.cardioasist_users'::regclass
          AND conname = 'cardioasist_users_billing_cycle_check'
    ) THEN
        ALTER TABLE public.cardioasist_users
            ADD CONSTRAINT cardioasist_users_billing_cycle_check
            CHECK (billing_cycle IS NULL OR billing_cycle IN ('monthly', 'annual'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.cardioasist_users'::regclass
          AND conname = 'cardioasist_users_trial_case_limit_check'
    ) THEN
        ALTER TABLE public.cardioasist_users
            ADD CONSTRAINT cardioasist_users_trial_case_limit_check
            CHECK (trial_case_limit >= 0);
    END IF;
END $$;

-- 3. Índices únicos parciales (email, colegiado normalizado por país, teléfono Komodo)
CREATE UNIQUE INDEX IF NOT EXISTS uq_ca_users_email_lower
    ON public.cardioasist_users (lower(email))
    WHERE email IS NOT NULL AND btrim(email) <> '';

CREATE UNIQUE INDEX IF NOT EXISTS uq_ca_users_license_norm
    ON public.cardioasist_users (
        upper(country),
        upper(regexp_replace(license_number, '[^A-Za-z0-9]', '', 'g'))
    )
    WHERE license_number IS NOT NULL AND btrim(license_number) <> '';

CREATE INDEX IF NOT EXISTS idx_ca_users_audit_plan
    ON public.cardioasist_users (audit_status, plan_tier);

CREATE UNIQUE INDEX IF NOT EXISTS uq_ca_users_komodo_phone
    ON public.cardioasist_users (komodo_phone)
    WHERE komodo_phone IS NOT NULL AND btrim(komodo_phone) <> '';

-- 4. Preservar intacta a la fundadora dra.cardio y cuentas admin/superadmin
UPDATE public.cardioasist_users
SET plan_tier = 'founder_courtesy',
    audit_status = 'approved',
    updated_at = now()
WHERE lower(username) = 'dra.cardio' OR role IN ('admin', 'superadmin');

UPDATE public.cardioasist_users
SET trial_ends_at = created_at + interval '30 days'
WHERE plan_tier = 'trial' AND trial_ends_at IS NULL;

-- 5. Tokens de restablecimiento de contraseña (solo hash SHA-256)
CREATE TABLE IF NOT EXISTS public.cardioasist_password_resets (
    id         bigserial PRIMARY KEY,
    user_id    bigint NOT NULL REFERENCES public.cardioasist_users(id) ON DELETE CASCADE,
    token_hash char(64) NOT NULL UNIQUE,
    issued_by  text NOT NULL DEFAULT 'self' CHECK (issued_by IN ('self', 'admin')),
    expires_at timestamptz NOT NULL,
    used_at    timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ca_pwd_resets_user
    ON public.cardioasist_password_resets (user_id, created_at DESC);

-- 6. Ledger de suscripciones y pagos CardioAsist v2 (SIN PayPal)
CREATE TABLE IF NOT EXISTS public.cardioasist_subscriptions (
    id                bigserial PRIMARY KEY,
    user_id           bigint NOT NULL REFERENCES public.cardioasist_users(id) ON DELETE CASCADE,
    plan_tier         text NOT NULL CHECK (plan_tier IN ('resident', 'early_adopter', 'pro')),
    billing_cycle     text NOT NULL CHECK (billing_cycle IN ('monthly', 'annual')),
    payment_method    text NOT NULL CHECK (
        payment_method IN ('pago_movil_bdv', 'bsc_usdc', 'bsc_usdt', 'depay_web3', 'admin_grant')
    ),
    payment_reference text NOT NULL UNIQUE,
    amount_usd        numeric(10,2) NOT NULL CHECK (amount_usd >= 0),
    amount_ves        numeric(14,2),
    bcv_rate          numeric(12,4),
    currency          text NOT NULL,
    status            text NOT NULL DEFAULT 'confirmed'
                      CHECK (status IN ('pending', 'confirmed', 'rejected')),
    period_start      timestamptz NOT NULL DEFAULT now(),
    period_end        timestamptz NOT NULL,
    payer_wallet      text,
    meta              jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ca_subs_user
    ON public.cardioasist_subscriptions (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_ca_subs_created
    ON public.cardioasist_subscriptions (created_at DESC);
