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

    @staticmethod
    def _merge_results(
        primary: list[dict[str, Any]],
        extra: list[dict[str, Any]],
        limit: int,
    ) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        for row in [*primary, *extra]:
            code = str(row["loinc_num"])
            if code not in merged:
                merged[code] = row
        ordered = sorted(
            merged.values(),
            key=lambda row: (-float(row.get("score", 0.0)), str(row["loinc_num"])),
        )
        return ordered[:limit]

    async def search(
        self,
        query: str,
        *,
        region: str = "es",
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Búsqueda híbrida en dos fases sobre la variante regional seleccionada."""
        cleaned_query = query.strip()
        code_query = cleaned_query.upper()

        phase1_stmt = text(
            """
            WITH params AS (
                SELECT
                    CAST(:raw_query AS text) AS q_raw,
                    CAST(:code_query AS text) AS q_code,
                    lower(public.f_unaccent(CAST(:raw_query AS text))) AS q_norm,
                    websearch_to_tsquery('public.es_unaccent', CAST(:raw_query AS text)) AS q_ts
            ),
            branch AS (
                SELECT
                    l.loinc_num, l.region, l.linguistic_variant, l.long_common_name,
                    l.short_name, l.component, l.property, l.time_aspect,
                    l.system_specimen, l.scale_type, l.method_type, l.loinc_class,
                    l.status, l.version, l.source,
                    LEAST(
                        1.0,
                        CASE
                            WHEN l.loinc_num = p.q_code THEN 1.0
                            WHEN l.loinc_num LIKE p.q_code || '%' THEN 0.90
                            ELSE 0.0
                        END
                        + (0.60 * ts_rank_cd(l.search_tsv, p.q_ts))
                        + (0.40 * similarity(l.search_text_norm, p.q_norm))
                    )::float8 AS score
                FROM public.loinc_terms l
                CROSS JOIN params p
                WHERE l.region = :region
                  AND l.loinc_num = p.q_code
                UNION ALL
                SELECT
                    l.loinc_num, l.region, l.linguistic_variant, l.long_common_name,
                    l.short_name, l.component, l.property, l.time_aspect,
                    l.system_specimen, l.scale_type, l.method_type, l.loinc_class,
                    l.status, l.version, l.source,
                    LEAST(
                        1.0,
                        CASE
                            WHEN l.loinc_num = p.q_code THEN 1.0
                            WHEN l.loinc_num LIKE p.q_code || '%' THEN 0.90
                            ELSE 0.0
                        END
                        + (0.60 * ts_rank_cd(l.search_tsv, p.q_ts))
                        + (0.40 * similarity(l.search_text_norm, p.q_norm))
                    )::float8 AS score
                FROM public.loinc_terms l
                CROSS JOIN params p
                WHERE l.region = :region
                  AND char_length(p.q_code) >= 2
                  AND l.loinc_num >= p.q_code
                  AND l.loinc_num < p.q_code || chr(1114111)
                UNION ALL
                SELECT
                    l.loinc_num, l.region, l.linguistic_variant, l.long_common_name,
                    l.short_name, l.component, l.property, l.time_aspect,
                    l.system_specimen, l.scale_type, l.method_type, l.loinc_class,
                    l.status, l.version, l.source,
                    LEAST(
                        1.0,
                        CASE
                            WHEN l.loinc_num = p.q_code THEN 1.0
                            WHEN l.loinc_num LIKE p.q_code || '%' THEN 0.90
                            ELSE 0.0
                        END
                        + (0.60 * ts_rank_cd(l.search_tsv, p.q_ts))
                        + (0.40 * similarity(l.search_text_norm, p.q_norm))
                    )::float8 AS score
                FROM public.loinc_terms l
                CROSS JOIN params p
                WHERE l.region = :region
                  AND l.search_tsv @@ p.q_ts
            ),
            dedup AS (
                SELECT DISTINCT ON (loinc_num)
                    loinc_num, region, linguistic_variant, long_common_name, short_name,
                    component, property, time_aspect, system_specimen, scale_type,
                    method_type, loinc_class, status, version, source, score
                FROM branch
                ORDER BY loinc_num ASC, score DESC
            )
            SELECT
                loinc_num, region, linguistic_variant, long_common_name, short_name,
                component, property, time_aspect, system_specimen, scale_type,
                method_type, loinc_class, status, version, source,
                ROUND(score::numeric, 4)::float8 AS score
            FROM dedup
            ORDER BY score DESC, loinc_num ASC
            LIMIT :limit
            """
        )
        phase2_stmt = text(
            """
            WITH params AS (
                SELECT
                    CAST(:raw_query AS text) AS q_raw,
                    CAST(:code_query AS text) AS q_code,
                    lower(public.f_unaccent(CAST(:raw_query AS text))) AS q_norm,
                    websearch_to_tsquery('public.es_unaccent', CAST(:raw_query AS text)) AS q_ts
            )
            SELECT
                l.loinc_num, l.region, l.linguistic_variant, l.long_common_name,
                l.short_name, l.component, l.property, l.time_aspect,
                l.system_specimen, l.scale_type, l.method_type, l.loinc_class,
                l.status, l.version, l.source,
                ROUND(
                    LEAST(
                        1.0,
                        CASE
                            WHEN l.loinc_num = p.q_code THEN 1.0
                            WHEN l.loinc_num LIKE p.q_code || '%' THEN 0.90
                            ELSE 0.0
                        END
                        + (0.60 * ts_rank_cd(l.search_tsv, p.q_ts))
                        + (0.40 * similarity(l.search_text_norm, p.q_norm))
                    )::numeric,
                    4
                )::float8 AS score
            FROM public.loinc_terms l
            CROSS JOIN params p
            WHERE l.region = :region
              AND l.search_text_norm % p.q_norm
              AND p.q_norm <% l.search_text_norm
            ORDER BY score DESC, l.loinc_num ASC
            LIMIT :fetch_limit
            """
        )
        params = {
            "raw_query": cleaned_query,
            "code_query": code_query,
            "region": region,
            "limit": limit,
        }
        try:
            async with self._session_factory() as session:
                result = await session.execute(phase1_stmt, params)
                rows = [dict(row) for row in result.mappings().all()]
                if len(rows) < limit:
                    await session.execute(text("SET LOCAL pg_trgm.similarity_threshold = 0.15"))
                    await session.execute(
                        text("SET LOCAL pg_trgm.word_similarity_threshold = 0.45")
                    )
                    fallback = await session.execute(
                        phase2_stmt,
                        {**params, "fetch_limit": limit + len(rows)},
                    )
                    rows = self._merge_results(
                        rows,
                        [dict(row) for row in fallback.mappings().all()],
                        limit,
                    )
                return rows
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError() from exc
