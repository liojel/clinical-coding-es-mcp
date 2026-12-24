-- 007: pacientes con patologia medica / no quirurgica (codigo CM-YYYY-NNNN, seguimiento propio).
-- Aditiva e idempotente; los casos existentes quedan como 'quirurgico'.
BEGIN;

-- 1. Tipo de manejo + datos propios del caso medico
ALTER TABLE public.cardioasist_cases
    ADD COLUMN IF NOT EXISTS management_type text NOT NULL DEFAULT 'quirurgico';
ALTER TABLE public.cardioasist_cases
    ADD COLUMN IF NOT EXISTS evaluation_date date;
ALTER TABLE public.cardioasist_cases
    ADD COLUMN IF NOT EXISTS management_plan text;

ALTER TABLE public.cardioasist_cases DROP CONSTRAINT IF EXISTS chk_ca_cases_mgmt_type;
ALTER TABLE public.cardioasist_cases
    ADD CONSTRAINT chk_ca_cases_mgmt_type CHECK (management_type IN ('quirurgico', 'medico'));

ALTER TABLE public.cardioasist_cases DROP CONSTRAINT IF EXISTS chk_ca_cases_mgmt_plan;
ALTER TABLE public.cardioasist_cases
    ADD CONSTRAINT chk_ca_cases_mgmt_plan CHECK (
        management_plan IS NULL
        OR management_plan IN ('tratamiento_medico', 'vigilancia', 'derivacion', 'pendiente_decision')
    );

-- 2. Campos quirurgicos pasan a ser obligatorios solo si el manejo es quirurgico
ALTER TABLE public.cardioasist_cases ALTER COLUMN surgery_date DROP NOT NULL;
ALTER TABLE public.cardioasist_cases ALTER COLUMN primary_proc_code DROP NOT NULL;
ALTER TABLE public.cardioasist_cases ALTER COLUMN primary_proc_label DROP NOT NULL;
ALTER TABLE public.cardioasist_cases ALTER COLUMN approach DROP NOT NULL;

ALTER TABLE public.cardioasist_cases DROP CONSTRAINT IF EXISTS chk_ca_cases_surgical_fields;
ALTER TABLE public.cardioasist_cases
    ADD CONSTRAINT chk_ca_cases_surgical_fields CHECK (
        (management_type = 'medico' AND evaluation_date IS NOT NULL)
        OR (
            management_type = 'quirurgico'
            AND surgery_date IS NOT NULL
            AND primary_proc_code IS NOT NULL
            AND primary_proc_label IS NOT NULL
            AND approach IS NOT NULL
        )
    );

CREATE INDEX IF NOT EXISTS idx_ca_cases_mgmt
    ON public.cardioasist_cases (owner_user_id, management_type) WHERE deleted_at IS NULL;

-- 3. Contador anual por prefijo (CV / CM)
ALTER TABLE public.cardioasist_case_counters
    ADD COLUMN IF NOT EXISTS prefix text NOT NULL DEFAULT 'CV';
ALTER TABLE public.cardioasist_case_counters
    DROP CONSTRAINT IF EXISTS cardioasist_case_counters_pkey;
ALTER TABLE public.cardioasist_case_counters
    ADD CONSTRAINT cardioasist_case_counters_pkey PRIMARY KEY (prefix, case_year);

-- 4. Hitos de seguimiento propios del caso medico (1m, 3m) ademas de 30d/6m/1a/otro
ALTER TABLE public.cardioasist_followups
    DROP CONSTRAINT IF EXISTS cardioasist_followups_milestone_check;
ALTER TABLE public.cardioasist_followups
    ADD CONSTRAINT cardioasist_followups_milestone_check
    CHECK (milestone IN ('30d', '1m', '3m', '6m', '1a', 'otro'));

DROP INDEX IF EXISTS public.uq_ca_followup_milestone;
CREATE UNIQUE INDEX IF NOT EXISTS uq_ca_followup_milestone
    ON public.cardioasist_followups (case_id, milestone)
    WHERE milestone IN ('30d', '1m', '3m', '6m', '1a');

COMMIT;
