"""Servidor MCP (Streamable HTTP y stdio) con 7 herramientas oficiales y descripciones TDQS A."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field

from app.clients.aemps_cima import AempsCimaClient
from app.config import DEFAULT_NOTICE, Settings
from app.exceptions import AppError
from app.schemas import utc_now_iso
from app.security import sanitize_output_data
from app.services.cima_service import CimaService
from app.services.coding_service import CodingService

_READ_ONLY_LOCAL = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)

_READ_ONLY_EXTERNAL = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)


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
    cima_service: CimaService | None = None,
) -> FastMCP:
    """Crea y registra un servidor FastMCP conectado a CodingService y CimaService."""
    cfg = settings or coding_service.settings
    allowed_hosts = (
        settings.parsed_mcp_allowed_hosts
        if settings is not None
        else ["salud.komodohosting.cloud", "127.0.0.1:*", "localhost:*"]
    )
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    )
    resolved_cima_service = cima_service or CimaService(
        cima_client=AempsCimaClient(
            base_url=cfg.cima_base_url,
            timeout_seconds=cfg.cima_timeout_seconds,
            cache_repo=None,
            ttl_search_hours=cfg.cima_cache_ttl_search_hours,
            ttl_detail_hours=cfg.cima_cache_ttl_detail_hours,
            ttl_ft_hours=cfg.cima_cache_ttl_ft_hours,
        ),
        settings=cfg,
    )

    mcp = FastMCP(
        name="clinical-coding-es-mcp",
        instructions=(
            "Servidor MCP determinista de referencia clínica oficial en español (7 herramientas, "
            "solo lectura, cero PII de pacientes): CIE-10-ES 6ª edición (diagnósticos y "
            "procedimientos), CIE-11 OMS (release 2026-01), LOINC 2.83 (variantes es/ar/mx) y "
            "medicamentos/Fichas Técnicas oficiales de AEMPS CIMA. Usa exclusivamente estos "
            "catálogos como referencia técnica; no sustituye juicio ni diagnóstico médico."
        ),
        stateless_http=True,
        json_response=True,
        streamable_http_path="/",
        transport_security=transport_security,
    )

    @mcp.tool(
        title="Validar código clínico oficial (CIE-10-ES, CIE-11, LOINC)",
        description=(
            "Verifica de forma determinista si un código clínico existe exactamente en su "
            "catálogo oficial, si es facturable o final, su jerarquía y sus notas asociadas. "
            "Cuándo usarla: para confirmar un código candidato antes de registrarlo o citarlo "
            "(si aún no conoces el código, usa search_cie10, search_cie11, search_loinc_es o "
            "map_clinical_text). Sistemas admitidos: CIE10-DX, CIE10-PCS, CIE11 (WHO ICD-API v2) "
            "y LOINC (variantes es/ar/mx). Formato de entrada: código clínico exacto y nombre del "
            "sistema; no incluir datos personales de pacientes. Formato de salida: objeto JSON con "
            "code_system, version, source, retrieved_at, notice, code, normalized_code, is_valid, "
            "billable, title, parent_code, hierarchy, requires_seventh_char y notes; ante sistema "
            "o parámetro inválido devuelve un bloque estructurado 'error' (p. ej. "
            "INVALID_CODE_SYSTEM). Ejemplos: ('E11.9', 'CIE10-DX'), ('0DTJ4ZZ', 'CIE10-PCS'), "
            "('5A11', 'CIE11'), ('2345-7', 'LOINC')."
        ),
        annotations=_READ_ONLY_EXTERNAL,
    )
    async def validate_code(
        code: Annotated[
            str,
            Field(
                description=(
                    "Código clínico exacto a validar (no vacío, sin datos de pacientes). "
                    "Ejemplos: 'E11.9' (CIE10-DX), '0DTJ4ZZ' (CIE10-PCS), '5A11' (CIE11), "
                    "'2345-7' o '4548-4' (LOINC)."
                )
            ),
        ],
        system: Annotated[
            str,
            Field(
                description=(
                    "Sistema de codificación oficial (insensible a mayúsculas). Valores válidos: "
                    "'CIE10-DX' (diagnósticos), 'CIE10-PCS' (procedimientos), 'CIE11' (OMS) o "
                    "'LOINC' (laboratorio)."
                )
            ),
        ],
    ) -> dict[str, Any]:
        try:
            result = await coding_service.validate_code(code=code, system=system)
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    @mcp.tool(
        title="Buscar códigos CIE-10-ES (diagnósticos o procedimientos)",
        description=(
            "Realiza búsquedas en español (insensibles a tildes y tolerantes a variaciones "
            "léxicas) sobre el catálogo oficial local CIE-10-ES 6ª edición (Enero 2026) del "
            "Ministerio de Sanidad de España (eCIEmaps): 102,448 diagnósticos y 78,948 "
            "procedimientos. Cuándo usarla: para codificación específica bajo estándar español "
            "CIE-10-ES (para la clasificación OMS más reciente usa search_cie11; para comparar "
            "ambas en una sola llamada usa map_clinical_text). Formato de entrada: término clínico "
            "o prefijo de código sin datos de pacientes, type ('diagnostico' o 'procedimiento'), "
            "billable_only (booleano) y limit entre 1 y 50 (por defecto 10). Formato de salida: "
            "objeto JSON con code_system ('CIE10-DX' o 'CIE10-PCS'), version, source, "
            "retrieved_at, notice, query, type, billable_only, total y results[] (code, "
            "code_type, title, billable, parent_code, chapter, section, requires_seventh_char, "
            "excludes1, score, source); ante parámetros inválidos devuelve 'error'. Ejemplos: "
            "query='neumonia', type='diagnostico', billable_only=true; "
            "query='apendice', type='procedimiento'."
        ),
        annotations=_READ_ONLY_LOCAL,
    )
    async def search_cie10(
        query: Annotated[
            str,
            Field(
                description=(
                    "Texto clínico en español (sin necesidad de tildes) o prefijo de código "
                    "CIE-10-ES. No incluir datos personales de pacientes. "
                    "Ejemplos: 'neumonia', 'insuficiencia venosa', 'E11.9', 'apendice'."
                )
            ),
        ],
        type: Annotated[
            str,
            Field(
                description=(
                    "Subsistema CIE-10-ES a consultar: 'diagnostico' (CIE10-DX, por defecto) "
                    "o 'procedimiento' (CIE10-PCS)."
                )
            ),
        ] = "diagnostico",
        billable_only: Annotated[
            bool,
            Field(
                description=(
                    "Si es True, devuelve únicamente códigos finales/facturables. "
                    "Si es False (por defecto), incluye también categorías padre."
                )
            ),
        ] = False,
        limit: Annotated[
            int,
            Field(
                description=(
                    "Número máximo de resultados a devolver (entero entre 1 y 50; por defecto 10)."
                )
            ),
        ] = 10,
    ) -> dict[str, Any]:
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

    @mcp.tool(
        title="Buscar códigos CIE-11 (OMS) en español",
        description=(
            "Busca códigos oficiales de la clasificación CIE-11 MMS de la Organización Mundial "
            "de la Salud (OMS) en español (release 2026-01, licencia CC BY-ND 3.0 IGO) "
            "mediante WHO ICD-API v2 con caché persistente en PostgreSQL. Cuándo usarla: "
            "cuando necesites códigos CIE-11 actuales de la OMS para diagnósticos, síndromes "
            "o enfermedades; usa search_cie10 para CIE-10-ES (España, 6ª edición) o "
            "map_clinical_text para obtener candidatos de CIE-10-ES y CIE-11 simultáneamente. "
            "Formato de entrada: término diagnóstico, enfermedad o síndrome en español sin "
            "datos personales de pacientes (query no vacío) y limit entero entre 1 y 50 "
            "(por defecto 10). Formato de salida: objeto JSON con code_system ('CIE11'), "
            "version, source, retrieved_at, notice, query, total y results[] (cada ítem incluye "
            "code, title, uri, chapter, is_leaf, score y source); ante entrada inválida o "
            "indisponibilidad temporal de WHO ICD-API devuelve un bloque estructurado 'error' "
            "con code, message y details. Ejemplos: 'diabetes mellitus tipo 2', "
            "'hipertensión esencial', 'insuficiencia cardíaca'."
        ),
        annotations=_READ_ONLY_EXTERNAL,
    )
    async def search_cie11(
        query: Annotated[
            str,
            Field(
                description=(
                    "Término clínico, diagnóstico o síndrome en español (no vacío y sin datos "
                    "personales de pacientes). Ejemplos: 'diabetes mellitus tipo 2', "
                    "'hipertensión esencial', 'insuficiencia cardíaca'."
                )
            ),
        ],
        limit: Annotated[
            int,
            Field(
                description=(
                    "Número máximo de códigos CIE-11 a devolver (entero entre 1 y 50; "
                    "por defecto 10)."
                )
            ),
        ] = 10,
    ) -> dict[str, Any]:
        try:
            result = await coding_service.search_cie11(query=query, limit=limit)
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    @mcp.tool(
        title="Buscar pruebas de laboratorio LOINC en español",
        description=(
            "Busca pruebas de laboratorio, paneles y observaciones clínicas en el catálogo "
            "oficial local LOINC 2.83 respetando la variante lingüística regional en español: "
            "'es' (España, esES12, 67,120 términos), 'ar' (Argentina, esAR7, 38,293 términos) "
            "o 'mx' (México, esMX28, 83,231 términos). Cuándo usarla: para normalizar nombres "
            "de exámenes de laboratorio o signos clínicos a códigos LOINC estándar. Formato de "
            "entrada: nombre de la prueba o código LOINC (sin datos de pacientes), region "
            "('es', 'ar' o 'mx'; por defecto 'es') y limit entre 1 y 50 (por defecto 10). "
            "Formato de salida: objeto JSON con code_system ('LOINC-ES', 'LOINC-AR' o "
            "'LOINC-MX'), version, source, retrieved_at, notice, query, region, total y "
            "results[] (loinc_num, region, linguistic_variant, long_common_name, short_name, "
            "component, property, time_aspect, system_specimen, scale_type, method_type, "
            "loinc_class, status, score, source); ante parámetros inválidos devuelve 'error'. "
            "Ejemplos: query='glucemia', region='ar'; query='hemoglobina A1c', region='es'."
        ),
        annotations=_READ_ONLY_LOCAL,
    )
    async def search_loinc_es(
        query: Annotated[
            str,
            Field(
                description=(
                    "Nombre de la prueba de laboratorio o código LOINC exacto/parcial "
                    "(sin datos de pacientes). Ejemplos: 'glucemia', 'hemoglobina A1c', '2345-7'."
                )
            ),
        ],
        region: Annotated[
            str,
            Field(
                description=(
                    "Variante lingüística oficial LOINC 2.83 en español: 'es' (España, esES12; "
                    "por defecto), 'ar' (Argentina, esAR7) o 'mx' (México, esMX28)."
                )
            ),
        ] = "es",
        limit: Annotated[
            int,
            Field(
                description=(
                    "Número máximo de resultados a devolver (entero entre 1 y 50; por defecto 10)."
                )
            ),
        ] = 10,
    ) -> dict[str, Any]:
        try:
            result = await coding_service.search_loinc_es(
                query=query,
                region=region,
                limit=limit,
            )
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    @mcp.tool(
        title="Mapear texto clínico libre a CIE-10-ES y CIE-11",
        description=(
            "Mapea una descripción clínica libre en español (diagnóstico presunto, motivo o "
            "síntoma) a candidatos simultáneos de CIE-10-ES (diagnósticos) y CIE-11 (OMS) "
            "ordenados por puntaje de coincidencia. Cuándo usarla: cuando el usuario aporta una "
            "frase clínica y necesitas comparar candidatos en ambos sistemas en una sola llamada "
            "(para búsquedas específicas usa search_cie10 o search_cie11; para confirmar un "
            "código exacto usa validate_code). Si una fuente externa falla temporalmente, "
            "devuelve resultados parciales con el detalle en warnings. Formato de entrada: "
            "text (mínimo 2 caracteres, estrictamente sin nombres, documentos ni PII de "
            "pacientes) y limit entre 1 y 20 por sistema (por defecto 5). Formato de salida: "
            "objeto JSON con code_system ('CIE10-DX+CIE11'), version, source, retrieved_at, "
            "notice, text, cie10_candidates[], cie11_candidates[], candidates[] y warnings[]. "
            "Ejemplos: 'diabetes mellitus tipo 2 sin complicaciones', 'hipertensión arterial'."
        ),
        annotations=_READ_ONLY_EXTERNAL,
    )
    async def map_clinical_text(
        text: Annotated[
            str,
            Field(
                description=(
                    "Descripción clínica, diagnóstico presunto o síntoma en español (mínimo 2 "
                    "caracteres, sin nombres ni datos personales de pacientes). "
                    "Ejemplos: 'diabetes mellitus tipo 2', 'insuficiencia venosa crónica'."
                )
            ),
        ],
        limit: Annotated[
            int,
            Field(
                description=(
                    "Número máximo de candidatos por cada sistema (CIE-10-ES y CIE-11; "
                    "entero entre 1 y 20; por defecto 5)."
                )
            ),
        ] = 5,
    ) -> dict[str, Any]:
        try:
            result = await coding_service.map_clinical_text(text=text, limit=limit)
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    @mcp.tool(
        title="Buscar medicamentos oficiales (AEMPS CIMA)",
        description=(
            "Busca medicamentos autorizados en España consultando la API oficial pública de la "
            "Agencia Española de Medicamentos y Productos Sanitarios (AEMPS — CIMA) con caché "
            "persistente en PostgreSQL y respaldo stale-while-error ante caídas temporales. "
            "Cuándo usarla: para localizar el número de registro oficial (nregistro), código "
            "ATC, dosis, laboratorio titular, vías de administración, alertas sanitarias o "
            "enlaces oficiales antes de obtener el contenido clínico completo mediante "
            "get_ficha_tecnica_cima. Requisitos de entrada: proporciona al menos uno de "
            "'query', 'principio_activo' o 'atc' (máximo 120 caracteres cada uno, sin datos "
            "de pacientes); limit entre 1 y 25 (por defecto 10); page >= 1 (por defecto 1); "
            "comercializado booleano (por defecto True). Formato de salida: objeto JSON con "
            "code_system ('AEMPS-CIMA'), version, source, retrieved_at, notice, query, "
            "principio_activo, atc, comercializado, page, limit, total_filas, cache_hit, "
            "cache_stale, warnings y results[] (nregistro, nombre, dosis, lab_titular, "
            "vtm_nombre, forma_farmaceutica, vias_administracion, cpresc, comerc, receta, "
            "generico, conduc, triangulo, huerfano, biosimilar, psum, notas, ema, "
            "ft_segmentada, ft_pdf_url, ft_html_url, ft_fecha, prospecto_pdf_url, "
            "prospecto_html_url); ante filtros vacíos o indisponibilidad devuelve 'error'. "
            "Ejemplos: query='enalapril', principio_activo='atorvastatina', atc='C09AA'."
        ),
        annotations=_READ_ONLY_EXTERNAL,
    )
    async def search_medicamentos_cima(
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Nombre comercial o término del medicamento (opcional, máx. 120 caracteres; "
                    "p. ej. 'enalapril', 'ibuprofeno'). Requiere indicar al menos uno de "
                    "'query', 'principio_activo' o 'atc'."
                )
            ),
        ] = None,
        principio_activo: Annotated[
            str | None,
            Field(
                description=(
                    "Nombre del principio activo en español (opcional, máx. 120 caracteres; "
                    "p. ej. 'atorvastatina', 'metformina')."
                )
            ),
        ] = None,
        atc: Annotated[
            str | None,
            Field(
                description=(
                    "Código ATC alfanumérico de 1 a 7 caracteres (opcional; p. ej. 'C09AA', "
                    "'C07', 'B01A', 'C10AA')."
                )
            ),
        ] = None,
        comercializado: Annotated[
            bool,
            Field(
                description=(
                    "Si es True (por defecto), filtra solo medicamentos comercializados en "
                    "España. Si es False, incluye también autorizados no comercializados."
                )
            ),
        ] = True,
        limit: Annotated[
            int,
            Field(
                description=(
                    "Número máximo de medicamentos devueltos por página (entero entre 1 y 25; "
                    "por defecto 10)."
                )
            ),
        ] = 10,
        page: Annotated[
            int,
            Field(
                description=(
                    "Número de página en los resultados paginados de AEMPS CIMA "
                    "(entero >= 1; por defecto 1)."
                )
            ),
        ] = 1,
    ) -> dict[str, Any]:
        try:
            result = await resolved_cima_service.search(
                query=query,
                principio_activo=principio_activo,
                atc=atc,
                comercializado=comercializado,
                limit=limit,
                page=page,
            )
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    @mcp.tool(
        title="Obtener Ficha Técnica oficial AEMPS CIMA por nregistro",
        description=(
            "Obtiene la Ficha Técnica clínica oficial de un medicamento autorizado en España "
            "desde AEMPS CIMA a partir de su número de registro (nregistro), saneada a texto "
            "plano limpio sin etiquetas HTML ni scripts, junto con principios activos, códigos "
            "ATC, alertas sanitarias (psum, notas, triangulo, conduc, receta) y un resumen "
            "compacto listo para compartir. Flujo recomendado: obtén primero el nregistro "
            "mediante search_medicamentos_cima (p. ej. '73300'). Comportamiento fallback: si "
            "la ficha no está segmentada en CIMA (p. ej. medicamentos centralizados EMA), "
            "devuelve segmentada=False junto con los enlaces oficiales ft_pdf_url y ft_html_url "
            "y una advertencia en warnings. Límites: secciones opcional en CSV de hasta 12 "
            "códigos (por defecto '4.1,4.2,4.3,4.4,4.5,4.6,4.8'); cero datos de pacientes. "
            "Formato de salida: objeto JSON con code_system ('AEMPS-CIMA'), version, source, "
            "retrieved_at, notice, nregistro, nombre, dosis, principios_activos[], atcs[], "
            "alertas, segmentada, ft_pdf_url, ft_html_url, ft_fecha, secciones_solicitadas[], "
            "secciones[] (seccion, titulo, texto, subsecciones[], disponible), resumen_whatsapp, "
            "cache_hit, cache_stale y warnings[]; ante nregistro inválido o inexistente devuelve "
            "'error' (INVALID_PARAMETER o MEDICAMENTO_NOT_FOUND)."
        ),
        annotations=_READ_ONLY_EXTERNAL,
    )
    async def get_ficha_tecnica_cima(
        nregistro: Annotated[
            str,
            Field(
                description=(
                    "Número de registro oficial del medicamento en AEMPS CIMA (1-20 caracteres "
                    "alfanuméricos, '.', '_' o '-'). Ejemplo: '73300'."
                )
            ),
        ],
        secciones: Annotated[
            str | None,
            Field(
                description=(
                    "Lista opcional separada por comas de hasta 12 secciones de la Ficha Técnica "
                    "(p. ej. '4.1,4.2,4.3,4.5'). Si se omite, devuelve las secciones clínicas "
                    "principales por defecto: '4.1,4.2,4.3,4.4,4.5,4.6,4.8'."
                )
            ),
        ] = None,
    ) -> dict[str, Any]:
        try:
            result = await resolved_cima_service.get_ficha_tecnica(
                nregistro=nregistro,
                secciones=secciones,
            )
            return sanitize_output_data(result.model_dump())
        except AppError as exc:
            return _error_payload(exc)

    return mcp
