"""Soporte de micropagos nativos x402 v2 (USDC en red Base eip155:8453)."""

from __future__ import annotations

import base64
import binascii
import json
import logging
from typing import Any

import httpx

from app.config import Settings

logger = logging.getLogger("clinical_coding_es.x402")

# Precios en unidades atómicas USDC (6 decimales: 1000 = $0.001)
X402_ROUTE_PRICES_ATOMIC: dict[str, int] = {
    "/v1/validate": 5000,
    "/v1/cie10/search": 6000,
    "/v1/loinc/search": 6000,
    "/v1/cie11/search": 8000,
    "/v1/map": 8000,
    "/mcp": 8000,
}

DEFAULT_X402_PRICE_ATOMIC = 6000


def get_x402_price_atomic(path: str) -> int:
    """Devuelve el precio atómico en USDC (6 decimales) para la ruta solicitada."""
    normalized = path.rstrip("/") or "/"
    if normalized.startswith("/mcp"):
        return X402_ROUTE_PRICES_ATOMIC["/mcp"]
    return X402_ROUTE_PRICES_ATOMIC.get(normalized, DEFAULT_X402_PRICE_ATOMIC)


def get_x402_prices_usd() -> dict[str, float]:
    """Devuelve el mapa legible de precios x402 en USD por ruta."""
    return {
        route: round(atomic / 1_000_000, 6)
        for route, atomic in X402_ROUTE_PRICES_ATOMIC.items()
    }


def _b64_encode_json(data: dict[str, Any]) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def _b64_decode_json(encoded: str) -> dict[str, Any] | None:
    try:
        raw = base64.b64decode(encoded.strip(), validate=True)
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None


def build_payment_required_payload(
    *,
    resource_url: str,
    path: str,
    settings: Settings,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Construye respuesta x402 v2, requisito `accepts[0]` y cabecera PAYMENT-REQUIRED."""
    amount_atomic = get_x402_price_atomic(path)
    requirement: dict[str, Any] = {
        "scheme": "exact",
        "network": settings.x402_network,
        "amount": str(amount_atomic),
        "asset": settings.x402_usdc_asset,
        "payTo": settings.x402_pay_to_wallet,
        "maxTimeoutSeconds": 60,
        "extra": {
            "name": "USD Coin",
            "version": "2",
        },
    }
    payload: dict[str, Any] = {
        "x402Version": 2,
        "error": (
            "Payment required. Envía una firma x402 en PAYMENT-SIGNATURE (USDC en Base) "
            f"o adquiere una API Key mensual en USDT desde {settings.public_base_url}/pricing."
        ),
        "resource": {
            "url": resource_url,
            "description": "Consulta clínica determinista oficial en español (sin PII).",
            "mimeType": "application/json",
        },
        "accepts": [requirement],
        "pricing_url": f"{settings.public_base_url.rstrip('/')}/pricing",
        "notice": settings.notice,
    }
    header_b64 = _b64_encode_json(payload)
    return payload, requirement, header_b64


async def verify_and_settle(
    *,
    payment_header_b64: str,
    payment_requirements: dict[str, Any],
    facilitator_url: str,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Verifica y liquida un pago x402 vía facilitador externo (/verify y /settle)."""
    payment_payload = _b64_decode_json(payment_header_b64)
    if payment_payload is None:
        return {"ok": False, "reason": "Cabecera PAYMENT-SIGNATURE inválida (no es Base64 JSON)."}

    base = facilitator_url.rstrip("/")
    req_body = {
        "x402Version": int(payment_payload.get("x402Version", 2)),
        "paymentPayload": payment_payload,
        "paymentRequirements": payment_requirements,
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(12.0))
    try:
        try:
            verify_resp = await client.post(f"{base}/verify", json=req_body)
            verify_resp.raise_for_status()
            verify_data = verify_resp.json()
        except Exception as exc:
            logger.warning("Fallo al verificar pago x402 (%s).", type(exc).__name__)
            return {"ok": False, "reason": "No se pudo verificar el pago con el facilitador x402."}

        if not verify_data.get("isValid"):
            reason = str(verify_data.get("invalidReason") or "Firma o fondos x402 inválidos.")
            return {"ok": False, "reason": reason}

        try:
            settle_resp = await client.post(f"{base}/settle", json=req_body)
            settle_resp.raise_for_status()
            settle_data = settle_resp.json()
        except Exception as exc:
            logger.warning("Fallo al liquidar pago x402 (%s).", type(exc).__name__)
            return {"ok": False, "reason": "No se pudo liquidar el pago con el facilitador x402."}

        if not settle_data.get("success"):
            reason = str(settle_data.get("errorReason") or "Liquidación x402 rechazada.")
            return {"ok": False, "reason": reason}

        tx_hash = str(settle_data.get("transaction") or "")
        payer = str(settle_data.get("payer") or verify_data.get("payer") or "")
        return {
            "ok": True,
            "tx_hash": tx_hash,
            "payer": payer,
            "settlement": settle_data,
            "payment_response_header": _b64_encode_json(settle_data),
        }
    finally:
        if owns_client:
            await client.aclose()
