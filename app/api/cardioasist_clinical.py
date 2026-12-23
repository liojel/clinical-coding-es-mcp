"""API REST clínica aislada para CardioAsist v2 (/v1/cardioasist/*, oculta de OpenAPI)."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.config import Settings
from app.exceptions import AppError, UnauthorizedError
from app.security import (
    CARDIOASIST_CLINICAL_COOKIE,
    CARDIOASIST_CLINICAL_COOKIE_PATH,
    ActiveDefenseGuard,
    get_real_client_ip,
    resolve_clinical_session_secret,
    sign_clinical_session,
    verify_clinical_session,
)
from app.services.cardioasist_export import (
    build_csv_export,
    build_csv_zip_export,
    build_xlsx_export,
)
from app.services.phi_crypto import (
    PhiCipher,
    hash_clinical_password,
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
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=8, max_length=200)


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

    # Pestaña 3 — Intra-operatorio
    surgery_date: date
    primary_proc_code: str = Field(..., min_length=1, max_length=32)
    primary_proc_label: str = Field(..., min_length=1, max_length=260)
    associated_procs: list[CodeItem] = Field(default_factory=list, max_length=20)
    approach: Literal["esternotomia", "minitoracotomia", "abierto", "endovascular", "hibrido"]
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


class CaseUpdateRequest(BaseModel):
    record_status: Literal["draft", "completed", "archived"] | None = None
    full_name: str | None = Field(default=None, min_length=2, max_length=180)
    medical_record: str | None = Field(default=None, min_length=1, max_length=80)
    hospital: str | None = Field(default=None, max_length=160)
    age_years: int | None = Field(default=None, ge=0, le=120)
    sex: Literal["M", "F", "O"] | None = None
    weight_kg: float | None = Field(default=None, ge=1, le=350)
    height_cm: float | None = Field(default=None, ge=30, le=250)
    branch: Literal["cardiac", "vascular"] | None = None
    priority: Literal["electiva", "urgencia", "emergencia"] | None = None
    primary_dx_code: str | None = Field(default=None, min_length=1, max_length=32)
    primary_dx_label: str | None = Field(default=None, min_length=1, max_length=260)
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
    surgery_date: date | None = None
    primary_proc_code: str | None = Field(default=None, min_length=1, max_length=32)
    primary_proc_label: str | None = Field(default=None, min_length=1, max_length=260)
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


class FollowupUpsertRequest(BaseModel):
    milestone: Literal["30d", "6m", "1a", "otro"]
    followup_date: date
    vital_status: Literal["vivo", "fallecido", "perdido"]
    nyha_class: int | None = Field(default=None, ge=1, le=4)
    rutherford_grade: int | None = Field(default=None, ge=0, le=6)
    graft_patency: Literal["permeable", "estenosis", "ocluido", "no_aplica"] | None = None
    readmission: bool = False
    reintervention: bool = False
    notes: str | None = Field(default=None, max_length=5000)
    extra_data: dict[str, Any] = Field(default_factory=dict)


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


def _user_public_dict(user: dict[str, Any], expires_at: str | None = None) -> dict[str, Any]:
    return {
        "authenticated": True,
        "user_id": int(user["id"]),
        "username": user["username"],
        "display_name": user["display_name"],
        "role": user["role"],
        "must_change_password": bool(user.get("must_change_password")),
        "linked_api_key_id": user.get("linked_api_key_id"),
        "expires_at": expires_at,
    }


def _owner_scope(user: dict[str, Any]) -> int | None:
    return None if user.get("role") == "admin" else int(user["id"])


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
    if user is None or not user.get("is_active"):
        raise UnauthorizedError("Cuenta clínica inactiva o inexistente.")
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


def _decrypt_case_row(row: dict[str, Any], cipher: PhiCipher) -> dict[str, Any]:
    cc = str(row["case_code"])
    out = {k: v for k, v in row.items() if not k.startswith("phi_") and k != "id"}
    out["full_name"] = cipher.decrypt_field(
        row.get("phi_full_name_enc"), case_code=cc, field_name="full_name"
    )
    out["medical_record"] = cipher.decrypt_field(
        row.get("phi_medical_record_enc"), case_code=cc, field_name="medical_record"
    )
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

    user = await repo.get_user_by_username(payload.username)
    ok = (
        user is not None
        and bool(user.get("is_active"))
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

    token, exp = sign_clinical_session(
        user_id=int(user["id"]),
        username=str(user["username"]),
        role=str(user["role"]),
        secret=secret,
        ttl_seconds=cfg.cardioasist_clinical_session_ttl_seconds,
    )
    exp_iso = datetime.fromtimestamp(exp, tz=UTC).isoformat()
    resp = JSONResponse(
        status_code=200,
        content=_user_public_dict(user, expires_at=exp_iso),
        headers=CLINICAL_HEADERS,
    )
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


@router.get("/v1/cardioasist/clinical/me")
async def clinical_me(user: dict[str, Any] = Depends(require_clinical_auth)) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content=_user_public_dict(user, expires_at=user.get("_session_expires_at")),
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
    token, exp = sign_clinical_session(
        user_id=int(user["id"]),
        username=str(user["username"]),
        role=str(user["role"]),
        secret=secret,
        ttl_seconds=cfg.cardioasist_clinical_session_ttl_seconds,
    )
    exp_iso = datetime.fromtimestamp(exp, tz=UTC).isoformat()
    user_updated = {**user, "must_change_password": False}
    resp = JSONResponse(
        status_code=200,
        content={**_user_public_dict(user_updated, expires_at=exp_iso), "updated": True},
        headers=CLINICAL_HEADERS,
    )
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


# ----------------------------------------------------------------------
# CRUD de casos quirúrgicos (4 pestañas + PHI AES-256-GCM)
# ----------------------------------------------------------------------
@router.get("/v1/cardioasist/cases")
async def list_cases(
    request: Request,
    branch: Literal["cardiac", "vascular"] | None = Query(default=None),
    priority: Literal["electiva", "urgencia", "emergencia"] | None = Query(default=None),
    status: Literal["draft", "completed", "archived"] | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    mrn: str | None = Query(default=None, max_length=80),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    repo, cipher = _get_repo_and_cipher(request)
    mrn_idx = cipher.blind_index(mrn) if mrn else None
    rows = await repo.list_cases(
        owner_user_id=_owner_scope(user),
        branch=branch,
        priority=priority,
        status=status,
        date_from=date_from,
        date_to=date_to,
        mrn_blind_idx=mrn_idx,
        limit=limit,
        offset=offset,
    )
    items = [_decrypt_case_row(r, cipher) for r in rows]
    if q and q.strip():
        needle = q.strip().lower()
        items = [
            it
            for it in items
            if needle in str(it.get("case_code") or "").lower()
            or needle in str(it.get("full_name") or "").lower()
            or needle in str(it.get("medical_record") or "").lower()
            or needle in str(it.get("primary_dx_label") or "").lower()
            or needle in str(it.get("primary_proc_label") or "").lower()
        ]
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
    case_code = await repo.reserve_next_case_code(payload.surgery_date.year)
    raw = payload.model_dump()

    db_data = {
        k: v
        for k, v in raw.items()
        if k not in {"full_name", "medical_record", "hospital", "evolution_notes"}
    }
    db_data["phi_full_name_enc"] = cipher.encrypt_field(
        payload.full_name, case_code=case_code, field_name="full_name"
    )
    db_data["phi_medical_record_enc"] = cipher.encrypt_field(
        payload.medical_record, case_code=case_code, field_name="medical_record"
    )
    db_data["phi_hospital_enc"] = cipher.encrypt_field(
        payload.hospital, case_code=case_code, field_name="hospital"
    )
    db_data["phi_mrn_blind_idx"] = cipher.blind_index(payload.medical_record)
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
        meta={"branch": payload.branch},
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
    row = await repo.get_case_by_code(case_code, owner_user_id=_owner_scope(user))
    if row is None:
        raise AppError(code="NOT_FOUND", message="Caso quirúrgico no encontrado.", status_code=404)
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
    existing = await repo.get_case_by_code(case_code, owner_user_id=_owner_scope(user))
    if existing is None:
        raise AppError(code="NOT_FOUND", message="Caso quirúrgico no encontrado.", status_code=404)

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

    updated = await repo.update_case(
        case_code=cc,
        owner_user_id=_owner_scope(user),
        updates=updates,
    )
    if updated is None:
        raise AppError(code="NOT_FOUND", message="Caso quirúrgico no encontrado.", status_code=404)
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
    ok = await repo.soft_delete_case(case_code=cc, owner_user_id=_owner_scope(user))
    if not ok:
        raise AppError(code="NOT_FOUND", message="Caso quirúrgico no encontrado.", status_code=404)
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
    existing = await repo.get_case_by_code(case_code, owner_user_id=_owner_scope(user))
    if existing is None:
        raise AppError(code="NOT_FOUND", message="Caso quirúrgico no encontrado.", status_code=404)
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
@router.get("/v1/cardioasist/cie10/search")
async def clinical_cie10_search(
    request: Request,
    query: str = Query(..., min_length=1, max_length=120),
    code_type: Literal["diagnostico", "procedimiento"] = Query(default="diagnostico"),
    billable_only: bool = Query(default=False),
    limit: int = Query(default=8, ge=1, le=20),
    user: dict[str, Any] = Depends(require_clinical_auth),
) -> JSONResponse:
    del user  # solo autenticación clínica
    coding_service = request.app.state.coding_service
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
    stats = await repo.get_stats(
        owner_user_id=_owner_scope(user),
        branch=branch,
        date_from=date_from,
        date_to=date_to,
    )
    return JSONResponse(status_code=200, content=stats, headers=CLINICAL_HEADERS)


@router.get("/v1/cardioasist/export")
async def export_anonymized_dataset(
    request: Request,
    format: Literal["xlsx", "csv", "zip"] = Query(default="xlsx"),
    branch: Literal["cardiac", "vascular"] | None = Query(default=None),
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
    owner = _owner_scope(user)
    cases = await repo.list_cases_for_export(
        owner_user_id=owner, branch=branch, date_from=date_from, date_to=date_to
    )
    followups = await repo.list_followups_for_export(
        owner_user_id=owner, branch=branch, date_from=date_from, date_to=date_to
    )
    stamp = datetime.now(UTC).strftime("%Y%m%d")

    if format == "xlsx":
        buf = build_xlsx_export(cases, followups)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = f"cardioasist_anon_{stamp}.xlsx"
    elif format == "zip":
        buf = build_csv_zip_export(cases, followups)
        media_type = "application/zip"
        filename = f"cardioasist_anon_{stamp}_csv_dict.zip"
    else:
        buf = build_csv_export(cases, followups)
        media_type = "text/csv; charset=utf-8"
        filename = f"cardioasist_anon_{stamp}.csv"

    await repo.record_audit(
        user_id=int(user["id"]),
        action=f"export_{format}",
        client_ip_hash=_ip_hash(get_real_client_ip(request)),
        meta={"format": format, "cases": len(cases), "followups": len(followups)},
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
