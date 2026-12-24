"""Apify Standby Proxy Actor (HTTP + MCP Streamable HTTP) con cobro Pay-Per-Event (PPE).

Reenvía tráfico autenticado hacia https://salud.komodohosting.cloud evitando duplicar
PostgreSQL ni los 370k códigos dentro del contenedor de Apify.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Awaitable, Callable

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

logger = logging.getLogger("apify_proxy_actor")

TOOL_TO_EVENT = {
    "validate_code": "validate-code",
    "search_cie10": "search-cie10",
    "search_cie11": "search-cie11",
    "search_loinc_es": "search-loinc-es",
    "map_clinical_text": "map-clinical-text",
    "search_medicamentos_cima": "search-medicamentos-cima",
    "get_ficha_tecnica_cima": "get-ficha-tecnica-cima",
}

REST_PATH_TO_EVENT = {
    "/v1/validate": "validate-code",
    "/v1/cie10/search": "search-cie10",
    "/v1/cie11/search": "search-cie11",
    "/v1/loinc/search": "search-loinc-es",
    "/v1/map": "map-clinical-text",
    "/v1/medicamentos/search": "search-medicamentos-cima",
}

ChargeCallback = Callable[[str], Awaitable[None]]


async def _default_apify_charge(event_name: str) -> None:
    """Ejecuta Actor.charge() únicamente cuando corre dentro de Apify."""
    if os.getenv("APIFY_IS_AT_HOME") != "1":
        return
    try:
        from apify import Actor

        await Actor.charge(event_name=event_name, count=1)
    except Exception as exc:
        logger.warning("No se pudo registrar cobro PPE '%s': %s", event_name, type(exc).__name__)


def _detect_mcp_event(body_bytes: bytes) -> str | None:
    if not body_bytes:
        return None
    try:
        payload = json.loads(body_bytes)
    except ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("method") != "tools/call":
        return None
    params = payload.get("params") or {}
    tool_name = str(params.get("name") or "").strip()
    return TOOL_TO_EVENT.get(tool_name)


def _is_successful_mcp_result(resp_bytes: bytes) -> bool:
    try:
        payload = json.loads(resp_bytes)
    except ValueError:
        return True
    if not isinstance(payload, dict):
        return False
    if payload.get("error"):
        return False
    result = payload.get("result")
    if isinstance(result, dict) and result.get("isError") is True:
        return False
    return True


def create_proxy_app(
    *,
    upstream_url: str | None = None,
    upstream_api_key: str | None = None,
    http_client: httpx.AsyncClient | None = None,
    charge_callback: ChargeCallback | None = None,
) -> FastAPI:
    """Crea la app FastAPI del Standby Actor (permite inyección en pruebas unitarias)."""
    base_url = (
        upstream_url or os.getenv("UPSTREAM_API_URL", "https://salud.komodohosting.cloud")
    ).rstrip("/")
    api_key = (
        upstream_api_key if upstream_api_key is not None else os.getenv("UPSTREAM_API_KEY", "")
    ).strip()
    charger = charge_callback or _default_apify_charge

    app = FastAPI(
        title="Clinical Coding ES — Apify Standby MCP Proxy",
        version="0.3.0",
    )

    async def _forward(
        request: Request,
        target_path: str,
        *,
        event_name: str | None,
        is_mcp: bool = False,
    ) -> Response:
        body = await request.body()
        headers = {
            "Accept": request.headers.get("accept", "application/json"),
            "Content-Type": request.headers.get("content-type", "application/json"),
        }
        if api_key:
            headers["X-API-Key"] = api_key

        url = f"{base_url}{target_path}"
        params = dict(request.query_params)

        if http_client is not None:
            resp = await http_client.request(
                request.method,
                url,
                params=params,
                headers=headers,
                content=body,
            )
        else:
            async with httpx.AsyncClient(timeout=httpx.Timeout(25.0)) as client:
                resp = await client.request(
                    request.method,
                    url,
                    params=params,
                    headers=headers,
                    content=body,
                )

        if (
            event_name
            and 200 <= resp.status_code < 300
            and (not is_mcp or _is_successful_mcp_result(resp.content))
        ):
            await charger(event_name)

        return Response(
            content=resp.content,
            status_code=resp.status_code,
            media_type=resp.headers.get("content-type", "application/json").split(";", 1)[0],
        )

    @app.get("/")
    async def root(request: Request) -> JSONResponse:
        if request.headers.get("x-apify-container-server-readiness-probe"):
            return JSONResponse({"status": "ready"}, status_code=200)
        return JSONResponse(
            {
                "service": "clinical-coding-es-mcp",
                "mode": "apify-standby-ppe",
                "endpoints": {"mcp": "/mcp", "rest": "/v1", "health": "/health"},
            }
        )

    @app.get("/health")
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok", "upstream_configured": bool(api_key)})

    @app.api_route("/mcp", methods=["GET", "POST", "DELETE", "OPTIONS"])
    @app.api_route("/mcp/", methods=["GET", "POST", "DELETE", "OPTIONS"])
    async def mcp_proxy(request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204)
        body = await request.body()
        event_name = _detect_mcp_event(body) if request.method == "POST" else None
        return await _forward(request, "/mcp/", event_name=event_name, is_mcp=True)

    @app.api_route("/v1/{subpath:path}", methods=["GET", "POST", "OPTIONS"])
    async def rest_proxy(subpath: str, request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204)
        target_path = f"/v1/{subpath}"
        event_name = REST_PATH_TO_EVENT.get(target_path)
        return await _forward(request, target_path, event_name=event_name, is_mcp=False)

    return app


app = create_proxy_app()
