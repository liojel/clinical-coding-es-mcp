-- 011: Separar HTTP 405 Method Not Allowed de errores 4xx accionables en api_usage_daily.
-- Aditiva e idempotente; preserva todas las filas históricas con status_405_count = 0.
BEGIN;

ALTER TABLE public.api_usage_daily
    ADD COLUMN IF NOT EXISTS status_405_count integer NOT NULL DEFAULT 0
    CHECK (status_405_count >= 0);

COMMIT;
