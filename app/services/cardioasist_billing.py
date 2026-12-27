"""Servicios de monetización, planes, Mailjet, Pago Móvil BDV y puente SSO Komodo."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import time
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any

import httpx

from app.config import Settings
from app.exceptions import InvalidParameterError

logger = logging.getLogger("clinical_coding_es.cardioasist_billing")

EARLY_ADOPTER_MAX_SLOTS = 50
TRIAL_CASE_LIMIT = 5
TRIAL_DAYS = 30
DEMO_CASE_LIMIT = 25

CYCLE_DAYS: dict[str, int] = {
    "monthly": 30,
    "annual": 365,
}

CARDIOASIST_PLANS: dict[str, dict[str, Any]] = {
    "founder_courtesy": {
        "plan_tier": "founder_courtesy",
        "label": "Cortesía Fundador",
        "monthly_usd": 0.0,
        "annual_usd": 0.0,
        "description": "Acceso vitalicio sin límites (fundadora, superadmin e invitados).",
    },
    "pro": {
        "plan_tier": "pro",
        "label": "Pro Especialista",
        "monthly_usd": 19.0,
        "annual_usd": 179.0,
        "description": "Casos ilimitados, analítica O/E completa y exportación científica.",
    },
    "early_adopter": {
        "plan_tier": "early_adopter",
        "label": "Early Adopter",
        "monthly_usd": 12.0,
        "annual_usd": 119.0,
        "description": "Tarifa congelada para los primeros 50 cirujanos pagando (no lifetime).",
    },
    "resident": {
        "plan_tier": "resident",
        "label": "Residente / Fellow",
        "monthly_usd": 9.0,
        "annual_usd": 79.0,
        "description": "Tarifa especial tras validación manual de constancia en /ops/.",
    },
}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,48}$")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_SSO_NONCE_CACHE: OrderedDict[str, float] = OrderedDict()
_SSO_NONCE_MAX = 5000


def _parse_dt(val: Any) -> datetime | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=UTC)
    if isinstance(val, str):
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def normalize_username(raw: str) -> str:
    clean = raw.strip().lower()
    if not _USERNAME_RE.match(clean):
        raise InvalidParameterError(
            "El usuario debe tener entre 3 y 48 caracteres (letras, números, ., _, -)."
        )
    return clean


def normalize_email(raw: str) -> str:
    clean = raw.strip().lower()
    if len(clean) > 160 or not _EMAIL_RE.match(clean):
        raise InvalidParameterError("Correo electrónico inválido.")
    return clean


def normalize_country(raw: str) -> str:
    clean = (raw or "VE").strip().upper()
    if not _COUNTRY_RE.match(clean):
        raise InvalidParameterError("El país debe ser un código ISO-2 válido (ej. VE, ES, CO).")
    return clean


def validate_license_number(license_number: str) -> str:
    clean = (license_number or "").strip()
    if len(clean) < 4 or len(clean) > 40:
        raise InvalidParameterError(
            "El número de colegiado médico es obligatorio (entre 4 y 40 caracteres)."
        )
    alnum = re.sub(r"[^A-Za-z0-9]", "", clean)
    if len(alnum) < 3 or len(set(alnum.lower())) < 2:
        raise InvalidParameterError("Ingresa un número de colegiado médico válido.")
    return clean


def normalize_license_key(license_number: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", license_number or "").upper()


def compute_user_entitlements(
    user: dict[str, Any],
    active_case_count: int,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Calcula permisos, límites de casos y bloqueos de exportación de forma determinista."""
    ref_now = now or datetime.now(UTC)
    plan_tier = str(user.get("plan_tier") or "trial")
    audit_status = str(user.get("audit_status") or "pending_audit")
    billing_cycle = user.get("billing_cycle")
    is_early_adopter = bool(user.get("is_early_adopter"))
    case_limit_raw = user.get("trial_case_limit")
    trial_limit = int(case_limit_raw) if case_limit_raw is not None else TRIAL_CASE_LIMIT
    trial_ends_dt = _parse_dt(user.get("trial_ends_at"))
    sub_exp_dt = _parse_dt(user.get("subscription_expires_at"))

    is_suspended = (not bool(user.get("is_active", True))) or (audit_status == "suspended")
    is_demo = bool(user.get("is_demo")) or plan_tier == "demo"
    is_founder = plan_tier == "founder_courtesy" and not is_demo
    is_paid_active = (
        plan_tier in {"pro", "early_adopter", "resident"}
        and sub_exp_dt is not None
        and sub_exp_dt > ref_now
    )
    trial_expired = plan_tier == "trial" and trial_ends_dt is not None and trial_ends_dt <= ref_now
    trial_limit_reached = plan_tier == "trial" and active_case_count >= trial_limit
    demo_limit_reached = is_demo and int(active_case_count) >= DEMO_CASE_LIMIT

    trial_days_remaining: int | None = None
    if plan_tier == "trial" and trial_ends_dt is not None:
        delta_sec = (trial_ends_dt - ref_now).total_seconds()
        trial_days_remaining = max(0, int((delta_sec + 86399) // 86400)) if delta_sec > 0 else 0

    block_reason: str | None = None
    if is_suspended:
        can_create_case = False
        block_reason = "ACCOUNT_SUSPENDED"
    elif is_demo:
        if demo_limit_reached:
            can_create_case = False
            block_reason = "DEMO_CASE_LIMIT"
        else:
            can_create_case = True
    elif is_founder or is_paid_active:
        can_create_case = True
    elif plan_tier == "trial":
        if trial_expired:
            can_create_case = False
            block_reason = "TRIAL_EXPIRED"
        elif trial_limit_reached:
            can_create_case = False
            block_reason = "TRIAL_CASE_LIMIT"
        else:
            can_create_case = True
    else:
        can_create_case = False
        block_reason = "SUBSCRIPTION_EXPIRED"

    has_full_features = (not is_suspended) and (is_demo or is_founder or is_paid_active)

    return {
        "plan_tier": plan_tier,
        "billing_cycle": billing_cycle,
        "audit_status": audit_status,
        "is_early_adopter": is_early_adopter,
        "is_demo": is_demo,
        "is_sandbox": is_demo,
        "role": str(user.get("role") or "surgeon"),
        "is_founder": is_founder,
        "is_paid_active": is_paid_active,
        "is_suspended": is_suspended,
        "case_count": int(active_case_count),
        "case_limit": (
            DEMO_CASE_LIMIT
            if is_demo
            else (None if (is_founder or is_paid_active) else trial_limit)
        ),
        "trial_ends_at": trial_ends_dt.isoformat() if trial_ends_dt else None,
        "trial_days_remaining": trial_days_remaining,
        "subscription_expires_at": sub_exp_dt.isoformat() if sub_exp_dt else None,
        "can_create_case": can_create_case,
        "block_reason": block_reason,
        "can_scientific_export": has_full_features,
        "can_raw_backup_export": not is_suspended,
        "can_advanced_stats": has_full_features,
        "resident_eligible": audit_status == "resident_verified" or plan_tier == "resident",
    }


def resolve_checkout_price(
    *,
    requested_plan: str,
    billing_cycle: str,
    user: dict[str, Any],
    early_adopter_used: int,
    max_early_slots: int = EARLY_ADOPTER_MAX_SLOTS,
) -> tuple[str, float, bool]:
    """Devuelve (plan_efectivo, precio_usd, otorgar_early_adopter)."""
    if billing_cycle not in CYCLE_DAYS:
        raise InvalidParameterError("Ciclo de facturación inválido (usa 'monthly' o 'annual').")

    req = requested_plan.strip().lower()
    if req not in {"pro", "early_adopter", "resident"}:
        raise InvalidParameterError("Plan inválido para pago.")

    user_is_ea = bool(user.get("is_early_adopter"))
    slots_left = max(0, int(max_early_slots) - int(early_adopter_used))

    if req == "resident":
        if user.get("audit_status") != "resident_verified" and user.get("plan_tier") != "resident":
            raise InvalidParameterError(
                "La tarifa Residente / Fellow requiere validación previa de constancia en /ops/."
            )
        price = CARDIOASIST_PLANS["resident"][f"{billing_cycle}_usd"]
        return "resident", float(price), user_is_ea

    if req == "early_adopter":
        if not user_is_ea and slots_left <= 0:
            raise InvalidParameterError(
                "Los 50 cupos Early Adopter ya se agotaron. Selecciona el plan Pro."
            )
        price = CARDIOASIST_PLANS["early_adopter"][f"{billing_cycle}_usd"]
        return "early_adopter", float(price), True

    # req == "pro": si aún hay cupos o ya era early adopter, congelamos tarifa de fundador
    if user_is_ea:
        price = CARDIOASIST_PLANS["early_adopter"][f"{billing_cycle}_usd"]
        return "early_adopter", float(price), True
    price = CARDIOASIST_PLANS["pro"][f"{billing_cycle}_usd"]
    return "pro", float(price), False


def build_plans_catalog_response(
    *,
    user: dict[str, Any],
    entitlements: dict[str, Any],
    early_adopter_used: int,
    settings: Settings,
) -> dict[str, Any]:
    max_slots = int(settings.cardioasist_early_adopter_max_slots or EARLY_ADOPTER_MAX_SLOTS)
    remaining = max(0, max_slots - int(early_adopter_used))
    wallet = settings.pay_usdt_bsc_wallet.strip()
    return {
        "default_cycle": "annual",
        "early_adopter_used": int(early_adopter_used),
        "early_adopter_max": max_slots,
        "early_adopter_remaining": remaining,
        "resident_eligible": bool(entitlements.get("resident_eligible")),
        "user_is_early_adopter": bool(user.get("is_early_adopter")),
        "plans": [
            {
                "plan_tier": "early_adopter",
                "label": CARDIOASIST_PLANS["early_adopter"]["label"],
                "monthly_usd": 12.0,
                "annual_usd": 119.0,
                "available": bool(user.get("is_early_adopter")) or remaining > 0,
                "description": CARDIOASIST_PLANS["early_adopter"]["description"],
            },
            {
                "plan_tier": "pro",
                "label": CARDIOASIST_PLANS["pro"]["label"],
                "monthly_usd": 19.0,
                "annual_usd": 179.0,
                "available": True,
                "description": CARDIOASIST_PLANS["pro"]["description"],
            },
            {
                "plan_tier": "resident",
                "label": CARDIOASIST_PLANS["resident"]["label"],
                "monthly_usd": 9.0,
                "annual_usd": 79.0,
                "available": bool(entitlements.get("resident_eligible")),
                "description": CARDIOASIST_PLANS["resident"]["description"],
            },
        ],
        "enable_pago_movil": bool(settings.enable_cardioasist_pago_movil),
        "payment_methods": {
            "pago_movil_bdv": {
                "enabled": bool(settings.enable_cardioasist_pago_movil),
                "label": "Pago Móvil BDV (VES · BCV)",
                "market": "Venezuela",
            },
            "bsc_usdc": {
                "enabled": bool(wallet),
                "label": "USDC (BSC BEP-20 · UE/MiCA)",
                "token": "USDC",
                "network": "BNB Smart Chain (BEP-20)",
                "contract": settings.pay_usdc_bsc_contract,
                "wallet": wallet,
            },
            "bsc_usdt": {
                "enabled": bool(wallet),
                "label": "USDT (BSC BEP-20)",
                "token": "USDT",
                "network": "BNB Smart Chain (BEP-20)",
                "contract": settings.pay_usdt_bsc_contract,
                "wallet": wallet,
            },
            "depay_web3": {
                "enabled": bool(settings.depay_integration_id.strip()),
                "integration_id": settings.depay_integration_id.strip(),
            },
        },
        "entitlements": entitlements,
    }


async def send_password_reset_email(
    *,
    settings: Settings,
    to_email: str,
    display_name: str,
    reset_url: str,
    http_client: httpx.AsyncClient | None = None,
) -> bool:
    """Envía enlace de restablecimiento de contraseña vía Mailjet v3.1 (sin loguear token)."""
    api_key = settings.mailjet_api_key.strip()
    secret_key = settings.mailjet_secret_key.strip()
    if not api_key or not secret_key or not to_email:
        return False

    payload = {
        "Messages": [
            {
                "From": {
                    "Email": settings.mailjet_sender_email,
                    "Name": settings.mailjet_sender_name,
                },
                "To": [{"Email": to_email, "Name": display_name or "Colega"}],
                "Subject": "Restablece tu contraseña en CardioAsist",
                "TextPart": (
                    f"Hola {display_name},\n\n"
                    "Solicitaste restablecer tu contraseña en CardioAsist.\n"
                    f"Usa este enlace único (válido 15 minutos):\n{reset_url}\n\n"
                    "Si no solicitaste este cambio, puedes ignorar este correo."
                ),
            }
        ]
    }
    owns = http_client is None
    client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(6.0))
    try:
        resp = await client.post(
            "https://api.mailjet.com/v3.1/send",
            json=payload,
            auth=(api_key, secret_key),
        )
        return resp.status_code in (200, 201)
    except Exception as exc:
        logger.warning("Fallo envío Mailjet reset (%s).", type(exc).__name__)
        return False
    finally:
        if owns:
            await client.aclose()


async def send_clinical_telegram_alert(settings: Settings, text: str) -> bool:
    """Envía alerta operativa Telegram no bloqueante (cero PHI, cero contraseñas)."""
    if not settings.telegram_bot_token or not settings.admin_chat_id:
        return False
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.5)) as client:
            resp = await client.post(
                url,
                json={"chat_id": settings.admin_chat_id, "text": text},
            )
            return resp.status_code == 200
    except Exception as exc:
        logger.warning("No se pudo enviar alerta Telegram clínica (%s).", type(exc).__name__)
        return False


