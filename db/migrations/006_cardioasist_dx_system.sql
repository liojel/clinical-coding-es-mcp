-- 006: sistema de codificación del diagnóstico principal (CIE-10-ES DX o CIE-11 OMS).
-- Aditiva e idempotente; los casos existentes quedan como CIE10-DX.
BEGIN;

ALTER TABLE public.cardioasist_cases
    ADD COLUMN IF NOT EXISTS primary_dx_system text NOT NULL DEFAULT 'CIE10-DX';

ALTER TABLE public.cardioasist_cases
    DROP CONSTRAINT IF EXISTS chk_ca_cases_dx_system;
ALTER TABLE public.cardioasist_cases
    ADD CONSTRAINT chk_ca_cases_dx_system CHECK (primary_dx_system IN ('CIE10-DX', 'CIE11'));

COMMIT;
