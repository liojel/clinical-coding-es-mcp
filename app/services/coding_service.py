"""Servicio de dominio que implementa las 5 operaciones del MVP 1."""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

from app.config import Settings
from app.exceptions import (
    AppError,
    InvalidCodeSystemError,
    InvalidParameterError,
)
from app.repositories.cie10_repo import normalize_code_compact
from app.schemas import (
    Cie10Item,
    Cie10SearchResponse,
    Cie11Item,
    Cie11SearchResponse,
    ClinicalMappingCandidate,
    LoincItem,
    LoincSearchResponse,
    MapClinicalTextResponse,
    ValidateCodeResponse,
)
from app.security import contains_hostile_input, sanitize_output_data

SUPPORTED_SYSTEMS = {"CIE10-DX", "CIE10-PCS", "CIE11", "LOINC"}
SUPPORTED_CIE10_TYPES = {"diagnostico", "procedimiento"}
SUPPORTED_LOINC_REGIONS = {"es", "ar", "mx"}


class Cie10RepoProtocol(Protocol):
    async def get_catalog_info(self, catalog_key: str) -> dict[str, Any] | None: ...
    async def get_by_code(self, code: str, code_type: str) -> dict[str, Any] | None: ...
    async def get_hierarchy(self, code: str, code_type: str, max_depth: int = 8) -> list[str]: ...
    async def search(
        self, query: str, *, code_type: str, billable_only: bool = False, limit: int = 10
    ) -> list[dict[str, Any]]: ...


class LoincRepoProtocol(Protocol):
    async def get_catalog_info(self, catalog_key: str) -> dict[str, Any] | None: ...
    async def get_by_code(
        self, loinc_num: str, *, region: str | None = None
    ) -> tuple[dict[str, Any] | None, list[str]]: ...
    async def search(
        self, query: str, *, region: str = "es", limit: int = 10
    ) -> list[dict[str, Any]]: ...


class WhoIcd11ClientProtocol(Protocol):
    release: str
    source: str

    async def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]: ...
    async def validate_code(self, code: str) -> dict[str, Any]: ...