async def fetch_pago_movil_info(
    settings: Settings,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Obtiene tasa oficial BCV y coordenadas oficiales BDV 0102 del ecosistema Komodo."""
    endpoints = [
        f"{settings.komodo_pronosticos_internal_url}?action=datos_pago_movil_hosting",
        f"{settings.komodo_pronosticos_public_url}?action=datos_pago_movil_hosting",
    ]
    owns = http_client is None
    client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(4.5))
    try:
        for url in endpoints:
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("status") == "success":
                        raw_rate = float(data.get("bcv_usd_rate") or 0)
                        if raw_rate > 50000:
                            raw_rate = round(raw_rate / 10000.0, 4)
                        if raw_rate > 0:
                            return {
                                "status": "success",
                                "bcv_usd_rate": raw_rate,
                                "banco": str(data.get("banco") or "0102"),
                                "banco_nombre": str(
                                    data.get("banco_nombre") or "Banco de Venezuela"
                                ),
                                "cedula": str(data.get("cedula") or "V-10.307.503"),
                                "telefono": str(data.get("telefono") or "0424-9172266"),
                            }
            except Exception:
                continue
    finally:
        if owns:
            await client.aclose()

    return {
        "status": "unavailable",
        "bcv_usd_rate": 0.0,
        "banco": "0102",
        "banco_nombre": "Banco de Venezuela",
        "cedula": "V-10.307.503",
        "telefono": "0424-9172266",
    }


async def reconcile_pago_movil_reference(
    *,
    settings: Settings,
    reference: str,
    amount_usd: float,
    bcv_rate: float,
    user_id: int,
    username: str,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Concilia una referencia de Pago Móvil BDV vía HMAC-SHA256 contra Pronósticos."""
    clean_ref = re.sub(r"\D+", "", str(reference or ""))
    if len(clean_ref) < 4 or len(clean_ref) > 20:
        raise InvalidParameterError(
            "La referencia bancaria debe tener entre 4 y 20 dígitos numéricos."
        )
    secret = settings.komodo_sso_secret.strip()
    if not secret:
        return {
            "status": "error",
            "code": "PAGO_MOVIL_NOT_CONFIGURED",
            "message": "Conciliación Pago Móvil BDV no configurada en el servidor.",
        }
    if bcv_rate <= 0:
        return {
            "status": "error",
            "code": "BCV_UNAVAILABLE",
            "message": "No se pudo obtener la tasa oficial BCV en este momento.",
        }

    monto_bs = round(float(amount_usd) * float(bcv_rate), 2)
    action = "conciliar_pago_hosting"
    timestamp = str(int(time.time()))
    payload = {
        "referencia": clean_ref,
        "monto_bs": monto_bs,
        "user_id": int(user_id),
        "username": f"cardio:{username}",
    }
    raw_body = json.dumps(payload, separators=(",", ":"))
    sig = hmac.new(
        secret.encode("utf-8"),
        f"{action}:{timestamp}:{raw_body}".encode(),
        hashlib.sha256,
    ).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-SSO-Timestamp": timestamp,
        "X-SSO-Signature": sig,
        "X-Komodo-Auth": secret,
    }
    endpoints = [
        f"{settings.komodo_pronosticos_internal_url}?action={action}",
        f"{settings.komodo_pronosticos_public_url}?action={action}",
    ]

    owns = http_client is None
    client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(6.0))
    last_err = ""
    res_data: dict[str, Any] | None = None
    try:
        for url in endpoints:
            try:
                resp = await client.post(url, content=raw_body, headers=headers)
                res_data = resp.json()
                break
            except Exception as exc:
                last_err = type(exc).__name__
                continue
    finally:
        if owns:
            await client.aclose()

    if not res_data:
        return {
            "status": "error",
            "code": "BANK_UPSTREAM_UNAVAILABLE",
            "message": f"No se pudo contactar al verificador bancario ({last_err}).",
        }
    return {
        **res_data,
        "clean_ref": clean_ref,
        "amount_ves": monto_bs,
        "bcv_rate": bcv_rate,
    }


