"""Repositorio asíncrono de caché persistente para respuestas de AEMPS CIMA."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.exceptions import DatabaseUnavailableError

logger = logging.getLogger("clinical_coding_es.cima_cache")


class CimaCacheRepository:
    """Almacena respuestas de AEMPS CIMA en public.cima_cache (SQL 100% parametrizado)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get_with_stale(self, cache_key: str) -> dict[str, Any] | None:
        """Recupera una entrada aunque esté expirada para soportar stale-while-error."""
        stmt = text(
            """
            SELECT payload,
                   (expires_at <= now()) AS is_stale,
                   source_updated_at
            FROM public.cima_cache
            WHERE cache_key = CAST(:cache_key AS text)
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
                    payload = json.loads(payload)
                source_updated = row[2]
                return {
                    "payload": payload,
                    "is_stale": bool(row[1]),
                    "source_updated_at": (
                        source_updated.isoformat() if isinstance(source_updated, datetime) else None
                    ),
                }
        except (SQLAlchemyError, ValueError) as exc:
            logger.warning(
                "Fallo lectura de caché CIMA (%s); se omite caché.",
                type(exc).__name__,
            )
            return None

    async def set(
        self,
        cache_key: str,
        *,
        operation: str,
        lookup_value: str,
        payload: Any,
        ttl_hours: int = 24,
        source_updated_at: datetime | None = None,
    ) -> None:
        """Inserta o actualiza una entrada en public.cima_cache."""
        stmt = text(
            """
            INSERT INTO public.cima_cache (
                cache_key, operation, lookup_value, payload,
                source_updated_at, created_at, expires_at
            )
            VALUES (
                CAST(:cache_key AS text),
                CAST(:operation AS text),
                CAST(:lookup_value AS text),
                CAST(:payload AS jsonb),
                :source_updated_at,
                now(),
                now() + make_interval(hours => :ttl_hours)
            )
            ON CONFLICT (cache_key) DO UPDATE SET
                operation = EXCLUDED.operation,
                lookup_value = EXCLUDED.lookup_value,
                payload = EXCLUDED.payload,
                source_updated_at = EXCLUDED.source_updated_at,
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
                        "lookup_value": lookup_value[:250],
                        "payload": json.dumps(payload, ensure_ascii=False),
                        "source_updated_at": source_updated_at,
                        "ttl_hours": max(1, int(ttl_hours)),
                    },
                )
                await session.commit()
        except SQLAlchemyError as exc:
            logger.warning(
                "Fallo escritura de caché CIMA (%s); se continúa sin cachear.",
                type(exc).__name__,
            )

    async def purge_expired(self, older_than_days: int = 30) -> int:
        """Elimina entradas expiradas hace más de N días para proteger disco y RAM."""
        stmt = text(
            """
            DELETE FROM public.cima_cache
            WHERE expires_at <= now() - make_interval(days => :days)
            """
        )
        try:
            async with self._session_factory() as session:
                result = await session.execute(stmt, {"days": max(0, int(older_than_days))})
                await session.commit()
                return int(result.rowcount or 0)
        except SQLAlchemyError:
            return 0

    async def get_stats(self) -> dict[str, Any]:
        """Devuelve estadísticas de ocupación y vigencia de public.cima_cache."""
        sql_totals = text(
            """
            SELECT COUNT(*) AS total_rows,
                   COUNT(*) FILTER (WHERE expires_at > now()) AS valid_rows,
                   COUNT(*) FILTER (WHERE expires_at <= now()) AS expired_rows,
                   COALESCE(SUM(pg_column_size(payload)), 0) AS payload_bytes,
                   pg_total_relation_size('public.cima_cache') AS table_bytes,
                   MIN(created_at) AS oldest_created_at,
                   MAX(created_at) AS newest_created_at
            FROM public.cima_cache
            """
        )
        sql_by_op = text(
            """
            SELECT operation,
                   COUNT(*) AS total_rows,
                   COUNT(*) FILTER (WHERE expires_at > now()) AS valid_rows,
                   COUNT(*) FILTER (WHERE expires_at <= now()) AS expired_rows
            FROM public.cima_cache
            GROUP BY operation
            ORDER BY total_rows DESC, operation ASC
            """
        )
        try:
            async with self._session_factory() as session:
                tot = (await session.execute(sql_totals)).mappings().one()
                ops = (await session.execute(sql_by_op)).mappings().all()
        except SQLAlchemyError as exc:
            logger.warning("Error DB al consultar stats de cima_cache (%s).", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

        return {
            "available": True,
            "table": "public.cima_cache",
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
