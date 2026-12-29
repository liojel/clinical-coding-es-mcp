"""API REST clínica aislada para CardioAsist v2 (/v1/cardioasist/*, oculta de OpenAPI)."""

from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from app.api.cardioasist import _is_expired_iso, _session_public_info
from app.config import Settings
from app.exceptions import AppError, InvalidParameterError, UnauthorizedError
from app.security import (
    CARDIOASIST_CLINICAL_COOKIE,
    CARDIOASIST_CLINICAL_COOKIE_PATH,
    CARDIOASIST_SESSION_COOKIE,
    ActiveDefenseGuard,
    get_real_client_ip,
    resolve_clinical_session_secret,
    resolve_session_secret,
    sign_clinical_session,
    verify_cardioasist_session,
    verify_clinical_session,
)
from app.services.cardioasist_assist import (
    ASSIST_DISCLAIMER,
    ASSIST_PHI_NOTICE,
    SUPPORT_WHATSAPP_DISPLAY,
    SUPPORT_WHATSAPP_URL,
    detect_phi,
    fallback_reply,
    guard_assistant_output,
    is_hostile_prompt,
)
from app.services.cardioasist_billing import (
    CARDIOASIST_PLANS,
    CYCLE_DAYS,
    EARLY_ADOPTER_MAX_SLOTS,
    TRIAL_CASE_LIMIT,
    TRIAL_DAYS,
    build_plans_catalog_response,
    compute_user_entitlements,
    fetch_pago_movil_info,
    normalize_country,
    normalize_email,
    normalize_username,
    reconcile_pago_movil_reference,
    resolve_checkout_price,
    send_clinical_telegram_alert,
    send_password_reset_email,
    validate_komodo_sso_token,
    validate_license_number,
)
from app.services.cardioasist_export import (
    build_csv_export,
    build_csv_zip_export,
    build_raw_json_export,
    build_xlsx_export,
)
from app.services.cardioasist_protocols import (
    PROTOCOLS_CATALOG_VERSION,
    list_protocols_summary,
    match_protocol,
    sanitize_protocol_payload,
)
from app.services.crypto_billing import verify_bsc_token_receipt
from app.services.phi_crypto import (
    PhiCipher,
    format_and_validate_national_id,
    hash_clinical_password,
    mask_national_id,
    normalize_national_id,
    verify_clinical_password,
)

router = APIRouter(tags=["CardioAsist v2 Clínico"], include_in_schema=False)

CLINICAL_HEADERS: dict[str, str] = {
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class ClinicalLoginRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=160)
    password: str = Field(..., min_length=8, max_length=200)


class ClinicalRegisterRequest(BaseModel):
    display_name: str = Field(..., min_length=3, max_length=140)
    username: str = Field(..., min_length=3, max_length=48)
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=8, max_length=200)
    country: str = Field(default="VE", min_length=2, max_length=2)
    specialty: str = Field(default="Cirugía Cardiovascular", min_length=2, max_length=120)
    license_number: str = Field(..., min_length=4, max_length=40)


class ClinicalForgotPasswordRequest(BaseModel):
    identifier: str = Field(..., min_length=3, max_length=160)


class ClinicalResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=200)
    new_password: str = Field(..., min_length=8, max_length=200)


class ClinicalSsoRequest(BaseModel):
    sso_token: str = Field(..., min_length=16, max_length=4096)


class SubscriptionPagoMovilRequest(BaseModel):
    plan_tier: Literal["pro", "early_adopter", "resident"] = "early_adopter"
    billing_cycle: Literal["monthly", "annual"] = "annual"
    reference: str = Field(..., min_length=4, max_length=32)


class SubscriptionCryptoRequest(BaseModel):
    plan_tier: Literal["pro", "early_adopter", "resident"] = "early_adopter"
    billing_cycle: Literal["monthly", "annual"] = "annual"
    token: Literal["USDC", "USDT"] = "USDC"
    tx_hash: str = Field(..., min_length=60, max_length=80)


class ClinicalChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=8, max_length=200)
    new_password: str = Field(..., min_length=8, max_length=200)


