"""Punto de entrada unificado: API REST (/v1) + Servidor MCP Streamable HTTP (/mcp)."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse

from app.api.v1 import router as v1_router
from app.clients.who_icd11 import WhoIcd11Client
from app.config import Settings, get_settings
from app.db import DatabaseManager
from app.exceptions import AppError
from app.mcp_server.server import build_mcp_server
from app.repositories.cie10_repo import Cie10Repository
from app.repositories.icd11_cache_repo import Icd11CacheRepository
from app.repositories.loinc_repo import LoincRepository
from app.schemas import ErrorDetail, ErrorResponse
from app.security import (
    ActiveDefenseGuard,
    get_real_client_ip,
    is_authorized_request,
    is_honey_token_path,
    sanitize_output_data,
)
from app.services.coding_service import CodingService

logger = logging.getLogger("clinical_coding_es")


def _error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    notice: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorDetail(
            code=code,
            message=sanitize_output_data(message),
            details=sanitize_output_data(details or {}),
        ),
        notice=notice,
    )
    return JSONResponse(status_code=status_code, content=body.model_dump())


def create_app(
    *,
    settings: Settings | None = None,
    coding_service: CodingService | None = None,
    defense_guard: ActiveDefenseGuard | None = None,
) -> FastAPI:
    """Construye la aplicación FastAPI montando REST /v1, MCP /mcp y Active Defense."""
    cfg = settings or get_settings()
    logging.basicConfig(level=getattr(logging, cfg.log_level.upper(), logging.INFO))

    db_manager: DatabaseManager | None = None
    who_client: WhoIcd11Client | None = None

    if coding_service is None:
        db_manager = DatabaseManager(cfg.database_url)
        cache_repo = Icd11CacheRepository(db_manager.session_factory)
        who_client = WhoIcd11Client(
            base_url=cfg.who_icd11_base_url,
            release=cfg.who_icd11_release,
            mode=cfg.who_icd11_mode,
            token_url=cfg.who_icd11_token_url,
            client_id=cfg.who_icd11_client_id,
            client_secret=cfg.who_icd11_client_secret,
            timeout_seconds=cfg.who_icd11_timeout_seconds,
            source=cfg.who_icd11_source,
            cache_repo=cache_repo,
            cache_ttl_hours=cfg.who_icd11_cache_ttl_hours,
        )
        coding_service = CodingService(
            cie10_repo=Cie10Repository(db_manager.session_factory),
            loinc_repo=LoincRepository(db_manager.session_factory),
            who_client=who_client,
            settings=cfg,
        )

    guard = defense_guard or ActiveDefenseGuard(
        rate_limit_per_min=cfg.rate_limit_per_min,
        rate_limit_per_day=cfg.rate_limit_per_day,
        max_buckets=cfg.rate_limit_max_buckets,
        autoban_hours=cfg.autoban_hours,
        whitelist_ips=cfg.parsed_whitelist_ips,
        telegram_bot_token=cfg.telegram_bot_token,
        admin_chat_id=cfg.admin_chat_id,
    )

    mcp_server = build_mcp_server(coding_service, cfg)
    mcp_app = mcp_server.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with mcp_server.session_manager.run():
            try:
                yield
            finally:
                if who_client is not None:
                    await who_client.aclose()
                if db_manager is not None:
                    await db_manager.dispose()

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description=(
            "API REST determinista y Servidor MCP (Streamable HTTP) de Codificación Clínica "
            "en Español: CIE-10-ES 6ª ed. (Diagnósticos y Procedimientos), CIE-11 OMS (2026-01) "
            "y LOINC 2.83 (ES/AR/MX). Solo datos oficiales de referencia; no almacena datos "
            "de pacientes ni constituye consejo médico."
        ),
        servers=[
            {
                "url": "https://salud.komodohosting.cloud",
                "description": "Producción HTTPS (REST /v1 y MCP /mcp/)",
            }
        ],
        openapi_tags=[
            {
                "name": "Codificación Clínica",
                "description": (
                    "Validación, búsqueda híbrida y mapeo determinista de códigos oficiales."
                ),
            },
            {
                "name": "Servicio",
                "description": "Información general y estado operativo del servicio.",
            },
        ],
        lifespan=lifespan,
    )

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
            servers=app.servers,
            tags=app.openapi_tags,
        )
        components = schema.setdefault("components", {})
        components["securitySchemes"] = {
            "ApiKeyAuth": {
                "type": "apiKey",
                "in": "header",
                "name": "X-API-Key",
                "description": "Llave de acceso API para consumo directo.",
            },
            "BearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "description": "Token Bearer equivalente a X-API-Key.",
            },
        }
        for path, methods in schema.get("paths", {}).items():
            if path.startswith("/v1"):
                for op in methods.values():
                    if isinstance(op, dict):
                        op["security"] = [{"ApiKeyAuth": []}, {"BearerAuth": []}]
        app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = custom_openapi  # type: ignore[method-assign]

    app.state.settings = cfg
    app.state.coding_service = coding_service
    app.state.db_manager = db_manager
    app.state.mcp_server = mcp_server
    app.state.defense_guard = guard

    if cfg.parsed_cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.parsed_cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "X-API-Key", "X-RapidAPI-Proxy-Secret"],
        )

    @app.middleware("http")
    async def active_defense_middleware(request: Request, call_next):
        client_ip = get_real_client_ip(request)
        path = request.url.path

        if is_honey_token_path(path):
            if guard.is_whitelisted(client_ip):
                return _error_response(
                    status_code=404,
                    code="NOT_FOUND",
                    message="Recurso no encontrado.",
                    notice=cfg.notice,
                )
            guard.ban_ip(client_ip, reason=f"honey-token:{path}")
            user_agent = request.headers.get("user-agent", "")
            asyncio.create_task(
                guard.send_telegram_alert(
                    ip=client_ip,
                    path=path,
                    user_agent=user_agent,
                    action=f"Auto-ban {cfg.autoban_hours}h aplicado.",
                )
            )
            return _error_response(
                status_code=403,
                code="ACCESS_DENIED",
                message="Acceso denegado.",
                notice=cfg.notice,
            )

        if guard.is_banned(client_ip):
            return _error_response(
                status_code=403,
                code="ACCESS_DENIED",
                message="Acceso temporalmente bloqueado por seguridad.",
                notice=cfg.notice,
            )

        if path.startswith("/v1") or path.startswith("/mcp"):
            allowed, reason = guard.check_rate_limit(client_ip)
            if not allowed:
                return _error_response(
                    status_code=429,
                    code="RATE_LIMITED",
                    message=reason,
                    notice=cfg.notice,
                )

        if (
            path.startswith("/mcp")
            and request.method != "OPTIONS"
            and not is_authorized_request(
                expected_api_key=cfg.api_key,
                expected_rapidapi_secret=cfg.rapidapi_proxy_secret,
                x_api_key=request.headers.get("x-api-key"),
                authorization=request.headers.get("authorization"),
                x_rapidapi_proxy_secret=request.headers.get("x-rapidapi-proxy-secret"),
            )
        ):
            return _error_response(
                status_code=401,
                code="UNAUTHORIZED",
                message=(
                    "Se requiere una cabecera 'X-API-Key' o 'Authorization: Bearer' válida."
                ),
                notice=cfg.notice,
            )

        return await call_next(request)

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return _error_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
            notice=cfg.notice,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return _error_response(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Los parámetros enviados no cumplen el esquema requerido.",
            details={"errors": exc.errors()},
            notice=cfg.notice,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Error interno no controlado: %s", type(exc).__name__)
        return _error_response(
            status_code=500,
            code="INTERNAL_ERROR",
            message="Error interno del servidor.",
            notice=cfg.notice,
        )

    @app.get("/", tags=["Servicio"])
    async def root() -> dict[str, Any]:
        return {
            "service": cfg.app_name,
            "version": cfg.app_version,
            "endpoints": {
                "health": "/health",
                "docs": "/docs",
                "openapi": "/openapi.json",
                "rest_v1": "/v1",
                "mcp_streamable_http": "/mcp",
            },
            "notice": cfg.notice,
        }

    @app.get("/health", tags=["Servicio"])
    async def health() -> dict[str, Any]:
        db_ok: bool | None = None
        if db_manager is not None:
            db_ok = await db_manager.check_health()
        status = "ok" if db_ok is not False else "degraded"
        return {
            "status": status,
            "version": cfg.app_version,
            "database_connected": db_ok,
            "who_icd11_mode": cfg.who_icd11_mode,
            "who_icd11_release": cfg.who_icd11_release,
            "notice": cfg.notice,
        }

    app.include_router(v1_router)
    app.mount("/mcp", mcp_app)
    return app


app = create_app()
