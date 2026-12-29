"""Endpoints de sesión HttpOnly y servicio estático seguro para la PWA CardioAsist."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.config import Settings
from app.exceptions import AppError, UnauthorizedError
from app.security import (
    CARDIOASIST_SESSION_COOKIE,
    resolve_session_secret,
    sign_cardioasist_session,
    verify_cardioasist_session,
)
from app.services.crypto_billing import hash_api_key

router = APIRouter(tags=["CardioAsist PWA"])

STATIC_DIR = Path(__file__).resolve().parent.parent / "static" / "cardioasist"
ASSIST_STATIC_DIR = Path(__file__).resolve().parent.parent / "static" / "cardioasist-assist"
PROTOCOLS_STATIC_DIR = Path(__file__).resolve().parent.parent / "static" / "cardioasist-protocols"

ALLOWED_ASSIST_ASSETS: dict[str, str] = {
    "fab.js": "application/javascript; charset=utf-8",
    "fab.css": "text/css; charset=utf-8",
    "widget.js": "application/javascript; charset=utf-8",
    "widget.css": "text/css; charset=utf-8",
}

ALLOWED_PROTOCOL_ASSETS: dict[str, str] = {
    "protocols.js": "application/javascript; charset=utf-8",
    "protocols.css": "text/css; charset=utf-8",
}

ALLOWED_ASSETS: dict[str, str] = {
    "index.html": "text/html; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
    "clinical.js": "application/javascript; charset=utf-8",
    "manifest.webmanifest": "application/manifest+json; charset=utf-8",
    "sw.js": "application/javascript; charset=utf-8",
    "icon.svg": "image/svg+xml",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
}

PWA_SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "manifest-src 'self'; "
        "worker-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
}


class CardioAsistSessionRequest(BaseModel):
    api_key: str = Field(
        ...,
        min_length=8,
        max_length=200,
        description="Llave nominativa kmd_clin_.",
    )


def _clear_session_cookie(response: Response, cfg: Settings) -> None:
    response.delete_cookie(
        key=CARDIOASIST_SESSION_COOKIE,
        path="/",
        httponly=True,
        secure=cfg.cardioasist_cookie_secure,
        samesite="strict",
    )


def _is_expired_iso(expires_at_iso: str) -> bool:
    try:
        exp_dt = datetime.fromisoformat(expires_at_iso.replace("Z", "+00:00"))
        return exp_dt.timestamp() <= datetime.now(exp_dt.tzinfo).timestamp()
    except ValueError:
        return True


def _session_public_info(status: dict[str, Any], notice: str) -> dict[str, Any]:
    return {
        "authenticated": True,
        "key_prefix": status.get("key_prefix"),
        "client_label": status.get("client_label") or "Colega autorizado",
        "client_channel": status.get("client_channel") or "cardioasist_colleague",
        "plan": status.get("plan"),
        "monthly_quota": int(status.get("monthly_quota") or 0),
        "requests_used": int(status.get("requests_used") or 0),
        "requests_remaining": int(status.get("requests_remaining") or 0),
        "expires_at": status.get("expires_at"),
        "notice": notice,
    }


@router.post("/v1/cardioasist/session")
async def create_cardioasist_session(
    payload: CardioAsistSessionRequest,
    request: Request,
) -> JSONResponse:
    """Intercambia una llave kmd_clin_... válida por una cookie HttpOnly firmada (30d)."""
    cfg: Settings = request.app.state.settings
    repo = getattr(request.app.state, "billing_repo", None)
    if repo is None:
        raise AppError(
            code="SESSION_UNAVAILABLE",
            message="El almacén de llaves no está disponible.",
            status_code=503,
        )

    secret = resolve_session_secret(cfg.cardioasist_session_secret, cfg.api_key)
    if not secret:
        raise AppError(
            code="SESSION_NOT_CONFIGURED",
            message="La firma de sesión CardioAsist no está configurada.",
            status_code=503,
        )

    raw_key = payload.api_key.strip()
    status = await repo.get_api_key_status(hash_api_key(raw_key))
    if status is None or not status.get("is_active"):
        raise UnauthorizedError("Llave de acceso inválida o revocada.")
    if _is_expired_iso(str(status.get("expires_at") or "")):
        raise UnauthorizedError("Llave de acceso expirada.")
    if int(status.get("requests_remaining") or 0) <= 0:
        raise AppError(
            code="QUOTA_EXCEEDED",
            message="La cuota mensual de esta llave está agotada.",
            status_code=429,
        )

    api_key_id = int(status["api_key_id"])
    token = sign_cardioasist_session(
        api_key_id=api_key_id,
        secret=secret,
        ttl_seconds=cfg.cardioasist_session_ttl_seconds,
    )
    resp = JSONResponse(status_code=200, content=_session_public_info(status, cfg.notice))
    resp.set_cookie(
        key=CARDIOASIST_SESSION_COOKIE,
        value=token,
        max_age=max(60, int(cfg.cardioasist_session_ttl_seconds)),
        path="/",
        httponly=True,
        secure=cfg.cardioasist_cookie_secure,
        samesite="strict",
    )
    return resp


@router.get("/v1/cardioasist/session")
async def get_cardioasist_session(request: Request) -> JSONResponse:
    """Verifica la cookie kmd_ca_session sin consumir cuota."""
    cfg: Settings = request.app.state.settings
    cookie_val = request.cookies.get(CARDIOASIST_SESSION_COOKIE)
    secret = resolve_session_secret(cfg.cardioasist_session_secret, cfg.api_key)
    if not cookie_val or not secret:
        resp = JSONResponse(
            status_code=401,
            content={
                "error": {
                    "code": "SESSION_REQUIRED",
                    "message": "Inicia sesión con tu llave de colega.",
                    "details": {},
                },
                "notice": cfg.notice,
            },
        )
        if cookie_val:
            _clear_session_cookie(resp, cfg)
        return resp

    claims = verify_cardioasist_session(cookie_val, secret)
    repo = getattr(request.app.state, "billing_repo", None)
    if claims is None or repo is None:
        resp = JSONResponse(
            status_code=401,
            content={
                "error": {
                    "code": "SESSION_INVALID",
                    "message": "Sesión inválida o expirada.",
                    "details": {},
                },
                "notice": cfg.notice,
            },
        )
        _clear_session_cookie(resp, cfg)
        return resp

    status = await repo.get_api_key_by_id(int(claims["api_key_id"]))
    if (
        status is None
        or not status.get("is_active")
        or _is_expired_iso(str(status.get("expires_at") or ""))
    ):
        resp = JSONResponse(
            status_code=401,
            content={
                "error": {
                    "code": "SESSION_REVOKED",
                    "message": "La llave asociada a esta sesión fue revocada o expiró.",
                    "details": {},
                },
                "notice": cfg.notice,
            },
        )
        _clear_session_cookie(resp, cfg)
        return resp

    return JSONResponse(status_code=200, content=_session_public_info(status, cfg.notice))


@router.post("/v1/cardioasist/logout")
async def logout_cardioasist_session(request: Request) -> JSONResponse:
    """Cierra la sesión CardioAsist eliminando la cookie HttpOnly."""
    cfg: Settings = request.app.state.settings
    resp = JSONResponse(
        status_code=200,
        content={"authenticated": False, "notice": cfg.notice},
    )
    _clear_session_cookie(resp, cfg)
    return resp


def _serve_asset(filename: str) -> FileResponse:
    media_type = ALLOWED_ASSETS.get(filename)
    if media_type is None:
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    target = (STATIC_DIR / filename).resolve()
    if STATIC_DIR.resolve() not in target.parents or not target.is_file():
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    headers = dict(PWA_SECURITY_HEADERS)
    if filename in {"index.html", "sw.js"}:
        headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
        headers["Pragma"] = "no-cache"
        headers["Expires"] = "0"
        if filename == "sw.js":
            headers["Service-Worker-Allowed"] = "/cardioasist/"
    elif filename in {"manifest.webmanifest", "app.js", "clinical.js", "styles.css"}:
        headers["Cache-Control"] = "no-cache, must-revalidate, max-age=0"
    else:
        headers["Cache-Control"] = "public, max-age=86400"
    return FileResponse(path=str(target), media_type=media_type, headers=headers)


@router.api_route("/cardioasist", methods=["GET", "HEAD"], include_in_schema=False)
async def cardioasist_redirect() -> RedirectResponse:
    return RedirectResponse(url="/cardioasist/", status_code=307)


@router.api_route("/cardioasist/", methods=["GET", "HEAD"], include_in_schema=False)
async def cardioasist_index() -> FileResponse:
    return _serve_asset("index.html")


@router.api_route(
    "/cardioasist/assist/{filename}", methods=["GET", "HEAD"], include_in_schema=False
)
async def cardioasist_assist_asset(filename: str) -> FileResponse:
    """Sirve el disparador FAB y el bundle diferido del Asistente IA (CSP 'self')."""
    media_type = ALLOWED_ASSIST_ASSETS.get(filename)
    if media_type is None:
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    target = (ASSIST_STATIC_DIR / filename).resolve()
    if ASSIST_STATIC_DIR.resolve() not in target.parents or not target.is_file():
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    headers = dict(PWA_SECURITY_HEADERS)
    headers["Cache-Control"] = "no-cache, must-revalidate, max-age=0"
    return FileResponse(path=str(target), media_type=media_type, headers=headers)


@router.api_route(
    "/cardioasist/protocols/{filename}", methods=["GET", "HEAD"], include_in_schema=False
)
async def cardioasist_protocols_asset(filename: str) -> FileResponse:
    """Sirve el bundle diferido de fichas clínicas estructuradas (CSP 'self')."""
    media_type = ALLOWED_PROTOCOL_ASSETS.get(filename)
    if media_type is None:
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    target = (PROTOCOLS_STATIC_DIR / filename).resolve()
    if PROTOCOLS_STATIC_DIR.resolve() not in target.parents or not target.is_file():
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    headers = dict(PWA_SECURITY_HEADERS)
    headers["Cache-Control"] = "no-cache, must-revalidate, max-age=0"
    return FileResponse(path=str(target), media_type=media_type, headers=headers)


@router.api_route("/cardioasist/{asset:path}", methods=["GET", "HEAD"], include_in_schema=False)
async def cardioasist_asset(asset: str) -> FileResponse:
    # Whitelist estricta: bloquea cualquier path traversal o archivo no declarado
    if "/" in asset or "\\" in asset or ".." in asset:
        raise AppError(code="NOT_FOUND", message="Recurso no encontrado.", status_code=404)
    return _serve_asset(asset)
