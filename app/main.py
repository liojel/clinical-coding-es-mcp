"""Punto de entrada unificado: API REST (/v1) + Servidor MCP Streamable HTTP (/mcp)."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, Response

from app.api.admin import router as admin_router
from app.api.billing import router as billing_router
from app.api.cardioasist import router as cardioasist_router
from app.api.cardioasist_clinical import router as cardioasist_clinical_router
from app.api.medicamentos import router as medicamentos_router
from app.api.v1 import router as v1_router
from app.clients.aemps_cima import AempsCimaClient
from app.clients.who_icd11 import WhoIcd11Client
from app.config import Settings, get_settings
from app.db import DatabaseManager
from app.exceptions import AppError
from app.mcp_server.server import build_mcp_server
from app.repositories.billing_repo import BillingRepository
from app.repositories.cardioasist_repo import CardioAsistRepository
from app.repositories.cie10_repo import Cie10Repository
from app.repositories.cima_cache_repo import CimaCacheRepository
from app.repositories.icd11_cache_repo import Icd11CacheRepository
from app.repositories.loinc_repo import LoincRepository
from app.repositories.usage_repo import UsageRepository, normalize_usage_endpoint
from app.schemas import ErrorDetail, ErrorResponse
from app.security import (
    ADMIN_SESSION_COOKIE,
    ADMIN_SESSION_COOKIE_PATH,
    CARDIOASIST_SESSION_COOKIE,
    ActiveDefenseGuard,
    extract_mcp_rpc_method,
    get_real_client_ip,
    install_uvicorn_access_redaction_filter,
    is_authorized_request,
    is_cloudflare_ip,
    is_honey_token_path,
    is_mcp_public_discovery_payload,
    resolve_admin_session_secret,
    resolve_session_secret,
    sanitize_mcp_user_agent,
    sanitize_output_data,
    verify_admin_session,
    verify_cardioasist_session,
)
from app.services.cardioasist_assist import AssistRateLimiter, CardioAssistEngine
from app.services.cima_service import CimaService
from app.services.coding_service import CodingService
from app.services.crypto_billing import hash_api_key
from app.services.phi_crypto import PhiCipher
from app.services.x402_service import (
    build_payment_required_payload,
    get_x402_price_atomic,
    verify_and_settle,
)

PUBLIC_V1_PATHS = frozenset(
    {
        "/v1/billing/plans",
        "/v1/billing/verify-usdt",
        "/v1/billing/me",
        "/v1/cardioasist/session",
        "/v1/cardioasist/logout",
    }
)

logger = logging.getLogger("clinical_coding_es")

MCP_ACCESS_LOG_MAX_BODY_BYTES = 8_192
MCP_DISCOVERY_SCHEMA_URL = (
    "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"
)
WELL_KNOWN_MCP_CACHE_CONTROL = "public, max-age=300"
WELL_KNOWN_GLAMA_JSON = {
    "$schema": "https://glama.ai/mcp/schemas/server.json",
    "maintainers": ["liojel"],
}


def _scope_header_value(scope: dict[str, Any], name: bytes) -> str | None:
    for raw_name, raw_value in scope.get("headers", []):
        if bytes(raw_name).lower() == name:
            return bytes(raw_value).decode("latin-1", "replace")
    return None


class McpAccessLogMiddleware:
    """Registra una línea acotada por petición /mcp (método, status, RPC y UA sanitizado)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or not str(scope.get("path", "")).startswith("/mcp"):
            await self.app(scope, receive, send)
            return

        http_method = str(scope.get("method", "")).upper() or "-"
        user_agent = sanitize_mcp_user_agent(_scope_header_value(scope, b"user-agent"))
        body_parts: list[bytes] = []
        body_size = 0
        status_code = 0

        async def receive_with_capture() -> dict[str, Any]:
            nonlocal body_size
            message = await receive()
            if message.get("type") == "http.request" and body_size < MCP_ACCESS_LOG_MAX_BODY_BYTES:
                chunk = message.get("body", b"") or b""
                if chunk:
                    remaining = MCP_ACCESS_LOG_MAX_BODY_BYTES - body_size
                    body_parts.append(chunk[:remaining])
                    body_size += min(len(chunk), remaining)
            return message

        async def send_with_capture(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 0) or 0)
            await send(message)

        try:
            await self.app(scope, receive_with_capture, send_with_capture)
        finally:
            rpc_method = extract_mcp_rpc_method(b"".join(body_parts))
            logger.info(
                "mcp_access method=%s status=%s rpc=%s ua=%s",
                http_method,
                status_code,
                rpc_method,
                json.dumps(user_agent, ensure_ascii=True),
            )


