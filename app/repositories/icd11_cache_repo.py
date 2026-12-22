"""Repositorio asíncrono de caché persistente para consultas WHO ICD-API (CIE-11)."""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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
