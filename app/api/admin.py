"""Endpoints administrativos (/v1/admin/*) y panel web liviano (/ops/)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.config import Settings
from app.exceptions import AppError, InvalidParameterError, UnauthorizedError
from app.security import (
    ADMIN_SESSION_COOKIE,
    ADMIN_SESSION_COOKIE_PATH,
    get_real_client_ip,
    resolve_admin_session_secret,
    sign_admin_session,
    verify_admin_session,
)
from app.services.cardioasist_billing import send_password_reset_email
from app.services.crypto_billing import generate_api_key
from app.services.phi_crypto import hash_clinical_password, verify_clinical_password

STATIC_DIR = Path(__file__).resolve().parent.parent / "static" / "ops"

ALLOWED_OPS_ASSETS: dict[str, str] = {
    "index.html": "text/html; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
}

OPS_SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Cache-Control": "no-cache, no-store, must-revalidate, max-age=0",
}

ADMIN_JSON_HEADERS: dict[str, str] = {
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
}

ALLOWED_CHANNELS = frozenset(
    {"cardioasist_colleague", "internal", "usdt_selfserve", "rapidapi", "x402"}
)
ALLOWED_PLANS = frozenset({"custom", "pro", "ultra", "mega"})
ALLOWED_SCOPES = frozenset({"clinical", "cima"})
ALLOWED_KEY_STATUSES = frozenset({"active", "revoked", "expired", "quota_exceeded"})


class AdminSessionRequest(BaseModel):
    api_key: str = Field(..., min_length=8, max_length=256)


class AdminPasswordLoginRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=160)
    password: str = Field(..., min_length=8, max_length=200)


class AdminForgotPasswordRequest(BaseModel):
    identifier: str = Field(..., min_length=3, max_length=160)


class AdminResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=200)
    new_password: str = Field(..., min_length=8, max_length=200)


class AdminChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=8, max_length=200)
    new_password: str = Field(..., min_length=8, max_length=200)


class AdminCreateKeyRequest(BaseModel):
    client_label: str = Field(..., min_length=2, max_length=120)
    client_channel: str = Field(default="cardioasist_colleague", max_length=60)
    plan: str = Field(default="custom", max_length=20)
    monthly_quota: int = Field(default=3000, ge=1, le=1_000_000)
    duration_days: int = Field(default=120, ge=1, le=3650)
    scopes: list[str] | None = Field(default=None)


def _extract_master_header(request: Request) -> str:
    x_api_key = request.headers.get("x-api-key")
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    authorization = request.headers.get("authorization")
    if authorization:
        parts = authorization.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
    return ""


def _clear_admin_cookie(response: Response, cfg: Settings) -> None:
    response.delete_cookie(
        key=ADMIN_SESSION_COOKIE,
        path=ADMIN_SESSION_COOKIE_PATH,
        httponly=True,
        secure=cfg.admin_cookie_secure,
        samesite="strict",
    )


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


def _authenticate_admin(request: Request) -> dict[str, Any] | None:
    """Devuelve contexto de auth admin (header maestro o cookie firmada) o None."""
    cfg: Settings = request.app.state.settings
    expected = cfg.api_key.strip()
    if not expected:
        return None

    candidate = _extract_master_header(request)
    if candidate and hmac.compare_digest(candidate, expected):
        return {"auth_mode": "api_key", "expires_at": None}

    cookie_val = request.cookies.get(ADMIN_SESSION_COOKIE)
    if cookie_val:
        secret = resolve_admin_session_secret(cfg.admin_session_secret, expected)
        claims = verify_admin_session(cookie_val, secret, expected)
        if claims is not None:
            exp_iso = datetime.fromtimestamp(int(claims["exp"]), tz=UTC).isoformat()
            return {
                "auth_mode": "cookie",
                "expires_at": exp_iso,
                "user_id": claims.get("user_id"),
                "username": claims.get("username"),
            }

    return None


def require_admin_auth(request: Request) -> dict[str, Any]:
    """Exige API_KEY maestra (header) o cookie kmd_admin_session válida + chequeo CSRF."""
    cfg: Settings = request.app.state.settings
    if not cfg.api_key.strip():
        raise UnauthorizedError("API_KEY maestra no configurada.")

    ctx = _authenticate_admin(request)
    if ctx is None:
        raise UnauthorizedError("Se requiere sesión administrativa o API_KEY maestra.")

    if ctx["auth_mode"] == "cookie" and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if not _is_allowed_origin(request, cfg):
            raise AppError(
                code="CSRF_ORIGIN_DENIED",
                message="Origen no autorizado para mutación administrativa.",
                status_code=403,
            )
    return ctx


router = APIRouter(tags=["Administración Ops"])


@router.post("/v1/admin/session", include_in_schema=False)
async def create_admin_session(
    payload: AdminSessionRequest,
    request: Request,
) -> JSONResponse:
    """Intercambia la API_KEY maestra por una cookie HttpOnly de corta duración (12h)."""
    cfg: Settings = request.app.state.settings
    expected = cfg.api_key.strip()
    if not expected:
        raise UnauthorizedError("API_KEY maestra no configurada.")

    guard = request.app.state.defense_guard
    client_ip = get_real_client_ip(request)
    user_agent = request.headers.get("user-agent", "")

    allowed, retry_after = guard.check_admin_login_allowed(client_ip)
    if not allowed:
        headers = {**ADMIN_JSON_HEADERS, "Retry-After": str(retry_after)}
        return JSONResponse(
            status_code=429,
            headers=headers,
            content={
                "error": {
                    "code": "ADMIN_LOGIN_LOCKED",
                    "message": ("Demasiados intentos fallidos. Acceso temporalmente bloqueado."),
                    "details": {"retry_after_seconds": retry_after},
                },
                "notice": cfg.notice,
            },
        )

    candidate = payload.api_key.strip()
    if not candidate or not hmac.compare_digest(candidate, expected):
        locked_now, lock_retry, escalated_ban = guard.record_admin_login_failure(client_ip)
        if locked_now or escalated_ban:
            action = (
                f"Bloqueo login /ops/ ({lock_retry}s) + auto-ban {cfg.autoban_hours}h."
                if escalated_ban
                else f"Bloqueo temporal login /ops/ ({lock_retry}s) tras fallos reiterados."
            )
            asyncio.create_task(
                guard.send_telegram_alert(
                    ip=client_ip,
                    path="/v1/admin/session",
                    user_agent=user_agent,
                    action=action,
                )
            )
        await asyncio.sleep(0.35)
        if locked_now:
            headers = {**ADMIN_JSON_HEADERS, "Retry-After": str(lock_retry)}
            return JSONResponse(
                status_code=429,
                headers=headers,
                content={
                    "error": {
                        "code": "ADMIN_LOGIN_LOCKED",
                        "message": (
                            "Demasiados intentos fallidos. Acceso temporalmente bloqueado."
                        ),
                        "details": {"retry_after_seconds": lock_retry},
                    },
                    "notice": cfg.notice,
                },
            )
        return JSONResponse(
            status_code=401,
            headers=ADMIN_JSON_HEADERS,
            content={
                "error": {
                    "code": "UNAUTHORIZED",
                    "message": "Credencial administrativa inválida.",
                    "details": {},
                },
                "notice": cfg.notice,
            },
        )

    guard.clear_admin_login_failures(client_ip)
    secret = resolve_admin_session_secret(cfg.admin_session_secret, expected)
    ttl = max(300, min(86400, int(cfg.admin_session_ttl_seconds)))
    token, exp_ts = sign_admin_session(expected, secret, ttl_seconds=ttl)
    exp_iso = datetime.fromtimestamp(exp_ts, tz=UTC).isoformat()

    resp = JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={
            "authenticated": True,
            "expires_at": exp_iso,
            "ttl_seconds": ttl,
            "notice": cfg.notice,
        },
    )
    resp.set_cookie(
        key=ADMIN_SESSION_COOKIE,
        value=token,
        max_age=ttl,
        path=ADMIN_SESSION_COOKIE_PATH,
        httponly=True,
        secure=cfg.admin_cookie_secure,
        samesite="strict",
    )
    return resp


@router.get("/v1/admin/bootstrap", include_in_schema=False)
async def get_admin_bootstrap(request: Request) -> JSONResponse:
    """Devuelve estado de sesión admin con HTTP 200 (evita ruido 401 al abrir /ops/)."""
    cfg: Settings = request.app.state.settings
    ctx = _authenticate_admin(request)
    if ctx is None:
        resp = JSONResponse(
            status_code=200,
            headers=ADMIN_JSON_HEADERS,
            content={"authenticated": False, "notice": cfg.notice},
        )
        if request.cookies.get(ADMIN_SESSION_COOKIE):
            _clear_admin_cookie(resp, cfg)
        return resp
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={
            "authenticated": True,
            "auth_mode": ctx["auth_mode"],
            "expires_at": ctx["expires_at"],
            "username": ctx.get("username"),
            "notice": cfg.notice,
        },
    )


@router.post("/v1/admin/login", include_in_schema=False)
async def login_admin_with_password(
    payload: AdminPasswordLoginRequest,
    request: Request,
) -> JSONResponse:
    """Inicia sesión en /ops/ con usuario/correo y contraseña (solo superadmin/admin)."""
    cfg: Settings = request.app.state.settings
    expected = cfg.api_key.strip()
    if not expected:
        raise UnauthorizedError("API_KEY maestra no configurada.")
    if not _is_allowed_origin(request, cfg):
        raise AppError(
            code="CSRF_ORIGIN_DENIED",
            message="Origen no autorizado.",
            status_code=403,
        )

    guard = request.app.state.defense_guard
    client_ip = get_real_client_ip(request)
    allowed, retry_after = guard.check_admin_login_allowed(client_ip)
    if not allowed:
        return JSONResponse(
            status_code=429,
            headers={**ADMIN_JSON_HEADERS, "Retry-After": str(retry_after)},
            content={
                "error": {
                    "code": "ADMIN_LOGIN_LOCKED",
                    "message": "Demasiados intentos fallidos. Acceso temporalmente bloqueado.",
                    "details": {"retry_after_seconds": retry_after},
                },
                "notice": cfg.notice,
            },
        )

    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El repositorio de usuarios no está disponible.",
            status_code=503,
        )

    user = await repo.get_user_by_identifier(payload.username)
    ok = (
        user is not None
        and bool(user.get("is_active"))
        and str(user.get("audit_status") or "") != "suspended"
        and str(user.get("role") or "") in {"superadmin", "admin"}
        and verify_clinical_password(payload.password, user.get("password_hash"))
    )
    if not ok:
        locked_now, lock_retry, escalated_ban = guard.record_admin_login_failure(client_ip)
        asyncio.create_task(
            repo.record_audit(
                user_id=int(user["id"]) if user else None,
                action="ops_login_fail",
                meta={"locked": locked_now, "banned": escalated_ban},
            )
        )
        if locked_now or escalated_ban:
            asyncio.create_task(
                guard.send_telegram_alert(
                    ip=client_ip,
                    path="/v1/admin/login",
                    user_agent=request.headers.get("user-agent", ""),
                    action=(
                        f"Bloqueo login /ops/ ({lock_retry}s) + auto-ban {cfg.autoban_hours}h."
                        if escalated_ban
                        else f"Bloqueo temporal login /ops/ ({lock_retry}s)."
                    ),
                )
            )
        await asyncio.sleep(0.35)
        if locked_now:
            return JSONResponse(
                status_code=429,
                headers={**ADMIN_JSON_HEADERS, "Retry-After": str(lock_retry)},
                content={
                    "error": {
                        "code": "ADMIN_LOGIN_LOCKED",
                        "message": "Demasiados intentos fallidos. Acceso temporalmente bloqueado.",
                        "details": {"retry_after_seconds": lock_retry},
                    },
                    "notice": cfg.notice,
                },
            )
        return JSONResponse(
            status_code=401,
            headers=ADMIN_JSON_HEADERS,
            content={
                "error": {
                    "code": "UNAUTHORIZED",
                    "message": "Credenciales administrativas inválidas.",
                    "details": {},
                },
                "notice": cfg.notice,
            },
        )

    assert user is not None
    guard.clear_admin_login_failures(client_ip)
    await repo.touch_last_login(int(user["id"]))
    asyncio.create_task(repo.record_audit(user_id=int(user["id"]), action="ops_login_ok", meta={}))

    secret = resolve_admin_session_secret(cfg.admin_session_secret, expected)
    ttl = max(300, min(86400, int(cfg.admin_session_ttl_seconds)))
    token, exp_ts = sign_admin_session(
        expected,
        secret,
        ttl_seconds=ttl,
        user_id=int(user["id"]),
        username=str(user["username"]),
    )
    exp_iso = datetime.fromtimestamp(exp_ts, tz=UTC).isoformat()
    resp = JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={
            "authenticated": True,
            "auth_mode": "cookie",
            "username": user["username"],
            "display_name": user["display_name"],
            "expires_at": exp_iso,
            "ttl_seconds": ttl,
            "notice": cfg.notice,
        },
    )
    resp.set_cookie(
        key=ADMIN_SESSION_COOKIE,
        value=token,
        max_age=ttl,
        path=ADMIN_SESSION_COOKIE_PATH,
        httponly=True,
        secure=cfg.admin_cookie_secure,
        samesite="strict",
    )
    return resp


@router.post("/v1/admin/forgot-password", include_in_schema=False)
async def forgot_admin_password(
    payload: AdminForgotPasswordRequest,
    request: Request,
) -> JSONResponse:
    """Envía enlace de reset por Mailjet si la cuenta es admin/superadmin activa con correo."""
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
            and str(user.get("role") or "") in {"superadmin", "admin"}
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
            reset_url = f"{cfg.public_base_url.rstrip('/')}/ops/#reset={raw_token}"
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
                    action="ops_password_reset_requested",
                    meta={},
                )
            )
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={
            "requested": True,
            "message": (
                "Si la cuenta administrativa existe y tiene correo registrado, "
                "enviamos un enlace válido por 15 minutos."
            ),
            "notice": cfg.notice,
        },
    )


@router.post("/v1/admin/reset-password", include_in_schema=False)
async def reset_admin_password(
    payload: AdminResetPasswordRequest,
    request: Request,
) -> JSONResponse:
    """Restablece la contraseña de una cuenta superadmin/admin con token de un solo uso."""
    cfg: Settings = request.app.state.settings
    if not _is_allowed_origin(request, cfg):
        raise AppError(code="CSRF_ORIGIN_DENIED", message="Origen no autorizado.", status_code=403)
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El repositorio de usuarios no está disponible.",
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
    user = await repo.get_user_by_id(int(consumed["user_id"]))
    if (
        user is None
        or not bool(user.get("is_active"))
        or str(user.get("audit_status") or "") == "suspended"
        or str(user.get("role") or "") not in {"superadmin", "admin"}
    ):
        raise AppError(
            code="RESET_TOKEN_INVALID",
            message="El enlace no corresponde a una cuenta administrativa activa.",
            status_code=400,
        )
    await repo.update_password(
        int(user["id"]),
        hash_clinical_password(payload.new_password),
        must_change_password=False,
    )
    asyncio.create_task(
        repo.record_audit(user_id=int(user["id"]), action="ops_password_reset_ok", meta={})
    )
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={
            "reset": True,
            "message": "Contraseña actualizada. Ya puedes iniciar sesión.",
            "notice": cfg.notice,
        },
    )


@router.post("/v1/admin/change-password", include_in_schema=False)
async def change_admin_password(
    payload: AdminChangePasswordRequest,
    request: Request,
    ctx: dict[str, Any] = Depends(require_admin_auth),
) -> JSONResponse:
    """Cambia la contraseña de la cuenta admin/superadmin autenticada en /ops/."""
    cfg: Settings = request.app.state.settings
    uid = ctx.get("user_id")
    if not uid:
        raise InvalidParameterError(
            "Inicia sesión con tu usuario y contraseña para cambiar la clave."
        )
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El repositorio de usuarios no está disponible.",
            status_code=503,
        )
    user = await repo.get_user_by_id(int(uid))
    if user is None or not verify_clinical_password(
        payload.current_password, user.get("password_hash")
    ):
        raise UnauthorizedError("La contraseña actual no es correcta.")
    await repo.update_password(
        int(uid),
        hash_clinical_password(payload.new_password),
        must_change_password=False,
    )
    asyncio.create_task(repo.record_audit(user_id=int(uid), action="ops_password_change", meta={}))
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={"updated": True, "notice": cfg.notice},
    )


@router.get("/v1/admin/session", include_in_schema=False)
async def get_admin_session(request: Request) -> JSONResponse:
    """Verifica el estado de la sesión admin sin exponer secretos."""
    cfg: Settings = request.app.state.settings
    ctx = _authenticate_admin(request)
    if ctx is None:
        resp = JSONResponse(
            status_code=401,
            headers=ADMIN_JSON_HEADERS,
            content={
                "error": {
                    "code": "SESSION_REQUIRED",
                    "message": "Inicia sesión con la llave maestra.",
                    "details": {},
                },
                "notice": cfg.notice,
            },
        )
        if request.cookies.get(ADMIN_SESSION_COOKIE):
            _clear_admin_cookie(resp, cfg)
        return resp
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={
            "authenticated": True,
            "auth_mode": ctx["auth_mode"],
            "expires_at": ctx["expires_at"],
            "username": ctx.get("username"),
            "notice": cfg.notice,
        },
    )


@router.post("/v1/admin/logout", include_in_schema=False)
async def logout_admin_session(request: Request) -> JSONResponse:
    """Cierra la sesión admin eliminando la cookie kmd_admin_session."""
    cfg: Settings = request.app.state.settings
    resp = JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={"authenticated": False, "notice": cfg.notice},
    )
    _clear_admin_cookie(resp, cfg)
    return resp


@router.get(
    "/v1/admin/usage/summary",
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def get_usage_summary(
    request: Request,
    days: int = Query(default=7, ge=1, le=90, description="Ventana de días (1-90)."),
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    usage_repo = getattr(request.app.state, "usage_repo", None)
    if usage_repo is None:
        raise AppError(
            code="USAGE_REPO_UNAVAILABLE",
            message="El repositorio de analítica de uso no está disponible.",
            status_code=503,
        )
    summary = await usage_repo.get_summary(days=days)
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={**summary, "notice": cfg.notice},
    )


@router.get(
    "/v1/admin/keys",
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def list_admin_keys(
    request: Request,
    channel: str | None = Query(default=None, max_length=60),
    status: str | None = Query(default=None, max_length=24),
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "billing_repo", None)
    if repo is None:
        raise AppError(
            code="BILLING_REPO_UNAVAILABLE",
            message="El repositorio de llaves no está disponible.",
            status_code=503,
        )
    norm_channel = (channel or "").strip() or None
    if norm_channel and norm_channel not in ALLOWED_CHANNELS:
        raise InvalidParameterError(
            "Canal inválido.",
            details={"allowed_channels": sorted(ALLOWED_CHANNELS)},
        )
    norm_status = (status or "").strip().lower() or None
    if norm_status and norm_status not in ALLOWED_KEY_STATUSES:
        raise InvalidParameterError(
            "Estado inválido.",
            details={"allowed_statuses": sorted(ALLOWED_KEY_STATUSES)},
        )

    all_keys = await repo.list_api_keys(channel=norm_channel)
    status_counts = {s: 0 for s in ("active", "revoked", "expired", "quota_exceeded")}
    for item in all_keys:
        st = str(item.get("status") or ("active" if item.get("is_active") else "revoked"))
        if st in status_counts:
            status_counts[st] += 1

    filtered = [k for k in all_keys if k.get("status") == norm_status] if norm_status else all_keys
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={
            "count": len(filtered),
            "status_counts": status_counts,
            "keys": filtered,
            "notice": cfg.notice,
        },
    )


@router.post(
    "/v1/admin/keys",
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def create_admin_key(
    payload: AdminCreateKeyRequest,
    request: Request,
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "billing_repo", None)
    if repo is None:
        raise AppError(
            code="BILLING_REPO_UNAVAILABLE",
            message="El repositorio de llaves no está disponible.",
            status_code=503,
        )

    label = payload.client_label.strip()
    if len(label) < 2:
        raise InvalidParameterError("client_label debe tener al menos 2 caracteres.")

    channel = payload.client_channel.strip()
    if channel not in ALLOWED_CHANNELS:
        raise InvalidParameterError(
            "client_channel inválido.",
            details={"allowed_channels": sorted(ALLOWED_CHANNELS)},
        )

    plan = payload.plan.strip().lower()
    if plan not in ALLOWED_PLANS:
        raise InvalidParameterError(
            "plan inválido.",
            details={"allowed_plans": sorted(ALLOWED_PLANS)},
        )

    raw_scopes = payload.scopes if payload.scopes is not None else ["clinical", "cima"]
    clean_scopes = [s.strip().lower() for s in raw_scopes if s and s.strip()]
    if not clean_scopes or any(s not in ALLOWED_SCOPES for s in clean_scopes):
        raise InvalidParameterError(
            "scopes inválidos.",
            details={"allowed_scopes": sorted(ALLOWED_SCOPES)},
        )
    # Deduplicar preservando orden
    scopes = list(dict.fromkeys(clean_scopes))

    raw_key, key_prefix, key_hash = generate_api_key()
    created = await repo.create_admin_api_key(
        key_prefix=key_prefix,
        key_hash=key_hash,
        client_label=label,
        monthly_quota=payload.monthly_quota,
        duration_days=payload.duration_days,
        client_channel=channel,
        plan=plan,
        scopes=scopes,
    )
    return JSONResponse(
        status_code=201,
        headers=ADMIN_JSON_HEADERS,
        content={
            **created,
            "api_key": raw_key,
            "warning": "Guarda esta llave ahora: solo se muestra una vez.",
            "notice": cfg.notice,
        },
    )


@router.post(
    "/v1/admin/keys/{api_key_id}/revoke",
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def revoke_admin_key(
    api_key_id: int,
    request: Request,
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "billing_repo", None)
    if repo is None:
        raise AppError(
            code="BILLING_REPO_UNAVAILABLE",
            message="El repositorio de llaves no está disponible.",
            status_code=503,
        )
    if api_key_id <= 0:
        raise InvalidParameterError("api_key_id inválido.")
    revoked = await repo.revoke_api_key(api_key_id=api_key_id)
    if revoked <= 0:
        raise AppError(
            code="KEY_NOT_FOUND",
            message="No se encontró la llave indicada.",
            status_code=404,
        )
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={"revoked": True, "api_key_id": api_key_id, "notice": cfg.notice},
    )


@router.get(
    "/v1/admin/orders",
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def get_admin_orders(
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=50, ge=1, le=200),
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "billing_repo", None)
    if repo is None:
        raise AppError(
            code="BILLING_REPO_UNAVAILABLE",
            message="El repositorio de órdenes no está disponible.",
            status_code=503,
        )
    summary = await repo.get_payment_orders_summary(days=days, limit=limit)
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={**summary, "notice": cfg.notice},
    )


@router.get(
    "/v1/admin/cache/stats",
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def get_admin_cache_stats(request: Request) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    cima_cache_repo = getattr(request.app.state, "cima_cache_repo", None)
    icd11_cache_repo = getattr(request.app.state, "icd11_cache_repo", None)

    cima_stats = (
        await cima_cache_repo.get_stats()
        if cima_cache_repo is not None
        else {"available": False, "table": "public.cima_cache"}
    )
    icd11_stats = (
        await icd11_cache_repo.get_stats()
        if icd11_cache_repo is not None
        else {"available": False, "table": "public.icd11_cache"}
    )
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={
            "cima_cache": cima_stats,
            "icd11_cache": icd11_stats,
            "notice": cfg.notice,
        },
    )


class AdminClinicalUserPatch(BaseModel):
    audit_status: Literal["pending_audit", "approved", "resident_verified", "suspended"] | None = (
        None
    )
    role: (
        Literal["surgeon", "researcher", "admin", "superadmin", "qa_demo", "directora_medica"]
        | None
    ) = None
    is_demo: bool | None = None
    plan_tier: (
        Literal["founder_courtesy", "trial", "resident", "early_adopter", "pro", "demo"] | None
    ) = None
    billing_cycle: Literal["monthly", "annual"] | None = None
    subscription_days: int | None = Field(default=None, ge=1, le=3650)
    is_active: bool | None = None
    audit_notes: str | None = Field(default=None, max_length=400)
    komodo_username: str | None = Field(default=None, max_length=80)
    komodo_phone: str | None = Field(default=None, max_length=32)


def _serve_ops_asset(filename: str) -> FileResponse:
    media_type = ALLOWED_OPS_ASSETS.get(filename)
    if media_type is None:
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    target = (STATIC_DIR / filename).resolve()
    if STATIC_DIR.resolve() not in target.parents or not target.is_file():
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    return FileResponse(path=str(target), media_type=media_type, headers=dict(OPS_SECURITY_HEADERS))


@router.get(
    "/v1/admin/clinical/users",
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def list_admin_clinical_users(
    request: Request,
    audit_status: str | None = Query(default=None, max_length=32),
    plan_tier: str | None = Query(default=None, max_length=32),
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El repositorio clínico no está disponible.",
            status_code=503,
        )
    allowed_audit = {"pending_audit", "approved", "resident_verified", "suspended"}
    allowed_plans = {"founder_courtesy", "trial", "resident", "early_adopter", "pro", "demo"}
    norm_audit = (audit_status or "").strip() or None
    norm_plan = (plan_tier or "").strip() or None
    if norm_audit and norm_audit not in allowed_audit:
        raise InvalidParameterError("audit_status inválido.")
    if norm_plan and norm_plan not in allowed_plans:
        raise InvalidParameterError("plan_tier inválido.")

    all_users = await repo.list_users_with_case_counts()
    ea_used = sum(1 for u in all_users if u.get("is_early_adopter") and not u.get("is_demo"))
    max_ea = int(cfg.cardioasist_early_adopter_max_slots or 50)
    summary = {
        "total_users": len(all_users),
        "demo_users": sum(1 for u in all_users if u.get("is_demo")),
        "pending_audit": sum(
            1
            for u in all_users
            if u.get("audit_status") == "pending_audit" and not u.get("is_demo")
        ),
        "early_adopter_used": ea_used,
        "early_adopter_max": max_ea,
        "early_adopter_remaining": max(0, max_ea - ea_used),
    }
    filtered = [
        u
        for u in all_users
        if (not norm_audit or u.get("audit_status") == norm_audit)
        and (not norm_plan or u.get("plan_tier") == norm_plan)
    ]
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={"summary": summary, "users": filtered, "notice": cfg.notice},
    )


@router.patch(
    "/v1/admin/clinical/users/{user_id}",
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def patch_admin_clinical_user(
    user_id: int,
    payload: AdminClinicalUserPatch,
    request: Request,
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El repositorio clínico no está disponible.",
            status_code=503,
        )
    target = await repo.get_user_by_id(user_id)
    if target is None:
        raise AppError(code="USER_NOT_FOUND", message="Usuario no encontrado.", status_code=404)

    sent = payload.model_dump(exclude_unset=True)
    updates: dict[str, Any] = {}
    for k in (
        "role",
        "is_demo",
        "audit_status",
        "plan_tier",
        "billing_cycle",
        "is_active",
        "audit_notes",
        "komodo_username",
        "komodo_phone",
    ):
        if k in sent:
            updates[k] = sent[k]

    target_is_demo = bool(target.get("is_demo"))
    req_is_demo = sent.get("is_demo")
    req_role = sent.get("role")
    req_plan = sent.get("plan_tier")
    wants_demo = req_is_demo is True or req_role == "qa_demo" or req_plan == "demo"
    leaving_demo = (
        req_is_demo is False
        or (target_is_demo and req_role is not None and req_role != "qa_demo")
        or (target_is_demo and req_plan is not None and req_plan != "demo")
    )
    contradictory_demo = (
        req_is_demo is True
        and (
            (req_role is not None and req_role != "qa_demo")
            or (req_plan is not None and req_plan != "demo")
        )
    ) or (req_is_demo is False and (req_role == "qa_demo" or req_plan == "demo"))
    if wants_demo and (leaving_demo or contradictory_demo):
        raise InvalidParameterError("La cuenta no puede ser demo y no-demo a la vez.")
    if wants_demo:
        updates.update(
            {
                "is_demo": True,
                "role": "qa_demo",
                "plan_tier": "demo",
                "audit_status": "approved",
                "is_active": True,
                "subscription_expires_at": None,
                "is_early_adopter": False,
                "billing_cycle": None,
            }
        )
    elif leaving_demo:
        updates["is_demo"] = False
        updates["role"] = req_role if req_role and req_role != "qa_demo" else "surgeon"
        if req_plan is None:
            updates["plan_tier"] = "trial"
            updates["audit_status"] = "approved"

    if sent.get("audit_status") == "suspended":
        updates["is_active"] = False
    elif sent.get("audit_status") in {"approved", "resident_verified"} and "is_active" not in sent:
        updates["is_active"] = True

    if sent.get("plan_tier") == "founder_courtesy":
        updates["subscription_expires_at"] = None
        if target.get("audit_status") == "pending_audit" and "audit_status" not in sent:
            updates["audit_status"] = "approved"
    elif sent.get("plan_tier") == "early_adopter":
        updates["is_early_adopter"] = True

    sub_days = sent.get("subscription_days")
    if sub_days and not updates.get("is_demo") and sent.get("plan_tier") != "founder_courtesy":
        updates["subscription_expires_at"] = datetime.now(UTC) + timedelta(days=int(sub_days))
        if hasattr(repo, "activate_subscription") and sent.get("plan_tier") in {
            "resident",
            "early_adopter",
            "pro",
        }:
            await repo.activate_subscription(
                user_id=user_id,
                plan_tier=str(sent["plan_tier"]),
                billing_cycle=str(sent.get("billing_cycle") or "annual"),
                payment_method="admin_grant",
                payment_reference=f"adm:{user_id}:{secrets.token_hex(6)}",
                amount_usd=0.0,
                currency="USD",
                duration_days=int(sub_days),
                grant_early_adopter=(sent.get("plan_tier") == "early_adopter"),
                max_early_slots=int(cfg.cardioasist_early_adopter_max_slots or 50),
                meta={"granted_by": "ops"},
            )
            updates.pop("subscription_expires_at", None)

    updated = await repo.admin_update_user(user_id, updates)
    await repo.record_audit(
        user_id=user_id,
        action="admin_user_update",
        meta={"fields": sorted(updates.keys())},
    )
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={"user": updated, "notice": cfg.notice},
    )


@router.post(
    "/v1/admin/clinical/users/{user_id}/reset-link",
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def create_admin_clinical_reset_link(
    user_id: int,
    request: Request,
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El repositorio clínico no está disponible.",
            status_code=503,
        )
    target = await repo.get_user_by_id(user_id)
    if target is None:
        raise AppError(code="USER_NOT_FOUND", message="Usuario no encontrado.", status_code=404)

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    exp = datetime.now(UTC) + timedelta(minutes=60)
    await repo.create_password_reset_token(
        user_id=user_id,
        token_hash=token_hash,
        issued_by="admin",
        expires_at=exp,
    )
    reset_url = f"{cfg.public_base_url.rstrip('/')}/cardioasist/#reset={raw_token}"
    return JSONResponse(
        status_code=201,
        headers=ADMIN_JSON_HEADERS,
        content={
            "user_id": user_id,
            "username": target["username"],
            "reset_url": reset_url,
            "expires_at": exp.isoformat(),
            "notice": cfg.notice,
        },
    )


@router.get(
    "/v1/admin/clinical/subscriptions",
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def get_admin_clinical_subscriptions(
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=50, ge=1, le=200),
) -> JSONResponse:
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "cardioasist_repo", None)
    if repo is None:
        raise AppError(
            code="REGISTRY_UNAVAILABLE",
            message="El repositorio clínico no está disponible.",
            status_code=503,
        )
    summary = await repo.list_subscriptions_summary(days=days, limit=limit)
    return JSONResponse(
        status_code=200,
        headers=ADMIN_JSON_HEADERS,
        content={**summary, "notice": cfg.notice},
    )


@router.get("/ops", include_in_schema=False)
async def ops_redirect() -> RedirectResponse:
    return RedirectResponse(url="/ops/", status_code=307, headers=dict(OPS_SECURITY_HEADERS))


@router.get("/ops/", include_in_schema=False)
async def ops_index() -> FileResponse:
    return _serve_ops_asset("index.html")


@router.get("/ops/{asset:path}", include_in_schema=False)
async def ops_asset(asset: str) -> FileResponse:
    if "/" in asset or "\\" in asset or ".." in asset:
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    return _serve_ops_asset(asset)