class CodeItem(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    label: str = Field(default="", max_length=240)


class DeviceItem(BaseModel):
    type: str = Field(default="", max_length=80)
    brand: str = Field(default="", max_length=80)
    size: str = Field(default="", max_length=40)
    lot: str = Field(default="", max_length=80)


class CaseCreateRequest(BaseModel):
    record_status: Literal["draft", "completed", "archived"] = "draft"

    # Pestaña 1 — Identificación (PHI) y demografía
    full_name: str = Field(..., min_length=2, max_length=180)
    medical_record: str = Field(..., min_length=1, max_length=80)
    national_id: str | None = Field(default=None, max_length=32)
    hospital: str | None = Field(default=None, max_length=160)
    age_years: int = Field(..., ge=0, le=120)
    sex: Literal["M", "F", "O"]
    weight_kg: float | None = Field(default=None, ge=1, le=350)
    height_cm: float | None = Field(default=None, ge=30, le=250)

    # Pestaña 2 — Pre-operatorio y riesgo
    branch: Literal["cardiac", "vascular"]
    priority: Literal["electiva", "urgencia", "emergencia"]
    primary_dx_code: str = Field(..., min_length=1, max_length=32)
    primary_dx_label: str = Field(..., min_length=1, max_length=260)
    primary_dx_system: Literal["CIE10-DX", "CIE11"] = "CIE10-DX"
    secondary_dx_codes: list[CodeItem] = Field(default_factory=list, max_length=20)
    comorb_hta: bool = False
    comorb_dm: bool = False
    comorb_dm_insulin: bool = False
    comorb_dyslipidemia: bool = False
    comorb_smoking: Literal["nunca", "exfumador", "activo"] = "nunca"
    comorb_ckd: bool = False
    preop_creatinine_mg_dl: float | None = Field(default=None, ge=0.1, le=30)
    comorb_copd: bool = False
    comorb_afib: bool = False
    comorb_prior_stroke: bool = False
    comorb_prior_cv_surgery: bool = False
    lvef_pct: int | None = Field(default=None, ge=5, le=90)
    nyha_class: int | None = Field(default=None, ge=1, le=4)
    euroscore2_pct: float | None = Field(default=None, ge=0, le=100)
    ccs_angina_class: int | None = Field(default=None, ge=0, le=4)
    preop_critical_state: bool = False
    vascular_territory: (
        Literal[
            "aortico",
            "carotideo",
            "aortoiliaco",
            "femoropopliteo",
            "infrapopliteo",
            "acceso_dialisis",
            "venoso",
            "otro",
        ]
        | None
    ) = None
    rutherford_grade: int | None = Field(default=None, ge=0, le=6)
    fontaine_stage: Literal["I", "IIa", "IIb", "III", "IV"] | None = None
    preop_abi: float | None = Field(default=None, ge=0, le=2.5)

    # Tipo de manejo: quirúrgico (CV-) o médico / no quirúrgico (CM-)
    management_type: Literal["quirurgico", "medico"] = "quirurgico"
    evaluation_date: date | None = None
    management_plan: (
        Literal["tratamiento_medico", "vigilancia", "derivacion", "pendiente_decision"] | None
    ) = None

    # Pestaña 3 — Intra-operatorio (opcional en fase Pre-op; se completa luego)
    surgery_date: date | None = None
    primary_proc_code: str | None = Field(default=None, max_length=32)
    primary_proc_label: str | None = Field(default=None, max_length=260)
    associated_procs: list[CodeItem] = Field(default_factory=list, max_length=20)
    approach: (
        Literal["esternotomia", "minitoracotomia", "abierto", "endovascular", "hibrido"] | None
    ) = None
    surgery_duration_min: int | None = Field(default=None, ge=1, le=2400)
    cpb_time_min: int | None = Field(default=None, ge=0, le=1200)
    cross_clamp_time_min: int | None = Field(default=None, ge=0, le=900)
    devices_json: list[DeviceItem] = Field(default_factory=list, max_length=20)
    estimated_blood_loss_ml: int | None = Field(default=None, ge=0, le=20000)
    rbc_units: int = Field(default=0, ge=0, le=50)
    ffp_units: int = Field(default=0, ge=0, le=50)
    platelet_units: int = Field(default=0, ge=0, le=50)

    # Pestaña 4 — Post-operatorio y evolución
    icu_days: float | None = Field(default=None, ge=0, le=365)
    hospital_los_days: float | None = Field(default=None, ge=0, le=365)
    ventilation_hours: float | None = Field(default=None, ge=0, le=5000)
    comp_bleeding_reop: bool = False
    comp_postop_afib: bool = False
    comp_aki: bool = False
    comp_infection_mediast: bool = False
    comp_stroke_tia: bool = False
    comp_graft_thrombosis: bool = False
    comp_major_amputation: bool = False
    discharge_status: Literal["vivo", "fallecido", "traslado", "en_curso"] | None = None
    mortality_30d: bool | None = None
    evolution_notes: str | None = Field(default=None, max_length=10000)
    extra_protocol_data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("national_id")
    @classmethod
    def _validate_create_national_id(cls, value: str | None) -> str | None:
        return format_and_validate_national_id(value)

    @model_validator(mode="after")
    def _check_management_fields(self) -> CaseCreateRequest:
        if self.management_type == "quirurgico":
            # Fase Pre-op: los datos intra-operatorios (fecha quirúrgica, CIE-10-PCS,
            # abordaje) son opcionales al crear y pueden completarse después.
            for name in ("primary_proc_code", "primary_proc_label"):
                if getattr(self, name) == "":
                    setattr(self, name, None)
        else:
            if self.evaluation_date is None:
                self.evaluation_date = date.today()
            # Un caso médico no lleva datos intra/post-operatorios quirúrgicos
            self.surgery_date = None
            self.primary_proc_code = None
            self.primary_proc_label = None
            self.approach = None
        return self


class CaseUpdateRequest(BaseModel):
    record_status: Literal["draft", "completed", "archived"] | None = None
    full_name: str | None = Field(default=None, min_length=2, max_length=180)
    medical_record: str | None = Field(default=None, min_length=1, max_length=80)
    national_id: str | None = Field(default=None, max_length=32)
    hospital: str | None = Field(default=None, max_length=160)
    age_years: int | None = Field(default=None, ge=0, le=120)
    sex: Literal["M", "F", "O"] | None = None
    weight_kg: float | None = Field(default=None, ge=1, le=350)
    height_cm: float | None = Field(default=None, ge=30, le=250)
    branch: Literal["cardiac", "vascular"] | None = None
    priority: Literal["electiva", "urgencia", "emergencia"] | None = None
    primary_dx_code: str | None = Field(default=None, min_length=1, max_length=32)
    primary_dx_label: str | None = Field(default=None, min_length=1, max_length=260)
    primary_dx_system: Literal["CIE10-DX", "CIE11"] | None = None
    secondary_dx_codes: list[CodeItem] | None = Field(default=None, max_length=20)
    comorb_hta: bool | None = None
    comorb_dm: bool | None = None
    comorb_dm_insulin: bool | None = None
    comorb_dyslipidemia: bool | None = None
    comorb_smoking: Literal["nunca", "exfumador", "activo"] | None = None
    comorb_ckd: bool | None = None
    preop_creatinine_mg_dl: float | None = Field(default=None, ge=0.1, le=30)
    comorb_copd: bool | None = None
    comorb_afib: bool | None = None
    comorb_prior_stroke: bool | None = None
    comorb_prior_cv_surgery: bool | None = None
    lvef_pct: int | None = Field(default=None, ge=5, le=90)
    nyha_class: int | None = Field(default=None, ge=1, le=4)
    euroscore2_pct: float | None = Field(default=None, ge=0, le=100)
    ccs_angina_class: int | None = Field(default=None, ge=0, le=4)
    preop_critical_state: bool | None = None
    vascular_territory: (
        Literal[
            "aortico",
            "carotideo",
            "aortoiliaco",
            "femoropopliteo",
            "infrapopliteo",
            "acceso_dialisis",
            "venoso",
            "otro",
        ]
        | None
    ) = None
    rutherford_grade: int | None = Field(default=None, ge=0, le=6)
    fontaine_stage: Literal["I", "IIa", "IIb", "III", "IV"] | None = None
    preop_abi: float | None = Field(default=None, ge=0, le=2.5)
    management_type: Literal["quirurgico", "medico"] | None = None
    evaluation_date: date | None = None
    management_plan: (
        Literal["tratamiento_medico", "vigilancia", "derivacion", "pendiente_decision"] | None
    ) = None
    surgery_date: date | None = None
    primary_proc_code: str | None = Field(default=None, max_length=32)
    primary_proc_label: str | None = Field(default=None, max_length=260)
    associated_procs: list[CodeItem] | None = Field(default=None, max_length=20)
    approach: (
        Literal["esternotomia", "minitoracotomia", "abierto", "endovascular", "hibrido"] | None
    ) = None
    surgery_duration_min: int | None = Field(default=None, ge=1, le=2400)
    cpb_time_min: int | None = Field(default=None, ge=0, le=1200)
    cross_clamp_time_min: int | None = Field(default=None, ge=0, le=900)
    devices_json: list[DeviceItem] | None = Field(default=None, max_length=20)
    estimated_blood_loss_ml: int | None = Field(default=None, ge=0, le=20000)
    rbc_units: int | None = Field(default=None, ge=0, le=50)
    ffp_units: int | None = Field(default=None, ge=0, le=50)
    platelet_units: int | None = Field(default=None, ge=0, le=50)
    icu_days: float | None = Field(default=None, ge=0, le=365)
    hospital_los_days: float | None = Field(default=None, ge=0, le=365)
    ventilation_hours: float | None = Field(default=None, ge=0, le=5000)
    comp_bleeding_reop: bool | None = None
    comp_postop_afib: bool | None = None
    comp_aki: bool | None = None
    comp_infection_mediast: bool | None = None
    comp_stroke_tia: bool | None = None
    comp_graft_thrombosis: bool | None = None
    comp_major_amputation: bool | None = None
    discharge_status: Literal["vivo", "fallecido", "traslado", "en_curso"] | None = None
    mortality_30d: bool | None = None
    evolution_notes: str | None = Field(default=None, max_length=10000)
    extra_protocol_data: dict[str, Any] | None = None

    @field_validator("national_id")
    @classmethod
    def _validate_update_national_id(cls, value: str | None) -> str | None:
        return format_and_validate_national_id(value)


class FollowupUpsertRequest(BaseModel):
    milestone: Literal["30d", "1m", "3m", "6m", "1a", "otro"]
    followup_date: date
    vital_status: Literal["vivo", "fallecido", "perdido"]
    nyha_class: int | None = Field(default=None, ge=1, le=4)
    rutherford_grade: int | None = Field(default=None, ge=0, le=6)
    graft_patency: Literal["permeable", "estenosis", "ocluido", "no_aplica"] | None = None
    readmission: bool = False
    reintervention: bool = False
    notes: str | None = Field(default=None, max_length=5000)
    extra_data: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_medical_extra_data(self) -> FollowupUpsertRequest:
        ed = dict(self.extra_data or {})
        allowed_status = {"estable", "mejoria", "progresion", "indicacion_quirurgica"}
        allowed_adh = {"buena", "parcial", "mala", "no_aplica"}
        allowed_chg = {"sin_cambios", "ajuste_dosis", "cambio_farmaco", "pase_a_cirugia"}

        cs = ed.get("clinical_status")
        if cs is not None and cs != "" and cs not in allowed_status:
            raise ValueError("clinical_status inválido en seguimiento médico.")
        ta = ed.get("therapy_adherence")
        if ta is not None and ta != "" and ta not in allowed_adh:
            raise ValueError("therapy_adherence inválido en seguimiento médico.")
        tc = ed.get("therapy_change")
        if tc is not None and tc != "" and tc not in allowed_chg:
            raise ValueError("therapy_change inválido en seguimiento médico.")
        lvef = ed.get("lvef_pct")
        if lvef is not None and lvef != "":
            if isinstance(lvef, bool):
                raise ValueError("lvef_pct debe ser un entero entre 5 y 90.")
            try:
                lvef_i = int(lvef)
                if float(lvef) != lvef_i:
                    raise ValueError("lvef_pct debe ser entero.")
            except (TypeError, ValueError) as exc:
                raise ValueError("lvef_pct debe ser un entero entre 5 y 90.") from exc
            if not (5 <= lvef_i <= 90):
                raise ValueError("lvef_pct debe estar entre 5 y 90.")
            ed["lvef_pct"] = lvef_i
        self.extra_data = ed
        return self


def _ip_hash(ip: str) -> str:
    return hashlib.sha256((ip or "").encode("utf-8")).hexdigest()[:16]


def _origin_of(url: str) -> str:
    parsed = urlparse(url.strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _is_allowed_origin(request: Request, cfg: Settings) -> bool:
    origin_header = (request.headers.get("origin") or "").strip()
    if not origin_header:
        return True
    req_origin = _origin_of(origin_header)
    if not req_origin:
        return False
    allowed = {
        _origin_of(cfg.public_base_url),
        _origin_of(f"{request.url.scheme}://{request.url.netloc}"),
    }
    allowed.discard("")
    return req_origin in allowed


def _clear_clinical_cookie(response: Response, cfg: Settings) -> None:
    response.delete_cookie(
        key=CARDIOASIST_CLINICAL_COOKIE,
        path=CARDIOASIST_CLINICAL_COOKIE_PATH,
        httponly=True,
        secure=cfg.cardioasist_cookie_secure,
        samesite="strict",
    )


def _get_repo_and_cipher(request: Request) -> tuple[Any, PhiCipher]:
    repo = getattr(request.app.state, "cardioasist_repo", None)
    cipher: PhiCipher | None = getattr(request.app.state, "phi_cipher", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El registro clínico no está disponible.",
            status_code=503,
        )
    if cipher is None:
        raise AppError(
            code="PHI_KEY_NOT_CONFIGURED",
            message="El cifrado PHI no está configurado en el servidor.",
            status_code=503,
        )
    return repo, cipher


def _user_public_dict(
    user: dict[str, Any],
    *,
    entitlements: dict[str, Any] | None = None,
    expires_at: str | None = None,
) -> dict[str, Any]:
    return {
        "authenticated": True,
        "user_id": int(user["id"]),
        "username": user["username"],
        "display_name": user["display_name"],
        "role": user["role"],
        "is_demo": bool(user.get("is_demo")),
        "account_mode": "demo" if user.get("is_demo") else "clinical",
        "email": user.get("email"),
        "country": user.get("country") or "VE",
        "specialty": user.get("specialty") or "Cirugía Cardiovascular",
        "license_number": user.get("license_number"),
        "audit_status": user.get("audit_status") or "pending_audit",
        "plan_tier": user.get("plan_tier") or "trial",
        "must_change_password": bool(user.get("must_change_password")),
        "linked_api_key_id": user.get("linked_api_key_id"),
        "expires_at": expires_at,
        "entitlements": entitlements,
    }


def _owner_scope(user: dict[str, Any]) -> int:
    # Aislamiento estricto para TODOS los roles: solo casos propios (cero PHI cruzado)
    return int(user["id"])


def _is_demo_user(user: dict[str, Any]) -> bool:
    return bool(user.get("is_demo"))


def _require_not_demo(user: dict[str, Any]) -> None:
    if _is_demo_user(user):
        raise AppError(
            code="DEMO_ACCOUNT",
            message="Las cuentas QA / Demo no tienen acceso a facturación ni planes.",
            status_code=403,
        )


async def _get_entitlements(repo: Any, user: dict[str, Any]) -> dict[str, Any]:
    is_demo = _is_demo_user(user)
    case_count = await repo.count_active_cases_for_user(int(user["id"]), is_demo=is_demo)
    return compute_user_entitlements(user, case_count)


def _issue_clinical_cookie_response(
    *,
    user: dict[str, Any],
    entitlements: dict[str, Any],
    cfg: Settings,
    secret: str,
    status_code: int = 200,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    token, exp = sign_clinical_session(
        user_id=int(user["id"]),
        username=str(user["username"]),
        role=str(user["role"]),
        secret=secret,
        ttl_seconds=cfg.cardioasist_clinical_session_ttl_seconds,
    )
    exp_iso = datetime.fromtimestamp(exp, tz=UTC).isoformat()
    body = _user_public_dict(user, entitlements=entitlements, expires_at=exp_iso)
    if extra:
        body.update(extra)
    resp = JSONResponse(status_code=status_code, content=body, headers=CLINICAL_HEADERS)
    resp.set_cookie(
        key=CARDIOASIST_CLINICAL_COOKIE,
        value=token,
        max_age=max(300, min(86400, int(cfg.cardioasist_clinical_session_ttl_seconds))),
        path=CARDIOASIST_CLINICAL_COOKIE_PATH,
        httponly=True,
        secure=cfg.cardioasist_cookie_secure,
        samesite="strict",
    )
    return resp


async def require_clinical_auth(request: Request) -> dict[str, Any]:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El registro clínico no está disponible.",
            status_code=503,
        )
    cookie_val = request.cookies.get(CARDIOASIST_CLINICAL_COOKIE)
    secret = resolve_clinical_session_secret(cfg.cardioasist_clinical_session_secret, cfg.api_key)
    if not cookie_val or not secret:
        raise UnauthorizedError("Se requiere sesión clínica válida.")
    claims = verify_clinical_session(cookie_val, secret)
    if claims is None:
        raise UnauthorizedError("Sesión clínica inválida o expirada.")
    user = await repo.get_user_by_id(int(claims["user_id"]))
    if (
        user is None
        or not user.get("is_active")
        or str(user.get("audit_status") or "") == "suspended"
    ):
        raise UnauthorizedError("Cuenta clínica suspendida, inactiva o inexistente.")
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not _is_allowed_origin(
        request, cfg
    ):
        raise AppError(
            code="CSRF_ORIGIN_DENIED",
            message="Origen no autorizado para operación clínica.",
            status_code=403,
        )
    exp_iso = datetime.fromtimestamp(int(claims["exp"]), tz=UTC).isoformat()
    user["_session_expires_at"] = exp_iso
    return user


def _sanitize_extra_protocol_data(extra: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(extra or {})
    if "_pathology_protocol" in out:
        sanitized = sanitize_protocol_payload(out.get("_pathology_protocol"))
        if sanitized is None:
            out.pop("_pathology_protocol", None)
        else:
            out["_pathology_protocol"] = sanitized
    return out


_NID_LIKE_RE = re.compile(
    r"^(?:ID[-\s.]?[A-Za-z0-9.\-]{4,20}"
    r"|[VEPvep][-\s.]?[A-Za-z0-9.]{5,18}"
    r"|\d{5,10}"
    r"|(?=[A-Za-z0-9.\-]*\d)(?=[A-Za-z0-9.\-]*[A-Za-z])[A-Za-z0-9.\-]{6,20})$",
    re.IGNORECASE,
)


def _decrypt_case_row(
    row: dict[str, Any], cipher: PhiCipher, *, mask_only_national_id: bool = False
) -> dict[str, Any]:
    cc = str(row["case_code"])
    out = {k: v for k, v in row.items() if not k.startswith("phi_") and k != "id"}
    out["full_name"] = cipher.decrypt_field(
        row.get("phi_full_name_enc"), case_code=cc, field_name="full_name"
    )
    out["medical_record"] = cipher.decrypt_field(
        row.get("phi_medical_record_enc"), case_code=cc, field_name="medical_record"
    )
    nid = cipher.decrypt_field(
        row.get("phi_national_id_enc"), case_code=cc, field_name="national_id"
    )
    out["national_id_masked"] = mask_national_id(nid)
    if not mask_only_national_id:
        out["national_id"] = nid
    out["hospital"] = cipher.decrypt_field(
        row.get("phi_hospital_enc"), case_code=cc, field_name="hospital"
    )
    out["evolution_notes"] = cipher.decrypt_field(
        row.get("phi_evolution_notes_enc"), case_code=cc, field_name="evolution_notes"
    )
    return out


def _decrypt_followup_row(row: dict[str, Any], cipher: PhiCipher, case_code: str) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if k not in {"phi_notes_enc", "case_id"}}
    out["notes"] = cipher.decrypt_field(
        row.get("phi_notes_enc"), case_code=case_code, field_name=f"followup_{row.get('milestone')}"
    )
    return out


def _stream_spooled_file(buf: Any, chunk_size: int = 65536) -> Iterator[bytes]:
    try:
        while True:
            chunk = buf.read(chunk_size)
            if not chunk:
                break
            yield chunk
    finally:
        buf.close()


# ----------------------------------------------------------------------
# Bootstrap unificado sin 401 (evita errores rojos en consola al abrir login)
# ----------------------------------------------------------------------
@router.get("/v1/cardioasist/bootstrap")
async def cardioasist_bootstrap(request: Request) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    clin_repo = getattr(request.app.state, "cardioasist_repo", None)
    billing_repo = getattr(request.app.state, "billing_repo", None)

    clear_clin = False
    clear_col = False

    clin_cookie = request.cookies.get(CARDIOASIST_CLINICAL_COOKIE)
    if clin_cookie and clin_repo is not None:
        clin_secret = resolve_clinical_session_secret(
            cfg.cardioasist_clinical_session_secret, cfg.api_key
        )
        claims = verify_clinical_session(clin_cookie, clin_secret) if clin_secret else None
        if claims is not None:
            user = await clin_repo.get_user_by_id(int(claims["user_id"]))
            if (
                user is not None
                and user.get("is_active")
                and str(user.get("audit_status") or "") != "suspended"
            ):
                ent = await _get_entitlements(clin_repo, user)
                exp_iso = datetime.fromtimestamp(int(claims["exp"]), tz=UTC).isoformat()
                return JSONResponse(
                    status_code=200,
                    content={
                        "authenticated": True,
                        "mode": "clinical",
                        "clinical": _user_public_dict(user, entitlements=ent, expires_at=exp_iso),
                        "colleague": None,
                    },
                    headers=CLINICAL_HEADERS,
                )
        clear_clin = True

    col_cookie = request.cookies.get(CARDIOASIST_SESSION_COOKIE)
    if col_cookie and billing_repo is not None:
        col_secret = resolve_session_secret(cfg.cardioasist_session_secret, cfg.api_key)
        col_claims = verify_cardioasist_session(col_cookie, col_secret) if col_secret else None
        if col_claims is not None:
            status = await billing_repo.get_api_key_by_id(int(col_claims["api_key_id"]))
            if (
                status is not None
                and status.get("is_active")
                and not _is_expired_iso(str(status.get("expires_at") or ""))
            ):
                return JSONResponse(
                    status_code=200,
                    content={
                        "authenticated": True,
                        "mode": "colleague",
                        "clinical": None,
                        "colleague": _session_public_info(status, cfg.notice),
                    },
                    headers=CLINICAL_HEADERS,
                )
        clear_col = True

    resp = JSONResponse(
        status_code=200,
        content={
            "authenticated": False,
            "mode": None,
            "clinical": None,
            "colleague": None,
        },
        headers=CLINICAL_HEADERS,
    )
    if clear_clin:
        _clear_clinical_cookie(resp, cfg)
    if clear_col:
        resp.delete_cookie(
            key=CARDIOASIST_SESSION_COOKIE,
            path="/",
            httponly=True,
            secure=cfg.cardioasist_cookie_secure,
            samesite="strict",
        )
    return resp


# ----------------------------------------------------------------------
# Autenticación clínica dedicada (kmd_ca_clin_session)
# ----------------------------------------------------------------------
@router.post("/v1/cardioasist/clinical/login")
async def clinical_login(payload: ClinicalLoginRequest, request: Request) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    guard: ActiveDefenseGuard = request.app.state.defense_guard
    client_ip = get_real_client_ip(request)

    if not _is_allowed_origin(request, cfg):
        raise AppError(
            code="CSRF_ORIGIN_DENIED",
            message="Origen no autorizado.",
            status_code=403,
        )

    allowed, retry_after = guard.check_clinical_login_allowed(client_ip)
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={
                "error": {
                    "code": "CLINICAL_LOGIN_LOCKED",
                    "message": "Demasiados intentos fallidos. Intenta más tarde.",
                    "details": {"retry_after_seconds": retry_after},
                },
                "notice": cfg.notice,
            },
            headers={**CLINICAL_HEADERS, "Retry-After": str(retry_after)},
        )

    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El registro clínico no está disponible.",
            status_code=503,
        )

    secret = resolve_clinical_session_secret(cfg.cardioasist_clinical_session_secret, cfg.api_key)
    if not secret:
        raise AppError(
            code="CLINICAL_SESSION_NOT_CONFIGURED",
            message="La sesión clínica no está configurada.",
            status_code=503,
        )

    user = await repo.get_user_by_identifier(payload.username)
    ok = (
        user is not None
        and bool(user.get("is_active"))
        and str(user.get("audit_status") or "") != "suspended"
        and verify_clinical_password(payload.password, user.get("password_hash"))
    )
    if not ok:
        locked, lock_retry, banned = guard.record_clinical_login_failure(client_ip)
        asyncio.create_task(
            repo.record_audit(
                user_id=int(user["id"]) if user else None,
                action="login_fail",
                client_ip_hash=_ip_hash(client_ip),
                meta={"locked": locked, "banned": banned},
            )
        )
        if locked or banned:
            asyncio.create_task(
                guard.send_telegram_alert(
                    ip=client_ip,
                    path="/v1/cardioasist/clinical/login",
                    user_agent=request.headers.get("user-agent", ""),
                    action=(
                        "Lockout clínico + auto-ban 24h"
                        if banned
                        else f"Lockout login clínico {lock_retry}s"
                    ),
                )
            )
        if locked:
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "CLINICAL_LOGIN_LOCKED",
                        "message": "Demasiados intentos fallidos. Cuenta bloqueada temporalmente.",
                        "details": {"retry_after_seconds": lock_retry},
                    },
                    "notice": cfg.notice,
                },
                headers={**CLINICAL_HEADERS, "Retry-After": str(lock_retry)},
            )
        raise UnauthorizedError("Credenciales clínicas inválidas.")

    assert user is not None
    guard.clear_clinical_login_failures(client_ip)
    await repo.touch_last_login(int(user["id"]))
    asyncio.create_task(
        repo.record_audit(
            user_id=int(user["id"]),
            action="login_ok",
            client_ip_hash=_ip_hash(client_ip),
            meta={},
        )
    )
    entitlements = await _get_entitlements(repo, user)
    return _issue_clinical_cookie_response(
        user=user,
        entitlements=entitlements,
        cfg=cfg,
        secret=secret,
    )


