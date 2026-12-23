"""Repositorio asíncrono de caché persistente para consultas WHO ICD-API (CIE-11)."""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.exceptions import DatabaseUnavailableError

logger = logging.getLogger("clinical_coding_es.icd11_cache")


class Icd11CacheRepository:
    """Almacena respuestas normalizadas de CIE-11 en public.icd11_cache (SQL parametrizado)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get(self, cache_key: str) -> Any | None:
        stmt = text(
            """
            SELECT payload
            FROM public.icd11_cache
            WHERE cache_key = :cache_key
              AND expires_at > now()
            LIMIT 1
            """
        )
        try:
            async with self._session_factory() as session:
                result = await session.execute(stmt, {"cache_key": cache_key})
                row = result.first()
                if not row:
                    return None
                payload = row[0]
                if isinstance(payload, str):
                    return json.loads(payload)
                return payload
        except (SQLAlchemyError, ValueError) as exc:
            logger.warning(
                "Fallo lectura de caché CIE-11 (%s); se omite caché.",
                type(exc).__name__,
            )
            return None

    async def set(
        self,
        cache_key: str,
        *,
        operation: str,
        release: str,
        lookup_value: str,
        payload: Any,
        ttl_hours: int = 168,
    ) -> None:
        stmt = text(
            """
            INSERT INTO public.icd11_cache (
                cache_key, operation, release, lookup_value, payload, created_at, expires_at
            )
            VALUES (
                :cache_key, :operation, :release, :lookup_value,
                CAST(:payload AS jsonb), now(),
                now() + make_interval(hours => :ttl_hours)
            )
            ON CONFLICT (cache_key) DO UPDATE SET
                operation = EXCLUDED.operation,
                release = EXCLUDED.release,
                lookup_value = EXCLUDED.lookup_value,
                payload = EXCLUDED.payload,
                created_at = now(),
                expires_at = EXCLUDED.expires_at
            """
        )
        try:
            async with self._session_factory() as session:
                await session.execute(
                    stmt,
                    {
                        "cache_key": cache_key,
                        "operation": operation,
                        "release": release,
                        "lookup_value": lookup_value[:250],
                        "payload": json.dumps(payload, ensure_ascii=False),
                        "ttl_hours": max(1, ttl_hours),
                    },
                )
                await session.commit()
        except SQLAlchemyError as exc:
            logger.warning(
                "Fallo escritura de caché CIE-11 (%s); se continúa sin cachear.",
                type(exc).__name__,
            )

    async def purge_expired(self) -> int:
        stmt = text("DELETE FROM public.icd11_cache WHERE expires_at <= now()")
        try:
            async with self._session_factory() as session:
                result = await session.execute(stmt)
                await session.commit()
                return int(result.rowcount or 0)
        except SQLAlchemyError:
            return 0

    async def get_stats(self) -> dict[str, Any]:
        """Devuelve estadísticas de ocupación y vigencia de public.icd11_cache."""
        sql_totals = text(
            """
            SELECT COUNT(*) AS total_rows,
                   COUNT(*) FILTER (WHERE expires_at > now()) AS valid_rows,
                   COUNT(*) FILTER (WHERE expires_at <= now()) AS expired_rows,
                   COALESCE(SUM(pg_column_size(payload)), 0) AS payload_bytes,
                   pg_total_relation_size('public.icd11_cache') AS table_bytes,
                   MIN(created_at) AS oldest_created_at,
                   MAX(created_at) AS newest_created_at
            FROM public.icd11_cache
            """
        )
        sql_by_op = text(
            """
            SELECT operation,
                   COUNT(*) AS total_rows,
                   COUNT(*) FILTER (WHERE expires_at > now()) AS valid_rows,
                   COUNT(*) FILTER (WHERE expires_at <= now()) AS expired_rows
            FROM public.icd11_cache
            GROUP BY operation
            ORDER BY total_rows DESC, operation ASC
            """
        )
        try:
            async with self._session_factory() as session:
                tot = (await session.execute(sql_totals)).mappings().one()
                ops = (await session.execute(sql_by_op)).mappings().all()
        except SQLAlchemyError as exc:
            logger.warning("Error DB al consultar stats de icd11_cache (%s).", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

        return {
            "available": True,
            "table": "public.icd11_cache",
            "total_rows": int(tot["total_rows"] or 0),
            "valid_rows": int(tot["valid_rows"] or 0),
            "expired_rows": int(tot["expired_rows"] or 0),
            "payload_bytes": int(tot["payload_bytes"] or 0),
            "table_bytes": int(tot["table_bytes"] or 0),
            "oldest_created_at": (
                tot["oldest_created_at"].isoformat()
                if tot["oldest_created_at"] is not None
                else None
            ),
            "newest_created_at": (
                tot["newest_created_at"].isoformat()
                if tot["newest_created_at"] is not None
                else None
            ),
            "by_operation": [
                {
                    "operation": r["operation"],
                    "total_rows": int(r["total_rows"] or 0),
                    "valid_rows": int(r["valid_rows"] or 0),
                    "expired_rows": int(r["expired_rows"] or 0),
                }
                for r in ops
            ],
        }
