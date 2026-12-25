-- 009: RBAC / aislamiento Zero-PHI por rol y sandbox QA/Demo.
-- Aditiva e idempotente: usuarios demo (qa_demo + plan demo), casos is_demo y
-- contadores separados QA-CM / QA-CV sin tocar correlativos clinicos CM- / CV-.
BEGIN;

ALTER TABLE public.cardioasist_users
    ADD COLUMN IF NOT EXISTS is_demo boolean NOT NULL DEFAULT false;

ALTER TABLE public.cardioasist_users DROP CONSTRAINT IF EXISTS cardioasist_users_role_check;
ALTER TABLE public.cardioasist_users
    ADD CONSTRAINT cardioasist_users_role_check CHECK (
        role IN ('surgeon', 'researcher', 'admin', 'superadmin', 'qa_demo')
    );

ALTER TABLE public.cardioasist_users DROP CONSTRAINT IF EXISTS cardioasist_users_plan_tier_check;
ALTER TABLE public.cardioasist_users
    ADD CONSTRAINT cardioasist_users_plan_tier_check CHECK (
        plan_tier IN ('founder_courtesy', 'trial', 'resident', 'early_adopter', 'pro', 'demo')
    );

ALTER TABLE public.cardioasist_users DROP CONSTRAINT IF EXISTS chk_ca_users_demo_scope;
ALTER TABLE public.cardioasist_users
    ADD CONSTRAINT chk_ca_users_demo_scope CHECK (
        (is_demo AND role = 'qa_demo' AND plan_tier = 'demo')
        OR (NOT is_demo AND role <> 'qa_demo' AND plan_tier <> 'demo')
    );

ALTER TABLE public.cardioasist_cases
    ADD COLUMN IF NOT EXISTS is_demo boolean NOT NULL DEFAULT false;

ALTER TABLE public.cardioasist_cases DROP CONSTRAINT IF EXISTS chk_ca_cases_demo_code;
ALTER TABLE public.cardioasist_cases
    ADD CONSTRAINT chk_ca_cases_demo_code CHECK (
        (is_demo = false AND case_code NOT LIKE 'QA-%')
        OR (is_demo = true AND case_code LIKE 'QA-%')
    );

CREATE INDEX IF NOT EXISTS idx_ca_cases_demo_owner
    ON public.cardioasist_cases (is_demo, owner_user_id) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_ca_cases_owner_demo_date
    ON public.cardioasist_cases (owner_user_id, is_demo, surgery_date DESC) WHERE deleted_at IS NULL;

ALTER TABLE public.cardioasist_case_counters
    ADD COLUMN IF NOT EXISTS is_demo boolean NOT NULL DEFAULT false;
ALTER TABLE public.cardioasist_case_counters DROP CONSTRAINT IF EXISTS cardioasist_case_counters_pkey;
ALTER TABLE public.cardioasist_case_counters
    ADD CONSTRAINT cardioasist_case_counters_pkey PRIMARY KEY (is_demo, prefix, case_year);

COMMIT;