@router.post("/v1/cardioasist/clinical/register")
async def clinical_register(
    payload: ClinicalRegisterRequest,
    request: Request,
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    if not _is_allowed_origin(request, cfg):
        raise AppError(code="CSRF_ORIGIN_DENIED", message="Origen no autorizado.", status_code=403)
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El registro clínico no está disponible.",
            status_code=503,
        )
    secret = resolve_clinical_session_secret(cfg.cardioasist_clinical_session_secret, cfg.api_key)
    if not secret:
        raise AppError(
            code="CLINICAL_SESSION_NOT_CONFIGURED",
            message="La sesión clínica no está configurada.",
            status_code=503,
        )

    username = normalize_username(payload.username)
    email = normalize_email(payload.email)
    country = normalize_country(payload.country)
    license_number = validate_license_number(payload.license_number)
    display_name = payload.display_name.strip()
    specialty = payload.specialty.strip()

    if await repo.get_user_by_username(username) is not None:
        raise AppError(
            code="USERNAME_EXISTS",
            message="Ese nombre de usuario ya está registrado.",
            status_code=409,
        )
    if await repo.get_user_by_email(email) is not None:
        raise AppError(
            code="EMAIL_EXISTS",
            message="Ese correo electrónico ya está registrado.",
            status_code=409,
        )
    if await repo.get_user_by_license(country, license_number) is not None:
        raise AppError(
            code="LICENSE_EXISTS",
            message="Ese número de colegiado ya está registrado para ese país.",
            status_code=409,
        )

    trial_limit = int(cfg.cardioasist_trial_case_limit or TRIAL_CASE_LIMIT)
    trial_days = int(cfg.cardioasist_trial_days or TRIAL_DAYS)
    trial_ends = datetime.now(UTC) + timedelta(days=trial_days)

    user = await repo.create_user(
        username=username,
        display_name=display_name,
        password_hash=hash_clinical_password(payload.password),
        role="surgeon",
        must_change_password=False,
        email=email,
        country=country,
        specialty=specialty,
        license_number=license_number,
        audit_status="pending_audit",
        plan_tier="trial",
        trial_case_limit=trial_limit,
        trial_ends_at=trial_ends,
    )
    asyncio.create_task(
        repo.record_audit(
            user_id=int(user["id"]),
            action="user_register",
            client_ip_hash=_ip_hash(get_real_client_ip(request)),
            meta={"country": country, "plan_tier": "trial"},
        )
    )
    asyncio.create_task(
        send_clinical_telegram_alert(
            cfg,
            "🩺 [NUEVO REGISTRO · CardioAsist v2]\n"
            f"Usuario: {username} ({display_name})\n"
            f"País: {country} | Colegiado: {license_number}\n"
            f"Especialidad: {specialty}\n"
            f"Estado: pending_audit (Prueba {trial_limit} casos / {trial_days}d)\n"
            f"Auditar en: {cfg.public_base_url.rstrip('/')}/ops/",
        )
    )
    entitlements = compute_user_entitlements(user, 0)
    return _issue_clinical_cookie_response(
        user=user,
        entitlements=entitlements,
        cfg=cfg,
        secret=secret,
        status_code=201,
        extra={"registered": True},
    )