async def _build_mcp_discovery_manifest(mcp_server: Any, cfg: Settings) -> dict[str, Any]:
    """Construye el manifiesto público MCP v0.3.0 sin rutas internas ni secretos."""
    tools_payload: list[dict[str, Any]] = []
    for tool in await mcp_server.list_tools():
        tools_payload.append(
            {
                "name": tool.name,
                "title": getattr(tool, "title", None) or tool.name,
                "description": getattr(tool, "description", None) or "",
            }
        )
    public_base = cfg.public_base_url.rstrip("/")
    x402_active = bool(cfg.x402_enabled and cfg.x402_pay_to_wallet.strip())
    return {
        "$schema": MCP_DISCOVERY_SCHEMA_URL,
        "name": "cloud.komodohosting.salud/clinical-coding-es-mcp",
        "title": "Codificación Clínica en Español MCP (CIE-10-ES, CIE-11, LOINC, AEMPS CIMA)",
        "description": (
            "CIE-10-ES 2026, CIE-11 OMS, LOINC 2.83 (ES/AR/MX) y AEMPS CIMA en español. "
            "7 tools, sin PII."
        ),
        "version": cfg.app_version,
        "protocol": "mcp",
        "transport": "streamable-http",
        "endpoint": f"{public_base}/mcp/",
        "remotes": [{"type": "streamable-http", "url": f"{public_base}/mcp/"}],
        "repository": {
            "url": "https://github.com/liojel/clinical-coding-es-mcp",
            "source": "github",
        },
        "websiteUrl": f"{public_base}/pricing",
        "tools": tools_payload,
        "authentication": {
            "api_key": {
                "enabled": True,
                "headers": ["X-API-Key", "Authorization"],
            },
            "x402": {
                "enabled": x402_active,
                "protocol": "x402",
                "network": cfg.x402_network,
                "asset": "USDC",
            },
            "public_discovery_methods": [
                "initialize",
                "ping",
                "notifications/initialized",
                "tools/list",
            ],
            "paid_methods": ["tools/call"],
            "pricing_url": f"{public_base}/pricing",
        },
        "notice": cfg.notice,
    }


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


def _extract_client_api_key(request: Request) -> str:
    x_api_key = request.headers.get("x-api-key")
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    auth = request.headers.get("authorization")
    if auth:
        parts = auth.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
    return ""


