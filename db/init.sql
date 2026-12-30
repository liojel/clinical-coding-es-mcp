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
    status_405_count integer NOT NULL DEFAULT 0 CHECK (status_405_count >= 0),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_api_usage_daily UNIQUE NULLS NOT DISTINCT (
        usage_date, actor_type, api_key_id, endpoint, status_class
    )
);

CREATE INDEX IF NOT EXISTS idx_api_usage_daily_date
    ON public.api_usage_daily (usage_date DESC);

CREATE INDEX IF NOT EXISTS idx_api_usage_daily_key_date
    ON public.api_usage_daily (api_key_id, usage_date DESC);

-- CardioAsist v2 — Registro Quirúrgico Cardiovascular + Auditoría Cero-PHI (Migraciones 004 y 005)
CREATE TABLE IF NOT EXISTS public.cardioasist_users (
    id                      bigserial PRIMARY KEY,
    username                text NOT NULL UNIQUE,
    display_name            text NOT NULL,
    role                    text NOT NULL DEFAULT 'surgeon'
                            CHECK (role IN ('surgeon', 'researcher', 'admin', 'superadmin', 'qa_demo')),
    password_hash           text NOT NULL,
    linked_api_key_id       bigint REFERENCES public.api_keys(id) ON DELETE SET NULL,
    is_active               boolean NOT NULL DEFAULT true,
    must_change_password    boolean NOT NULL DEFAULT false,
    email                   text,
    country                 text NOT NULL DEFAULT 'VE',
    specialty               text NOT NULL DEFAULT 'Cirugía Cardiovascular',
    license_number          text,
    audit_status            text NOT NULL DEFAULT 'pending_audit'
                            CHECK (audit_status IN ('pending_audit', 'approved', 'resident_verified', 'suspended')),
    plan_tier               text NOT NULL DEFAULT 'trial'
                            CHECK (plan_tier IN ('founder_courtesy', 'trial', 'resident', 'early_adopter', 'pro', 'demo')),
    billing_cycle           text
                            CHECK (billing_cycle IS NULL OR billing_cycle IN ('monthly', 'annual')),
    is_early_adopter        boolean NOT NULL DEFAULT false,
    is_demo                 boolean NOT NULL DEFAULT false,
    trial_case_limit        integer NOT NULL DEFAULT 5 CHECK (trial_case_limit >= 0),
    trial_ends_at           timestamptz,
    subscription_expires_at timestamptz,
    audit_notes             text,
    komodo_username         text,
    komodo_phone            text,
    last_login_at           timestamptz,
    created_at              timestamptz NOT NULL DEFAULT now(),
    updated_at              timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT chk_ca_users_demo_scope CHECK (
        (is_demo AND role = 'qa_demo' AND plan_tier = 'demo')
        OR (NOT is_demo AND role <> 'qa_demo' AND plan_tier <> 'demo')
    )
);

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

CREATE TABLE IF NOT EXISTS public.cardioasist_case_counters (
    is_demo    boolean NOT NULL DEFAULT false,
    prefix     text NOT NULL DEFAULT 'CV',
    case_year  smallint NOT NULL,
    last_seq   integer NOT NULL DEFAULT 0 CHECK (last_seq >= 0),
    PRIMARY KEY (is_demo, prefix, case_year)
);

