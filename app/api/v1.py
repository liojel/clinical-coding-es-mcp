"""Endpoints REST v1 para codificación clínica en español."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Request

from app.config import Settings
from app.exceptions import UnauthorizedError
from app.schemas import (
    Cie10SearchResponse,
    Cie11SearchResponse,
    ErrorResponse,
    LoincSearchResponse,
    MapClinicalTextRequest,
    MapClinicalTextResponse,
    ValidateCodeResponse,
)
from app.security import is_authorized_request
from app.services.coding_service import CodingService

ERROR_RESPONSES = {
    400: {"model": ErrorResponse, "description": "Parámetro o sistema de codificación inválido."},
    401: {"model": ErrorResponse, "description": "Credenciales ausentes o inválidas."},
    429: {"model": ErrorResponse, "description": "Límite de peticiones excedido."},
    503: {"model": ErrorResponse, "description": "Base de datos o WHO ICD-API no disponible."},
}


def get_coding_service(request: Request) -> CodingService:
    return request.app.state.coding_service


def verify_optional_auth(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_rapidapi_proxy_secret: str | None = Header(default=None, alias="X-RapidAPI-Proxy-Secret"),
) -> None:
    """Autenticación opcional por X-API-Key, Authorization: Bearer o RapidAPI Proxy Secret.

    Si ninguna variable está configurada en `.env`, se permite acceso libre (entorno local).
    """
    settings: Settings = request.app.state.settings
    if getattr(request.state, "auth_verified", False):
        return
    if not is_authorized_request(
        expected_api_key=settings.api_key,
        expected_rapidapi_secret=settings.rapidapi_proxy_secret,
        x_api_key=x_api_key,
        authorization=authorization,
        x_rapidapi_proxy_secret=x_rapidapi_proxy_secret,
    ):
        raise UnauthorizedError(
            "Se requiere una cabecera 'X-API-Key', 'Authorization: Bearer' "
            "o 'X-RapidAPI-Proxy-Secret' válida."
        )


router = APIRouter(
    prefix="/v1",
    tags=["Codificación Clínica"],
    dependencies=[Depends(verify_optional_auth)],
    responses=ERROR_RESPONSES,
)


@router.get(
    "/validate",
    response_model=ValidateCodeResponse,
    summary="Valida un código clínico oficial",
    description=(
        "Verifica existencia exacta, condición de código final/facturable, jerarquía y notas "
        "en CIE10-DX, CIE10-PCS, CIE11 (OMS) o LOINC (ES/AR/MX)."
    ),
)
async def validate_code(
    code: str = Query(
        ...,
        min_length=1,
        description="Código clínico a validar (p. ej. E11.9, I87.2, 5A11, 4548-4).",
        openapi_examples={
            "cie10_dx": {"summary": "CIE-10-ES Diabetes tipo 2", "value": "E11.9"},
            "cie10_insuf": {"summary": "CIE-10-ES Insuficiencia venosa", "value": "I87.2"},
            "cie11": {"summary": "CIE-11 Diabetes tipo 2", "value": "5A11"},
            "loinc": {"summary": "LOINC Hemoglobina A1c", "value": "4548-4"},
        },
    ),
    system: str = Query(
        ...,
        description="Sistema: CIE10-DX, CIE10-PCS, CIE11 o LOINC.",
        openapi_examples={
            "cie10_dx": {"summary": "Diagnósticos CIE-10-ES", "value": "CIE10-DX"},
            "cie10_pcs": {"summary": "Procedimientos CIE-10-ES", "value": "CIE10-PCS"},
            "cie11": {"summary": "CIE-11 OMS", "value": "CIE11"},
            "loinc": {"summary": "LOINC en español", "value": "LOINC"},
        },
    ),
    service: CodingService = Depends(get_coding_service),
) -> ValidateCodeResponse:
    return await service.validate_code(code=code, system=system)


@router.get(
    "/cie10/search",
    response_model=Cie10SearchResponse,
    summary="Búsqueda híbrida en español sobre CIE-10-ES",
    description=(
        "Búsqueda léxica sin tildes y por trigramas sobre CIE-10-ES 6ª edición (Enero 2026): "
        "102,448 diagnósticos y 78,948 procedimientos oficiales."
    ),
)
async def search_cie10(
    query: str = Query(
        ...,
        min_length=1,
        description="Término clínico o código parcial (tolerante a tildes).",
        openapi_examples={
            "neumonia": {"summary": "Sin tildes", "value": "neumonia"},
            "insuficiencia": {"summary": "Vascular", "value": "insuficiencia venosa"},
            "apendice": {"summary": "Procedimiento", "value": "apendice"},
        },
    ),
    type: str = Query(
        default="diagnostico",
        description="diagnostico o procedimiento.",
        openapi_examples={
            "dx": {"summary": "Diagnóstico", "value": "diagnostico"},
            "pcs": {"summary": "Procedimiento", "value": "procedimiento"},
        },
    ),
    billable_only: bool = Query(default=False, description="Solo códigos finales/facturables."),
    limit: int = Query(default=10, ge=1, le=50, description="Número máximo de resultados."),
    service: CodingService = Depends(get_coding_service),
) -> Cie10SearchResponse:
    return await service.search_cie10(
        query=query,
        type=type,
        billable_only=billable_only,
        limit=limit,
    )


@router.get(
    "/cie11/search",
    response_model=Cie11SearchResponse,
    summary="Búsqueda estructurada en CIE-11 (WHO ICD-API v2 en español)",
    description=(
        "Proxy normalizado contra WHO ICD-API v2 (release 2026-01, CC BY-ND 3.0 IGO) "
        "con caché persistente en PostgreSQL."
    ),
)
async def search_cie11(
    query: str = Query(
        ...,
        min_length=1,
        description="Término clínico en español.",
        openapi_examples={
            "diabetes": {"summary": "Diabetes", "value": "diabetes mellitus tipo 2"},
            "hipertension": {"summary": "Hipertensión", "value": "hipertension esencial"},
        },
    ),
    limit: int = Query(default=10, ge=1, le=50, description="Número máximo de resultados."),
    service: CodingService = Depends(get_coding_service),
) -> Cie11SearchResponse:
    return await service.search_cie11(query=query, limit=limit)


@router.get(
    "/loinc/search",
    response_model=LoincSearchResponse,
    summary="Búsqueda de observaciones/laboratorio LOINC en español",
    description=(
        "Consulta LOINC 2.83 respetando la variante regional oficial: "
        "es (esES12, 67,120), ar (esAR7, 38,293) o mx (esMX28, 83,231)."
    ),
)
async def search_loinc_es(
    query: str = Query(
        ...,
        min_length=1,
        description="Prueba de laboratorio o código LOINC.",
        openapi_examples={
            "hba1c": {"summary": "Hemoglobina A1c", "value": "hemoglobina a1c"},
            "glucosa": {"summary": "Glucosa", "value": "glucosa"},
            "dimero": {"summary": "Dímero D", "value": "dimero d"},
        },
    ),
    region: str = Query(
        default="es",
        description="Variante regional: es, ar o mx.",
        openapi_examples={
            "es": {"summary": "España (esES12)", "value": "es"},
            "ar": {"summary": "Argentina (esAR7)", "value": "ar"},
            "mx": {"summary": "México (esMX28)", "value": "mx"},
        },
    ),
    limit: int = Query(default=10, ge=1, le=50, description="Número máximo de resultados."),
    service: CodingService = Depends(get_coding_service),
) -> LoincSearchResponse:
    return await service.search_loinc_es(query=query, region=region, limit=limit)


@router.post(
    "/map",
    response_model=MapClinicalTextResponse,
    summary="Mapea texto clínico libre en español a candidatos CIE-10-ES y CIE-11",
    description=(
        "Recibe una descripción clínica o síntoma en lenguaje natural en español y devuelve "
        "códigos candidatos normalizados en CIE-10-ES y CIE-11 ordenados por puntaje."
    ),
)
async def map_clinical_text(
    payload: MapClinicalTextRequest,
    service: CodingService = Depends(get_coding_service),
) -> MapClinicalTextResponse:
    return await service.map_clinical_text(text=payload.text, limit=payload.limit)
