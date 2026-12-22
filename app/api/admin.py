"""Endpoints administrativos de solo lectura (exclusivos con API_KEY maestra)."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request

from app.config import Settings
from app.exceptions import AppError, UnauthorizedError


def _extract_bearer(authorization: str | None) -> str:
    if not authorization:
        return ""
    parts = authorization.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


def require_master_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> None:
    """Exige exclusivamente la API_KEY maestra (rechaza llaves de cliente y cookies)."""
    cfg: Settings = request.app.state.settings
    expected = cfg.api_key.strip()
    if not expected:
        raise UnauthorizedError("API_KEY maestra no configurada.")
    candidate = (x_api_key or "").strip() or _extract_bearer(authorization)
    if not candidate or not hmac.compare_digest(candidate, expected):
        raise UnauthorizedError("Se requiere la API_KEY maestra para endpoints administrativos.")


router = APIRouter(
    prefix="/v1/admin",
    tags=["Administración"],
    dependencies=[Depends(require_master_api_key)],
)


@router.get(
    "/usage/summary",
    summary="Resumen agregado de uso de API (cero PII)",
    description=(
        "Devuelve contadores diarios agregados por endpoint, cliente/canal y día "
        "desde public.api_usage_daily. Sin queries, texto clínico ni IPs en claro."
    ),
)
async def get_usage_summary(
    request: Request,
    days: int = Query(default=7, ge=1, le=90, description="Ventana de días (1-90)."),
) -> dict[str, Any]:
    cfg: Settings = request.app.state.settings
    usage_repo = getattr(request.app.state, "usage_repo", None)
    if usage_repo is None:
        raise AppError(
            code="USAGE_REPO_UNAVAILABLE",
            message="El repositorio de analítica de uso no está disponible.",
            status_code=503,
        )
    summary = await usage_repo.get_summary(days=days)
    return {**summary, "notice": cfg.notice}