def validate_komodo_sso_token(
    token: str,
    secret: str,
    *,
    consume_nonce: bool = True,
) -> dict[str, Any] | None:
    """Valida token HMAC-SHA256 emitido por komodo-hosting/app/sso_manager.py."""
    clean_secret = (secret or "").strip()
    if not token or not clean_secret:
        return None
    try:
        padded = token.strip() + "=" * (-len(token.strip()) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        last_dot = raw.rfind(b".")
        if last_dot == -1:
            return None
        json_bytes = raw[:last_dot]
        sig_str = raw[last_dot + 1 :].decode("ascii")
        expected_sig = hmac.new(
            clean_secret.encode("utf-8"), json_bytes, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected_sig, sig_str):
            return None
        data = json.loads(json_bytes.decode("utf-8"))
        if not isinstance(data, dict) or not data.get("exp"):
            return None
        now_ts = time.time()
        if now_ts > float(data["exp"]):
            return None
        nonce = str(data.get("nonce") or "").strip()
        if consume_nonce and nonce:
            # Limpiar nonces vencidos
            expired_keys = [k for k, exp in _SSO_NONCE_CACHE.items() if exp <= now_ts]
            for k in expired_keys:
                _SSO_NONCE_CACHE.pop(k, None)
            if nonce in _SSO_NONCE_CACHE:
                return None
            while len(_SSO_NONCE_CACHE) >= _SSO_NONCE_MAX:
                _SSO_NONCE_CACHE.popitem(last=False)
            _SSO_NONCE_CACHE[nonce] = float(data["exp"]) + 60.0
        return data
    except Exception:
        return None
