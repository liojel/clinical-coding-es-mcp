"""Repositorio PostgreSQL para tracking agregado diario de uso de API (cero PII)."""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.exceptions import DatabaseUnavailableError

logger = logging.getLogger("clinical_coding_es.usage_repo")

_NREG_PATH_RE = re.compile(r"^/v1/medicamentos/([^/]+)(/.*)?$")
_VALID_ACTORS = frozenset(
    {"api_key", "master", "rapidapi", "x402", "cardioasist_session", "public"}
)


def normalize_usage_endpoint(path: str, route_path: str | None = None) -> str:
    """Normaliza la ruta para analítica diaria garantizando cero query strings ni IDs crudos."""
    raw_path = (path or "/").split("?", 1)[0].strip()
    if not raw_path.startswith("/"):
        raw_path = "/" + raw_path
    # Priorizar path.startswith("/mcp") porque app.mount("/mcp", ...) reporta route_path="/"
    if raw_path.startswith("/mcp"):
        return "/mcp"

    clean_route = (route_path or "").split("?", 1)[0].strip()
    if clean_route and not clean_route.startswith("/"):
        clean_route = "/" + clean_route

    candidate = clean_route if (clean_route and clean_route != "/") else raw_path
    if candidate.startswith("/mcp"):
        return "/mcp"
    if candidate.startswith("/v1/medicamentos/") and not candidate.startswith(
        "/v1/medicamentos/search"
    ):
        match = _NREG_PATH_RE.match(candidate)
        if match and match.group(1) != "{nregistro}":
            suffix = match.group(2) or ""
            return f"/v1/medicamentos/{{nregistro}}{suffix}"
    return candidate[:120]


def _status_to_class(status_code: int) -> str:
    if status_code >= 500:
        return "5xx"
    if status_code >= 400:
        return "4xx"
    return "2xx"