def create_app(
    *,
    settings: Settings | None = None,
    coding_service: CodingService | None = None,
    cima_service: CimaService | None = None,
    defense_guard: ActiveDefenseGuard | None = None,
    billing_repo: Any | None = None,
    usage_repo: Any | None = None,
    cima_cache_repo: Any | None = None,
    icd11_cache_repo: Any | None = None,
    billing_http_client: Any | None = None,
    cardioasist_repo: Any | None = None,
    phi_cipher: PhiCipher | None = None,
) -> FastAPI:
    """Construye la aplicación FastAPI montando REST /v1, /cardioasist/, /pricing y /mcp."""
    cfg = settings or get_settings()
    logging.basicConfig(level=getattr(logging, cfg.log_level.upper(), logging.INFO))
    install_uvicorn_access_redaction_filter()

    db_manager: DatabaseManager | None = None
    who_client: WhoIcd11Client | None = None
    cima_client: AempsCimaClient | None = None
    resolved_billing_repo = billing_repo
    resolved_usage_repo = usage_repo
    resolved_cima_cache_repo = cima_cache_repo
    resolved_icd11_cache_repo = icd11_cache_repo
    resolved_cardioasist_repo = cardioasist_repo
    resolved_phi_cipher = phi_cipher

    if resolved_phi_cipher is None and cfg.cardioasist_phi_key.strip():
        resolved_phi_cipher = PhiCipher(cfg.cardioasist_phi_key, cfg.cardioasist_phi_legacy_keys)

    if coding_service is None:
        db_manager = DatabaseManager(cfg.database_url)
        if resolved_icd11_cache_repo is None:
            resolved_icd11_cache_repo = Icd11CacheRepository(db_manager.session_factory)
        if resolved_billing_repo is None:
            resolved_billing_repo = BillingRepository(db_manager.session_factory)
        if resolved_usage_repo is None:
            resolved_usage_repo = UsageRepository(db_manager.session_factory)
        if resolved_cardioasist_repo is None:
            resolved_cardioasist_repo = CardioAsistRepository(db_manager.session_factory)
        who_client = WhoIcd11Client(
            base_url=cfg.who_icd11_base_url,
            release=cfg.who_icd11_release,
            mode=cfg.who_icd11_mode,
            token_url=cfg.who_icd11_token_url,
            client_id=cfg.who_icd11_client_id,
            client_secret=cfg.who_icd11_client_secret,
            timeout_seconds=cfg.who_icd11_timeout_seconds,
            source=cfg.who_icd11_source,
            cache_repo=resolved_icd11_cache_repo,
            cache_ttl_hours=cfg.who_icd11_cache_ttl_hours,
        )
        coding_service = CodingService(
            cie10_repo=Cie10Repository(db_manager.session_factory),
            loinc_repo=LoincRepository(db_manager.session_factory),
            who_client=who_client,
            settings=cfg,
        )

    if cima_service is None:
        if resolved_cima_cache_repo is None and db_manager is not None:
            resolved_cima_cache_repo = CimaCacheRepository(db_manager.session_factory)
        cima_client = AempsCimaClient(
            base_url=cfg.cima_base_url,
            timeout_seconds=cfg.cima_timeout_seconds,
            cache_repo=resolved_cima_cache_repo,
            ttl_search_hours=cfg.cima_cache_ttl_search_hours,
            ttl_detail_hours=cfg.cima_cache_ttl_detail_hours,
            ttl_ft_hours=cfg.cima_cache_ttl_ft_hours,
        )
        cima_service = CimaService(cima_client=cima_client, settings=cfg)

    guard = defense_guard or ActiveDefenseGuard(
        rate_limit_per_min=cfg.rate_limit_per_min,
        rate_limit_per_day=cfg.rate_limit_per_day,
        mcp_discovery_rate_limit_per_min=cfg.mcp_discovery_rate_limit_per_min,
        mcp_discovery_rate_limit_per_day=cfg.mcp_discovery_rate_limit_per_day,
        max_buckets=cfg.rate_limit_max_buckets,
        autoban_hours=cfg.autoban_hours,
        whitelist_ips=cfg.parsed_whitelist_ips,
        telegram_bot_token=cfg.telegram_bot_token,
        admin_chat_id=cfg.admin_chat_id,
        admin_login_max_attempts=cfg.admin_login_max_attempts,
        admin_login_window_seconds=cfg.admin_login_window_seconds,
        admin_login_lockout_seconds=cfg.admin_login_lockout_seconds,
        admin_login_ban_threshold_24h=cfg.admin_login_ban_threshold_24h,
        clinical_login_max_attempts=cfg.cardioasist_clinical_login_max_attempts,
        clinical_login_window_seconds=cfg.cardioasist_clinical_login_window_seconds,
        clinical_login_lockout_seconds=cfg.cardioasist_clinical_login_lockout_seconds,
        clinical_login_ban_threshold_24h=cfg.cardioasist_clinical_login_ban_threshold_24h,
    )

    mcp_server = build_mcp_server(coding_service, cfg, cima_service=cima_service)
    mcp_app = mcp_server.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        install_uvicorn_access_redaction_filter()
        async with mcp_server.session_manager.run():
            try:
                yield
            finally:
                if cima_client is not None:
                    await cima_client.aclose()
                if who_client is not None:
                    await who_client.aclose()
                if db_manager is not None:
                    await db_manager.dispose()

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description=(
            "API REST determinista y Servidor MCP (Streamable HTTP) de Codificación Clínica "
            "en Español: CIE-10-ES 6ª ed. (Diagnósticos y Procedimientos), CIE-11 OMS (2026-01), "
            "LOINC 2.83 (ES/AR/MX) y Medicamentos AEMPS CIMA (Fichas Técnicas oficiales). "
            "Solo datos oficiales de referencia; no almacena datos "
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
                "name": "Medicamentos AEMPS CIMA",
                "description": (
                    "Búsqueda oficial de medicamentos y Fichas Técnicas segmentadas "
                    "(AEMPS CIMA) con caché persistente y stale-while-error."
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
    app.state.cima_service = cima_service
    app.state.db_manager = db_manager
    app.state.mcp_server = mcp_server
    app.state.defense_guard = guard
    app.state.billing_repo = resolved_billing_repo
    app.state.usage_repo = resolved_usage_repo
    app.state.cima_cache_repo = resolved_cima_cache_repo
    app.state.icd11_cache_repo = resolved_icd11_cache_repo
    app.state.billing_http_client = billing_http_client
    app.state.cardioasist_repo = resolved_cardioasist_repo
    app.state.phi_cipher = resolved_phi_cipher
    app.state.assist_engine = CardioAssistEngine(cfg)
    app.state.assist_limiter = AssistRateLimiter(
        per_min=cfg.assist_rate_limit_per_min,
        per_day=cfg.assist_rate_limit_per_day,
        global_per_day=cfg.assist_global_limit_per_day,
        max_buckets=cfg.rate_limit_max_buckets,
    )

    if cfg.parsed_cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.parsed_cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=[
                "Content-Type",
                "X-API-Key",
                "Authorization",
                "X-RapidAPI-Proxy-Secret",
                "PAYMENT-SIGNATURE",
                "X-PAYMENT",
            ],
            expose_headers=["PAYMENT-REQUIRED", "PAYMENT-RESPONSE"],
        )

    @app.middleware("http")
    async def active_defense_middleware(request: Request, call_next):
        started = time.perf_counter()
        client_ip = get_real_client_ip(request)
        path = request.url.path
        is_clinical_route = (
            path == "/v1/cardioasist/bootstrap"
            or path.startswith("/v1/cardioasist/clinical/")
            or path.startswith("/v1/cardioasist/subscription")
            or path == "/v1/cardioasist/cases"
            or path.startswith("/v1/cardioasist/cases/")
            or path.startswith("/v1/cardioasist/cie10/")
            or path == "/v1/cardioasist/stats"
            or path == "/v1/cardioasist/export"
            or path == "/v1/cardioasist/protocols"
            or path.startswith("/v1/cardioasist/protocols/")
            or path.startswith("/v1/cardioasist/assist/")
        )
        is_tracked_route = (
            request.method != "OPTIONS"
            and (path.startswith("/v1") or path.startswith("/mcp"))
            and not path.startswith("/v1/admin")
            and not is_clinical_route
        )
        actor_type = "public"
        api_key_id: int | None = None

        def _schedule_usage(resp: Response) -> Response:
            repo_usage = app.state.usage_repo
            if is_tracked_route and repo_usage is not None:
                route_obj = request.scope.get("route")
                route_path = getattr(route_obj, "path", None)
                endpoint = normalize_usage_endpoint(path, route_path)
                latency_ms = max(0, int((time.perf_counter() - started) * 1000))
                cache_hit = bool(getattr(request.state, "cache_hit", False))
                asyncio.create_task(
                    repo_usage.record_daily_usage(
                        actor_type=actor_type,
                        api_key_id=api_key_id,
                        endpoint=endpoint,
                        status_code=resp.status_code,
                        latency_ms=latency_ms,
                        cache_hit=cache_hit,
                    )
                )
            return resp

        def _clear_ca_cookie(resp: Response) -> Response:
            resp.delete_cookie(
                key=CARDIOASIST_SESSION_COOKIE,
                path="/",
                httponly=True,
                secure=cfg.cardioasist_cookie_secure,
                samesite="strict",
            )
            return resp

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
            ban_action = (
                "Auto-ban 1h (/32 CF) aplicado."
                if is_cloudflare_ip(client_ip)
                else f"Auto-ban {cfg.autoban_hours}h aplicado."
            )
            asyncio.create_task(
                guard.send_telegram_alert(
                    ip=client_ip,
                    path=path,
                    user_agent=user_agent,
                    action=ban_action,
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
                return _schedule_usage(
                    _error_response(
                        status_code=429,
                        code="RATE_LIMITED",
                        message=reason,
                        notice=cfg.notice,
                    )
                )

        # Endpoints administrativos: API_KEY maestra (header) o cookie kmd_admin_session
        if path.startswith("/v1/admin"):
            if (
                path
                in {
                    "/v1/admin/bootstrap",
                    "/v1/admin/session",
                    "/v1/admin/login",
                    "/v1/admin/forgot-password",
                    "/v1/admin/reset-password",
                    "/v1/admin/logout",
                }
                or request.method == "OPTIONS"
            ):
                resp = await call_next(request)
                resp.headers.setdefault("Cache-Control", "no-store")
                resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
                return resp

            expected_master = cfg.api_key.strip()
            candidate_key = _extract_client_api_key(request)
            header_ok = bool(
                expected_master
                and candidate_key
                and hmac.compare_digest(candidate_key, expected_master)
            )
            admin_cookie = request.cookies.get(ADMIN_SESSION_COOKIE)
            cookie_ok = False
            if not header_ok and admin_cookie and expected_master:
                admin_secret = resolve_admin_session_secret(
                    cfg.admin_session_secret, expected_master
                )
                cookie_ok = (
                    verify_admin_session(admin_cookie, admin_secret, expected_master) is not None
                )
            if not header_ok and not cookie_ok:
                err_resp = _error_response(
                    status_code=401,
                    code="UNAUTHORIZED",
                    message="Se requiere sesión administrativa o API_KEY maestra.",
                    notice=cfg.notice,
                )
                err_resp.headers["Cache-Control"] = "no-store"
                err_resp.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
                if admin_cookie:
                    err_resp.delete_cookie(
                        key=ADMIN_SESSION_COOKIE,
                        path=ADMIN_SESSION_COOKIE_PATH,
                        httponly=True,
                        secure=cfg.admin_cookie_secure,
                        samesite="strict",
                    )
                return err_resp
            request.state.auth_verified = True
            resp = await call_next(request)
            resp.headers.setdefault("Cache-Control", "no-store")
            resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
            return resp

        # Endpoints clínicos CardioAsist v2: auth aislada kmd_ca_clin_session en el router
        if is_clinical_route:
            resp = await call_next(request)
            resp.headers.setdefault("Cache-Control", "no-store")
            resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
            return resp

        needs_auth = request.method != "OPTIONS" and (
            path.startswith("/mcp") or (path.startswith("/v1") and path not in PUBLIC_V1_PATHS)
        )
        if needs_auth and path.startswith("/mcp"):
            has_mcp_creds = bool(
                _extract_client_api_key(request)
                or (request.headers.get("x-rapidapi-proxy-secret") or "").strip()
                or (request.headers.get("payment-signature") or "").strip()
                or (request.headers.get("x-payment") or "").strip()
            )
            if not has_mcp_creds:
                if request.method == "GET":
                    actor_type = "public"
                    err_405 = _error_response(
                        status_code=405,
                        code="METHOD_NOT_ALLOWED",
                        message="Usa POST /mcp/ con JSON-RPC 2.0 (servidor stateless sin SSE).",
                        notice=cfg.notice,
                    )
                    err_405.headers["Allow"] = "POST, OPTIONS"
                    return _schedule_usage(err_405)
                if request.method == "POST":
                    raw_body = await request.body()
                    if is_mcp_public_discovery_payload(raw_body):
                        actor_type = "public"
                        disc_ok, disc_reason = guard.check_mcp_discovery_rate_limit(client_ip)
                        if not disc_ok:
                            return _schedule_usage(
                                _error_response(
                                    status_code=429,
                                    code="RATE_LIMITED",
                                    message=disc_reason,
                                    notice=cfg.notice,
                                )
                            )
                        request.state.auth_verified = True
                        needs_auth = False
                        try:
                            parsed_disc = json.loads(raw_body.decode("utf-8"))
                        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                            parsed_disc = None
                        if (
                            isinstance(parsed_disc, dict)
                            and parsed_disc.get("jsonrpc") == "2.0"
                            and parsed_disc.get("method") == "server/discover"
                        ):
                            manifest = await _build_mcp_discovery_manifest(mcp_server, cfg)
                            return _schedule_usage(
                                JSONResponse(
                                    status_code=200,
                                    content={
                                        "jsonrpc": "2.0",
                                        "id": parsed_disc.get("id"),
                                        "result": manifest,
                                    },
                                )
                            )

        x402_response_header: str | None = None
        if needs_auth:
            auth_enforced = bool(
                cfg.api_key.strip()
                or cfg.rapidapi_proxy_secret.strip()
                or (cfg.x402_enabled and cfg.x402_pay_to_wallet.strip())
            )
            master_key = cfg.api_key.strip()
            rapid_secret = cfg.rapidapi_proxy_secret.strip()
            header_key = _extract_client_api_key(request)
            header_rapid = (request.headers.get("x-rapidapi-proxy-secret") or "").strip()

            if not auth_enforced:
                request.state.auth_verified = True
            elif master_key and header_key and hmac.compare_digest(header_key, master_key):
                request.state.auth_verified = True
                actor_type = "master"
            elif rapid_secret and header_rapid and hmac.compare_digest(header_rapid, rapid_secret):
                request.state.auth_verified = True
                actor_type = "rapidapi"
            elif is_authorized_request(
                expected_api_key=cfg.api_key,
                expected_rapidapi_secret=cfg.rapidapi_proxy_secret,
                x_api_key=request.headers.get("x-api-key"),
                authorization=request.headers.get("authorization"),
                x_rapidapi_proxy_secret=request.headers.get("x-rapidapi-proxy-secret"),
            ) and (master_key or rapid_secret):
                request.state.auth_verified = True
                actor_type = "master"
            else:
                repo = app.state.billing_repo
                if header_key and repo is not None:
                    consume = await repo.consume_api_key_quota(hash_api_key(header_key))
                    status_key = consume.get("status")
                    if status_key == "valid":
                        request.state.auth_verified = True
                        actor_type = "api_key"
                        api_key_id = consume.get("api_key_id")
                    elif status_key == "quota_exceeded":
                        actor_type = "api_key"
                        return _schedule_usage(
                            _error_response(
                                status_code=429,
                                code="QUOTA_EXCEEDED",
                                message=(
                                    "Cuota mensual de API Key agotada. "
                                    f"Renueva sin PayPal en {cfg.public_base_url}/pricing."
                                ),
                                details={"pricing_url": f"{cfg.public_base_url}/pricing"},
                                notice=cfg.notice,
                            )
                        )
                    elif status_key == "expired":
                        actor_type = "api_key"
                        return _schedule_usage(
                            _error_response(
                                status_code=401,
                                code="KEY_EXPIRED",
                                message=(
                                    "API Key expirada. "
                                    f"Renueva sin PayPal en {cfg.public_base_url}/pricing."
                                ),
                                details={"pricing_url": f"{cfg.public_base_url}/pricing"},
                                notice=cfg.notice,
                            )
                        )

                # Autenticación de colega CardioAsist vía cookie HttpOnly (solo /v1/*)
                if not getattr(request.state, "auth_verified", False) and path.startswith("/v1"):
                    ca_cookie = request.cookies.get(CARDIOASIST_SESSION_COOKIE)
                    if ca_cookie:
                        actor_type = "cardioasist_session"
                        session_secret = resolve_session_secret(
                            cfg.cardioasist_session_secret, cfg.api_key
                        )
                        claims = verify_cardioasist_session(ca_cookie, session_secret)
                        if claims is None or repo is None:
                            return _schedule_usage(
                                _clear_ca_cookie(
                                    _error_response(
                                        status_code=401,
                                        code="SESSION_INVALID",
                                        message="Sesión inválida o expirada. Ingresa tu llave.",
                                        notice=cfg.notice,
                                    )
                                )
                            )
                        kid = int(claims["api_key_id"])
                        consume = await repo.consume_api_key_quota_by_id(kid)
                        status_key = consume.get("status")
                        if status_key == "valid":
                            request.state.auth_verified = True
                            api_key_id = kid
                        elif status_key == "quota_exceeded":
                            api_key_id = kid
                            return _schedule_usage(
                                _error_response(
                                    status_code=429,
                                    code="QUOTA_EXCEEDED",
                                    message="Cuota mensual de esta llave agotada.",
                                    notice=cfg.notice,
                                )
                            )
                        else:
                            api_key_id = kid if status_key != "not_found" else None
                            return _schedule_usage(
                                _clear_ca_cookie(
                                    _error_response(
                                        status_code=401,
                                        code="SESSION_REVOKED",
                                        message=(
                                            "La llave asociada a esta sesión fue revocada o expiró."
                                        ),
                                        notice=cfg.notice,
                                    )
                                )
                            )

                if not getattr(request.state, "auth_verified", False):
                    if cfg.x402_enabled and cfg.x402_pay_to_wallet.strip():
                        actor_type = "x402"
                        resource_url = f"{cfg.public_base_url.rstrip('/')}{path}"
                        body_402, requirement, header_b64 = build_payment_required_payload(
                            resource_url=resource_url,
                            path=path,
                            settings=cfg,
                        )
                        payment_sig = (
                            request.headers.get("payment-signature")
                            or request.headers.get("x-payment")
                            or ""
                        ).strip()
                        if not payment_sig:
                            return _schedule_usage(
                                JSONResponse(
                                    status_code=402,
                                    content=body_402,
                                    headers={"PAYMENT-REQUIRED": header_b64},
                                )
                            )
                        settled = await verify_and_settle(
                            payment_header_b64=payment_sig,
                            payment_requirements=requirement,
                            facilitator_url=cfg.x402_facilitator_url,
                            http_client=app.state.billing_http_client,
                        )
                        if not settled.get("ok"):
                            body_402["error"] = sanitize_output_data(
                                str(settled.get("reason") or "Pago x402 inválido.")
                            )
                            return _schedule_usage(
                                JSONResponse(
                                    status_code=402,
                                    content=body_402,
                                    headers={"PAYMENT-REQUIRED": header_b64},
                                )
                            )
                        request.state.auth_verified = True
                        x402_response_header = str(settled["payment_response_header"])
                        if repo is not None and settled.get("tx_hash"):
                            amount_usd = round(get_x402_price_atomic(path) / 1_000_000, 6)
                            asyncio.create_task(
                                repo.record_x402_order(
                                    tx_hash=str(settled["tx_hash"]),
                                    plan="x402-pay-per-call",
                                    amount_usd=amount_usd,
                                    payer_wallet=str(settled.get("payer") or "") or None,
                                    recipient_wallet=cfg.x402_pay_to_wallet.strip().lower(),
                                    raw_metadata={"path": path},
                                )
                            )
                    else:
                        return _schedule_usage(
                            _error_response(
                                status_code=401,
                                code="UNAUTHORIZED",
                                message=(
                                    "Se requiere una cabecera 'X-API-Key' o "
                                    "'Authorization: Bearer' válida."
                                ),
                                notice=cfg.notice,
                            )
                        )

        response = await call_next(request)
        if x402_response_header:
            response.headers["PAYMENT-RESPONSE"] = x402_response_header
        return _schedule_usage(response)

    app.add_middleware(McpAccessLogMiddleware)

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
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        if request.url.path.startswith(("/v1/cardioasist", "/v1/admin/")):
            # Nunca reflejar 'input' ni 'ctx' en errores 422 clínicos/admin (anti-fuga PHI/claves)
            safe_errors = [
                {
                    "loc": err.get("loc"),
                    "msg": err.get("msg"),
                    "type": err.get("type"),
                }
                for err in exc.errors()
            ]
            return _error_response(
                status_code=422,
                code="VALIDATION_ERROR",
                message="Los parámetros enviados no cumplen el esquema requerido.",
                details={"errors": safe_errors},
                notice=cfg.notice,
            )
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

    @app.get("/.well-known/mcp-registry-auth", include_in_schema=False)
    async def mcp_registry_auth() -> Response:
        proof = cfg.mcp_registry_auth_proof.strip()
        if not proof:
            return _error_response(
                status_code=404,
                code="NOT_FOUND",
                message="Recurso no encontrado.",
                notice=cfg.notice,
            )
        return Response(
            content=f"{proof}\n",
            media_type="text/plain; charset=utf-8",
            status_code=200,
        )

    @app.get("/.well-known/mcp.json", include_in_schema=False)
    async def mcp_well_known_manifest() -> JSONResponse:
        payload = await _build_mcp_discovery_manifest(mcp_server, cfg)
        return JSONResponse(
            content=payload,
            headers={
                "Cache-Control": WELL_KNOWN_MCP_CACHE_CONTROL,
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/.well-known/mcp/server-card.json", include_in_schema=False)
    async def mcp_well_known_server_card() -> JSONResponse:
        payload = await _build_mcp_discovery_manifest(mcp_server, cfg)
        return JSONResponse(
            content=payload,
            headers={
                "Cache-Control": WELL_KNOWN_MCP_CACHE_CONTROL,
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/.well-known/glama.json", include_in_schema=False)
    async def well_known_glama_json() -> JSONResponse:
        return JSONResponse(
            content=WELL_KNOWN_GLAMA_JSON,
            headers={
                "Cache-Control": "public, max-age=3600",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            '<rect width="64" height="64" rx="14" fill="#0f766e"/>'
            '<path d="M27 16h10v11h11v10H37v11H27V37H16V27h11z" fill="#e6fffa"/>'
            "</svg>"
        )
        return Response(
            content=svg,
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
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
                "pricing": "/pricing",
                "cardioasist": "/cardioasist/",
                "billing_plans": "/v1/billing/plans",
                "medicamentos": "/v1/medicamentos",
                "rest_v1": "/v1",
                "mcp_streamable_http": "/mcp",
            },
            "x402_enabled": bool(cfg.x402_enabled and cfg.x402_pay_to_wallet.strip()),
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

    app.include_router(admin_router)
    app.include_router(billing_router)
    app.include_router(cardioasist_clinical_router)
    app.include_router(cardioasist_router)
    app.include_router(medicamentos_router)
    app.include_router(v1_router)
    app.mount("/mcp", mcp_app)
    return app


app = create_app()