@router.post("/v1/cardioasist/clinical/forgot-password")
async def clinical_forgot_password(
    payload: ClinicalForgotPasswordRequest,
    request: Request,
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    if not _is_allowed_origin(request, cfg):
        raise AppError(code="CSRF_ORIGIN_DENIED", message="Origen no autorizado.", status_code=403)
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is not None:
        user = await repo.get_user_by_identifier(payload.identifier)
        if (
            user is not None
            and bool(user.get("is_active"))
            and str(user.get("audit_status") or "") != "suspended"
            and user.get("email")
        ):
            raw_token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            exp = datetime.now(UTC) + timedelta(minutes=15)
            await repo.create_password_reset_token(
                user_id=int(user["id"]),
                token_hash=token_hash,
                issued_by="self",
                expires_at=exp,
            )
            reset_url = f"{cfg.public_base_url.rstrip('/')}/cardioasist/#reset={raw_token}"
            http_client = getattr(request.app.state, "billing_http_client", None)
            await send_password_reset_email(
                settings=cfg,
                to_email=str(user["email"]),
                display_name=str(user["display_name"]),
                reset_url=reset_url,
                http_client=http_client,
            )
            asyncio.create_task(
                repo.record_audit(
                    user_id=int(user["id"]),
                    action="password_reset_requested",
                    client_ip_hash=_ip_hash(get_real_client_ip(request)),
                    meta={"issued_by": "self"},
                )
            )
    return JSONResponse(
        status_code=200,
        content={
            "requested": True,
            "message": (
                "Si la cuenta existe y tiene correo registrado, "
                "enviamos un enlace de restablecimiento (válido 15 minutos)."
            ),
        },
        headers=CLINICAL_HEADERS,
    )


@router.post("/v1/cardioasist/clinical/reset-password")
async def clinical_reset_password(
    payload: ClinicalResetPasswordRequest,
    request: Request,
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    if not _is_allowed_origin(request, cfg):
        raise AppError(code="CSRF_ORIGIN_DENIED", message="Origen no autorizado.", status_code=403)
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El registro clínico no está disponible.",
            status_code=503,
        )
    token_hash = hashlib.sha256(payload.token.strip().encode("utf-8")).hexdigest()
    consumed = await repo.consume_password_reset_token(token_hash)
    if consumed is None:
        raise AppError(
            code="RESET_TOKEN_INVALID",
            message="El enlace de restablecimiento es inválido, expiró o ya fue usado.",
            status_code=400,
        )
    await repo.update_password(
        int(consumed["user_id"]),
        hash_clinical_password(payload.new_password),
        must_change_password=False,
    )
    asyncio.create_task(
        repo.record_audit(
            user_id=int(consumed["user_id"]),
            action="password_reset_completed",
            client_ip_hash=_ip_hash(get_real_client_ip(request)),
            meta={"issued_by": consumed.get("issued_by")},
        )
    )
    return JSONResponse(
        status_code=200,
        content={"reset": True, "message": "Contraseña actualizada. Ya puedes iniciar sesión."},
        headers=CLINICAL_HEADERS,
    )


@router.post("/v1/cardioasist/clinical/sso")
async def clinical_sso_login(
    payload: ClinicalSsoRequest,
    request: Request,
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    if not _is_allowed_origin(request, cfg):
        raise AppError(code="CSRF_ORIGIN_DENIED", message="Origen no autorizado.", status_code=403)
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El registro clínico no está disponible.",
            status_code=503,
        )
    claims = validate_komodo_sso_token(payload.sso_token, cfg.komodo_sso_secret)
    if claims is None:
        raise UnauthorizedError("Token SSO Komodo inválido, expirado o reutilizado.")
    user = await repo.get_user_by_komodo_link(
        phone=str(claims.get("phone") or ""),
        username=str(claims.get("username") or claims.get("user") or ""),
    )
    if user is None:
        raise AppError(
            code="SSO_ACCOUNT_NOT_LINKED",
            message=(
                "Tu cuenta Komodo aún no está vinculada a una cuenta médica de CardioAsist. "
                "Regístrate con tu número de colegiado o pide vinculación en /ops/."
            ),
            status_code=403,
        )
    if not bool(user.get("is_active")) or str(user.get("audit_status") or "") == "suspended":
        raise UnauthorizedError("La cuenta clínica vinculada está suspendida o inactiva.")
    secret = resolve_clinical_session_secret(cfg.cardioasist_clinical_session_secret, cfg.api_key)
    if not secret:
        raise AppError(
            code="CLINICAL_SESSION_NOT_CONFIGURED",
            message="La sesión clínica no está configurada.",
            status_code=503,
        )
    await repo.touch_last_login(int(user["id"]))
    asyncio.create_task(
        repo.record_audit(
            user_id=int(user["id"]),
            action="login_sso_komodo",
            client_ip_hash=_ip_hash(get_real_client_ip(request)),
            meta={},
        )
    )
    entitlements = await _get_entitlements(repo, user)
    return _issue_clinical_cookie_response(
        user=user,
        entitlements=entitlements,
        cfg=cfg,
        secret=secret,
        extra={"sso": True},
    )


@router.get("/v1/cardioasist/clinical/me")
async def clinical_me(
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    repo = request.app.state.cardioasist_repo
    entitlements = await _get_entitlements(repo, user)
    return JSONResponse(
        status_code=200,
        content=_user_public_dict(
            user, entitlements=entitlements, expires_at=user.get("_session_expires_at")
        ),
        headers=CLINICAL_HEADERS,
    )


@router.post("/v1/cardioasist/clinical/logout")
async def clinical_logout(request: Request) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    resp = JSONResponse(
        status_code=200,
        content={"authenticated": False},
        headers=CLINICAL_HEADERS,
    )
    _clear_clinical_cookie(resp, cfg)
    return resp


@router.post("/v1/cardioasist/clinical/change-password")
async def clinical_change_password(
    payload: ClinicalChangePasswordRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    repo = request.app.state.cardioasist_repo
    if not verify_clinical_password(payload.current_password, user.get("password_hash")):
        raise UnauthorizedError("La contraseña actual no es correcta.")
    new_hash = hash_clinical_password(payload.new_password)
    await repo.update_password(int(user["id"]), new_hash, must_change_password=False)
    await repo.record_audit(
        user_id=int(user["id"]),
        action="password_change",
        client_ip_hash=_ip_hash(get_real_client_ip(request)),
    )
    secret = resolve_clinical_session_secret(cfg.cardioasist_clinical_session_secret, cfg.api_key)
    user_updated = {**user, "must_change_password": False}
    entitlements = await _get_entitlements(repo, user_updated)
    return _issue_clinical_cookie_response(
        user=user_updated,
        entitlements=entitlements,
        cfg=cfg,
        secret=secret,
        extra={"updated": True},
    )


# ----------------------------------------------------------------------
# CRUD de casos quirúrgicos (4 pestañas + PHI AES-256-GCM)
# ----------------------------------------------------------------------
@router.get("/v1/cardioasist/cases")
async def list_cases(
    request: Request,
    branch: Literal["cardiac", "vascular"] | None = Query(default=None),
    priority: Literal["electiva", "urgencia", "emergencia"] | None = Query(default=None),
    status: Literal["draft", "completed", "archived"] | None = Query(default=None),
    management_type: Literal["quirurgico", "medico"] | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    mrn: str | None = Query(default=None, max_length=80),
    national_id: str | None = Query(default=None, max_length=40),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    repo, cipher = _get_repo_and_cipher(request)
    mrn_idx = cipher.blind_index(mrn) if mrn else None
    nid_idxs: list[str] | None = None
    if national_id and national_id.strip():
        nid_idxs = cipher.blind_index_national_id_candidates(national_id)
        if not nid_idxs:
            return JSONResponse(
                status_code=200,
                content={"count": 0, "cases": []},
                headers=CLINICAL_HEADERS,
            )

    owner_id = _owner_scope(user)
    is_demo = _is_demo_user(user)
    q_clean = q.strip() if q and q.strip() else ""
    rows: list[dict[str, Any]] | None = None

    if q_clean and not mrn_idx and not nid_idxs and _NID_LIKE_RE.fullmatch(q_clean):
        q_nid_idxs = cipher.blind_index_national_id_candidates(q_clean)
        if q_nid_idxs:
            nid_rows = await repo.list_cases(
                owner_user_id=owner_id,
                is_demo=is_demo,
                branch=branch,
                priority=priority,
                status=status,
                management_type=management_type,
                date_from=date_from,
                date_to=date_to,
                national_id_blind_idxs=q_nid_idxs,
                limit=limit,
                offset=offset,
            )
            if nid_rows:
                rows = nid_rows
                q_clean = ""

    if rows is None:
        rows = await repo.list_cases(
            owner_user_id=owner_id,
            is_demo=is_demo,
            branch=branch,
            priority=priority,
            status=status,
            management_type=management_type,
            date_from=date_from,
            date_to=date_to,
            mrn_blind_idx=mrn_idx,
            national_id_blind_idxs=nid_idxs,
            limit=limit,
            offset=offset,
        )

    items = [_decrypt_case_row(r, cipher, mask_only_national_id=False) for r in rows]
    if q_clean:
        needle = q_clean.lower()
        norm_q = normalize_national_id(q_clean)
        items = [
            it
            for it in items
            if needle in str(it.get("case_code") or "").lower()
            or needle in str(it.get("full_name") or "").lower()
            or needle in str(it.get("medical_record") or "").lower()
            or needle in str(it.get("primary_dx_label") or "").lower()
            or needle in str(it.get("primary_proc_label") or "").lower()
            or (
                bool(norm_q)
                and norm_q in normalize_national_id(it.get("national_id"))
            )
        ]
    for it in items:
        it.pop("national_id", None)
    return JSONResponse(
        status_code=200,
        content={"count": len(items), "cases": items},
        headers=CLINICAL_HEADERS,
    )


@router.post("/v1/cardioasist/cases")
async def create_case(
    payload: CaseCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    repo, cipher = _get_repo_and_cipher(request)
    ent = await _get_entitlements(repo, user)
    if not ent["can_create_case"]:
        reason = ent.get("block_reason")
        if reason == "TRIAL_CASE_LIMIT":
            msg = (
                f"Alcanzaste el límite de {ent['case_limit']} casos del plan Prueba. "
                "Tus casos siguen accesibles; actualiza tu plan para cargar casos ilimitados."
            )
        elif reason == "TRIAL_EXPIRED":
            msg = (
                "Tu periodo de Prueba de 30 días venció. "
                "Tus casos siguen accesibles; actualiza tu plan para crear nuevos registros."
            )
        elif reason == "DEMO_CASE_LIMIT":
            msg = f"Alcanzaste el límite de {ent['case_limit']} casos del sandbox QA / Demo."
        else:
            msg = (
                "Tu suscripción venció. Tus casos siguen accesibles; "
                "renueva tu plan para crear nuevos registros."
            )
        raise AppError(
            code="UPGRADE_REQUIRED",
            message=msg,
            status_code=402,
            details={
                "reason": reason,
                "case_count": ent["case_count"],
                "case_limit": ent["case_limit"],
                "trial_ends_at": ent["trial_ends_at"],
                "plan_tier": ent["plan_tier"],
            },
        )
    is_demo = _is_demo_user(user)
    is_medical = payload.management_type == "medico"
    index_date = payload.evaluation_date if is_medical else payload.surgery_date
    if index_date is None:
        index_date = date.today()
    case_code = await repo.reserve_next_case_code(
        index_date.year, "CM" if is_medical else "CV", is_demo=is_demo
    )
    raw = payload.model_dump()

    db_data = {
        k: v
        for k, v in raw.items()
        if k not in {"full_name", "medical_record", "national_id", "hospital", "evolution_notes"}
    }
    db_data["is_demo"] = is_demo
    db_data["extra_protocol_data"] = _sanitize_extra_protocol_data(
        db_data.get("extra_protocol_data")
    )
    db_data["phi_full_name_enc"] = cipher.encrypt_field(
        payload.full_name, case_code=case_code, field_name="full_name"
    )
    db_data["phi_medical_record_enc"] = cipher.encrypt_field(
        payload.medical_record, case_code=case_code, field_name="medical_record"
    )
    db_data["phi_national_id_enc"] = cipher.encrypt_field(
        payload.national_id, case_code=case_code, field_name="national_id"
    )
    db_data["phi_hospital_enc"] = cipher.encrypt_field(
        payload.hospital, case_code=case_code, field_name="hospital"
    )
    db_data["phi_mrn_blind_idx"] = cipher.blind_index(payload.medical_record)
    db_data["phi_national_id_blind_idx"] = cipher.blind_index_national_id(payload.national_id)
    db_data["phi_evolution_notes_enc"] = cipher.encrypt_field(
        payload.evolution_notes, case_code=case_code, field_name="evolution_notes"
    )

    created = await repo.create_case(
        case_code=case_code,
        owner_user_id=int(user["id"]),
        data=db_data,
    )
    await repo.record_audit(
        user_id=int(user["id"]),
        action="case_create",
        case_code=case_code,
        client_ip_hash=_ip_hash(get_real_client_ip(request)),
        meta={
            "branch": payload.branch,
            "management_type": payload.management_type,
            "scope": "demo" if is_demo else "clinical",
        },
    )
    return JSONResponse(
        status_code=201,
        content={"case": _decrypt_case_row(created, cipher)},
        headers=CLINICAL_HEADERS,
    )


@router.get("/v1/cardioasist/cases/{case_code}")
async def get_case(
    case_code: str,
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    repo, cipher = _get_repo_and_cipher(request)
    row = await repo.get_case_by_code(
        case_code, owner_user_id=_owner_scope(user), is_demo=_is_demo_user(user)
    )
    if row is None:
        raise AppError(code="NOT_FOUND", message="Caso clínico no encontrado.", status_code=404)
    followups_raw = await repo.list_followups_for_case(int(row["id"]))
    followups = [_decrypt_followup_row(f, cipher, str(row["case_code"])) for f in followups_raw]
    await repo.record_audit(
        user_id=int(user["id"]),
        action="case_read",
        case_code=str(row["case_code"]),
        client_ip_hash=_ip_hash(get_real_client_ip(request)),
    )
    return JSONResponse(
        status_code=200,
        content={"case": _decrypt_case_row(row, cipher), "followups": followups},
        headers=CLINICAL_HEADERS,
    )


@router.put("/v1/cardioasist/cases/{case_code}")
async def update_case(
    case_code: str,
    payload: CaseUpdateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    repo, cipher = _get_repo_and_cipher(request)
    existing = await repo.get_case_by_code(
        case_code, owner_user_id=_owner_scope(user), is_demo=_is_demo_user(user)
    )
    if existing is None:
        raise AppError(code="NOT_FOUND", message="Caso clínico no encontrado.", status_code=404)

    cc = str(existing["case_code"])
    sent = payload.model_dump(exclude_unset=True)
    updates: dict[str, Any] = {}
    for k, v in sent.items():
        if k == "full_name" and v is not None:
            updates["phi_full_name_enc"] = cipher.encrypt_field(
                v, case_code=cc, field_name="full_name"
            )
        elif k == "medical_record" and v is not None:
            updates["phi_medical_record_enc"] = cipher.encrypt_field(
                v, case_code=cc, field_name="medical_record"
            )
            updates["phi_mrn_blind_idx"] = cipher.blind_index(v)
        elif k == "national_id":
            updates["phi_national_id_enc"] = cipher.encrypt_field(
                v, case_code=cc, field_name="national_id"
            )
            updates["phi_national_id_blind_idx"] = cipher.blind_index_national_id(v)
        elif k == "extra_protocol_data" and v is not None:
            updates["extra_protocol_data"] = _sanitize_extra_protocol_data(v)
        elif k == "hospital":
            updates["phi_hospital_enc"] = cipher.encrypt_field(
                v, case_code=cc, field_name="hospital"
            )
        elif k == "evolution_notes":
            updates["phi_evolution_notes_enc"] = cipher.encrypt_field(
                v, case_code=cc, field_name="evolution_notes"
            )
        else:
            updates[k] = v

    merged = {**existing, **sent}
    if merged.get("management_type") == "medico":
        if not merged.get("evaluation_date"):
            today = date.today()
            updates["evaluation_date"] = today
            merged["evaluation_date"] = today
    else:
        for name in ("primary_proc_code", "primary_proc_label"):
            if updates.get(name) == "":
                updates[name] = None

    updated = await repo.update_case(
        case_code=cc,
        owner_user_id=_owner_scope(user),
        updates=updates,
        is_demo=_is_demo_user(user),
    )
    if updated is None:
        raise AppError(code="NOT_FOUND", message="Caso clínico no encontrado.", status_code=404)
    await repo.record_audit(
        user_id=int(user["id"]),
        action="case_update",
        case_code=cc,
        client_ip_hash=_ip_hash(get_real_client_ip(request)),
        meta={"fields_count": len(updates)},
    )
    return JSONResponse(
        status_code=200,
        content={"case": _decrypt_case_row(updated, cipher)},
        headers=CLINICAL_HEADERS,
    )


@router.delete("/v1/cardioasist/cases/{case_code}")
async def delete_case(
    case_code: str,
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    repo, _ = _get_repo_and_cipher(request)
    cc = case_code.strip().upper()
    ok = await repo.soft_delete_case(
        case_code=cc, owner_user_id=_owner_scope(user), is_demo=_is_demo_user(user)
    )
    if not ok:
        raise AppError(code="NOT_FOUND", message="Caso clínico no encontrado.", status_code=404)
    await repo.record_audit(
        user_id=int(user["id"]),
        action="case_delete",
        case_code=cc,
        client_ip_hash=_ip_hash(get_real_client_ip(request)),
    )
    return JSONResponse(
        status_code=200,
        content={"deleted": True, "case_code": cc},
        headers=CLINICAL_HEADERS,
    )


@router.post("/v1/cardioasist/cases/{case_code}/followups")
async def upsert_case_followup(
    case_code: str,
    payload: FollowupUpsertRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    repo, cipher = _get_repo_and_cipher(request)
    existing = await repo.get_case_by_code(
        case_code, owner_user_id=_owner_scope(user), is_demo=_is_demo_user(user)
    )
    if existing is None:
        raise AppError(code="NOT_FOUND", message="Caso clínico no encontrado.", status_code=404)
    cc = str(existing["case_code"])
    enc_notes = cipher.encrypt_field(
        payload.notes, case_code=cc, field_name=f"followup_{payload.milestone}"
    )
    row = await repo.upsert_followup(
        case_id=int(existing["id"]),
        milestone=payload.milestone,
        followup_date=payload.followup_date,
        vital_status=payload.vital_status,
        nyha_class=payload.nyha_class,
        rutherford_grade=payload.rutherford_grade,
        graft_patency=payload.graft_patency,
        readmission=payload.readmission,
        reintervention=payload.reintervention,
        phi_notes_enc=enc_notes,
        extra_data=payload.extra_data,
    )
    await repo.record_audit(
        user_id=int(user["id"]),
        action="followup_upsert",
        case_code=cc,
        client_ip_hash=_ip_hash(get_real_client_ip(request)),
        meta={"milestone": payload.milestone},
    )
    return JSONResponse(
        status_code=200,
        content={"followup": _decrypt_followup_row(row, cipher, cc)},
        headers=CLINICAL_HEADERS,
    )


# ----------------------------------------------------------------------
# Estadísticas quirúrgicas y exportación científica 100% anonimizada
# ----------------------------------------------------------------------
@router.get("/v1/cardioasist/protocols")
async def get_clinical_protocols(
    full: bool = Query(default=False),
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    del user  # solo autenticación clínica
    return JSONResponse(
        status_code=200,
        content=list_protocols_summary(include_full=full),
        headers=CLINICAL_HEADERS,
    )


@router.get("/v1/cardioasist/protocols/match")
async def match_clinical_protocol(
    code: str | None = Query(default=None, max_length=32),
    label: str | None = Query(default=None, max_length=260),
    protocol_id: str | None = Query(default=None, max_length=64),
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    del user  # solo autenticación clínica
    matched = match_protocol(code=code, label=label, protocol_id=protocol_id)
    summary = list_protocols_summary(include_full=False)
    return JSONResponse(
        status_code=200,
        content={
            "matched": matched is not None,
            "protocol": matched,
            "catalog_version": PROTOCOLS_CATALOG_VERSION,
            "available": summary["available"],
        },
        headers=CLINICAL_HEADERS,
    )


@router.get("/v1/cardioasist/cie10/search")
async def clinical_cie10_search(
    request: Request,
    query: str = Query(..., min_length=1, max_length=120),
    code_type: Literal["diagnostico", "procedimiento"] = Query(default="diagnostico"),
    system: Literal["CIE10-DX", "CIE11"] = Query(default="CIE10-DX"),
    billable_only: bool = Query(default=False),
    limit: int = Query(default=8, ge=1, le=20),
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    del user  # solo autenticación clínica
    coding_service = request.app.state.coding_service
    if system == "CIE11" and code_type == "diagnostico":
        res11 = await coding_service.search_cie11(query=query, limit=min(limit * 3, 30))
        data = res11.model_dump() if hasattr(res11, "model_dump") else res11
        items = [
            it
            for it in (data.get("results") or [])
            if it.get("code") and "&" not in it["code"] and "/" not in it["code"]
        ][:limit]
        data["results"], data["total"] = items, len(items)
        return JSONResponse(status_code=200, content=data, headers=CLINICAL_HEADERS)
    result = await coding_service.search_cie10(
        query=query,
        type=code_type,
        billable_only=billable_only,
        limit=limit,
    )
    payload = result.model_dump() if hasattr(result, "model_dump") else result
    return JSONResponse(status_code=200, content=payload, headers=CLINICAL_HEADERS)


@router.get("/v1/cardioasist/stats")
async def get_clinical_stats(
    request: Request,
    branch: Literal["cardiac", "vascular"] | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El registro clínico no está disponible.",
            status_code=503,
        )
    ent = await _get_entitlements(repo, user)
    stats = await repo.get_stats(
        owner_user_id=_owner_scope(user),
        is_demo=_is_demo_user(user),
        branch=branch,
        date_from=date_from,
        date_to=date_to,
    )
    if not ent["can_advanced_stats"]:
        mort = stats.get("mortality") or {}
        stats = {
            **stats,
            "advanced_locked": True,
            "mortality": {
                "evaluated_n": mort.get("evaluated_n", 0),
                "observed_n": mort.get("observed_n", 0),
                "observed_30d_pct": mort.get("observed_30d_pct"),
                "expected_euroscore2_avg_pct": None,
                "oe_evaluated_n": 0,
                "oe_ratio": None,
            },
            "complication_rates_pct": {},
            "durations": {},
        }
    else:
        stats = {**stats, "advanced_locked": False}
    return JSONResponse(status_code=200, content=stats, headers=CLINICAL_HEADERS)


@router.get("/v1/cardioasist/export")
async def export_anonymized_dataset(
    request: Request,
    format: Literal["xlsx", "csv", "zip", "json"] = Query(default="xlsx"),
    branch: Literal["cardiac", "vascular"] | None = Query(default=None),
    management_type: Literal["quirurgico", "medico"] | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> StreamingResponse:
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El registro clínico no está disponible.",
            status_code=503,
        )
    ent = await _get_entitlements(repo, user)
    if format in {"xlsx", "zip"} and not ent["can_scientific_export"]:
        raise AppError(
            code="SCIENTIFIC_EXPORT_LOCKED",
            message=(
                "La exportación científica (.xlsx / .zip con diccionario SPSS/R/Jamovi) "
                "requiere plan activo. En Prueba siempre tienes respaldo plano CSV/JSON."
            ),
            status_code=402,
            details={"format": format, "plan_tier": ent["plan_tier"]},
        )

    owner = _owner_scope(user)
    is_demo = _is_demo_user(user)
    cases = await repo.list_cases_for_export(
        owner_user_id=owner,
        is_demo=is_demo,
        branch=branch,
        management_type=management_type,
        date_from=date_from,
        date_to=date_to,
    )
    followups = await repo.list_followups_for_export(
        owner_user_id=owner,
        is_demo=is_demo,
        branch=branch,
        management_type=management_type,
        date_from=date_from,
        date_to=date_to,
    )
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    prefix = "cardioasist_demo" if is_demo else "cardioasist_anon"

    if format == "xlsx":
        buf = build_xlsx_export(cases, followups)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = f"{prefix}_{stamp}.xlsx"
    elif format == "zip":
        buf = build_csv_zip_export(cases, followups)
        media_type = "application/zip"
        filename = f"{prefix}_{stamp}_csv_dict.zip"
    elif format == "json":
        buf = build_raw_json_export(cases, followups)
        media_type = "application/json; charset=utf-8"
        filename = f"{'cardioasist_demo_backup' if is_demo else 'cardioasist_backup'}_{stamp}.json"
    else:
        buf = build_csv_export(cases, followups)
        media_type = "text/csv; charset=utf-8"
        filename = f"{prefix}_{stamp}.csv"

    await repo.record_audit(
        user_id=int(user["id"]),
        action=f"export_{format}",
        client_ip_hash=_ip_hash(get_real_client_ip(request)),
        meta={
            "format": format,
            "cases": len(cases),
            "followups": len(followups),
            "scope": "demo" if is_demo else "clinical",
        },
    )
    headers = {
        **CLINICAL_HEADERS,
        "Content-Disposition": f'attachment; filename="{filename}"',
    }
    return StreamingResponse(
        _stream_spooled_file(buf),
        media_type=media_type,
        headers=headers,
    )


# ----------------------------------------------------------------------
# Monetización Bloque 2 — Suscripciones sin PayPal (BDV BCV + USDC/USDT)
# ----------------------------------------------------------------------
@router.get("/v1/cardioasist/subscription/plans")
async def get_subscription_plans(
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    _require_not_demo(user)
    cfg: Settings = request.app.state.settings
    repo = request.app.state.cardioasist_repo
    ent = await _get_entitlements(repo, user)
    ea_used = await repo.count_early_adopters()
    return JSONResponse(
        status_code=200,
        content=build_plans_catalog_response(
            user=user,
            entitlements=ent,
            early_adopter_used=ea_used,
            settings=cfg,
        ),
        headers=CLINICAL_HEADERS,
    )


@router.get("/v1/cardioasist/subscription/pago-movil/info")
async def get_subscription_pago_movil_info(
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    _require_not_demo(user)
    cfg: Settings = request.app.state.settings
    http_client = getattr(request.app.state, "billing_http_client", None)
    info = await fetch_pago_movil_info(cfg, http_client=http_client)
    rate = float(info.get("bcv_usd_rate") or 0)
    amounts_ves: dict[str, dict[str, float]] = {}
    if rate > 0:
        for tier in ("early_adopter", "pro", "resident"):
            amounts_ves[tier] = {
                "monthly": round(CARDIOASIST_PLANS[tier]["monthly_usd"] * rate, 2),
                "annual": round(CARDIOASIST_PLANS[tier]["annual_usd"] * rate, 2),
            }
    if not cfg.enable_cardioasist_pago_movil:
        return JSONResponse(
            status_code=200,
            content={
                "status": "disabled",
                "enable_pago_movil": False,
                "bcv_usd_rate": rate,
                "amounts_ves": amounts_ves,
            },
            headers=CLINICAL_HEADERS,
        )
    return JSONResponse(
        status_code=200,
        content={**info, "enable_pago_movil": True, "amounts_ves": amounts_ves},
        headers=CLINICAL_HEADERS,
    )


@router.post("/v1/cardioasist/subscription/pago-movil/verify")
async def verify_subscription_pago_movil(
    payload: SubscriptionPagoMovilRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    _require_not_demo(user)
    cfg: Settings = request.app.state.settings
    if not cfg.enable_cardioasist_pago_movil:
        raise AppError(
            code="PAGO_MOVIL_DISABLED",
            message=(
                "Pago Móvil deshabilitado temporalmente. Usa USDC/USDT (BEP-20) "
                "o coordina en Bs. por WhatsApp Ventas (+58 412-4987913)."
            ),
            status_code=400,
        )
    repo = request.app.state.cardioasist_repo
    http_client = getattr(request.app.state, "billing_http_client", None)

    ea_used = await repo.count_early_adopters()
    max_ea = int(cfg.cardioasist_early_adopter_max_slots or EARLY_ADOPTER_MAX_SLOTS)
    eff_plan, price_usd, grant_ea = resolve_checkout_price(
        requested_plan=payload.plan_tier,
        billing_cycle=payload.billing_cycle,
        user=user,
        early_adopter_used=ea_used,
        max_early_slots=max_ea,
    )

    clean_ref = "".join(ch for ch in payload.reference if ch.isdigit())
    if len(clean_ref) < 4:
        raise InvalidParameterError("La referencia debe tener al menos 4 dígitos.")
    sub_ref = f"pm:{clean_ref}"
    if await repo.subscription_reference_exists(sub_ref):
        raise AppError(
            code="REFERENCE_ALREADY_USED",
            message="Esta referencia de Pago Móvil ya fue utilizada.",
            status_code=409,
        )

    info = await fetch_pago_movil_info(cfg, http_client=http_client)
    bcv_rate = float(info.get("bcv_usd_rate") or 0)
    rec = await reconcile_pago_movil_reference(
        settings=cfg,
        reference=clean_ref,
        amount_usd=price_usd,
        bcv_rate=bcv_rate,
        user_id=int(user["id"]),
        username=str(user["username"]),
        http_client=http_client,
    )
    if rec.get("status") == "pending":
        return JSONResponse(
            status_code=202,
            content={
                "activated": False,
                "status": "pending",
                "message": (
                    "Pago aún no detectado en BDV. Si acabas de transferir, "
                    "espera 15–30 segundos y vuelve a verificar."
                ),
            },
            headers=CLINICAL_HEADERS,
        )
    if rec.get("status") != "success":
        raise AppError(
            code=str(rec.get("code") or "PAYMENT_NOT_VERIFIED"),
            message=str(rec.get("message") or "No se pudo verificar el Pago Móvil BDV."),
            status_code=400,
        )

    sub = await repo.activate_subscription(
        user_id=int(user["id"]),
        plan_tier=eff_plan,
        billing_cycle=payload.billing_cycle,
        payment_method="pago_movil_bdv",
        payment_reference=sub_ref,
        amount_usd=price_usd,
        currency="VES",
        duration_days=CYCLE_DAYS[payload.billing_cycle],
        grant_early_adopter=grant_ea,
        max_early_slots=max_ea,
        amount_ves=float(rec.get("amount_ves") or round(price_usd * bcv_rate, 2)),
        bcv_rate=bcv_rate,
        meta={"bank_ref": clean_ref},
    )
    updated_user = await repo.get_user_by_id(int(user["id"])) or user
    ent = await _get_entitlements(repo, updated_user)
    asyncio.create_task(
        send_clinical_telegram_alert(
            cfg,
            "💰 [SUSCRIPCIÓN BDV · CardioAsist v2]\n"
            f"Usuario: {user['username']}\n"
            f"Plan: {eff_plan} ({payload.billing_cycle})\n"
            f"Monto: ${price_usd:.2f} (Bs. {sub.get('amount_ves')})\n"
            f"Ref: {clean_ref}",
        )
    )
    return JSONResponse(
        status_code=200,
        content={"activated": True, "subscription": sub, "entitlements": ent},
        headers=CLINICAL_HEADERS,
    )


@router.post("/v1/cardioasist/subscription/crypto/verify")
async def verify_subscription_crypto(
    payload: SubscriptionCryptoRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    _require_not_demo(user)
    cfg: Settings = request.app.state.settings
    repo = request.app.state.cardioasist_repo
    billing_repo = getattr(request.app.state, "billing_repo", None)
    http_client = getattr(request.app.state, "billing_http_client", None)

    ea_used = await repo.count_early_adopters()
    max_ea = int(cfg.cardioasist_early_adopter_max_slots or EARLY_ADOPTER_MAX_SLOTS)
    eff_plan, price_usd, grant_ea = resolve_checkout_price(
        requested_plan=payload.plan_tier,
        billing_cycle=payload.billing_cycle,
        user=user,
        early_adopter_used=ea_used,
        max_early_slots=max_ea,
    )

    tx_clean = payload.tx_hash.strip().lower()
    sub_ref = f"bsc:{tx_clean}"
    if await repo.subscription_reference_exists(sub_ref):
        raise AppError(
            code="TX_ALREADY_USED",
            message="Esta transacción (tx_hash) ya fue utilizada en CardioAsist.",
            status_code=409,
        )
    if billing_repo is not None and await billing_repo.tx_hash_exists(tx_clean):
        raise AppError(
            code="TX_ALREADY_USED",
            message="Esta transacción (tx_hash) ya fue utilizada en otra orden.",
            status_code=409,
        )

    contract = cfg.pay_usdc_bsc_contract if payload.token == "USDC" else cfg.pay_usdt_bsc_contract
    payment_method = "bsc_usdc" if payload.token == "USDC" else "bsc_usdt"
    verified = await verify_bsc_token_receipt(
        tx_hash=tx_clean,
        expected_wallet=cfg.pay_usdt_bsc_wallet,
        min_amount_usd=price_usd,
        contract=contract,
        token_symbol=payload.token,
        decimals=18,
        rpc_urls=cfg.parsed_bsc_rpc_urls,
        http_client=http_client,
    )

    sub = await repo.activate_subscription(
        user_id=int(user["id"]),
        plan_tier=eff_plan,
        billing_cycle=payload.billing_cycle,
        payment_method=payment_method,
        payment_reference=sub_ref,
        amount_usd=float(verified["amount_usd"]),
        currency=payload.token,
        duration_days=CYCLE_DAYS[payload.billing_cycle],
        grant_early_adopter=grant_ea,
        max_early_slots=max_ea,
        payer_wallet=verified.get("payer_wallet"),
        meta={"block_number": verified.get("block_number"), "token": payload.token},
    )
    updated_user = await repo.get_user_by_id(int(user["id"])) or user
    ent = await _get_entitlements(repo, updated_user)
    asyncio.create_task(
        send_clinical_telegram_alert(
            cfg,
            f"💰 [SUSCRIPCIÓN {payload.token} BEP-20 · CardioAsist v2]\n"
            f"Usuario: {user['username']}\n"
            f"Plan: {eff_plan} ({payload.billing_cycle})\n"
            f"Monto: {verified['amount_usd']:.2f} {payload.token}\n"
            f"Tx: {tx_clean[:12]}...{tx_clean[-6:]}",
        )
    )
    return JSONResponse(
        status_code=200,
        content={"activated": True, "subscription": sub, "entitlements": ent},
        headers=CLINICAL_HEADERS,
    )


# ----------------------------------------------------------------------
# Asistente IA CardioAsist (Zero-PHI, rate limit y menú contextual)
# ----------------------------------------------------------------------
class AssistChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=800)


ASSIST_HIDDEN_PRICING_ROLES = frozenset({"directora_medica", "superadmin"})
ASSIST_PWA_VERSION = "cardioasist-shell-v17"


async def _resolve_clinical_user(request: Request) -> dict[str, Any] | None:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        return None
    cookie_val = request.cookies.get(CARDIOASIST_CLINICAL_COOKIE)
    if not cookie_val:
        return None
    secret = resolve_clinical_session_secret(cfg.cardioasist_clinical_session_secret, cfg.api_key)
    if not secret:
        return None
    claims = verify_clinical_session(cookie_val, secret)
    if claims is None:
        return None
    user = await repo.get_user_by_id(int(claims["user_id"]))
    if (
        user is None
        or not user.get("is_active")
        or str(user.get("audit_status") or "") == "suspended"
    ):
        return None
    return user


async def _resolve_colleague_session(request: Request) -> dict[str, Any] | None:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "billing_repo", None)
    cookie_val = request.cookies.get(CARDIOASIST_SESSION_COOKIE)
    if not cookie_val or repo is None:
        return None
    secret = resolve_session_secret(cfg.cardioasist_session_secret, cfg.api_key)
    if not secret:
        return None
    claims = verify_cardioasist_session(cookie_val, secret)
    if claims is None:
        return None
    status = await repo.get_api_key_by_id(int(claims["api_key_id"]))
    if (
        status is None
        or not status.get("is_active")
        or _is_expired_iso(str(status.get("expires_at") or ""))
    ):
        return None
    return status


def _assist_menu(*, clinical: bool, show_pricing: bool) -> list[dict[str, Any]]:
    whatsapp_item = {
        "id": "whatsapp",
        "label": "Soporte WhatsApp" if clinical else "WhatsApp Soporte",
        "subtitle": SUPPORT_WHATSAPP_DISPLAY,
        "action": "whatsapp",
        "url": SUPPORT_WHATSAPP_URL,
    }
    if not clinical:
        return [
            {
                "id": "assistant",
                "label": "Asistente IA",
                "subtitle": "Guía de uso y codificación 24/7",
                "action": "chat",
            },
            {
                "id": "demo",
                "label": "Probar Modo QA / Demo",
                "subtitle": "Entorno de prueba sin PHI",
                "action": "demo",
            },
            {"id": "guide", "label": "Guía Rápida & FAQ", "action": "guide"},
            whatsapp_item,
        ]
    items: list[dict[str, Any]] = [
        {
            "id": "assistant",
            "label": "Asistente IA (Guía y Codificación)",
            "subtitle": "Guía de uso y codificación 24/7",
            "action": "chat",
        },
        {"id": "guide", "label": "Guía Rápida & FAQ", "action": "guide"},
        {"id": "report", "label": "Reportar incidencia / Sugerencia", "action": "report"},
        whatsapp_item,
    ]
    if show_pricing:
        items.append(
            {
                "id": "pricing",
                "label": "Planes y Activación",
                "subtitle": "Suscripción y API",
                "action": "link",
                "url": "/pricing",
            }
        )
    return items


def _assist_config_payload(
    *,
    context: str,
    is_demo: bool,
    role: str | None,
    show_pricing: bool,
    notice: str,
) -> dict[str, Any]:
    clinical = context == "clinical"
    return {
        "context": context,
        "is_demo": is_demo,
        "role": role,
        "show_pricing": show_pricing,
        "menu": _assist_menu(clinical=clinical, show_pricing=show_pricing),
        "whatsapp": {
            "display": SUPPORT_WHATSAPP_DISPLAY,
            "url": SUPPORT_WHATSAPP_URL,
        },
        "disclaimer": ASSIST_DISCLAIMER,
        "phi_notice": ASSIST_PHI_NOTICE,
        "pwa_version": ASSIST_PWA_VERSION,
        "notice": notice,
    }


@router.get("/v1/cardioasist/assist/config")
async def cardioasist_assist_config(request: Request) -> JSONResponse:
    """Menú contextual y visibilidad de Planes según sesión real (nunca confía en el cliente)."""
    cfg: Settings = request.app.state.settings
    user = await _resolve_clinical_user(request)
    if user is not None:
        repo = getattr(request.app.state, "cardioasist_repo", None)
        ent = await _get_entitlements(repo, user) if repo is not None else {}
        role = str(user.get("role") or "surgeon")
        is_demo = _is_demo_user(user)
        active_sub = bool(ent.get("is_paid_active") or ent.get("is_founder"))
        show_pricing = role not in ASSIST_HIDDEN_PRICING_ROLES and (is_demo or not active_sub)
        return JSONResponse(
            status_code=200,
            content=_assist_config_payload(
                context="clinical",
                is_demo=is_demo,
                role=role,
                show_pricing=show_pricing,
                notice=cfg.notice,
            ),
            headers=CLINICAL_HEADERS,
        )

    colleague = await _resolve_colleague_session(request)
    if colleague is not None:
        return JSONResponse(
            status_code=200,
            content=_assist_config_payload(
                context="clinical",
                is_demo=False,
                role="colleague",
                show_pricing=False,
                notice=cfg.notice,
            ),
            headers=CLINICAL_HEADERS,
        )

    return JSONResponse(
        status_code=200,
        content=_assist_config_payload(
            context="public",
            is_demo=False,
            role=None,
            show_pricing=True,
            notice=cfg.notice,
        ),
        headers=CLINICAL_HEADERS,
    )


@router.post("/v1/cardioasist/assist/chat")
async def cardioasist_assist_chat(
    payload: AssistChatRequest,
    request: Request,
) -> JSONResponse:
    """Chat guiado con Zero-PHI, AI Shield, rate limit y output guard (sin guardar prompts)."""
    cfg: Settings = request.app.state.settings
    if not _is_allowed_origin(request, cfg):
        raise AppError(
            code="CSRF_ORIGIN_DENIED",
            message="Origen no autorizado.",
            status_code=403,
        )

    user = await _resolve_clinical_user(request)
    limiter = getattr(request.app.state, "assist_limiter", None)
    if limiter is not None:
        bucket_key = (
            f"user:{int(user['id'])}" if user is not None else f"ip:{get_real_client_ip(request)}"
        )
        allowed, reason, retry_after = limiter.check_and_record(bucket_key)
        if not allowed:
            messages = {
                "ASSIST_DAILY_LIMIT": (
                    "Alcanzaste el límite diario del asistente (30/día). Intenta mañana."
                ),
                "ASSIST_GLOBAL_LIMIT": (
                    "El asistente alcanzó su cupo global diario. Intenta más tarde."
                ),
                "ASSIST_RATE_LIMITED": (
                    "Demasiadas consultas seguidas (5/min). Espera unos segundos."
                ),
            }
            code = reason or "ASSIST_RATE_LIMITED"
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": code,
                        "message": messages.get(code, "Límite de uso alcanzado."),
                        "details": {"retry_after_seconds": int(retry_after)},
                    },
                    "notice": cfg.notice,
                },
                headers={**CLINICAL_HEADERS, "Retry-After": str(max(1, int(retry_after)))},
            )

    message = payload.message.strip()
    if not message:
        raise AppError(
            code="ASSIST_EMPTY",
            message="Escribe una consulta breve para el asistente.",
            status_code=400,
        )
    if detect_phi(message):
        raise AppError(
            code="PHI_DETECTED",
            message=(
                "No ingreses nombres, cédulas, teléfonos ni correos de pacientes. "
                "Reformula tu consulta sin datos identificables."
            ),
            status_code=400,
        )
    if is_hostile_prompt(message):
        raise AppError(
            code="ASSIST_PROMPT_BLOCKED",
            message="No puedo procesar esa solicitud. Reformula tu consulta sobre CardioAsist.",
            status_code=400,
        )

    context = "clinical" if user is not None else "public"
    engine = getattr(request.app.state, "assist_engine", None)
    if engine is None:
        reply = fallback_reply(message, context)
    else:
        reply = await engine.generate(message, context)
    return JSONResponse(
        status_code=200,
        content={
            "reply": guard_assistant_output(reply),
            "context": context,
            "disclaimer": ASSIST_DISCLAIMER,
            "phi_notice": ASSIST_PHI_NOTICE,
            "notice": cfg.notice,
        },
        headers=CLINICAL_HEADERS,
    )
