"""Repositorio asíncrono de CIE-10-ES con SQL 100% parametrizado."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.exceptions import DatabaseUnavailableError


def normalize_code_compact(code: str) -> str:
    """Normaliza un código CIE-10 en mayúsculas sin espacios ni puntos."""
    return re.sub(r"[\s.]+", "", code.strip().upper())


class Cie10Repository:
    """Acceso a la tabla cie10_codes (búsqueda exacta, FTS español y trigramas)."""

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

    async def get_by_code(self, code: str, code_type: str) -> dict[str, Any] | None:
        compact = normalize_code_compact(code)
        stmt = text(
            """
            SELECT
                code, code_compact, code_type, title, parent_code, chapter, section,
                billable, requires_seventh_char, seventh_char_notes, excludes1,
                excludes2, includes_notes, extra_notes, edition, source
            FROM public.cie10_codes
            WHERE code_type = :code_type
              AND code_compact = :code_compact
            LIMIT 1
            """
        )
        try:
            async with self._session_factory() as session:
                result = await session.execute(
                    stmt,
                    {"code_type": code_type, "code_compact": compact},
                )
                row = result.mappings().first()
                return dict(row) if row else None
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError() from exc

    async def get_hierarchy(self, code: str, code_type: str, max_depth: int = 8) -> list[str]:
        """Construye la jerarquía ascendente de códigos padre mediante CTE recursivo."""
        compact = normalize_code_compact(code)
        stmt = text(
            """
            WITH RECURSIVE ancestors AS (
                SELECT code, parent_code, 0 AS depth
                FROM public.cie10_codes
                WHERE code_type = :code_type AND code_compact = :code_compact
                UNION ALL
                SELECT c.code, c.parent_code, a.depth + 1
                FROM public.cie10_codes c
                JOIN ancestors a
                  ON c.code_type = :code_type
                 AND c.code = a.parent_code
                WHERE a.depth < :max_depth
            )
            SELECT code
            FROM ancestors
            ORDER BY depth DESC
            """
        )
        try:
            async with self._session_factory() as session:
                result = await session.execute(
                    stmt,
                    {
                        "code_type": code_type,
                        "code_compact": compact,
                        "max_depth": max_depth,
                    },
                )
                return [str(r[0]) for r in result.all()]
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
            code = str(row["code"])
            if code not in merged:
                merged[code] = row
        ordered = sorted(
            merged.values(),
            key=lambda row: (
                -float(row.get("score", 0.0)),
                0 if row.get("billable") else 1,
                str(row["code"]),
            ),
        )
        return ordered[:limit]

    async def search(
        self,
        query: str,
        *,
        code_type: str,
        billable_only: bool = False,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Búsqueda híbrida en dos fases: código/FTS y fallback trigram."""
        cleaned_query = query.strip()
        compact_query = normalize_code_compact(cleaned_query)

        phase1_stmt = text(
            """
            WITH params AS (
                SELECT
                    CAST(:raw_query AS text) AS q_raw,
                    CAST(:compact_query AS text) AS q_compact,
                    lower(public.f_unaccent(CAST(:raw_query AS text))) AS q_norm,
                    websearch_to_tsquery('public.es_unaccent', CAST(:raw_query AS text)) AS q_ts,
                    ARRAY(
                        SELECT left(t, GREATEST(3, LEAST(6, char_length(t) - 3)))
                        FROM unnest(regexp_split_to_array(
                            trim(regexp_replace(
                                lower(public.f_unaccent(CAST(:raw_query AS text))),
                                '[^a-z0-9]+', ' ', 'g')),
                            '[ ]+')) AS t
                        WHERE char_length(t) >= 4
                    ) AS q_prefixes
            ),
            branch AS (
                SELECT
                    c.code, c.code_type, c.title, c.billable, c.parent_code, c.chapter,
                    c.section, c.requires_seventh_char, c.excludes1, c.edition, c.source,
                    LEAST(
                        1.0,
                        CASE
                            WHEN c.code_compact = p.q_compact THEN 1.0
                            WHEN c.code_compact LIKE p.q_compact || '%' THEN 0.90
                            ELSE 0.0
                        END
                        + (0.60 * ts_rank_cd(c.search_tsv, p.q_ts))
                        + (0.40 * similarity(c.search_text_norm, p.q_norm))
                        + (0.50 * COALESCE((
                            SELECT count(*) FILTER (
                                WHERE c.search_text_norm ~ ('(^|[^a-z0-9])' || w.pfx)
                            )::float8 / NULLIF(count(*), 0)
                            FROM unnest(p.q_prefixes) AS w(pfx)
                        ), 0))
                    )::float8 AS score
                FROM public.cie10_codes c
                CROSS JOIN params p
                WHERE c.code_type = :code_type
                  AND c.code_compact = p.q_compact
                UNION ALL
                SELECT
                    c.code, c.code_type, c.title, c.billable, c.parent_code, c.chapter,
                    c.section, c.requires_seventh_char, c.excludes1, c.edition, c.source,
                    LEAST(
                        1.0,
                        CASE
                            WHEN c.code_compact = p.q_compact THEN 1.0
                            WHEN c.code_compact LIKE p.q_compact || '%' THEN 0.90
                            ELSE 0.0
                        END
                        + (0.60 * ts_rank_cd(c.search_tsv, p.q_ts))
                        + (0.40 * similarity(c.search_text_norm, p.q_norm))
                        + (0.50 * COALESCE((
                            SELECT count(*) FILTER (
                                WHERE c.search_text_norm ~ ('(^|[^a-z0-9])' || w.pfx)
                            )::float8 / NULLIF(count(*), 0)
                            FROM unnest(p.q_prefixes) AS w(pfx)
                        ), 0))
                    )::float8 AS score
                FROM public.cie10_codes c
                CROSS JOIN params p
                WHERE c.code_type = :code_type
                  AND char_length(p.q_compact) >= 2
                  AND c.code_compact >= p.q_compact
                  AND c.code_compact < p.q_compact || chr(1114111)
                UNION ALL
                SELECT
                    c.code, c.code_type, c.title, c.billable, c.parent_code, c.chapter,
                    c.section, c.requires_seventh_char, c.excludes1, c.edition, c.source,
                    LEAST(
                        1.0,
                        CASE
                            WHEN c.code_compact = p.q_compact THEN 1.0
                            WHEN c.code_compact LIKE p.q_compact || '%' THEN 0.90
                            ELSE 0.0
                        END
                        + (0.60 * ts_rank_cd(c.search_tsv, p.q_ts))
                        + (0.40 * similarity(c.search_text_norm, p.q_norm))
                        + (0.50 * COALESCE((
                            SELECT count(*) FILTER (
                                WHERE c.search_text_norm ~ ('(^|[^a-z0-9])' || w.pfx)
                            )::float8 / NULLIF(count(*), 0)
                            FROM unnest(p.q_prefixes) AS w(pfx)
                        ), 0))
                    )::float8 AS score
                FROM public.cie10_codes c
                CROSS JOIN params p
                WHERE c.code_type = :code_type
                  AND c.search_tsv @@ p.q_ts
            ),
            dedup AS (
                SELECT DISTINCT ON (code)
                    code, code_type, title, billable, parent_code, chapter, section,
                    requires_seventh_char, excludes1, edition, source, score
                FROM branch
                ORDER BY code ASC, score DESC
            )
            SELECT
                code, code_type, title, billable, parent_code, chapter, section,
                requires_seventh_char, excludes1, edition, source,
                ROUND(score::numeric, 4)::float8 AS score
            FROM dedup
            WHERE (:billable_only = false OR billable = true)
            ORDER BY score DESC, billable DESC, code ASC
            LIMIT :limit
            """
        )
        phase2_stmt = text(
            """
            WITH params AS (
                SELECT
                    CAST(:raw_query AS text) AS q_raw,
                    CAST(:compact_query AS text) AS q_compact,
                    lower(public.f_unaccent(CAST(:raw_query AS text))) AS q_norm,
                    websearch_to_tsquery('public.es_unaccent', CAST(:raw_query AS text)) AS q_ts,
                    ARRAY(
                        SELECT left(t, GREATEST(3, LEAST(6, char_length(t) - 3)))
                        FROM unnest(regexp_split_to_array(
                            trim(regexp_replace(
                                lower(public.f_unaccent(CAST(:raw_query AS text))),
                                '[^a-z0-9]+', ' ', 'g')),
                            '[ ]+')) AS t
                        WHERE char_length(t) >= 4
                    ) AS q_prefixes
            ),
            fuzzy AS (
                SELECT
                    c.code, c.code_type, c.title, c.billable, c.parent_code, c.chapter,
                    c.section, c.requires_seventh_char, c.excludes1, c.edition, c.source,
                    ROUND(
                        LEAST(
                            1.0,
                            CASE
                                WHEN c.code_compact = p.q_compact THEN 1.0
                                WHEN c.code_compact LIKE p.q_compact || '%' THEN 0.90
                                ELSE 0.0
                            END
                            + (0.60 * ts_rank_cd(c.search_tsv, p.q_ts))
                            + (0.40 * similarity(c.search_text_norm, p.q_norm))
                            + (0.50 * COALESCE((
                                SELECT count(*) FILTER (
                                    WHERE c.search_text_norm ~ ('(^|[^a-z0-9])' || w.pfx)
                                )::float8 / NULLIF(count(*), 0)
                                FROM unnest(p.q_prefixes) AS w(pfx)
                            ), 0))
                        )::numeric,
                        4
                    )::float8 AS score
                FROM public.cie10_codes c
                CROSS JOIN params p
                WHERE c.code_type = :code_type
                  AND c.search_text_norm % p.q_norm
                  AND p.q_norm <% c.search_text_norm
            )
            SELECT
                code, code_type, title, billable, parent_code, chapter, section,
                requires_seventh_char, excludes1, edition, source, score
            FROM fuzzy
            WHERE (:billable_only = false OR billable = true)
            ORDER BY score DESC, billable DESC, code ASC
            LIMIT :fetch_limit
            """
        )
        params = {
            "raw_query": cleaned_query,
            "compact_query": compact_query,
            "code_type": code_type,
            "billable_only": billable_only,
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
