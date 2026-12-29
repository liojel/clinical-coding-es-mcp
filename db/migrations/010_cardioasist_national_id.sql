-- 010: Cédula de identidad cifrada (AES-256-GCM + índice ciego HMAC-SHA256).
-- Aditiva e idempotente; preserva todos los casos existentes (NULL permitidos).
BEGIN;

ALTER TABLE public.cardioasist_cases
    ADD COLUMN IF NOT EXISTS phi_national_id_enc text,
    ADD COLUMN IF NOT EXISTS phi_national_id_blind_idx char(64);

CREATE INDEX IF NOT EXISTS idx_ca_cases_owner_nid_blind
    ON public.cardioasist_cases (owner_user_id, is_demo, phi_national_id_blind_idx)
    WHERE deleted_at IS NULL AND phi_national_id_blind_idx IS NOT NULL;

COMMIT;