CREATE TABLE IF NOT EXISTS public.cardioasist_cases (
    id                         bigserial PRIMARY KEY,
    case_code                  text NOT NULL UNIQUE,
    owner_user_id              bigint NOT NULL REFERENCES public.cardioasist_users(id),
    is_demo                    boolean NOT NULL DEFAULT false,
    record_status              text NOT NULL DEFAULT 'draft'
                               CHECK (record_status IN ('draft', 'completed', 'archived')),
    phi_full_name_enc          text NOT NULL,
    phi_medical_record_enc     text NOT NULL,
    phi_hospital_enc           text,
    phi_mrn_blind_idx          char(64),
    phi_national_id_enc        text,
    phi_national_id_blind_idx  char(64),
    age_years                  smallint NOT NULL CHECK (age_years BETWEEN 0 AND 120),
    sex                        char(1) NOT NULL CHECK (sex IN ('M', 'F', 'O')),
    weight_kg                  numeric(5,2) CHECK (weight_kg BETWEEN 1 AND 350),
    height_cm                  numeric(5,1) CHECK (height_cm BETWEEN 30 AND 250),
    bmi                        numeric(4,1) GENERATED ALWAYS AS (
                                   CASE
                                       WHEN weight_kg IS NOT NULL AND height_cm IS NOT NULL AND height_cm > 0
                                       THEN round((weight_kg / ((height_cm / 100.0) * (height_cm / 100.0)))::numeric, 1)
                                       ELSE NULL
                                   END
                               ) STORED,
    branch                     text NOT NULL CHECK (branch IN ('cardiac', 'vascular')),
    priority                   text NOT NULL CHECK (priority IN ('electiva', 'urgencia', 'emergencia')),
    primary_dx_code            text NOT NULL,
    primary_dx_label           text NOT NULL,
    primary_dx_system          text NOT NULL DEFAULT 'CIE10-DX'
        CONSTRAINT chk_ca_cases_dx_system CHECK (primary_dx_system IN ('CIE10-DX', 'CIE11')),
    secondary_dx_codes         jsonb NOT NULL DEFAULT '[]'::jsonb,
    comorb_hta                 boolean NOT NULL DEFAULT false,
    comorb_dm                  boolean NOT NULL DEFAULT false,
    comorb_dm_insulin          boolean NOT NULL DEFAULT false,
    comorb_dyslipidemia        boolean NOT NULL DEFAULT false,
    comorb_smoking             text NOT NULL DEFAULT 'nunca'
                               CHECK (comorb_smoking IN ('nunca', 'exfumador', 'activo')),
    comorb_ckd                 boolean NOT NULL DEFAULT false,
    preop_creatinine_mg_dl     numeric(5,2) CHECK (preop_creatinine_mg_dl BETWEEN 0.1 AND 30),
    comorb_copd                boolean NOT NULL DEFAULT false,
    comorb_afib                boolean NOT NULL DEFAULT false,
    comorb_prior_stroke        boolean NOT NULL DEFAULT false,
    comorb_prior_cv_surgery    boolean NOT NULL DEFAULT false,
    lvef_pct                   smallint CHECK (lvef_pct BETWEEN 5 AND 90),
    nyha_class                 smallint CHECK (nyha_class BETWEEN 1 AND 4),
    euroscore2_pct             numeric(5,2) CHECK (euroscore2_pct BETWEEN 0 AND 100),
    ccs_angina_class           smallint CHECK (ccs_angina_class BETWEEN 0 AND 4),
    preop_critical_state       boolean NOT NULL DEFAULT false,
    vascular_territory         text CHECK (vascular_territory IN (
                                   'aortico', 'carotideo', 'aortoiliaco', 'femoropopliteo',
                                   'infrapopliteo', 'acceso_dialisis', 'venoso', 'otro'
                               )),
    rutherford_grade           smallint CHECK (rutherford_grade BETWEEN 0 AND 6),
    fontaine_stage             text CHECK (fontaine_stage IN ('I', 'IIa', 'IIb', 'III', 'IV')),
    preop_abi                  numeric(4,2) CHECK (preop_abi BETWEEN 0 AND 2.5),
    management_type            text NOT NULL DEFAULT 'quirurgico'
        CONSTRAINT chk_ca_cases_mgmt_type CHECK (management_type IN ('quirurgico', 'medico')),
    evaluation_date            date,
    management_plan            text
        CONSTRAINT chk_ca_cases_mgmt_plan CHECK (
            management_plan IS NULL
            OR management_plan IN ('tratamiento_medico', 'vigilancia', 'derivacion', 'pendiente_decision')
        ),
    surgery_date               date,
    primary_proc_code          text,
    primary_proc_label         text,
    associated_procs           jsonb NOT NULL DEFAULT '[]'::jsonb,
    approach                   text CHECK (approach IN (
                                   'esternotomia', 'minitoracotomia', 'abierto', 'endovascular', 'hibrido'
                               )),
    surgery_duration_min       integer CHECK (surgery_duration_min BETWEEN 1 AND 2400),
    cpb_time_min               integer CHECK (cpb_time_min BETWEEN 0 AND 1200),
    cross_clamp_time_min       integer CHECK (cross_clamp_time_min BETWEEN 0 AND 900),
    devices_json               jsonb NOT NULL DEFAULT '[]'::jsonb,
    estimated_blood_loss_ml    integer CHECK (estimated_blood_loss_ml BETWEEN 0 AND 20000),
    rbc_units                  smallint NOT NULL DEFAULT 0 CHECK (rbc_units BETWEEN 0 AND 50),
    ffp_units                  smallint NOT NULL DEFAULT 0 CHECK (ffp_units BETWEEN 0 AND 50),
    platelet_units             smallint NOT NULL DEFAULT 0 CHECK (platelet_units BETWEEN 0 AND 50),
    icu_days                   numeric(5,1) CHECK (icu_days BETWEEN 0 AND 365),
    hospital_los_days          numeric(5,1) CHECK (hospital_los_days BETWEEN 0 AND 365),
    ventilation_hours          numeric(6,1) CHECK (ventilation_hours BETWEEN 0 AND 5000),
    comp_bleeding_reop         boolean NOT NULL DEFAULT false,
    comp_postop_afib           boolean NOT NULL DEFAULT false,
    comp_aki                   boolean NOT NULL DEFAULT false,
    comp_infection_mediast     boolean NOT NULL DEFAULT false,
    comp_stroke_tia            boolean NOT NULL DEFAULT false,
    comp_graft_thrombosis      boolean NOT NULL DEFAULT false,
    comp_major_amputation      boolean NOT NULL DEFAULT false,
    discharge_status           text CHECK (discharge_status IN ('vivo', 'fallecido', 'traslado', 'en_curso')),
    mortality_30d              boolean,
    phi_evolution_notes_enc    text,
    extra_protocol_data        jsonb NOT NULL DEFAULT '{}'::jsonb,
    deleted_at                 timestamptz,
    created_at                 timestamptz NOT NULL DEFAULT now(),
    updated_at                 timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT chk_ca_cases_surgical_fields CHECK (
        management_type = 'quirurgico'
        OR evaluation_date IS NOT NULL
    ),
    CONSTRAINT chk_ca_cases_demo_code CHECK (
        (is_demo = false AND case_code NOT LIKE 'QA-%')
        OR (is_demo = true AND case_code LIKE 'QA-%')
    )
);