class UsageRepository:
    """Acceso 100% parametrizado a public.api_usage_daily (solo agregados, cero PII)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def record_daily_usage(
        self,
        *,
        actor_type: str,
        api_key_id: int | None,
        endpoint: str,
        status_code: int,
        latency_ms: int,
        cache_hit: bool = False,
    ) -> None:
        """UPSERT best-effort no bloqueante en public.api_usage_daily."""
        safe_actor = actor_type if actor_type in _VALID_ACTORS else "public"
        code_int = int(status_code)
        status_class = _status_to_class(code_int)
        is_405 = 1 if code_int == 405 else 0
        is_error = 1 if (code_int >= 400 and code_int not in (402, 405)) else 0
        hit_inc = 1 if cache_hit else 0
        safe_latency = max(0, int(latency_ms))
        safe_endpoint = normalize_usage_endpoint(endpoint)

        stmt = text(
            """
            INSERT INTO public.api_usage_daily (
                usage_date, actor_type, api_key_id, endpoint, status_class,
                request_count, cache_hits, total_latency_ms, error_count,
                status_405_count, updated_at
            )
            VALUES (
                CURRENT_DATE,
                CAST(:actor_type AS text),
                CAST(:api_key_id AS bigint),
                CAST(:endpoint AS text),
                CAST(:status_class AS text),
                1,
                CAST(:cache_hits AS integer),
                CAST(:latency_ms AS bigint),
                CAST(:error_count AS integer),
                CAST(:status_405_count AS integer),
                now()
            )
            ON CONFLICT ON CONSTRAINT uq_api_usage_daily DO UPDATE SET
                request_count    = public.api_usage_daily.request_count + 1,
                cache_hits       = public.api_usage_daily.cache_hits + EXCLUDED.cache_hits,
                total_latency_ms = (
                    public.api_usage_daily.total_latency_ms + EXCLUDED.total_latency_ms
                ),
                error_count      = public.api_usage_daily.error_count + EXCLUDED.error_count,
                status_405_count = (
                    public.api_usage_daily.status_405_count + EXCLUDED.status_405_count
                ),
                updated_at       = now()
            """
        )
        try:
            async with self._session_factory() as session:
                await session.execute(
                    stmt,
                    {
                        "actor_type": safe_actor,
                        "api_key_id": int(api_key_id) if api_key_id is not None else None,
                        "endpoint": safe_endpoint,
                        "status_class": status_class,
                        "cache_hits": hit_inc,
                        "latency_ms": safe_latency,
                        "error_count": is_error,
                        "status_405_count": is_405,
                    },
                )
                await session.commit()
        except SQLAlchemyError as exc:
            logger.warning(
                "No se pudo registrar métrica diaria de uso (%s).",
                type(exc).__name__,
            )

    async def get_summary(self, days: int = 7) -> dict[str, Any]:
        """Devuelve uso agregado de los últimos N días por total, endpoint, canal, cliente y día."""
        window = max(1, min(90, int(days)))
        params = {"days_offset": window - 1}

        sql_totals = text(
            """
            SELECT COALESCE(SUM(request_count), 0) AS requests,
                   COALESCE(SUM(cache_hits), 0) AS cache_hits,
                   COALESCE(
                       SUM(
                           CASE
                               WHEN status_class = '4xx' AND actor_type <> 'x402'
                                   THEN GREATEST(request_count - status_405_count, 0)
                               WHEN status_class = '5xx'
                                   THEN request_count
                               ELSE 0
                           END
                       ), 0
                   ) AS errors,
                   COALESCE(
                       SUM(
                           CASE
                               WHEN actor_type = 'x402' AND status_class = '4xx'
                                   THEN GREATEST(request_count - status_405_count, 0)
                               ELSE 0
                           END
                       ), 0
                   ) AS payment_challenges_402,
                   COALESCE(SUM(status_405_count), 0) AS method_not_allowed_405,
                   COALESCE(
                       SUM(
                           CASE
                               WHEN status_class = '4xx' AND actor_type <> 'x402'
                                   THEN GREATEST(request_count - status_405_count, 0)
                               ELSE 0
                           END
                       ), 0
                   ) AS errors_4xx,
                   COALESCE(
                       SUM(CASE WHEN status_class = '5xx' THEN request_count ELSE 0 END), 0
                   ) AS errors_5xx,
                   COALESCE(SUM(total_latency_ms), 0) AS total_latency_ms
            FROM public.api_usage_daily
            WHERE usage_date >= CURRENT_DATE - make_interval(days => :days_offset)
            """
        )
        sql_by_endpoint = text(
            """
            SELECT endpoint,
                   SUM(request_count) AS requests,
                   SUM(cache_hits) AS cache_hits,
                   SUM(
                       CASE
                           WHEN status_class = '4xx' AND actor_type <> 'x402'
                               THEN GREATEST(request_count - status_405_count, 0)
                           WHEN status_class = '5xx'
                               THEN request_count
                           ELSE 0
                       END
                   ) AS errors,
                   SUM(
                       CASE
                           WHEN actor_type = 'x402' AND status_class = '4xx'
                               THEN GREATEST(request_count - status_405_count, 0)
                           ELSE 0
                       END
                   ) AS payment_challenges_402,
                   SUM(status_405_count) AS method_not_allowed_405,
                   SUM(
                       CASE
                           WHEN status_class = '4xx' AND actor_type <> 'x402'
                               THEN GREATEST(request_count - status_405_count, 0)
                           ELSE 0
                       END
                   ) AS errors_4xx,
                   SUM(CASE WHEN status_class = '5xx' THEN request_count ELSE 0 END) AS errors_5xx,
                   SUM(total_latency_ms) AS total_latency_ms
            FROM public.api_usage_daily
            WHERE usage_date >= CURRENT_DATE - make_interval(days => :days_offset)
            GROUP BY endpoint
            ORDER BY requests DESC, endpoint ASC
            """
        )
        sql_by_channel = text(
            """
            SELECT
                CASE
                    WHEN k.client_channel IS NOT NULL AND k.client_channel <> ''
                        THEN k.client_channel
                    WHEN u.actor_type = 'x402' THEN 'x402'
                    WHEN u.actor_type = 'rapidapi' THEN 'rapidapi'
                    WHEN u.actor_type = 'master' THEN 'internal'
                    WHEN u.actor_type = 'cardioasist_session' THEN 'cardioasist_colleague'
                    ELSE u.actor_type
                END AS channel,
                SUM(u.request_count) AS requests,
                SUM(u.cache_hits) AS cache_hits,
                SUM(
                    CASE
                        WHEN u.status_class = '4xx' AND u.actor_type <> 'x402'
                            THEN GREATEST(u.request_count - u.status_405_count, 0)
                        WHEN u.status_class = '5xx'
                            THEN u.request_count
                        ELSE 0
                    END
                ) AS errors,
                SUM(
                    CASE
                        WHEN u.actor_type = 'x402' AND u.status_class = '4xx'
                            THEN GREATEST(u.request_count - u.status_405_count, 0)
                        ELSE 0
                    END
                ) AS payment_challenges_402,
                SUM(u.status_405_count) AS method_not_allowed_405,
                SUM(
                    CASE
                        WHEN u.status_class = '4xx' AND u.actor_type <> 'x402'
                            THEN GREATEST(u.request_count - u.status_405_count, 0)
                        ELSE 0
                    END
                ) AS errors_4xx,
                SUM(CASE WHEN u.status_class = '5xx' THEN u.request_count ELSE 0 END) AS errors_5xx,
                SUM(u.total_latency_ms) AS total_latency_ms
            FROM public.api_usage_daily u
            LEFT JOIN public.api_keys k ON k.id = u.api_key_id
            WHERE u.usage_date >= CURRENT_DATE - make_interval(days => :days_offset)
            GROUP BY 1
            ORDER BY requests DESC, channel ASC
            """
        )
        sql_by_client = text(
            """
            SELECT u.actor_type,
                   u.api_key_id,
                   k.key_prefix,
                   k.client_label,
                   k.client_channel,
                   k.plan,
                   k.monthly_quota,
                   k.requests_used,
                   k.is_active,
                   k.expires_at,
                   SUM(u.request_count) AS requests,
                   SUM(u.cache_hits) AS cache_hits,
                   SUM(
                       CASE
                           WHEN u.status_class = '4xx' AND u.actor_type <> 'x402'
                               THEN GREATEST(u.request_count - u.status_405_count, 0)
                           WHEN u.status_class = '5xx'
                               THEN u.request_count
                           ELSE 0
                       END
                   ) AS errors,
                   SUM(
                       CASE
                           WHEN u.actor_type = 'x402' AND u.status_class = '4xx'
                               THEN GREATEST(u.request_count - u.status_405_count, 0)
                           ELSE 0
                       END
                   ) AS payment_challenges_402,
                   SUM(u.status_405_count) AS method_not_allowed_405,
                   SUM(
                       CASE
                           WHEN u.status_class = '4xx' AND u.actor_type <> 'x402'
                               THEN GREATEST(u.request_count - u.status_405_count, 0)
                           ELSE 0
                       END
                   ) AS errors_4xx,
                   SUM(CASE WHEN u.status_class = '5xx' THEN u.request_count ELSE 0 END)
                       AS errors_5xx,
                   SUM(u.total_latency_ms) AS total_latency_ms
            FROM public.api_usage_daily u
            LEFT JOIN public.api_keys k ON k.id = u.api_key_id
            WHERE u.usage_date >= CURRENT_DATE - make_interval(days => :days_offset)
            GROUP BY u.actor_type, u.api_key_id, k.key_prefix,
                     k.client_label, k.client_channel, k.plan,
                     k.monthly_quota, k.requests_used, k.is_active, k.expires_at
            ORDER BY requests DESC, u.actor_type ASC
            """
        )
        sql_by_day = text(
            """
            SELECT usage_date::text AS date,
                   SUM(request_count) AS requests,
                   SUM(cache_hits) AS cache_hits,
                   SUM(
                       CASE
                           WHEN status_class = '4xx' AND actor_type <> 'x402'
                               THEN GREATEST(request_count - status_405_count, 0)
                           WHEN status_class = '5xx'
                               THEN request_count
                           ELSE 0
                       END
                   ) AS errors,
                   SUM(
                       CASE
                           WHEN actor_type = 'x402' AND status_class = '4xx'
                               THEN GREATEST(request_count - status_405_count, 0)
                           ELSE 0
                       END
                   ) AS payment_challenges_402,
                   SUM(status_405_count) AS method_not_allowed_405,
                   SUM(
                       CASE
                           WHEN status_class = '4xx' AND actor_type <> 'x402'
                               THEN GREATEST(request_count - status_405_count, 0)
                           ELSE 0
                       END
                   ) AS errors_4xx,
                   SUM(CASE WHEN status_class = '5xx' THEN request_count ELSE 0 END) AS errors_5xx
            FROM public.api_usage_daily
            WHERE usage_date >= CURRENT_DATE - make_interval(days => :days_offset)
            GROUP BY usage_date
            ORDER BY usage_date DESC
            """
        )

        try:
            async with self._session_factory() as session:
                tot = (await session.execute(sql_totals, params)).mappings().one()
                ep_rows = (await session.execute(sql_by_endpoint, params)).mappings().all()
                ch_rows = (await session.execute(sql_by_channel, params)).mappings().all()
                cl_rows = (await session.execute(sql_by_client, params)).mappings().all()
                day_rows = (await session.execute(sql_by_day, params)).mappings().all()
        except SQLAlchemyError as exc:
            logger.error("Error DB al consultar resumen de uso: %s", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

        total_reqs = int(tot["requests"] or 0)
        total_hits = int(tot["cache_hits"] or 0)
        total_errs = int(tot["errors"] or 0)
        total_402 = int(tot["payment_challenges_402"] or 0)
        total_405 = int(tot["method_not_allowed_405"] or 0)
        total_4xx = int(tot["errors_4xx"] or 0)
        total_5xx = int(tot["errors_5xx"] or 0)
        total_lat = int(tot["total_latency_ms"] or 0)

        return {
            "window_days": window,
            "totals": {
                "requests": total_reqs,
                "cache_hits": total_hits,
                "cache_hit_rate": round(total_hits / total_reqs, 4) if total_reqs else 0.0,
                "errors": total_errs,
                "payment_challenges_402": total_402,
                "method_not_allowed_405": total_405,
                "errors_4xx": total_4xx,
                "errors_5xx": total_5xx,
                "avg_latency_ms": round(total_lat / total_reqs, 2) if total_reqs else 0.0,
            },
            "by_endpoint": [
                {
                    "endpoint": r["endpoint"],
                    "requests": int(r["requests"]),
                    "cache_hits": int(r["cache_hits"]),
                    "errors": int(r["errors"]),
                    "payment_challenges_402": int(r["payment_challenges_402"]),
                    "method_not_allowed_405": int(r["method_not_allowed_405"]),
                    "errors_4xx": int(r["errors_4xx"]),
                    "errors_5xx": int(r["errors_5xx"]),
                    "avg_latency_ms": (
                        round(int(r["total_latency_ms"]) / int(r["requests"]), 2)
                        if int(r["requests"])
                        else 0.0
                    ),
                }
                for r in ep_rows
            ],
            "by_channel": [
                {
                    "channel": r["channel"],
                    "requests": int(r["requests"]),
                    "cache_hits": int(r["cache_hits"]),
                    "cache_hit_rate": (
                        round(int(r["cache_hits"]) / int(r["requests"]), 4)
                        if int(r["requests"])
                        else 0.0
                    ),
                    "errors": int(r["errors"]),
                    "payment_challenges_402": int(r["payment_challenges_402"]),
                    "method_not_allowed_405": int(r["method_not_allowed_405"]),
                    "errors_4xx": int(r["errors_4xx"]),
                    "errors_5xx": int(r["errors_5xx"]),
                    "avg_latency_ms": (
                        round(int(r["total_latency_ms"]) / int(r["requests"]), 2)
                        if int(r["requests"])
                        else 0.0
                    ),
                }
                for r in ch_rows
            ],
            "by_client": [
                {
                    "actor_type": r["actor_type"],
                    "api_key_id": int(r["api_key_id"]) if r["api_key_id"] is not None else None,
                    "key_prefix": r["key_prefix"],
                    "client_label": r["client_label"],
                    "client_channel": r["client_channel"],
                    "plan": r["plan"],
                    "monthly_quota": (
                        int(r["monthly_quota"]) if r["monthly_quota"] is not None else None
                    ),
                    "requests_used": (
                        int(r["requests_used"]) if r["requests_used"] is not None else None
                    ),
                    "is_active": (
                        bool(r["is_active"]) if r["is_active"] is not None else None
                    ),
                    "expires_at": (
                        r["expires_at"].isoformat() if r["expires_at"] is not None else None
                    ),
                    "requests": int(r["requests"]),
                    "cache_hits": int(r["cache_hits"]),
                    "errors": int(r["errors"]),
                    "payment_challenges_402": int(r["payment_challenges_402"]),
                    "method_not_allowed_405": int(r["method_not_allowed_405"]),
                    "errors_4xx": int(r["errors_4xx"]),
                    "errors_5xx": int(r["errors_5xx"]),
                    "avg_latency_ms": (
                        round(int(r["total_latency_ms"]) / int(r["requests"]), 2)
                        if int(r["requests"])
                        else 0.0
                    ),
                }
                for r in cl_rows
            ],
            "by_day": [
                {
                    "date": r["date"],
                    "requests": int(r["requests"]),
                    "cache_hits": int(r["cache_hits"]),
                    "errors": int(r["errors"]),
                    "payment_challenges_402": int(r["payment_challenges_402"]),
                    "method_not_allowed_405": int(r["method_not_allowed_405"]),
                    "errors_4xx": int(r["errors_4xx"]),
                    "errors_5xx": int(r["errors_5xx"]),
                }
                for r in day_rows
            ],
        }
