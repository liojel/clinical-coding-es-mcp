"""Servicio de dominio para medicamentos AEMPS CIMA y Fichas Técnicas segmentadas."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Protocol

from app.clients.aemps_cima import ms_timestamp_to_iso
from app.config import Settings
from app.exceptions import AppError, InvalidParameterError
from app.schemas import (
    CimaAtcItem,
    CimaDocumentLink,
    CimaFichaTecnicaResponse,
    CimaMedicamentoDetailResponse,
    CimaMedicamentoSummary,
    CimaPresentacion,
    CimaPrincipioActivo,
    CimaSearchResponse,
    CimaSeccionContenido,
    CimaSeccionesResponse,
    CimaSeccionIndex,
    CimaSubseccionContenido,
)
from app.security import contains_hostile_input, sanitize_output_data

DEFAULT_CLINICAL_SECTIONS: tuple[str, ...] = ("4.1", "4.2", "4.3", "4.4", "4.5", "4.6", "4.8")
MAX_SECTIONS_PER_REQUEST = 12
_NREG_RE = re.compile(r"^[0-9A-Za-z._-]{1,20}$")
_SECTION_RE = re.compile(r"^[0-9]{1,2}(\.[0-9]{1,2}){0,2}$")
_ATC_RE = re.compile(r"^[A-Za-z0-9]{1,7}$")


class CimaClientProtocol(Protocol):
    async def search_medicamentos(
        self,
        *,
        query: str | None = None,
        principio_activo: str | None = None,
        atc: str | None = None,
        comercializado: bool = True,
        page: int = 1,
    ) -> tuple[dict[str, Any], bool, bool, list[str]]: ...

    async def get_medicamento(
        self, nregistro: str
    ) -> tuple[dict[str, Any] | None, bool, bool, list[str]]: ...

    async def get_ft_secciones(
        self, nregistro: str
    ) -> tuple[list[dict[str, Any]], bool, bool, list[str]]: ...

    async def get_ft_contenido(
        self, nregistro: str, seccion: str
    ) -> tuple[dict[str, Any], bool, bool, list[str]]: ...


def _extract_docs_info(raw: dict[str, Any]) -> tuple[list[CimaDocumentLink], dict[str, Any]]:
    links: list[CimaDocumentLink] = []
    ft_info: dict[str, Any] = {
        "ft_segmentada": False,
        "ft_pdf_url": None,
        "ft_html_url": None,
        "ft_fecha": None,
        "prospecto_pdf_url": None,
        "prospecto_html_url": None,
    }
    labels = {1: "ficha_tecnica", 2: "prospecto", 3: "informe_publico_evaluacion"}
    for doc in raw.get("docs") or []:
        if not isinstance(doc, dict):
            continue
        tipo = doc.get("tipo")
        fecha_iso = ms_timestamp_to_iso(doc.get("fecha"))
        links.append(
            CimaDocumentLink(
                tipo=tipo if isinstance(tipo, int) else None,
                tipo_label=labels.get(tipo) if isinstance(tipo, int) else None,
                url_pdf=doc.get("url") or None,
                url_html=doc.get("urlHtml") or None,
                segmentado=bool(doc.get("secc")),
                fecha=fecha_iso,
            )
        )
        if tipo == 1:
            ft_info["ft_segmentada"] = bool(doc.get("secc"))
            ft_info["ft_pdf_url"] = doc.get("url") or None
            ft_info["ft_html_url"] = doc.get("urlHtml") or None
            ft_info["ft_fecha"] = fecha_iso
        elif tipo == 2:
            ft_info["prospecto_pdf_url"] = doc.get("url") or None
            ft_info["prospecto_html_url"] = doc.get("urlHtml") or None
    return links, ft_info


def _map_summary(raw: dict[str, Any]) -> CimaMedicamentoSummary:
    _, ft_info = _extract_docs_info(raw)
    vtm = raw.get("vtm") if isinstance(raw.get("vtm"), dict) else {}
    forma = (
        raw.get("formaFarmaceutica") if isinstance(raw.get("formaFarmaceutica"), dict) else {}
    )
    vias = [
        str(v.get("nombre")).strip()
        for v in (raw.get("viasAdministracion") or [])
        if isinstance(v, dict) and v.get("nombre")
    ]
    return CimaMedicamentoSummary(
        nregistro=str(raw.get("nregistro") or "").strip(),
        nombre=str(raw.get("nombre") or "").strip(),
        dosis=raw.get("dosis") or None,
        lab_titular=raw.get("labtitular") or None,
        vtm_nombre=vtm.get("nombre") or None,
        forma_farmaceutica=forma.get("nombre") or None,
        vias_administracion=vias,
        cpresc=raw.get("cpresc") or None,
        comerc=raw.get("comerc"),
        receta=raw.get("receta"),
        generico=raw.get("generico"),
        conduc=raw.get("conduc"),
        triangulo=raw.get("triangulo"),
        huerfano=raw.get("huerfano"),
        biosimilar=raw.get("biosimilar"),
        psum=raw.get("psum"),
        notas=raw.get("notas"),
        ema=raw.get("ema"),
        ft_segmentada=bool(ft_info["ft_segmentada"]),
        ft_pdf_url=ft_info["ft_pdf_url"],
        ft_html_url=ft_info["ft_html_url"],
        ft_fecha=ft_info["ft_fecha"],
        prospecto_pdf_url=ft_info["prospecto_pdf_url"],
        prospecto_html_url=ft_info["prospecto_html_url"],
    )


def _map_atcs(raw: dict[str, Any]) -> list[CimaAtcItem]:
    items: list[CimaAtcItem] = []
    for entry in raw.get("atcs") or []:
        if not isinstance(entry, dict) or not entry.get("codigo"):
            continue
        nivel = entry.get("nivel")
        items.append(
            CimaAtcItem(
                codigo=str(entry["codigo"]).strip(),
                nombre=str(entry.get("nombre") or "").strip(),
                nivel=nivel if isinstance(nivel, int) else None,
            )
        )
    return items


def _map_principios(raw: dict[str, Any]) -> list[CimaPrincipioActivo]:
    items: list[CimaPrincipioActivo] = []
    for entry in raw.get("principiosActivos") or []:
        if not isinstance(entry, dict) or not entry.get("nombre"):
            continue
        items.append(
            CimaPrincipioActivo(
                id=entry.get("id") if isinstance(entry.get("id"), int) else None,
                codigo=str(entry.get("codigo") or "") or None,
                nombre=str(entry["nombre"]).strip(),
                cantidad=str(entry.get("cantidad") or "") or None,
                unidad=str(entry.get("unidad") or "") or None,
            )
        )
    return items


def _build_whatsapp_summary(
    *,
    nombre: str,
    dosis: str | None,
    atcs: list[CimaAtcItem],
    alertas: dict[str, bool],
    secciones: list[CimaSeccionContenido],
    ft_pdf_url: str | None,
) -> str:
    lines: list[str] = [f"*{nombre}*"]
    if dosis:
        lines.append(f"Dosis: {dosis}")
    if atcs:
        top_atc = atcs[-1]
        lines.append(f"ATC: {top_atc.codigo} ({top_atc.nombre})")

    active_alerts = [
        label
        for key, label in (
            ("psum", "Problema de suministro"),
            ("notas", "Nota de seguridad AEMPS"),
            ("triangulo", "Seguimiento adicional"),
            ("conduc", "Puede afectar conducción"),
        )
        if alertas.get(key)
    ]
    if active_alerts:
        lines.append("Alertas: " + " | ".join(active_alerts))

    for sec in secciones:
        if not sec.disponible or not sec.texto:
            continue
        snippet = sec.texto.replace("\n\n", "\n").strip()
        if len(snippet) > 360:
            snippet = snippet[:357].rstrip() + "..."
        lines.append(f"\n*{sec.seccion} {sec.titulo}:*\n{snippet}")

    if ft_pdf_url:
        lines.append(f"\nFicha técnica oficial (PDF): {ft_pdf_url}")
    lines.append("\nFuente oficial AEMPS CIMA — referencia clínica, sin datos de pacientes.")
    return "\n".join(lines).strip()


class CimaService:
    """Orquesta búsquedas, detalle, índice y extracción limpia de Fichas Técnicas AEMPS CIMA."""

    def __init__(self, *, cima_client: CimaClientProtocol, settings: Settings) -> None:
        self.cima_client = cima_client
        self.settings = settings

    @staticmethod
    def _validate_nregistro(nregistro: str) -> str:
        cleaned = (nregistro or "").strip()
        if not _NREG_RE.match(cleaned):
            raise InvalidParameterError(
                "El parámetro 'nregistro' contiene caracteres inválidos o longitud fuera de rango."
            )
        return cleaned

    @staticmethod
    def _validate_safe_text(value: str | None, field_name: str) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 120:
            raise InvalidParameterError(
                f"El parámetro '{field_name}' excede la longitud máxima (120)."
            )
        if contains_hostile_input(cleaned):
            raise InvalidParameterError(
                "Entrada no admitida por las directivas de seguridad de la API."
            )
        return cleaned

    @staticmethod
    def _parse_sections(secciones_csv: str | None) -> list[str]:
        if not secciones_csv or not secciones_csv.strip():
            return list(DEFAULT_CLINICAL_SECTIONS)
        parsed: list[str] = []
        seen: set[str] = set()
        for raw_part in secciones_csv.split(","):
            sec = raw_part.strip()
            if not sec:
                continue
            if not _SECTION_RE.match(sec):
                raise InvalidParameterError(
                    f"Sección de Ficha Técnica inválida: '{sec}'."
                )
            if sec not in seen:
                seen.add(sec)
                parsed.append(sec)
        if not parsed:
            return list(DEFAULT_CLINICAL_SECTIONS)
        if len(parsed) > MAX_SECTIONS_PER_REQUEST:
            raise InvalidParameterError(
                f"Máximo {MAX_SECTIONS_PER_REQUEST} secciones por consulta."
            )
        return parsed

    def _base_meta(self) -> dict[str, str]:
        return {
            "code_system": "AEMPS-CIMA",
            "version": self.settings.cima_default_version,
            "source": self.settings.cima_default_source,
            "notice": self.settings.notice,
        }

    async def search(
        self,
        *,
        query: str | None = None,
        principio_activo: str | None = None,
        atc: str | None = None,
        comercializado: bool = True,
        limit: int = 10,
        page: int = 1,
    ) -> CimaSearchResponse:
        q = self._validate_safe_text(query, "query")
        pa = self._validate_safe_text(principio_activo, "principio_activo")
        atc_clean = self._validate_safe_text(atc, "atc")
        if atc_clean is not None:
            atc_clean = atc_clean.upper()
            if not _ATC_RE.match(atc_clean):
                raise InvalidParameterError("El parámetro 'atc' debe ser alfanumérico (1-7).")

        if not q and not pa and not atc_clean:
            raise InvalidParameterError(
                "Indica al menos uno de: 'query', 'principio_activo' o 'atc'."
            )
        if limit < 1 or limit > 25:
            raise InvalidParameterError("El parámetro 'limit' debe estar entre 1 y 25.")
        if page < 1:
            raise InvalidParameterError("El parámetro 'page' debe ser >= 1.")

        data, cache_hit, cache_stale, warnings = await self.cima_client.search_medicamentos(
            query=q,
            principio_activo=pa,
            atc=atc_clean,
            comercializado=comercializado,
            page=page,
        )
        raw_results = data.get("resultados") if isinstance(data, dict) else []
        items = [_map_summary(r) for r in raw_results[:limit] if isinstance(r, dict)]
        total_filas = int(data.get("totalFilas") or len(items)) if isinstance(data, dict) else 0

        resp = CimaSearchResponse(
            **self._base_meta(),
            query=q,
            principio_activo=pa,
            atc=atc_clean,
            comercializado=comercializado,
            page=page,
            limit=limit,
            total_filas=total_filas,
            results=items,
            cache_hit=cache_hit,
            cache_stale=cache_stale,
            warnings=warnings,
        )
        return CimaSearchResponse.model_validate(sanitize_output_data(resp.model_dump()))

    async def get_detail(self, nregistro: str) -> CimaMedicamentoDetailResponse:
        nreg = self._validate_nregistro(nregistro)
        raw, cache_hit, cache_stale, warnings = await self.cima_client.get_medicamento(nreg)
        if raw is None:
            raise AppError(
                code="MEDICAMENTO_NOT_FOUND",
                message=f"No se encontró el medicamento con nregistro '{nreg}' en AEMPS CIMA.",
                status_code=404,
            )

        docs, ft_info = _extract_docs_info(raw)
        all_warnings = list(warnings)
        secciones_ft: list[CimaSeccionIndex] = []
        if ft_info["ft_segmentada"]:
            idx_raw, idx_hit, idx_stale, idx_warnings = await self.cima_client.get_ft_secciones(
                nreg
            )
            cache_hit = cache_hit and idx_hit
            cache_stale = cache_stale or idx_stale
            all_warnings.extend(idx_warnings)
            secciones_ft = [
                CimaSeccionIndex(
                    seccion=str(item.get("seccion") or "").strip(),
                    titulo=str(item.get("titulo") or "").strip(),
                    orden=item.get("orden") if isinstance(item.get("orden"), int) else None,
                )
                for item in idx_raw
                if isinstance(item, dict) and item.get("seccion")
            ]

        vtm = raw.get("vtm") if isinstance(raw.get("vtm"), dict) else {}
        forma = (
            raw.get("formaFarmaceutica") if isinstance(raw.get("formaFarmaceutica"), dict) else {}
        )
        vias = [
            str(v.get("nombre")).strip()
            for v in (raw.get("viasAdministracion") or [])
            if isinstance(v, dict) and v.get("nombre")
        ]
        excipientes = [
            str(e.get("nombre")).strip()
            for e in (raw.get("excipientes") or [])
            if isinstance(e, dict) and e.get("nombre")
        ]
        presentaciones = [
            CimaPresentacion(
                cn=str(p.get("cn") or "").strip(),
                nombre=p.get("nombre") or None,
                comerc=p.get("comerc"),
                psum=p.get("psum"),
            )
            for p in (raw.get("presentaciones") or [])
            if isinstance(p, dict) and p.get("cn")
        ]

        resp = CimaMedicamentoDetailResponse(
            **self._base_meta(),
            nregistro=str(raw.get("nregistro") or nreg).strip(),
            nombre=str(raw.get("nombre") or "").strip(),
            dosis=raw.get("dosis") or None,
            pactivos_texto=raw.get("pactivos") or None,
            lab_titular=raw.get("labtitular") or None,
            lab_comercializador=raw.get("labcomercializador") or None,
            vtm_nombre=vtm.get("nombre") or None,
            forma_farmaceutica=forma.get("nombre") or None,
            vias_administracion=vias,
            cpresc=raw.get("cpresc") or None,
            comerc=raw.get("comerc"),
            receta=raw.get("receta"),
            generico=raw.get("generico"),
            conduc=raw.get("conduc"),
            triangulo=raw.get("triangulo"),
            huerfano=raw.get("huerfano"),
            biosimilar=raw.get("biosimilar"),
            psum=raw.get("psum"),
            notas=raw.get("notas"),
            ema=raw.get("ema"),
            atcs=_map_atcs(raw),
            principios_activos=_map_principios(raw),
            excipientes=excipientes,
            presentaciones=presentaciones,
            documentos=docs,
            ft_segmentada=bool(ft_info["ft_segmentada"]),
            ft_pdf_url=ft_info["ft_pdf_url"],
            ft_html_url=ft_info["ft_html_url"],
            secciones_ft=secciones_ft,
            cache_hit=cache_hit,
            cache_stale=cache_stale,
            warnings=list(dict.fromkeys(all_warnings)),
        )
        return CimaMedicamentoDetailResponse.model_validate(
            sanitize_output_data(resp.model_dump())
        )

    async def get_secciones(self, nregistro: str) -> CimaSeccionesResponse:
        nreg = self._validate_nregistro(nregistro)
        raw, cache_hit, cache_stale, warnings = await self.cima_client.get_medicamento(nreg)
        if raw is None:
            raise AppError(
                code="MEDICAMENTO_NOT_FOUND",
                message=f"No se encontró el medicamento con nregistro '{nreg}' en AEMPS CIMA.",
                status_code=404,
            )

        _, ft_info = _extract_docs_info(raw)
        all_warnings = list(warnings)
        secciones: list[CimaSeccionIndex] = []
        if not ft_info["ft_segmentada"]:
            all_warnings.append(
                "Este medicamento no dispone de Ficha Técnica segmentada en CIMA; "
                "consulta el documento oficial PDF/HTML."
            )
        else:
            idx_raw, idx_hit, idx_stale, idx_warnings = await self.cima_client.get_ft_secciones(
                nreg
            )
            cache_hit = cache_hit and idx_hit
            cache_stale = cache_stale or idx_stale
            all_warnings.extend(idx_warnings)
            secciones = [
                CimaSeccionIndex(
                    seccion=str(item.get("seccion") or "").strip(),
                    titulo=str(item.get("titulo") or "").strip(),
                    orden=item.get("orden") if isinstance(item.get("orden"), int) else None,
                )
                for item in idx_raw
                if isinstance(item, dict) and item.get("seccion")
            ]

        resp = CimaSeccionesResponse(
            **self._base_meta(),
            nregistro=str(raw.get("nregistro") or nreg).strip(),
            nombre=str(raw.get("nombre") or "").strip(),
            segmentada=bool(ft_info["ft_segmentada"]),
            ft_pdf_url=ft_info["ft_pdf_url"],
            ft_html_url=ft_info["ft_html_url"],
            secciones=secciones,
            cache_hit=cache_hit,
            cache_stale=cache_stale,
            warnings=list(dict.fromkeys(all_warnings)),
        )
        return CimaSeccionesResponse.model_validate(sanitize_output_data(resp.model_dump()))

    async def get_ficha_tecnica(
        self,
        nregistro: str,
        secciones: str | None = None,
    ) -> CimaFichaTecnicaResponse:
        nreg = self._validate_nregistro(nregistro)
        requested = self._parse_sections(secciones)

        raw, cache_hit, cache_stale, warnings = await self.cima_client.get_medicamento(nreg)
        if raw is None:
            raise AppError(
                code="MEDICAMENTO_NOT_FOUND",
                message=f"No se encontró el medicamento con nregistro '{nreg}' en AEMPS CIMA.",
                status_code=404,
            )

        _, ft_info = _extract_docs_info(raw)
        atcs = _map_atcs(raw)
        principios = _map_principios(raw)
        alertas = {
            "psum": bool(raw.get("psum")),
            "notas": bool(raw.get("notas")),
            "triangulo": bool(raw.get("triangulo")),
            "conduc": bool(raw.get("conduc")),
            "receta": bool(raw.get("receta")),
        }
        all_warnings = list(warnings)
        nombre = str(raw.get("nombre") or "").strip()
        dosis = raw.get("dosis") or None

        if not ft_info["ft_segmentada"]:
            all_warnings.append(
                "Ficha Técnica no segmentada en CIMA (p. ej. autorización EMA); "
                "se entregan enlaces oficiales PDF/HTML."
            )
            resumen = _build_whatsapp_summary(
                nombre=nombre,
                dosis=dosis,
                atcs=atcs,
                alertas=alertas,
                secciones=[],
                ft_pdf_url=ft_info["ft_pdf_url"],
            )
            resp = CimaFichaTecnicaResponse(
                **self._base_meta(),
                nregistro=str(raw.get("nregistro") or nreg).strip(),
                nombre=nombre,
                dosis=dosis,
                principios_activos=principios,
                atcs=atcs,
                alertas=alertas,
                segmentada=False,
                ft_pdf_url=ft_info["ft_pdf_url"],
                ft_html_url=ft_info["ft_html_url"],
                ft_fecha=ft_info["ft_fecha"],
                secciones_solicitadas=requested,
                secciones=[],
                resumen_whatsapp=resumen,
                cache_hit=cache_hit,
                cache_stale=cache_stale,
                warnings=list(dict.fromkeys(all_warnings)),
            )
            return CimaFichaTecnicaResponse.model_validate(
                sanitize_output_data(resp.model_dump())
            )

        sem = asyncio.Semaphore(4)

        async def _load_one(sec_id: str) -> tuple[dict[str, Any], bool, bool, list[str]]:
            async with sem:
                return await self.cima_client.get_ft_contenido(nreg, sec_id)

        sec_results = await asyncio.gather(*(_load_one(sec) for sec in requested))
        sections_out: list[CimaSeccionContenido] = []
        all_sec_hits = True
        for payload, sec_hit, sec_stale, sec_warnings in sec_results:
            all_sec_hits = all_sec_hits and sec_hit
            cache_stale = cache_stale or sec_stale
            all_warnings.extend(sec_warnings)
            sub_items = [
                CimaSubseccionContenido(
                    seccion=str(sub.get("seccion") or ""),
                    titulo=str(sub.get("titulo") or ""),
                    texto=str(sub.get("texto") or ""),
                )
                for sub in (payload.get("subsecciones") or [])
                if isinstance(sub, dict)
            ]
            sections_out.append(
                CimaSeccionContenido(
                    seccion=str(payload.get("seccion") or ""),
                    titulo=str(payload.get("titulo") or ""),
                    texto=str(payload.get("texto") or ""),
                    subsecciones=sub_items,
                    disponible=bool(payload.get("disponible")),
                )
            )

        cache_hit = cache_hit and all_sec_hits
        resumen = _build_whatsapp_summary(
            nombre=nombre,
            dosis=dosis,
            atcs=atcs,
            alertas=alertas,
            secciones=sections_out,
            ft_pdf_url=ft_info["ft_pdf_url"],
        )
        resp = CimaFichaTecnicaResponse(
            **self._base_meta(),
            nregistro=str(raw.get("nregistro") or nreg).strip(),
            nombre=nombre,
            dosis=dosis,
            principios_activos=principios,
            atcs=atcs,
            alertas=alertas,
            segmentada=True,
            ft_pdf_url=ft_info["ft_pdf_url"],
            ft_html_url=ft_info["ft_html_url"],
            ft_fecha=ft_info["ft_fecha"],
            secciones_solicitadas=requested,
            secciones=sections_out,
            resumen_whatsapp=resumen,
            cache_hit=cache_hit,
            cache_stale=cache_stale,
            warnings=list(dict.fromkeys(all_warnings)),
        )
        return CimaFichaTecnicaResponse.model_validate(sanitize_output_data(resp.model_dump()))
