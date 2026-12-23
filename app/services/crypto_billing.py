"""Verificación on-chain USDT (BSC BEP-20) y emisión de API Keys sin PayPal."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.config import Settings
from app.exceptions import AppError, InvalidParameterError, UpstreamUnavailableError

logger = logging.getLogger("clinical_coding_es.crypto_billing")

ERC20_TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
_TX_HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")

BILLING_PLANS: dict[str, dict[str, Any]] = {
    "pro": {
        "plan": "pro",
        "label": "Pro",
        "price_usd": 15.0,
        "monthly_quota": 5000,
        "duration_days": 30,
        "description": "Ideal para startups, bots clínicos y consultorios.",
    },
    "ultra": {
        "plan": "ultra",
        "label": "Ultra",
        "price_usd": 49.0,
        "monthly_quota": 25000,
        "duration_days": 30,
        "description": "Alto volumen para EHR, facturación y agentes en producción.",
    },
    "mega": {
        "plan": "mega",
        "label": "Mega",
        "price_usd": 149.0,
        "monthly_quota": 100000,
        "duration_days": 30,
        "description": "Escala empresarial para integradores y redes de salud.",
    },
}


def hash_api_key(raw_key: str) -> str:
    """Devuelve SHA-256 hexadecimal de una llave API."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    """Genera (llave_en_claro, prefijo_seguro, sha256_hash)."""
    raw = f"kmd_clin_{secrets.token_hex(24)}"
    return raw, raw[:16], hash_api_key(raw)


def _topic_to_address(topic: str) -> str:
    cleaned = topic.strip().lower()
    if len(cleaned) < 40:
        return ""
    return f"0x{cleaned[-40:]}"


async def verify_bsc_token_receipt(
    *,
    tx_hash: str,
    expected_wallet: str,
    min_amount_usd: float,
    contract: str,
    token_symbol: str = "USDT",
    decimals: int = 18,
    rpc_urls: list[str],
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Verifica un recibo BEP-20 (USDT/USDC) en BNB Smart Chain usando RPCs con failover."""
    tx_clean = tx_hash.strip()
    if not _TX_HASH_RE.match(tx_clean):
        raise InvalidParameterError(
            "Formato de tx_hash inválido. Debe ser hexadecimal 0x seguido de 64 caracteres."
        )
    if not expected_wallet.strip():
        raise AppError(
            code="BILLING_NOT_CONFIGURED",
            message=f"La billetera receptora {token_symbol} BEP-20 no está configurada.",
            status_code=503,
        )
    if not rpc_urls:
        raise UpstreamUnavailableError(
            service="bsc-rpc",
            message="No hay nodos RPC de BNB Smart Chain configurados.",
        )

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "eth_getTransactionReceipt",
        "params": [tx_clean],
    }

    receipt: dict[str, Any] | None = None
    last_error: str | None = None

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(6.0))
    try:
        for rpc_url in rpc_urls:
            try:
                resp = await client.post(rpc_url, json=payload)
                resp.raise_for_status()
                body = resp.json()
                if "result" in body:
                    receipt = body["result"]
                    break
                last_error = str(body.get("error", "respuesta sin campo result"))
            except Exception as exc:
                last_error = type(exc).__name__
                continue
    finally:
        if owns_client:
            await client.aclose()

    if receipt is None:
        if last_error:
            raise UpstreamUnavailableError(
                service="bsc-rpc",
                message="No se pudo consultar la transacción en BSC. Reintenta en unos segundos.",
            )
        raise AppError(
            code="TX_NOT_FOUND",
            message="Transacción aún no confirmada en BSC. Espera unos segundos y reintenta.",
            status_code=400,
        )

    if str(receipt.get("status", "")).lower() != "0x1":
        raise AppError(
            code="TX_FAILED",
            message="La transacción en BSC falló o fue revertida (status != 0x1).",
            status_code=400,
        )

    expected_addr = expected_wallet.strip().lower()
    contract_addr = contract.strip().lower()
    total_raw = 0
    payer_wallet: str | None = str(receipt.get("from", "")).lower() or None

    for log in receipt.get("logs") or []:
        if str(log.get("address", "")).lower() != contract_addr:
            continue
        topics = log.get("topics") or []
        if len(topics) < 3 or str(topics[0]).lower() != ERC20_TRANSFER_TOPIC:
            continue
        to_addr = _topic_to_address(str(topics[2]))
        if to_addr != expected_addr:
            continue
        raw_data = str(log.get("data", "0x0"))
        try:
            value_int = int(raw_data, 16)
        except ValueError:
            continue
        total_raw += value_int
        if payer_wallet is None:
            payer_wallet = _topic_to_address(str(topics[1])) or None

    amount_usd = total_raw / (10**decimals)
    if total_raw == 0:
        raise AppError(
            code="TX_RECIPIENT_MISMATCH",
            message=(
                f"No se encontró ninguna transferencia {token_symbol} BEP-20 hacia la "
                "billetera oficial en esta transacción."
            ),
            status_code=400,
        )

    required = min_amount_usd * 0.995
    if amount_usd < required:
        raise AppError(
            code="TX_INSUFFICIENT_AMOUNT",
            message=(
                f"Monto recibido insuficiente ({amount_usd:.4f} {token_symbol}). "
                f"Se requieren al menos {min_amount_usd:.2f} {token_symbol} para este plan."
            ),
            status_code=400,
            details={
                "received_amount": round(amount_usd, 6),
                "required_amount": min_amount_usd,
                "token": token_symbol,
            },
        )

    block_hex = receipt.get("blockNumber")
    block_number = int(block_hex, 16) if isinstance(block_hex, str) else None
    return {
        "tx_hash": tx_clean.lower(),
        "payer_wallet": payer_wallet,
        "recipient_wallet": expected_addr,
        "amount_usd": round(amount_usd, 6),
        "token": token_symbol,
        "block_number": block_number,
    }