CREATE INDEX IF NOT EXISTS idx_ca_cases_mgmt
    ON public.cardioasist_cases (owner_user_id, management_type) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_ca_cases_demo_owner
    ON public.cardioasist_cases (is_demo, owner_user_id) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_ca_cases_owner_demo_date
    ON public.cardioasist_cases (owner_user_id, is_demo, surgery_date DESC) WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_ca_cases_owner_date
    ON public.cardioasist_cases (owner_user_id, surgery_date DESC) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_ca_cases_branch_date
    ON public.cardioasist_cases (branch, surgery_date DESC) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_ca_cases_mrn_blind
    ON public.cardioasist_cases (owner_user_id, phi_mrn_blind_idx) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_ca_cases_owner_nid_blind
    ON public.cardioasist_cases (owner_user_id, is_demo, phi_national_id_blind_idx)
    WHERE deleted_at IS NULL AND phi_national_id_blind_idx IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_ca_cases_extra_gin
    ON public.cardioasist_cases USING gin (extra_protocol_data jsonb_path_ops);

CREATE TABLE IF NOT EXISTS public.cardioasist_followups (
    id               bigserial PRIMARY KEY,
    case_id          bigint NOT NULL REFERENCES public.cardioasist_cases(id) ON DELETE CASCADE,
    milestone        text NOT NULL CHECK (milestone IN ('30d', '1m', '3m', '6m', '1a', 'otro')),
    followup_date    date NOT NULL,
    vital_status     text NOT NULL CHECK (vital_status IN ('vivo', 'fallecido', 'perdido')),
    nyha_class       smallint CHECK (nyha_class BETWEEN 1 AND 4),
    rutherford_grade smallint CHECK (rutherford_grade BETWEEN 0 AND 6),
    graft_patency    text CHECK (graft_patency IN ('permeable', 'estenosis', 'ocluido', 'no_aplica')),
    readmission      boolean NOT NULL DEFAULT false,
    reintervention   boolean NOT NULL DEFAULT false,
    phi_notes_enc    text,
    extra_data       jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_ca_followup_milestone
    ON public.cardioasist_followups (case_id, milestone)
    WHERE milestone IN ('30d', '1m', '3m', '6m', '1a');

CREATE INDEX IF NOT EXISTS idx_ca_followups_case
    ON public.cardioasist_followups (case_id, followup_date DESC);

CREATE TABLE IF NOT EXISTS public.cardioasist_audit_log (
    id             bigserial PRIMARY KEY,
    user_id        bigint REFERENCES public.cardioasist_users(id) ON DELETE SET NULL,
    action         text NOT NULL,
    case_code      text,
    client_ip_hash char(16),
    meta           jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ca_audit_created
    ON public.cardioasist_audit_log (created_at DESC);
