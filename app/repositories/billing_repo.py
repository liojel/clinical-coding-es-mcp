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
            RETURNING plan, monthly_quota, requests_used, expires_at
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
            SELECT key_prefix, plan, monthly_quota, requests_used,
                   is_active, created_at, expires_at, last_used_at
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
                    "key_prefix": row["key_prefix"],
                    "plan": row["plan"],
                    "monthly_quota": quota,
                    "requests_used": used,
                    "requests_remaining": max(0, quota - used),
                    "is_active": bool(row["is_active"]),
                    "created_at": row["created_at"].isoformat(),
                    "expires_at": row["expires_at"].isoformat(),
                    "last_used_at": (
                        row["last_used_at"].isoformat() if row["last_used_at"] else None
                    ),
                }
        except SQLAlchemyError as exc:
            logger.error("Error DB al consultar api_key: %s", type(exc).__name__)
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
