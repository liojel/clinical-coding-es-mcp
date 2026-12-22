"""Repositorio asíncrono de LOINC en español (ES/AR/MX) con SQL 100% parametrizado."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.exceptions import DatabaseUnavailableError


class LoincRepository:
    """Acceso a la tabla loinc_terms (variantes regionales es, ar, mx)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get_catalog_info(self, catalog_key: str) -> dict[str, Any] | None:
        stmt = text(
            """
            SELECT catalog_key, version, source, source_file, sha256, record_count, loaded_at
            FROM public.catalog_metadata
            WHERE catalog_key = :catalog_key
            """
        )
        try:
            async with self._session_factory() as session:
                result = await session.execute(stmt, {"catalog_key": catalog_key})
                row = result.mappings().first()
                return dict(row) if row else None
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError() from exc

    async def get_by_code(
        self,
        loinc_num: str,
        *,
        region: str | None = None,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """Obtiene un código LOINC (priorizando la región indicada o es/ar/mx)."""
        normalized = loinc_num.strip().upper()
        stmt = text(
            """
            SELECT
                loinc_num, region, linguistic_variant, long_common_name, short_name,
                component, property, time_aspect, system_specimen, scale_type,
                method_type, loinc_class, related_names, status, version, source
            FROM public.loinc_terms
            WHERE upper(loinc_num) = :loinc_num
            ORDER BY
                CASE
                    WHEN region = :preferred_region THEN 0
                    WHEN region = 'es' THEN 1
                    WHEN region = 'mx' THEN 2
                    ELSE 3
                END
            """
        )
        try:
            async with self._session_factory() as session:
                result = await session.execute(
                    stmt,
                    {"loinc_num": normalized, "preferred_region": region or "es"},
                )
                rows = [dict(row) for row in result.mappings().all()]
                if not rows:
                    return None, []
                available_regions = [str(row["region"]) for row in rows]
                return rows[0], available_regions
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError() from exc

    async def search(
        self,
        query: str,
        *,
        region: str = "es",
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Búsqueda híbrida de términos LOINC en la variante regional seleccionada."""
        cleaned_query = query.strip()
        code_query = cleaned_query.upper()

        stmt = text(
            """
            WITH params AS (
                SELECT
                    CAST(:raw_query AS text) AS q_raw,
                    CAST(:code_query AS text) AS q_code,
                    lower(public.f_unaccent(CAST(:raw_query AS text))) AS q_norm,
                    websearch_to_tsquery('public.es_unaccent', CAST(:raw_query AS text)) AS q_ts
            ),
            scored AS (
                SELECT
                    l.loinc_num,
                    l.region,
                    l.linguistic_variant,
                    l.long_common_name,
                    l.short_name,
                    l.component,
                    l.property,
                    l.time_aspect,
                    l.system_specimen,
                    l.scale_type,
                    l.method_type,
                    l.loinc_class,
                    l.status,
                    l.version,
                    l.source,
                    LEAST(
                        1.0,
                        CASE
                            WHEN upper(l.loinc_num) = p.q_code THEN 1.0
                            WHEN upper(l.loinc_num) LIKE p.q_code || '%' THEN 0.90
                            ELSE 0.0
                        END
                        + (0.60 * ts_rank_cd(l.search_tsv, p.q_ts))
                        + (0.40 * similarity(l.search_text_norm, p.q_norm))
                    )::float8 AS score
                FROM public.loinc_terms l
                CROSS JOIN params p
                WHERE l.region = :region
                  AND (
                      upper(l.loinc_num) = p.q_code
                      OR (char_length(p.q_code) >= 2 AND upper(l.loinc_num) LIKE p.q_code || '%')
                      OR l.search_tsv @@ p.q_ts
                      OR similarity(l.search_text_norm, p.q_norm) >= 0.15
                  )
            )
            SELECT
                loinc_num, region, linguistic_variant, long_common_name, short_name,
                component, property, time_aspect, system_specimen, scale_type,
                method_type, loinc_class, status, version, source,
                ROUND(score::numeric, 4)::float8 AS score
            FROM scored
            ORDER BY score DESC, loinc_num ASC
            LIMIT :limit
            """
        )
        try:
            async with self._session_factory() as session:
                result = await session.execute(
                    stmt,
                    {
                        "raw_query": cleaned_query,
                        "code_query": code_query,
                        "region": region,
                        "limit": limit,
                    },
                )
                return [dict(row) for row in result.mappings().all()]
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError() from exc
