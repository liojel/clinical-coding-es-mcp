"""Endpoints administrativos (/v1/admin/*) y panel web liviano (/ops/)."""

from __future__ import annotations

import asyncio
import hmac
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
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
from app.services.crypto_billing import generate_api_key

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
    "Cache-Control": "no-cache",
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
            return {"auth_mode": "cookie", "expires_at": exp_iso}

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
                    "message": (
                        "Demasiados intentos fallidos. Acceso temporalmente bloqueado."
                    ),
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

    filtered = (
        [k for k in all_keys if k.get("status") == norm_status] if norm_status else all_keys
    )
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


def _serve_ops_asset(filename: str) -> FileResponse:
    media_type = ALLOWED_OPS_ASSETS.get(filename)
    if media_type is None:
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    target = (STATIC_DIR / filename).resolve()
    if STATIC_DIR.resolve() not in target.parents or not target.is_file():
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    return FileResponse(path=str(target), media_type=media_type, headers=dict(OPS_SECURITY_HEADERS))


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
