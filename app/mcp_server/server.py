"""Servidor MCP (Streamable HTTP) con protección DNS rebinding y las 5 herramientas MVP 1."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from app.config import DEFAULT_NOTICE, Settings
from app.exceptions import AppError
from app.schemas import utc_now_iso
from app.security import sanitize_output_data
from app.services.coding_service import CodingService


def _error_payload(exc: AppError) -> dict[str, Any]:
    return {
        "error": {
            "code": exc.code,
            "message": sanitize_output_data(exc.message),
            "details": sanitize_output_data(exc.details),
        },
        "retrieved_at": utc_now_iso(),
        "notice": DEFAULT_NOTICE,
    }


def build_mcp_server(
    coding_service: CodingService,
    settings: Settings | None = None,
) -> FastMCP:
    """Crea y registra un servidor FastMCP conectado a CodingService."""
    allowed_hosts = (
        settings.parsed_mcp_allowed_hosts
        if settings is not None
        else ["salud.komodohosting.cloud", "127.0.0.1:*", "localhost:*"]
    )
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    )

    mcp = FastMCP(
        name="clinical-coding-es-mcp",
        stateless_http=True,
        json_response=True,
        streamable_http_path="/",
        transport_security=transport_security,
    )

    @mcp.tool()
    async def validate_code(code: str, system: str) -> dict[str, Any]:
        """Valida si un código clínico existe y si es facturable/final.

        Args:
            code: Código clínico (p. ej. E11.9, 0DTJ4ZZ, 5A11, 2345-7).
            system: Sistema oficial: CIE10-DX, CIE10-PCS, CIE11 o LOINC.
        """
        try:
            result = await coding_service.validate_code(code=code, system=system)
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    @mcp.tool()
    async def search_cie10(
        query: str,
        type: str = "diagnostico",
        billable_only: bool = False,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Busca en español códigos oficiales CIE-10-ES (diagnósticos o procedimientos).

        Args:
            query: Texto clínico en español o prefijo de código.
            type: 'diagnostico' o 'procedimiento'.
            billable_only: Si es True, devuelve solo códigos finales/facturables.
            limit: Máximo de resultados (1-50).
        """
        try:
            result = await coding_service.search_cie10(
                query=query,
                type=type,
                billable_only=billable_only,
                limit=limit,
            )
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    @mcp.tool()
    async def search_cie11(query: str, limit: int = 10) -> dict[str, Any]:
        """Busca códigos CIE-11 en español usando WHO ICD-API v2 con caché persistente.

        Args:
            query: Término clínico o descripción en español.
            limit: Máximo de resultados (1-50).
        """
        try:
            result = await coding_service.search_cie11(query=query, limit=limit)
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    @mcp.tool()
    async def search_loinc_es(
        query: str,
        region: str = "es",
        limit: int = 10,
    ) -> dict[str, Any]:
        """Busca pruebas de laboratorio y observaciones clínicas LOINC en español.

        Args:
            query: Nombre de la prueba o código LOINC.
            region: Variante lingüística oficial: 'es' (España), 'ar' (Argentina) o 'mx' (México).
            limit: Máximo de resultados (1-50).
        """
        try:
            result = await coding_service.search_loinc_es(
                query=query,
                region=region,
                limit=limit,
            )
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    @mcp.tool()
    async def map_clinical_text(text: str, limit: int = 5) -> dict[str, Any]:
        """Mapea texto clínico libre en español a candidatos CIE-10-ES y CIE-11.

        Args:
            text: Descripción clínica, diagnóstico presunto o síntoma en español.
            limit: Máximo de candidatos por sistema (1-20).
        """
        try:
            result = await coding_service.map_clinical_text(text=text, limit=limit)
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    return mcp
