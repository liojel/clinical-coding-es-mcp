-- Migración 004: CardioAsist v2 — Registro Quirúrgico Cardiovascular + Auditoría Cero-PHI
-- 100% idempotente y compatible con komodo-db (postgres:16-alpine)

-- 1. Usuarios clínicos (separados de /ops/ y de api_keys de terceros)
CREATE TABLE IF NOT EXISTS public.cardioasist_users (
    id                   bigserial PRIMARY KEY,
    username             text NOT NULL UNIQUE,
    display_name         text NOT NULL,
    role                 text NOT NULL DEFAULT 'surgeon'
                         CHECK (role IN ('surgeon', 'researcher', 'admin')),
    password_hash        text NOT NULL,
    linked_api_key_id    bigint REFERENCES public.api_keys(id) ON DELETE SET NULL,
    is_active            boolean NOT NULL DEFAULT true,
    must_change_password boolean NOT NULL DEFAULT false,
    last_login_at        timestamptz,
    created_at           timestamptz NOT NULL DEFAULT now(),
    updated_at           timestamptz NOT NULL DEFAULT now()
);

-- 2. Contador anual atómico para código CV-YYYY-NNNN (sin colisiones)
CREATE TABLE IF NOT EXISTS public.cardioasist_case_counters (
    case_year  smallint PRIMARY KEY,
    last_seq   integer NOT NULL DEFAULT 0 CHECK (last_seq >= 0)
);

-- 3. Registro Quirúrgico Cardiovascular (Núcleo relacional + PHI cifrada AES-256-GCM + JSONB)
CREATE TABLE IF NOT EXISTS public.cardioasist_cases (
    id                         bigserial PRIMARY KEY,
    case_code                  text NOT NULL UNIQUE,
    owner_user_id              bigint NOT NULL REFERENCES public.cardioasist_users(id),
    record_status              text NOT NULL DEFAULT 'draft'
                               CHECK (record_status IN ('draft', 'completed', 'archived')),

    -- === PESTAÑA 1: Identificación (PHI cifrada en app) + Demografía ===
    phi_full_name_enc          text NOT NULL,
    phi_medical_record_enc     text NOT NULL,
    phi_hospital_enc           text,
    phi_mrn_blind_idx          char(64),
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

    -- === PESTAÑA 2: Pre-operatorio y Riesgo (STS/EuroSCORE II + SVS/Rutherford-Fontaine) ===
    branch                     text NOT NULL CHECK (branch IN ('cardiac', 'vascular')),
    priority                   text NOT NULL CHECK (priority IN ('electiva', 'urgencia', 'emergencia')),
    primary_dx_code            text NOT NULL,
    primary_dx_label           text NOT NULL,
    secondary_dx_codes         jsonb NOT NULL DEFAULT '[]'::jsonb,

    -- Comorbilidades booleanas explícitas (SPSS/R/Jamovi)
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

    -- Condicionales cardíacos
    euroscore2_pct             numeric(5,2) CHECK (euroscore2_pct BETWEEN 0 AND 100),
    ccs_angina_class           smallint CHECK (ccs_angina_class BETWEEN 0 AND 4),
    preop_critical_state       boolean NOT NULL DEFAULT false,

    -- Condicionales vasculares
    vascular_territory         text CHECK (vascular_territory IN (
                                   'aortico', 'carotideo', 'aortoiliaco', 'femoropopliteo',
                                   'infrapopliteo', 'acceso_dialisis', 'venoso', 'otro'
                               )),
    rutherford_grade           smallint CHECK (rutherford_grade BETWEEN 0 AND 6),
    fontaine_stage             text CHECK (fontaine_stage IN ('I', 'IIa', 'IIb', 'III', 'IV')),
    preop_abi                  numeric(4,2) CHECK (preop_abi BETWEEN 0 AND 2.5),

    -- === PESTAÑA 3: Intra-operatorio ===
    surgery_date               date NOT NULL,
    primary_proc_code          text NOT NULL,
    primary_proc_label         text NOT NULL,
    associated_procs           jsonb NOT NULL DEFAULT '[]'::jsonb,
    approach                   text NOT NULL CHECK (approach IN (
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

    -- === PESTAÑA 4: Post-operatorio, Complicaciones y Desenlaces ===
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

    -- === Capa extensible de investigación ===
    extra_protocol_data        jsonb NOT NULL DEFAULT '{}'::jsonb,
    deleted_at                 timestamptz,
    created_at                 timestamptz NOT NULL DEFAULT now(),
    updated_at                 timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ca_cases_owner_date
    ON public.cardioasist_cases (owner_user_id, surgery_date DESC) WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_ca_cases_branch_date
    ON public.cardioasist_cases (branch, surgery_date DESC) WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_ca_cases_mrn_blind
    ON public.cardioasist_cases (owner_user_id, phi_mrn_blind_idx) WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_ca_cases_extra_gin
    ON public.cardioasist_cases USING gin (extra_protocol_data jsonb_path_ops);

-- 4. Seguimientos longitudinales (30d / 6m / 1a / otro)
CREATE TABLE IF NOT EXISTS public.cardioasist_followups (
    id               bigserial PRIMARY KEY,
    case_id          bigint NOT NULL REFERENCES public.cardioasist_cases(id) ON DELETE CASCADE,
    milestone        text NOT NULL CHECK (milestone IN ('30d', '6m', '1a', 'otro')),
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
    WHERE milestone IN ('30d', '6m', '1a');

CREATE INDEX IF NOT EXISTS idx_ca_followups_case
    ON public.cardioasist_followups (case_id, followup_date DESC);

-- 5. Auditoría clínica de accesos y exportaciones (CERO PHI)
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
