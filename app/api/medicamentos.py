"""Endpoints REST v1 para medicamentos AEMPS CIMA con caché persistente."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.api.v1 import ERROR_RESPONSES, verify_optional_auth
from app.schemas import (
    CimaFichaTecnicaResponse,
    CimaMedicamentoDetailResponse,
    CimaSearchResponse,
    CimaSeccionesResponse,
)
from app.services.cima_service import CimaService


def get_cima_service(request: Request) -> CimaService:
    return request.app.state.cima_service


router = APIRouter(
    prefix="/v1/medicamentos",
    tags=["Medicamentos AEMPS CIMA"],
    dependencies=[Depends(verify_optional_auth)],
    responses=ERROR_RESPONSES,
)


@router.get(
    "/search",
    response_model=CimaSearchResponse,
    summary="Busca medicamentos oficiales en AEMPS CIMA",
    description=(
        "Consulta la API pública oficial de la AEMPS (CIMA) por nombre comercial, "
        "principio activo o código ATC con caché local en PostgreSQL y stale-while-error."
    ),
)
async def search_medicamentos(
    request: Request,
    query: str | None = Query(
        default=None,
        description="Nombre comercial o término del medicamento (p. ej. enalapril).",
    ),
    principio_activo: str | None = Query(
        default=None,
        description="Principio activo (p. ej. atorvastatina).",
    ),
    atc: str | None = Query(
        default=None,
        description="Código ATC (p. ej. C09AA, C07, B01A).",
    ),
    comercializado: bool = Query(
        default=True,
        description="Filtrar solo medicamentos comercializados.",
    ),
    limit: int = Query(default=10, ge=1, le=25, description="Máximo de resultados (1-25)."),
    page: int = Query(default=1, ge=1, description="Página de resultados de CIMA."),
    service: CimaService = Depends(get_cima_service),
) -> CimaSearchResponse:
    res = await service.search(
        query=query,
        principio_activo=principio_activo,
        atc=atc,
        comercializado=comercializado,
        limit=limit,
        page=page,
    )
    request.state.cache_hit = bool(res.cache_hit)
    return res


@router.get(
    "/{nregistro}",
    response_model=CimaMedicamentoDetailResponse,
    summary="Obtiene el detalle completo de un medicamento por nregistro",
    description=(
        "Devuelve ATC, principios activos, excipientes, presentaciones (CN), "
        "alertas sanitarias (psum, notas, triángulo) e índice de secciones FT."
    ),
)
async def get_medicamento_detail(
    nregistro: str,
    request: Request,
    service: CimaService = Depends(get_cima_service),
) -> CimaMedicamentoDetailResponse:
    res = await service.get_detail(nregistro=nregistro)
    request.state.cache_hit = bool(res.cache_hit)
    return res


@router.get(
    "/{nregistro}/secciones",
    response_model=CimaSeccionesResponse,
    summary="Obtiene el índice de secciones de la Ficha Técnica",
    description="Lista ligera de secciones disponibles para carga bajo demanda.",
)
async def get_medicamento_secciones(
    nregistro: str,
    request: Request,
    service: CimaService = Depends(get_cima_service),
) -> CimaSeccionesResponse:
    res = await service.get_secciones(nregistro=nregistro)
    request.state.cache_hit = bool(res.cache_hit)
    return res


@router.get(
    "/{nregistro}/ficha",
    response_model=CimaFichaTecnicaResponse,
    summary="Obtiene la Ficha Técnica segmentada en texto limpio",
    description=(
        "Extrae las secciones solicitadas (por defecto 4.1,4.2,4.3,4.4,4.5,4.6,4.8) "
        "saneadas a texto plano y genera un resumen listo para compartir. "
        "Si la ficha no es segmentada (p. ej. EMA), devuelve enlaces oficiales PDF/HTML."
    ),
)
async def get_medicamento_ficha(
    nregistro: str,
    request: Request,
    secciones: str | None = Query(
        default=None,
        description="Lista CSV opcional de secciones (p. ej. 4.1,4.2,4.3,4.4).",
    ),
    service: CimaService = Depends(get_cima_service),
) -> CimaFichaTecnicaResponse:
    res = await service.get_ficha_tecnica(nregistro=nregistro, secciones=secciones)
    request.state.cache_hit = bool(res.cache_hit)
    return res
