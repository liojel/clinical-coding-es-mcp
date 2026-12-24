"""Cliente HTTP asíncrono para AEMPS CIMA con caché PG, saneamiento HTML y stale-while-error."""

from __future__ import annotations

import html
import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any, Protocol

import httpx

from app.exceptions import UpstreamUnavailableError

logger = logging.getLogger("clinical_coding_es.aemps_cima")

_SKIP_TAGS = frozenset({"script", "style", "noscript", "iframe", "object", "svg"})
_BLOCK_TAGS = frozenset(
    {"p", "div", "section", "article", "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}
)
_CELL_TAGS = frozenset({"td", "th"})
_MULTI_SPACE_RE = re.compile(r"[ \t\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")


class CimaCacheProtocol(Protocol):
    async def get_with_stale(self, cache_key: str) -> dict[str, Any] | None: ...

    async def set(
        self,
        cache_key: str,
        *,
        operation: str,
        lookup_value: str,
        payload: Any,
        ttl_hours: int = 24,
        source_updated_at: datetime | None = None,
    ) -> None: ...


def _normalize_lookup(value: str | None) -> str:
    if not value:
        return ""
    norm = unicodedata.normalize("NFKD", value.strip().lower())
    norm = "".join(ch for ch in norm if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", norm).strip()


def ms_timestamp_to_dt(value: Any) -> datetime | None:
    """Convierte marcas de tiempo epoch en milisegundos de CIMA a datetime UTC."""
    if isinstance(value, (int, float)) and value > 0:
        try:
            return datetime.fromtimestamp(value / 1000.0, tz=UTC)
        except (OSError, OverflowError, ValueError):
            return None
    return None


def ms_timestamp_to_iso(value: Any) -> str | None:
    dt = ms_timestamp_to_dt(value)
    return dt.isoformat().replace("+00:00", "Z") if dt is not None else None


class _CleanTextHTMLParser(HTMLParser):
    """Convierte HTML de Fichas Técnicas AEMPS a texto plano legible usando stdlib."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._parts: list[str] = []
        self._skip_depth = 0
        self._in_row_cells = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "br":
            self._parts.append("\n")
        elif t == "li":
            self._ensure_newline()
            self._parts.append("• ")
        elif t == "tr":
            self._in_row_cells = 0
            self._ensure_newline()
        elif t in _CELL_TAGS:
            if self._in_row_cells > 0:
                self._parts.append(" | ")
            self._in_row_cells += 1
        elif t in _BLOCK_TAGS:
            self._ensure_newline()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t in _BLOCK_TAGS or t == "li":
            self._ensure_newline()
        elif t == "tr":
            self._in_row_cells = 0

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        self._parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._skip_depth > 0:
            return
        self._parts.append(html.unescape(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        if self._skip_depth > 0:
            return
        self._parts.append(html.unescape(f"&#{name};"))

    def _ensure_newline(self) -> None:
        if self._parts and not self._parts[-1].endswith("\n"):
            self._parts.append("\n")

    def get_text(self) -> str:
        raw = "".join(self._parts)
        raw = html.unescape(raw)
        raw = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
        lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in raw.split("\n")]
        cleaned = "\n".join(lines)
        cleaned = _MULTI_NL_RE.sub("\n\n", cleaned)
        return cleaned.strip()


def html_to_clean_text(raw_html: str | None) -> str:
    """Sanea HTML de CIMA a texto plano limpio (cero etiquetas, entidades decodificadas)."""
    if not raw_html:
        return ""
    parser = _CleanTextHTMLParser()
    parser.feed(raw_html)
    parser.close()
    return parser.get_text()


def _parse_ft_content_payload(requested_section: str, raw_data: Any) -> dict[str, Any]:
    """Normaliza /docSegmentado/contenido/1 (soporta dict o lista con subsecciones)."""
    items: list[dict[str, Any]]
    if isinstance(raw_data, dict):
        items = [raw_data]
    elif isinstance(raw_data, list):
        items = [entry for entry in raw_data if isinstance(entry, dict)]
    else:
        items = []

    if not items:
        return {
            "seccion": requested_section,
            "titulo": f"Sección {requested_section}",
            "texto": "",
            "subsecciones": [],
            "disponible": False,
        }

    root_item = next(
        (it for it in items if str(it.get("seccion", "")).strip() == requested_section),
        items[0],
    )
    root_title = str(root_item.get("titulo") or f"Sección {requested_section}").strip()
    root_text = html_to_clean_text(root_item.get("contenido"))

    subsecciones: list[dict[str, str]] = []
    combined_blocks: list[str] = []
    if root_text:
        combined_blocks.append(root_text)

    for item in items:
        sec_id = str(item.get("seccion") or "").strip()
        if item is root_item and len(items) == 1:
            continue
        if item is root_item:
            continue
        sub_title = str(item.get("titulo") or sec_id).strip()
        sub_text = html_to_clean_text(item.get("contenido"))
        if not sub_text:
            continue
        subsecciones.append(
            {
                "seccion": sec_id,
                "titulo": sub_title,
                "texto": sub_text,
            }
        )
        combined_blocks.append(f"{sec_id} {sub_title}\n{sub_text}")

    full_text = "\n\n".join(block for block in combined_blocks if block).strip()
    return {
        "seccion": requested_section,
        "titulo": root_title,
        "texto": full_text,
        "subsecciones": subsecciones,
        "disponible": bool(full_text),
    }


def _extract_ft_updated_dt(med_payload: dict[str, Any] | None) -> datetime | None:
    if not isinstance(med_payload, dict):
        return None
    for doc in med_payload.get("docs") or []:
        if isinstance(doc, dict) and doc.get("tipo") == 1:
            return ms_timestamp_to_dt(doc.get("fecha"))
    return None


class AempsCimaClient:
    """Cliente REST para https://cima.aemps.es/cima/rest/ con caché PG y resiliencia."""

    def __init__(
        self,
        *,
        base_url: str = "https://cima.aemps.es/cima/rest",
        timeout_seconds: float = 10.0,
        cache_repo: CimaCacheProtocol | None = None,
        ttl_search_hours: int = 24,
        ttl_detail_hours: int = 72,
        ttl_ft_hours: int = 168,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.cache_repo = cache_repo
        self.ttl_search_hours = max(1, int(ttl_search_hours))
        self.ttl_detail_hours = max(1, int(ttl_detail_hours))
        self.ttl_ft_hours = max(1, int(ttl_ft_hours))
        self._external_client = http_client is not None
        self._client = http_client or httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_seconds),
            headers={
                "Accept": "application/json",
                "User-Agent": "Komodo-ClinicalCodingES/0.3 (+https://salud.komodohosting.cloud)",
            },
        )

    async def aclose(self) -> None:
        """Cierra el cliente HTTP si fue instanciado internamente."""
        if not self._external_client:
            await self._client.aclose()

    async def _fetch_with_cache(
        self,
        *,
        cache_key: str,
        operation: str,
        lookup_value: str,
        ttl_hours: int,
        fetch_fn: Callable[[], Awaitable[tuple[Any, datetime | None]]],
    ) -> tuple[Any, bool, bool, list[str]]:
        stale_entry: dict[str, Any] | None = None
        if self.cache_repo is not None:
            entry = await self.cache_repo.get_with_stale(cache_key)
            if entry is not None:
                if not entry.get("is_stale"):
                    return entry["payload"], True, False, []
                stale_entry = entry

        try:
            payload, source_updated_at = await fetch_fn()
        except (httpx.HTTPError, ValueError, RuntimeError) as exc:
            logger.warning("Fallo al consultar AEMPS CIMA (%s: %s).", operation, type(exc).__name__)
            if stale_entry is not None:
                return (
                    stale_entry["payload"],
                    True,
                    True,
                    ["AEMPS CIMA no disponible temporalmente; se entrega copia en caché."],
                )
            raise UpstreamUnavailableError(
                service="aemps-cima",
                message="AEMPS CIMA no disponible temporalmente. Reintenta en unos segundos.",
            ) from exc

        if payload is not None and self.cache_repo is not None:
            await self.cache_repo.set(
                cache_key,
                operation=operation,
                lookup_value=lookup_value,
                payload=payload,
                ttl_hours=ttl_hours,
                source_updated_at=source_updated_at,
            )
        return payload, False, False, []

    async def _get_json(self, path: str, params: dict[str, Any]) -> Any | None:
        resp = await self._client.get(path, params=params)
        if resp.status_code in (204, 404):
            return None
        resp.raise_for_status()
        if not resp.content or not resp.content.strip():
            return None
        return resp.json()

    async def search_medicamentos(
        self,
        *,
        query: str | None = None,
        principio_activo: str | None = None,
        atc: str | None = None,
        comercializado: bool = True,
        page: int = 1,
    ) -> tuple[dict[str, Any], bool, bool, list[str]]:
        """Busca medicamentos en GET /medicamentos y cachea por página/filtros."""
        q_norm = _normalize_lookup(query)
        pa_norm = _normalize_lookup(principio_activo)
        atc_norm = (atc or "").strip().upper()
        comerc_flag = 1 if comercializado else 0
        cache_key = f"search:{q_norm}:pa={pa_norm}:atc={atc_norm}:c={comerc_flag}:p={page}"
        lookup_value = q_norm or pa_norm or atc_norm

        params: dict[str, Any] = {"pagina": page}
        if query and query.strip():
            params["nombre"] = query.strip()
        if principio_activo and principio_activo.strip():
            params["practiv1"] = principio_activo.strip()
        if atc_norm:
            params["atc"] = atc_norm
        if comercializado:
            params["comerc"] = 1

        async def _fetch() -> tuple[dict[str, Any], datetime | None]:
            data = await self._get_json("/medicamentos", params=params)
            if not isinstance(data, dict):
                return {"totalFilas": 0, "pagina": page, "resultados": []}, None
            resultados = data.get("resultados")
            if not isinstance(resultados, list):
                resultados = []
            total = int(data.get("totalFilas") or len(resultados))
            return (
                {
                    "totalFilas": total,
                    "pagina": int(data.get("pagina") or page),
                    "resultados": resultados,
                },
                None,
            )

        return await self._fetch_with_cache(
            cache_key=cache_key,
            operation="search",
            lookup_value=lookup_value,
            ttl_hours=self.ttl_search_hours,
            fetch_fn=_fetch,
        )

    async def get_medicamento(
        self,
        nregistro: str,
    ) -> tuple[dict[str, Any] | None, bool, bool, list[str]]:
        """Consulta el detalle de un medicamento en GET /medicamento?nregistro=..."""
        nreg = nregistro.strip()
        cache_key = f"detail:{nreg}"

        async def _fetch() -> tuple[dict[str, Any] | None, datetime | None]:
            data = await self._get_json("/medicamento", params={"nregistro": nreg})
            if not isinstance(data, dict) or not data.get("nregistro"):
                return None, None
            return data, _extract_ft_updated_dt(data)

        return await self._fetch_with_cache(
            cache_key=cache_key,
            operation="detail",
            lookup_value=nreg,
            ttl_hours=self.ttl_detail_hours,
            fetch_fn=_fetch,
        )

    async def get_ft_secciones(
        self,
        nregistro: str,
    ) -> tuple[list[dict[str, Any]], bool, bool, list[str]]:
        """Obtiene el índice de secciones de la Ficha Técnica (tipoDoc=1)."""
        nreg = nregistro.strip()
        cache_key = f"ft_idx:{nreg}"

        async def _fetch() -> tuple[list[dict[str, Any]], datetime | None]:
            data = await self._get_json("/docSegmentado/secciones/1", params={"nregistro": nreg})
            if not isinstance(data, list):
                return [], None
            return [item for item in data if isinstance(item, dict)], None

        return await self._fetch_with_cache(
            cache_key=cache_key,
            operation="ft_sections",
            lookup_value=nreg,
            ttl_hours=self.ttl_ft_hours,
            fetch_fn=_fetch,
        )

    async def get_ft_contenido(
        self,
        nregistro: str,
        seccion: str,
    ) -> tuple[dict[str, Any], bool, bool, list[str]]:
        """Obtiene y sanea una sección de la Ficha Técnica (tipoDoc=1)."""
        nreg = nregistro.strip()
        sec = seccion.strip()
        cache_key = f"ft_sec:{nreg}:{sec}"

        async def _fetch() -> tuple[dict[str, Any], datetime | None]:
            data = await self._get_json(
                "/docSegmentado/contenido/1",
                params={"nregistro": nreg, "seccion": sec},
            )
            parsed = _parse_ft_content_payload(sec, data)
            return parsed, None

        return await self._fetch_with_cache(
            cache_key=cache_key,
            operation="ft_content",
            lookup_value=f"{nreg}:{sec}",
            ttl_hours=self.ttl_ft_hours,
            fetch_fn=_fetch,
        )