async def verify_bsc_usdt_receipt(
    *,
    tx_hash: str,
    expected_wallet: str,
    min_amount_usd: float,
    contract: str,
    rpc_urls: list[str],
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Wrapper retrocompatible para verificación de recibos USDT BEP-20."""
    return await verify_bsc_token_receipt(
        tx_hash=tx_hash,
        expected_wallet=expected_wallet,
        min_amount_usd=min_amount_usd,
        contract=contract,
        token_symbol="USDT",
        decimals=18,
        rpc_urls=rpc_urls,
        http_client=http_client,
    )


async def send_billing_telegram_alert(
    *,
    settings: Settings,
    plan: str,
    amount_usd: float,
    tx_hash: str,
    key_prefix: str,
) -> bool:
    """Notifica una venta confirmada a Telegram sin exponer jamás la llave API."""
    if not settings.telegram_bot_token or not settings.admin_chat_id:
        return False
    short_tx = f"{tx_hash[:12]}...{tx_hash[-8:]}"
    message = (
        "💰 [NUEVA SUSCRIPCIÓN SIN PAYPAL · clinical-api-mcp]\n"
        f"Plan: {plan.upper()}\n"
        f"Monto: {amount_usd:.2f} USDT (BSC BEP-20)\n"
        f"Tx: {short_tx}\n"
        f"Key prefix: {key_prefix}***"
    )
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.0)) as client:
            await client.post(url, json={"chat_id": settings.admin_chat_id, "text": message})
        return True
    except Exception as exc:
        logger.warning("No se pudo enviar alerta Telegram de venta (%s).", type(exc).__name__)
        return False


async def verify_usdt_and_issue_key(
    *,
    plan_key: str,
    tx_hash: str,
    payer_email: str | None,
    billing_repo: Any,
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Orquesta la verificación anti-doble gasto, on-chain y emisión de API Key."""
    normalized_plan = plan_key.strip().lower()
    if normalized_plan not in BILLING_PLANS:
        raise InvalidParameterError(
            f"Plan inválido: '{plan_key}'. Planes disponibles: pro, ultra, mega.",
            details={"available_plans": list(BILLING_PLANS.keys())},
        )
    if billing_repo is None:
        raise AppError(
            code="BILLING_NOT_AVAILABLE",
            message="El repositorio de facturación no está disponible.",
            status_code=503,
        )

    tx_clean = tx_hash.strip()
    if not _TX_HASH_RE.match(tx_clean):
        raise InvalidParameterError(
            "Formato de tx_hash inválido. Debe ser hexadecimal 0x seguido de 64 caracteres."
        )

    if await billing_repo.tx_hash_exists(tx_clean):
        raise AppError(
            code="TX_ALREADY_USED",
            message="Esta transacción (tx_hash) ya fue utilizada para emitir una API Key.",
            status_code=409,
        )

    plan_cfg = BILLING_PLANS[normalized_plan]
    verified = await verify_bsc_usdt_receipt(
        tx_hash=tx_clean,
        expected_wallet=settings.pay_usdt_bsc_wallet,
        min_amount_usd=float(plan_cfg["price_usd"]),
        contract=settings.pay_usdt_bsc_contract,
        rpc_urls=settings.parsed_bsc_rpc_urls,
        http_client=http_client,
    )

    raw_key, key_prefix, key_hash = generate_api_key()
    expires_at = datetime.now(UTC) + timedelta(days=int(plan_cfg["duration_days"]))
    created = await billing_repo.create_order_and_api_key(
        key_prefix=key_prefix,
        key_hash=key_hash,
        plan=normalized_plan,
        monthly_quota=int(plan_cfg["monthly_quota"]),
        expires_at=expires_at,
        tx_hash=verified["tx_hash"],
        network="bsc-usdt",
        amount_usd=float(verified["amount_usd"]),
        payer_wallet=verified["payer_wallet"],
        recipient_wallet=verified["recipient_wallet"],
        payer_email=(payer_email or "").strip()[:160] or None,
        raw_metadata={"block_number": verified["block_number"]},
    )

    await send_billing_telegram_alert(
        settings=settings,
        plan=normalized_plan,
        amount_usd=float(verified["amount_usd"]),
        tx_hash=verified["tx_hash"],
        key_prefix=key_prefix,
    )

    return {
        "api_key": raw_key,
        "key_prefix": key_prefix,
        "plan": normalized_plan,
        "monthly_quota": int(plan_cfg["monthly_quota"]),
        "expires_at": created["expires_at"],
        "tx_hash": verified["tx_hash"],
        "amount_usd": verified["amount_usd"],
        "network": "bsc-usdt",
        "notice": (
            "Guarda esta API Key ahora: por seguridad solo se muestra una vez. "
            "Úsala en 'X-API-Key' o 'Authorization: Bearer'."
        ),
    }