class CodingService:
    """Orquesta validaciones, búsquedas híbridas y mapeo clínico determinista."""

    def __init__(
        self,
        *,
        cie10_repo: Cie10RepoProtocol,
        loinc_repo: LoincRepoProtocol,
        who_client: WhoIcd11ClientProtocol,
        settings: Settings,
    ) -> None:
        self.cie10_repo = cie10_repo
        self.loinc_repo = loinc_repo
        self.who_client = who_client
        self.settings = settings

    @staticmethod
    def _validate_limit(limit: int, max_limit: int = 50) -> int:
        if limit < 1 or limit > max_limit:
            raise InvalidParameterError(f"El parámetro 'limit' debe estar entre 1 y {max_limit}.")
        return limit

    @staticmethod
    def _validate_input_text(value: str, field_name: str) -> str:
        cleaned = (value or "").strip()
        if len(cleaned) < 1:
            raise InvalidParameterError(f"El parámetro '{field_name}' no puede estar vacío.")
        if contains_hostile_input(cleaned):
            raise InvalidParameterError(
                "Entrada no admitida por las directivas de seguridad de la API."
            )
        return cleaned

    async def validate_code(self, code: str, system: str) -> ValidateCodeResponse:
        cleaned_code = self._validate_input_text(code, "code")
        norm_system = (system or "").strip().upper()
        if norm_system not in SUPPORTED_SYSTEMS:
            raise InvalidCodeSystemError(system)

        if norm_system in {"CIE10-DX", "CIE10-PCS"}:
            code_type = "diagnostico" if norm_system == "CIE10-DX" else "procedimiento"
            record = await self.cie10_repo.get_by_code(cleaned_code, code_type)
            if not record:
                meta = await self.cie10_repo.get_catalog_info(norm_system)
                return ValidateCodeResponse(
                    code_system=norm_system,
                    version=meta["version"] if meta else self.settings.cie10_default_edition,
                    source=meta["source"] if meta else self.settings.cie10_default_source,
                    notice=self.settings.notice,
                    code=cleaned_code,
                    normalized_code=normalize_code_compact(cleaned_code),
                    is_valid=False,
                )

            hierarchy = await self.cie10_repo.get_hierarchy(record["code"], code_type)
            return ValidateCodeResponse(
                code_system=norm_system,
                version=record.get("edition") or self.settings.cie10_default_edition,
                source=record.get("source") or self.settings.cie10_default_source,
                notice=self.settings.notice,
                code=cleaned_code,
                normalized_code=str(record["code"]),
                is_valid=True,
                billable=bool(record["billable"]),
                title=str(record["title"]),
                parent_code=record.get("parent_code"),
                hierarchy=hierarchy or [str(record["code"])],
                requires_seventh_char=bool(record.get("requires_seventh_char", False)),
                notes=sanitize_output_data(
                    {
                        "chapter": record.get("chapter"),
                        "section": record.get("section"),
                        "seventh_char_notes": record.get("seventh_char_notes") or {},
                        "excludes1": record.get("excludes1") or [],
                        "excludes2": record.get("excludes2") or [],
                        "includes": record.get("includes_notes") or [],
                    }
                ),
            )

        if norm_system == "CIE11":
            result = sanitize_output_data(await self.who_client.validate_code(cleaned_code))
            return ValidateCodeResponse(
                code_system="CIE11",
                version=f"ICD-11 MMS {self.who_client.release}",
                source=self.who_client.source,
                notice=self.settings.notice,
                code=cleaned_code,
                normalized_code=result["normalized_code"],
                is_valid=bool(result["is_valid"]),
                billable=result.get("billable"),
                title=result.get("title"),
                parent_code=result.get("parent_code"),
                hierarchy=result.get("hierarchy") or [],
                requires_seventh_char=None,
                notes=result.get("notes") or {},
            )

        record, regions = await self.loinc_repo.get_by_code(cleaned_code)
        if not record:
            meta = await self.loinc_repo.get_catalog_info("LOINC-es")
            return ValidateCodeResponse(
                code_system="LOINC",
                version=meta["version"] if meta else self.settings.loinc_default_version,
                source=meta["source"] if meta else self.settings.loinc_default_source,
                notice=self.settings.notice,
                code=cleaned_code,
                normalized_code=cleaned_code.upper(),
                is_valid=False,
            )

        return ValidateCodeResponse(
            code_system="LOINC",
            version=str(record.get("version") or self.settings.loinc_default_version),
            source=str(record.get("source") or self.settings.loinc_default_source),
            notice=self.settings.notice,
            code=cleaned_code,
            normalized_code=str(record["loinc_num"]),
            is_valid=True,
            billable=True,
            title=str(record["long_common_name"]),
            parent_code=record.get("loinc_class"),
            hierarchy=[c for c in (record.get("loinc_class"), record["loinc_num"]) if c],
            requires_seventh_char=False,
            notes=sanitize_output_data(
                {
                    "region": record.get("region"),
                    "available_regions": regions,
                    "linguistic_variant": record.get("linguistic_variant"),
                    "short_name": record.get("short_name"),
                    "component": record.get("component"),
                    "property": record.get("property"),
                    "time_aspect": record.get("time_aspect"),
                    "system_specimen": record.get("system_specimen"),
                    "scale_type": record.get("scale_type"),
                    "method_type": record.get("method_type"),
                    "status": record.get("status"),
                }
            ),
        )

    async def search_cie10(
        self,
        query: str,
        type: str = "diagnostico",
        billable_only: bool = False,
        limit: int = 10,
    ) -> Cie10SearchResponse:
        cleaned_query = self._validate_input_text(query, "query")
        norm_type = (type or "").strip().lower()
        if norm_type not in SUPPORTED_CIE10_TYPES:
            raise InvalidParameterError(
                "El parámetro 'type' debe ser 'diagnostico' o 'procedimiento'."
            )
        safe_limit = self._validate_limit(limit, max_limit=50)
        code_system = "CIE10-DX" if norm_type == "diagnostico" else "CIE10-PCS"

        rows = await self.cie10_repo.search(
            cleaned_query,
            code_type=norm_type,
            billable_only=billable_only,
            limit=safe_limit,
        )
        items = [
            Cie10Item(
                code=str(r["code"]),
                code_type=norm_type,  # type: ignore[arg-type]
                title=str(r["title"]),
                billable=bool(r["billable"]),
                parent_code=r.get("parent_code"),
                chapter=r.get("chapter"),
                section=r.get("section"),
                requires_seventh_char=bool(r.get("requires_seventh_char", False)),
                excludes1=list(r.get("excludes1") or []),
                score=float(r.get("score", 0.0)),
                source=str(r.get("source") or self.settings.cie10_default_source),
            )
            for r in rows
        ]
        meta = await self.cie10_repo.get_catalog_info(code_system)
        version = (
            str(rows[0].get("edition"))
            if rows and rows[0].get("edition")
            else (meta["version"] if meta else self.settings.cie10_default_edition)
        )
        source = (
            str(rows[0].get("source"))
            if rows and rows[0].get("source")
            else (meta["source"] if meta else self.settings.cie10_default_source)
        )
        return Cie10SearchResponse(
            code_system=code_system,
            version=version,
            source=source,
            notice=self.settings.notice,
            query=cleaned_query,
            type=norm_type,  # type: ignore[arg-type]
            billable_only=billable_only,
            total=len(items),
            results=items,
        )

    async def search_cie11(self, query: str, limit: int = 10) -> Cie11SearchResponse:
        cleaned_query = self._validate_input_text(query, "query")
        safe_limit = self._validate_limit(limit, max_limit=50)
        raw_rows = await self.who_client.search(cleaned_query, limit=safe_limit)
        rows = sanitize_output_data(raw_rows)
        items = [
            Cie11Item(
                code=str(r.get("code") or ""),
                title=str(r.get("title") or ""),
                uri=r.get("uri"),
                chapter=r.get("chapter"),
                is_leaf=r.get("is_leaf"),
                score=float(r.get("score", 0.0)),
                source=str(r.get("source") or self.who_client.source),
            )
            for r in rows
        ]
        return Cie11SearchResponse(
            code_system="CIE11",
            version=f"ICD-11 MMS {self.who_client.release}",
            source=self.who_client.source,
            notice=self.settings.notice,
            query=cleaned_query,
            total=len(items),
            results=items,
        )

    async def search_loinc_es(
        self,
        query: str,
        region: str = "es",
        limit: int = 10,
    ) -> LoincSearchResponse:
        cleaned_query = self._validate_input_text(query, "query")
        norm_region = (region or "").strip().lower()
        if norm_region not in SUPPORTED_LOINC_REGIONS:
            raise InvalidParameterError(
                "El parámetro 'region' debe ser 'es', 'ar' o 'mx'."
            )
        safe_limit = self._validate_limit(limit, max_limit=50)
        rows = await self.loinc_repo.search(cleaned_query, region=norm_region, limit=safe_limit)
        items = [
            LoincItem(
                loinc_num=str(r["loinc_num"]),
                region=norm_region,  # type: ignore[arg-type]
                linguistic_variant=str(r["linguistic_variant"]),
                long_common_name=str(r["long_common_name"]),
                short_name=r.get("short_name"),
                component=r.get("component"),
                property=r.get("property"),
                time_aspect=r.get("time_aspect"),
                system_specimen=r.get("system_specimen"),
                scale_type=r.get("scale_type"),
                method_type=r.get("method_type"),
                loinc_class=r.get("loinc_class"),
                status=r.get("status"),
                score=float(r.get("score", 0.0)),
                source=str(r.get("source") or self.settings.loinc_default_source),
            )
            for r in rows
        ]
        meta = await self.loinc_repo.get_catalog_info(f"LOINC-{norm_region}")
        version = (
            str(rows[0].get("version"))
            if rows and rows[0].get("version")
            else (meta["version"] if meta else self.settings.loinc_default_version)
        )
        source = (
            str(rows[0].get("source"))
            if rows and rows[0].get("source")
            else (meta["source"] if meta else self.settings.loinc_default_source)
        )
        return LoincSearchResponse(
            code_system=f"LOINC-{norm_region.upper()}",
            version=version,
            source=source,
            notice=self.settings.notice,
            query=cleaned_query,
            region=norm_region,  # type: ignore[arg-type]
            total=len(items),
            results=items,
        )

    async def map_clinical_text(self, text: str, limit: int = 5) -> MapClinicalTextResponse:
        cleaned_text = self._validate_input_text(text, "text")
        if len(cleaned_text) < 2:
            raise InvalidParameterError(
                "El parámetro 'text' debe tener al menos 2 caracteres."
            )
        safe_limit = self._validate_limit(limit, max_limit=20)

        cie10_outcome, cie11_outcome = await asyncio.gather(
            self.search_cie10(
                cleaned_text,
                type="diagnostico",
                billable_only=False,
                limit=safe_limit,
            ),
            self.search_cie11(cleaned_text, limit=safe_limit),
            return_exceptions=True,
        )

        warnings: list[str] = []
        cie10_candidates: list[ClinicalMappingCandidate] = []
        cie11_candidates: list[ClinicalMappingCandidate] = []

        if isinstance(cie10_outcome, Exception):
            if isinstance(cie10_outcome, AppError):
                warnings.append(f"CIE-10-ES no disponible: {cie10_outcome.message}")
            else:
                warnings.append("CIE-10-ES temporalmente no disponible.")
        else:
            cie10_candidates = [
                ClinicalMappingCandidate(
                    code_system="CIE10-DX",
                    code=item.code,
                    title=item.title,
                    billable=item.billable,
                    score=item.score,
                    source=item.source,
                )
                for item in cie10_outcome.results
            ]

        if isinstance(cie11_outcome, Exception):
            if isinstance(cie11_outcome, AppError):
                warnings.append(f"CIE-11 no disponible: {cie11_outcome.message}")
            else:
                warnings.append("CIE-11 temporalmente no disponible.")
        else:
            cie11_candidates = [
                ClinicalMappingCandidate(
                    code_system="CIE11",
                    code=item.code,
                    title=item.title,
                    billable=item.is_leaf,
                    score=item.score,
                    source=item.source,
                )
                for item in cie11_outcome.results
            ]

        combined = sorted(
            [*cie10_candidates, *cie11_candidates],
            key=lambda item: item.score,
            reverse=True,
        )
        return MapClinicalTextResponse(
            code_system="CIE10-DX+CIE11",
            version=(
                f"{self.settings.cie10_default_edition} | "
                f"ICD-11 MMS {self.who_client.release}"
            ),
            source=f"{self.settings.cie10_default_source} | {self.who_client.source}",
            notice=self.settings.notice,
            text=cleaned_text,
            cie10_candidates=cie10_candidates,
            cie11_candidates=cie11_candidates,
            candidates=combined,
            warnings=warnings,
        )
