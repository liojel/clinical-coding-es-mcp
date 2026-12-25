-- 008: permitir casos quirurgicos en fase Pre-op (datos intra-operatorios opcionales).
-- La fecha de evaluacion sigue siendo obligatoria solo para manejo medico.
BEGIN;

ALTER TABLE public.cardioasist_cases DROP CONSTRAINT IF EXISTS chk_ca_cases_surgical_fields;
ALTER TABLE public.cardioasist_cases
    ADD CONSTRAINT chk_ca_cases_surgical_fields CHECK (
        management_type = 'quirurgico'
        OR evaluation_date IS NOT NULL
    );

COMMIT;
