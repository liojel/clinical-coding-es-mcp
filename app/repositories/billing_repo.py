"""Repositorio PostgreSQL para llaves API prepagadas y órdenes de pago sin PayPal."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.exceptions import AppError, DatabaseUnavailableError

logger = logging.getLogger("clinical_coding_es.billing_repo")


class BillingRepository:
    """Acceso 100% parametrizado a public.api_keys y public.payment_orders."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def consume_api_key_quota(self, key_hash: str) -> dict[str, Any]:
        """Valida vigencia/cuota y descuenta 1 petición de forma atómica."""
        sql_check = text(
            """
            SELECT plan, monthly_quota, requests_used, is_active, expires_at
            FROM public.api_keys
            WHERE key_hash = CAST(:key_hash AS text)
            """
        )
        sql_consume = text(
            """
            UPDATE public.api_keys
            SET requests_used = requests_used + 1,
                last_used_at = now()
            WHERE key_hash = CAST(:key_hash AS text)
              AND is_active = true
              AND expires_at > now()
              AND requests_used < monthly_quota
            RETURNING id, plan, monthly_quota, requests_used, expires_at
            """
        )
        try:
            async with self._session_factory() as session:
                updated = (
                    await session.execute(sql_consume, {"key_hash": key_hash})
                ).mappings().first()
                if updated is not None:
                    await session.commit()
                    return {
                        "status": "valid",
                        "api_key_id": int(updated["id"]),
                        "plan": updated["plan"],
                        "monthly_quota": int(updated["monthly_quota"]),
                        "requests_used": int(updated["requests_used"]),
                        "expires_at": updated["expires_at"].isoformat(),
                    }

                row = (
                    await session.execute(sql_check, {"key_hash": key_hash})
                ).mappings().first()
                if row is None:
                    return {"status": "not_found"}
                if not row["is_active"]:
                    return {"status": "inactive"}
                expires_at: datetime = row["expires_at"]
                if expires_at.timestamp() <= datetime.now(expires_at.tzinfo).timestamp():
                    return {"status": "expired", "expires_at": expires_at.isoformat()}
                return {
                    "status": "quota_exceeded",
                    "plan": row["plan"],
                    "monthly_quota": int(row["monthly_quota"]),
                    "requests_used": int(row["requests_used"]),
                    "expires_at": expires_at.isoformat(),
                }
        except SQLAlchemyError as exc:
            logger.error("Error DB al consumir cuota de api_key: %s", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

    async def get_api_key_status(self, key_hash: str) -> dict[str, Any] | None:
        """Consulta el estado actual de una llave API sin consumir cuota."""
        sql = text(
            """
            SELECT id, key_prefix, plan, monthly_quota, requests_used,
                   is_active, client_label, client_channel,
                   created_at, expires_at, last_used_at
            FROM public.api_keys
            WHERE key_hash = CAST(:key_hash AS text)
            """
        )
        try:
            async with self._session_factory() as session:
                row = (await session.execute(sql, {"key_hash": key_hash})).mappings().first()
                if row is None:
                    return None
                quota = int(row["monthly_quota"])
                used = int(row["requests_used"])
                return {
                    "api_key_id": int(row["id"]),
                    "key_prefix": row["key_prefix"],
                    "plan": row["plan"],
                    "monthly_quota": quota,
                    "requests_used": used,
                    "requests_remaining": max(0, quota - used),
                    "is_active": bool(row["is_active"]),
                    "client_label": row.get("client_label"),
                    "client_channel": row.get("client_channel") or "usdt_selfserve",
                    "created_at": row["created_at"].isoformat(),
                    "expires_at": row["expires_at"].isoformat(),
                    "last_used_at": (
                        row["last_used_at"].isoformat() if row["last_used_at"] else None
                    ),
                }
        except SQLAlchemyError as exc:
            logger.error("Error DB al consultar api_key: %s", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

    async def consume_api_key_quota_by_id(self, api_key_id: int) -> dict[str, Any]:
        """Valida vigencia/cuota por ID (cookie HttpOnly) y descuenta 1 petición atómicamente."""
        sql_check = text(
            """
            SELECT plan, monthly_quota, requests_used, is_active, expires_at
            FROM public.api_keys
            WHERE id = CAST(:api_key_id AS bigint)
            """
        )
        sql_consume = text(
            """
            UPDATE public.api_keys
            SET requests_used = requests_used + 1,
                last_used_at = now()
            WHERE id = CAST(:api_key_id AS bigint)
              AND is_active = true
              AND expires_at > now()
              AND requests_used < monthly_quota
            RETURNING id, plan, monthly_quota, requests_used, expires_at,
                      client_label, client_channel
            """
        )
        try:
            async with self._session_factory() as session:
                updated = (
                    await session.execute(sql_consume, {"api_key_id": int(api_key_id)})
                ).mappings().first()
                if updated is not None:
                    await session.commit()
                    return {
                        "status": "valid",
                        "api_key_id": int(updated["id"]),
                        "plan": updated["plan"],
                        "monthly_quota": int(updated["monthly_quota"]),
                        "requests_used": int(updated["requests_used"]),
                        "expires_at": updated["expires_at"].isoformat(),
                        "client_label": updated.get("client_label"),
                        "client_channel": updated.get("client_channel") or "usdt_selfserve",
                    }

                row = (
                    await session.execute(sql_check, {"api_key_id": int(api_key_id)})
                ).mappings().first()
                if row is None:
                    return {"status": "not_found"}
                if not row["is_active"]:
                    return {"status": "inactive"}
                expires_at: datetime = row["expires_at"]
                if expires_at.timestamp() <= datetime.now(expires_at.tzinfo).timestamp():
                    return {"status": "expired", "expires_at": expires_at.isoformat()}
                return {
                    "status": "quota_exceeded",
                    "plan": row["plan"],
                    "monthly_quota": int(row["monthly_quota"]),
                    "requests_used": int(row["requests_used"]),
                    "expires_at": expires_at.isoformat(),
                }
        except SQLAlchemyError as exc:
            logger.error("Error DB al consumir cuota por id: %s", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

    async def get_api_key_by_id(self, api_key_id: int) -> dict[str, Any] | None:
        """Consulta el estado actual de una llave API por ID sin consumir cuota."""
        sql = text(
            """
            SELECT id, key_prefix, plan, monthly_quota, requests_used,
                   is_active, client_label, client_channel,
                   created_at, expires_at, last_used_at
            FROM public.api_keys
            WHERE id = CAST(:api_key_id AS bigint)
            """
        )
        try:
            async with self._session_factory() as session:
                row = (
                    await session.execute(sql, {"api_key_id": int(api_key_id)})
                ).mappings().first()
                if row is None:
                    return None
                quota = int(row["monthly_quota"])
                used = int(row["requests_used"])
                return {
                    "api_key_id": int(row["id"]),
                    "key_prefix": row["key_prefix"],
                    "plan": row["plan"],
                    "monthly_quota": quota,
                    "requests_used": used,
                    "requests_remaining": max(0, quota - used),
                    "is_active": bool(row["is_active"]),
                    "client_label": row.get("client_label"),
                    "client_channel": row.get("client_channel") or "usdt_selfserve",
                    "created_at": row["created_at"].isoformat(),
                    "expires_at": row["expires_at"].isoformat(),
                    "last_used_at": (
                        row["last_used_at"].isoformat() if row["last_used_at"] else None
                    ),
                }
        except SQLAlchemyError as exc:
            logger.error("Error DB al consultar api_key por id: %s", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

    async def create_colleague_api_key(
        self,
        *,
        key_prefix: str,
        key_hash: str,
        client_label: str,
        monthly_quota: int = 3000,
        duration_days: int = 120,
        client_channel: str = "cardioasist_colleague",
        scopes: list[str] | None = None,
    ) -> dict[str, Any]:
        """Emite una llave nominativa 'custom' para colegas CardioAsist."""
        sql = text(
            """
            INSERT INTO public.api_keys (
                key_prefix, key_hash, plan, monthly_quota,
                client_label, client_channel, scopes, expires_at
            )
            VALUES (
                CAST(:key_prefix AS text),
                CAST(:key_hash AS text),
                'custom',
                CAST(:monthly_quota AS integer),
                CAST(:client_label AS text),
                CAST(:client_channel AS text),
                CAST(:scopes AS jsonb),
                now() + make_interval(days => :duration_days)
            )
            RETURNING id, key_prefix, plan, monthly_quota, client_label, client_channel, expires_at
            """
        )
        try:
            async with self._session_factory() as session:
                row = (
                    await session.execute(
                        sql,
                        {
                            "key_prefix": key_prefix,
                            "key_hash": key_hash,
                            "monthly_quota": max(1, int(monthly_quota)),
                            "client_label": client_label.strip()[:120],
                            "client_channel": client_channel.strip()[:60],
                            "scopes": json.dumps(scopes or ["clinical", "cima"]),
                            "duration_days": max(1, int(duration_days)),
                        },
                    )
                ).mappings().one()
                await session.commit()
                return {
                    "api_key_id": int(row["id"]),
                    "key_prefix": row["key_prefix"],
                    "plan": row["plan"],
                    "monthly_quota": int(row["monthly_quota"]),
                    "client_label": row["client_label"],
                    "client_channel": row["client_channel"],
                    "expires_at": row["expires_at"].isoformat(),
                }
        except SQLAlchemyError as exc:
            logger.error("Error DB al emitir llave de colega: %s", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

    async def list_api_keys(self, channel: str | None = None) -> list[dict[str, Any]]:
        """Lista metadatos seguros de llaves API (jamás incluye hashes completos)."""
        if channel:
            sql = text(
                """
                SELECT id, key_prefix, plan, monthly_quota, requests_used, is_active,
                       client_label, client_channel, created_at, expires_at, last_used_at
                FROM public.api_keys
                WHERE client_channel = CAST(:channel AS text)
                ORDER BY created_at DESC
                """
            )
            params: dict[str, Any] = {"channel": channel}
        else:
            sql = text(
                """
                SELECT id, key_prefix, plan, monthly_quota, requests_used, is_active,
                       client_label, client_channel, created_at, expires_at, last_used_at
                FROM public.api_keys
                ORDER BY created_at DESC
                """
            )
            params = {}
        try:
            async with self._session_factory() as session:
                rows = (await session.execute(sql, params)).mappings().all()
                return [
                    {
                        "api_key_id": int(r["id"]),
                        "key_prefix": r["key_prefix"],
                        "plan": r["plan"],
                        "monthly_quota": int(r["monthly_quota"]),
                        "requests_used": int(r["requests_used"]),
                        "is_active": bool(r["is_active"]),
                        "client_label": r["client_label"],
                        "client_channel": r["client_channel"],
                        "expires_at": r["expires_at"].isoformat(),
                        "last_used_at": (
                            r["last_used_at"].isoformat() if r["last_used_at"] else None
                        ),
                    }
                    for r in rows
                ]
        except SQLAlchemyError as exc:
            logger.error("Error DB al listar api_keys: %s", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

    async def revoke_api_key(
        self,
        *,
        key_prefix: str | None = None,
        api_key_id: int | None = None,
    ) -> int:
        """Desactiva inmediatamente una llave API por prefijo o ID."""
        if api_key_id is not None:
            sql = text(
                "UPDATE public.api_keys SET is_active = false WHERE id = CAST(:id AS bigint)"
            )
            params: dict[str, Any] = {"id": int(api_key_id)}
        elif key_prefix:
            sql = text(
                """
                UPDATE public.api_keys
                SET is_active = false
                WHERE key_prefix = CAST(:prefix AS text)
                """
            )
            params = {"prefix": key_prefix.strip()}
        else:
            raise AppError(
                code="INVALID_PARAMETER",
                message="Indica key_prefix o api_key_id para revocar.",
                status_code=400,
            )
        try:
            async with self._session_factory() as session:
                result = await session.execute(sql, params)
                await session.commit()
                return int(result.rowcount or 0)
        except SQLAlchemyError as exc:
            logger.error("Error DB al revocar api_key: %s", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

    async def tx_hash_exists(self, tx_hash: str) -> bool:
        """Verifica si un tx_hash ya fue acreditado previamente (anti-doble gasto)."""
        sql = text(
            """
            SELECT 1 FROM public.payment_orders
            WHERE lower(tx_hash) = lower(CAST(:tx_hash AS text))
            LIMIT 1
            """
        )
        try:
            async with self._session_factory() as session:
                row = (await session.execute(sql, {"tx_hash": tx_hash})).first()
                return row is not None
        except SQLAlchemyError as exc:
            logger.error("Error DB al comprobar tx_hash: %s", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

    async def create_order_and_api_key(
        self,
        *,
        key_prefix: str,
        key_hash: str,
        plan: str,
        monthly_quota: int,
        expires_at: datetime,
        tx_hash: str,
        network: str,
        amount_usd: float,
        payer_wallet: str | None,
        recipient_wallet: str,
        payer_email: str | None = None,
        raw_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Inserta la llave API y la orden de pago en una sola transacción atómica."""
        sql_key = text(
            """
            INSERT INTO public.api_keys (
                key_prefix, key_hash, plan, monthly_quota,
                payer_wallet, payer_email, expires_at
            )
            VALUES (
                CAST(:key_prefix AS text),
                CAST(:key_hash AS text),
                CAST(:plan AS text),
                CAST(:monthly_quota AS integer),
                CAST(:payer_wallet AS text),
                CAST(:payer_email AS text),
                :expires_at
            )
            RETURNING id, expires_at
            """
        )
        sql_order = text(
            """
            INSERT INTO public.payment_orders (
                tx_hash, network, plan, amount_usd,
                payer_wallet, recipient_wallet, api_key_id, raw_metadata
            )
            VALUES (
                CAST(:tx_hash AS text),
                CAST(:network AS text),
                CAST(:plan AS text),
                CAST(:amount_usd AS numeric),
                CAST(:payer_wallet AS text),
                CAST(:recipient_wallet AS text),
                CAST(:api_key_id AS bigint),
                CAST(:raw_metadata AS jsonb)
            )
            RETURNING id
            """
        )
        try:
            async with self._session_factory() as session:
                key_row = (
                    await session.execute(
                        sql_key,
                        {
                            "key_prefix": key_prefix,
                            "key_hash": key_hash,
                            "plan": plan,
                            "monthly_quota": monthly_quota,
                            "payer_wallet": payer_wallet,
                            "payer_email": payer_email,
                            "expires_at": expires_at,
                        },
                    )
                ).mappings().one()
                await session.execute(
                    sql_order,
                    {
                        "tx_hash": tx_hash.lower(),
                        "network": network,
                        "plan": plan,
                        "amount_usd": amount_usd,
                        "payer_wallet": payer_wallet,
                        "recipient_wallet": recipient_wallet,
                        "api_key_id": int(key_row["id"]),
                        "raw_metadata": json.dumps(raw_metadata or {}, ensure_ascii=False),
                    },
                )
                await session.commit()
                return {
                    "api_key_id": int(key_row["id"]),
                    "expires_at": key_row["expires_at"].isoformat(),
                }
        except IntegrityError as exc:
            raise AppError(
                code="TX_ALREADY_USED",
                message="Esta transacción (tx_hash) ya fue utilizada para emitir una API Key.",
                status_code=409,
            ) from exc
        except SQLAlchemyError as exc:
            logger.error("Error DB al crear orden y api_key: %s", type(exc).__name__)
            raise DatabaseUnavailableError() from exc

    async def record_x402_order(
        self,
        *,
        tx_hash: str,
        plan: str,
        amount_usd: float,
        payer_wallet: str | None,
        recipient_wallet: str,
        raw_metadata: dict[str, Any] | None = None,
    ) -> None:
        """Registra auditoría de micropago x402 (best-effort, idempotente)."""
        sql = text(
            """
            INSERT INTO public.payment_orders (
                tx_hash, network, plan, amount_usd,
                payer_wallet, recipient_wallet, raw_metadata
            )
            VALUES (
                CAST(:tx_hash AS text),
                'base-x402',
                CAST(:plan AS text),
                CAST(:amount_usd AS numeric),
                CAST(:payer_wallet AS text),
                CAST(:recipient_wallet AS text),
                CAST(:raw_metadata AS jsonb)
            )
            ON CONFLICT (tx_hash) DO NOTHING
            """
        )
        try:
            async with self._session_factory() as session:
                await session.execute(
                    sql,
                    {
                        "tx_hash": tx_hash.lower(),
                        "plan": plan,
                        "amount_usd": amount_usd,
                        "payer_wallet": payer_wallet,
                        "recipient_wallet": recipient_wallet,
                        "raw_metadata": json.dumps(raw_metadata or {}, ensure_ascii=False),
                    },
                )
                await session.commit()
        except SQLAlchemyError as exc:
            logger.warning("No se pudo registrar auditoría x402: %s", type(exc).__name__)
