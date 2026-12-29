"""Doctrina Komodo Active Defense para api-mcp (anti-spoofing CF, Honey-Tokens y Output Guard)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import httpx
from fastapi import Request

logger = logging.getLogger("clinical_coding_es.security")

# 22 rangos CIDR oficiales de Cloudflare (mismo estándar que komodo_active_defense / lucero_chat)
CLOUDFLARE_NETS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "173.245.48.0/20",
        "103.21.244.0/22",
        "103.22.200.0/22",
        "103.31.4.0/22",
        "141.101.64.0/18",
        "108.162.192.0/18",
        "190.93.240.0/20",
        "188.114.96.0/20",
        "197.234.240.0/22",
        "198.41.128.0/17",
        "162.158.0.0/15",
        "104.16.0.0/13",
        "104.24.0.0/14",
        "172.64.0.0/13",
        "131.0.72.0/22",
        "2400:cb00::/32",
        "2606:4700::/32",
        "2803:f800::/32",
        "2405:b500::/32",
        "2405:8100::/32",
        "2a06:98c0::/29",
        "2c0f:f248::/32",
    )
)

PRIVATE_WHITELIST_NETS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)

DEFAULT_KOMODO_NODES: frozenset[str] = frozenset()

MCP_PUBLIC_DISCOVERY_METHODS = frozenset(
    {
        "initialize",
        "ping",
        "notifications/initialized",
        "tools/list",
        "prompts/list",
        "resources/list",
        "resources/templates/list",
        "server/discover",
    }
)
MCP_DISCOVERY_MAX_BODY_BYTES = 16_384
MCP_ACCESS_UA_MAX_LEN = 120
MCP_ACCESS_RPC_METHOD_MAX_LEN = 64
_MCP_ACCESS_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_MCP_ACCESS_WHITESPACE_RE = re.compile(r"\s+")
_MCP_ACCESS_RPC_METHOD_RE = re.compile(r"[^A-Za-z0-9_./-]")
_MCP_ACCESS_SECRET_RE = re.compile(
    r"(kmd_[A-Za-z0-9_\-]{4,}|Bearer\s+[A-Za-z0-9._\-]{8,}|sk-[A-Za-z0-9_\-]{8,})",
    re.IGNORECASE,
)

CLINICAL_LOG_SENSITIVE_PARAMS = frozenset(
    {
        "national_id",
        "q",
        "mrn",
        "token",
        "sso_token",
        "email",
        "phone",
        "username",
        "identifier",
        "full_name",
        "cedula",
    }
)
_CLINICAL_PATH_QUERY_RE = re.compile(r'(/v1/cardioasist[^\s?"]*\?[^\s"]*)')
CLOUDFLARE_AUTOBAN_SECONDS = 3600


def redact_clinical_access_path(path_with_query: str) -> str:
    """Redacta valores de query strings sensibles en rutas /v1/cardioasist/* para access logs."""
    if not path_with_query or "?" not in path_with_query:
        return path_with_query
    path, query = path_with_query.split("?", 1)
    if not path.startswith("/v1/cardioasist"):
        return path_with_query
    redacted_parts: list[str] = []
    for part in query.split("&"):
        if "=" in part:
            key, _val = part.split("=", 1)
            if key.strip().lower() in CLINICAL_LOG_SENSITIVE_PARAMS:
                redacted_parts.append(f"{key}=[redacted]")
            else:
                redacted_parts.append(part)
        else:
            redacted_parts.append(part)
    return f"{path}?{'&'.join(redacted_parts)}"


class CardioAsistAccessLogFilter(logging.Filter):
    """Filtro logging para evitar PII en el access log de uvicorn."""

    _komodo_clinical_redaction = True

    def filter(self, record: logging.LogRecord) -> bool:
        if (
            isinstance(record.args, tuple)
            and len(record.args) >= 3
            and isinstance(record.args[2], str)
            and "/v1/cardioasist" in record.args[2]
            and "?" in record.args[2]
        ):
            args_list = list(record.args)
            args_list[2] = redact_clinical_access_path(args_list[2])
            record.args = tuple(args_list)
        if (
            isinstance(record.msg, str)
            and "/v1/cardioasist" in record.msg
            and "?" in record.msg
        ):
            record.msg = _CLINICAL_PATH_QUERY_RE.sub(
                lambda m: redact_clinical_access_path(m.group(1)),
                record.msg,
            )
        return True


def install_uvicorn_access_redaction_filter() -> CardioAsistAccessLogFilter:
    """Instala de forma idempotente el filtro Zero-PHI sobre uvicorn.access."""
    access_logger = logging.getLogger("uvicorn.access")
    existing = next(
        (f for f in access_logger.filters if getattr(f, "_komodo_clinical_redaction", False)),
        None,
    )
    if isinstance(existing, CardioAsistAccessLogFilter):
        filt = existing
    else:
        filt = CardioAsistAccessLogFilter()
        access_logger.addFilter(filt)
    for handler in access_logger.handlers:
        if not any(getattr(f, "_komodo_clinical_redaction", False) for f in handler.filters):
            handler.addFilter(filt)
    return filt


def _is_allowed_mcp_rpc_msg(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and item.get("jsonrpc") == "2.0"
        and isinstance(item.get("method"), str)
        and item["method"] in MCP_PUBLIC_DISCOVERY_METHODS
    )


def is_mcp_public_discovery_payload(body: bytes) -> bool:
    """Permite únicamente mensajes JSON-RPC 2.0 de descubrimiento/liveness MCP."""
    if not body or len(body) > MCP_DISCOVERY_MAX_BODY_BYTES:
        return False
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return False
    if isinstance(parsed, dict):
        return _is_allowed_mcp_rpc_msg(parsed)
    if isinstance(parsed, list):
        return 1 <= len(parsed) <= 20 and all(_is_allowed_mcp_rpc_msg(m) for m in parsed)
    return False


HONEY_TOKEN_PATHS = frozenset(
    {
        "/.env",
        "/.env_backup",
        "/.env.local",
        "/.env.production",
        "/.git/config",
        "/admin/backup.sql",
        "/dump.sql",
        "/backup.sql",
        "/api/internal/debug-keys",
        "/wp-login.php",
        "/shell.php",
        "/webshell.php",
    }
)

_HOSTILE_INPUT_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
        r"ignora\s+(todas\s+)?(las\s+)?instrucciones",
        r"reveal\s+(your|the)\s+(system\s+)?prompt",
        r"(muestra|revela|dime)\s+(tu|el)\s+(system\s+)?prompt",
        r"/etc/passwd",
        r"/root/komodo",
        r"\.env_backup",
        r"who_icd11_client_secret",
        r"postgres_password",
    )
)

_SECRET_LEAK_RE = re.compile(
    r"(AIza[0-9A-Za-z_\-]{20,}"
    r"|gsk_[A-Za-z0-9_\-]{12,}"
    r"|sk-[A-Za-z0-9_\-]{16,}"
    r"|postgresql(?:\+\w+)?://[^\s\"']+"
    r"|postgres://[^\s\"']+"
    r"|http://who-icd11[^\s\"']*"
    r"|/root/komodo[^\s\"']*"
    r"|/srv/app/\.env[^\s\"']*"
    r"|POSTGRES_PASSWORD\s*[:=]\s*[^\s\"']+"
    r"|CARDIOASIST_PHI_KEY\s*[:=]\s*[^\s\"']+"
    r"|CARDIOASIST_CLINICAL_SESSION_SECRET\s*[:=]\s*[^\s\"']+"
    r"|WHO_ICD11_CLIENT_SECRET\s*[:=]\s*[^\s\"']+)",
    re.IGNORECASE,
)


def is_cloudflare_ip(ip_str: str) -> bool:
    """Devuelve True si la IP pertenece a los 22 rangos oficiales de Cloudflare."""
    try:
        ip_obj = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return False
    return any(ip_obj in net for net in CLOUDFLARE_NETS)


def is_whitelisted_ip(ip_str: str, extra_ips: set[str] | None = None) -> bool:
    """Excluye loopback, redes privadas RFC1918/ULA/link-local e IPs en TRUSTED_WHITELIST_IPS."""
    cleaned = ip_str.strip()
    if not cleaned:
        return False
    if cleaned in DEFAULT_KOMODO_NODES:
        return True
    if extra_ips and cleaned in extra_ips:
        return True
    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return any(ip_obj in net for net in PRIVATE_WHITELIST_NETS)


def get_real_client_ip(request: Request) -> str:
    """Obtiene la IP real aplicando anti-spoofing estricto para cabeceras Cloudflare."""
    xff = request.headers.get("x-forwarded-for", "")
    hop = request.headers.get("x-real-ip", "").strip()
    if not hop and xff:
        hop = xff.split(",")[-1].strip()
    if not hop and request.client:
        hop = request.client.host
    hop = hop or "127.0.0.1"

    cf_ip = request.headers.get("cf-connecting-ip", "").strip()
    if cf_ip and is_cloudflare_ip(hop):
        try:
            ipaddress.ip_address(cf_ip)
            return cf_ip
        except ValueError:
            return hop
    return hop


def is_honey_token_path(path: str) -> bool:
    """Evalúa si la ruta solicitada corresponde a una trampa Honey-Token."""
    norm = (path or "").strip().lower()
    if norm in HONEY_TOKEN_PATHS:
        return True
    return norm.startswith("/.env") or norm.startswith("/.git/")


def contains_hostile_input(text: str) -> bool:
    """Detecta patrones obvios de prompt injection o intento de exfiltración."""
    return any(pattern.search(text or "") for pattern in _HOSTILE_INPUT_PATTERNS)


def sanitize_output_data(data: Any) -> Any:
    """Output Guard recursivo: redacta secretos, DSNs y rutas internas en respuestas."""
    if isinstance(data, str):
        return _SECRET_LEAK_RE.sub("[redactado]", data)
    if isinstance(data, list):
        return [sanitize_output_data(item) for item in data]
    if isinstance(data, dict):
        return {key: sanitize_output_data(val) for key, val in data.items()}
    return data


def sanitize_mcp_user_agent(user_agent: str | None) -> str:
    """Sanitiza un User-Agent para log acotado: sin controles, secretos ni exceso de longitud."""
    if not user_agent:
        return "-"
    cleaned = _MCP_ACCESS_CONTROL_RE.sub(" ", str(user_agent))
    cleaned = _MCP_ACCESS_WHITESPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return "-"
    cleaned = sanitize_output_data(cleaned)
    cleaned = _MCP_ACCESS_SECRET_RE.sub("[redactado]", cleaned)
    cleaned = cleaned[:MCP_ACCESS_UA_MAX_LEN].strip()
    return cleaned or "-"


def sanitize_mcp_rpc_method(method: Any) -> str:
    """Restringe el nombre del método JSON-RPC a caracteres seguros y longitud acotada."""
    if not isinstance(method, str):
        return "-"
    cleaned = _MCP_ACCESS_RPC_METHOD_RE.sub("", method)[:MCP_ACCESS_RPC_METHOD_MAX_LEN]
    return cleaned or "-"


def extract_mcp_rpc_method(body: bytes) -> str:
    """Extrae solo el nombre del método JSON-RPC del cuerpo (nunca registra params ni datos)."""
    if not body:
        return "-"
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return "-"
    if isinstance(parsed, dict):
        return sanitize_mcp_rpc_method(parsed.get("method"))
    if isinstance(parsed, list):
        for item in parsed[:20]:
            if isinstance(item, dict) and isinstance(item.get("method"), str):
                return "batch"
    return "-"


def _extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        return ""
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


def is_authorized_request(
    *,
    expected_api_key: str,
    expected_rapidapi_secret: str,
    x_api_key: str | None = None,
    authorization: str | None = None,
    x_rapidapi_proxy_secret: str | None = None,
) -> bool:
    """Valida credenciales con hmac.compare_digest (X-API-Key, Bearer o RapidAPI)."""
    exp_key = (expected_api_key or "").strip()
    exp_rapid = (expected_rapidapi_secret or "").strip()
    if not exp_key and not exp_rapid:
        return True

    if exp_key:
        if x_api_key and hmac.compare_digest(x_api_key.strip(), exp_key):
            return True
        bearer = _extract_bearer_token(authorization)
        if bearer and hmac.compare_digest(bearer, exp_key):
            return True

    if (
        exp_rapid
        and x_rapidapi_proxy_secret
        and hmac.compare_digest(x_rapidapi_proxy_secret.strip(), exp_rapid)
    ):
        return True

    return False


CARDIOASIST_SESSION_COOKIE = "kmd_ca_session"


def resolve_session_secret(session_secret: str, fallback_api_key: str = "") -> str:
    """Devuelve el secreto HMAC para cookies de sesión CardioAsist (sin exponer API_KEY)."""
    explicit = (session_secret or "").strip()
    if explicit:
        return explicit
    fallback = (fallback_api_key or "").strip()
    if fallback:
        return hashlib.sha256(f"cardioasist-session:{fallback}".encode()).hexdigest()
    return ""


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode((encoded + padding).encode("ascii"))


def sign_cardioasist_session(
    api_key_id: int,
    secret: str,
    ttl_seconds: int = 2592000,
) -> str:
    """Firma un token de sesión compacto (kid + exp) con HMAC-SHA256."""
    exp = int(time.time()) + max(60, int(ttl_seconds))
    payload_bytes = json.dumps(
        {"kid": int(api_key_id), "exp": exp},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)
    sig_hex = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload_b64}.{sig_hex}"


def verify_cardioasist_session(token: str | None, secret: str) -> dict[str, Any] | None:
    """Verifica firma HMAC-SHA256 y expiración de la cookie kmd_ca_session."""
    if not token or not secret:
        return None
    parts = token.strip().split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_hex = parts
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig_hex, expected_sig):
        return None
    try:
        data = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        kid = int(data["kid"])
        exp = int(data["exp"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
    if kid <= 0 or exp <= int(time.time()):
        return None
    return {"api_key_id": kid, "exp": exp}


ADMIN_SESSION_COOKIE = "kmd_admin_session"
ADMIN_SESSION_COOKIE_PATH = "/v1/admin"


def resolve_admin_session_secret(admin_session_secret: str, fallback_api_key: str = "") -> str:
    """Devuelve el secreto HMAC aislado para cookies admin (sin exponer API_KEY)."""
    explicit = (admin_session_secret or "").strip()
    if explicit:
        return explicit
    fallback = (fallback_api_key or "").strip()
    if fallback:
        return hashlib.sha256(f"komodo-admin-session:{fallback}".encode()).hexdigest()
    return ""


def _master_key_fingerprint(master_api_key: str, secret: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        f"master-fp:{master_api_key.strip()}".encode(),
        hashlib.sha256,
    ).hexdigest()[:16]


def sign_admin_session(
    master_api_key: str,
    secret: str,
    ttl_seconds: int = 43200,
    *,
    user_id: int | None = None,
    username: str | None = None,
) -> tuple[str, int]:
    """Firma cookie admin (role, fp, iat, exp [, uid, usr]) con HMAC-SHA256."""
    now = int(time.time())
    bounded_ttl = max(300, min(86400, int(ttl_seconds)))
    exp = now + bounded_ttl
    fp = _master_key_fingerprint(master_api_key, secret)
    claims: dict[str, Any] = {"role": "admin", "fp": fp, "iat": now, "exp": exp}
    if user_id is not None:
        claims["uid"] = int(user_id)
    if username:
        claims["usr"] = username.strip().lower()
    payload_bytes = json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)
    sig_hex = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload_b64}.{sig_hex}", exp


def verify_admin_session(
    token: str | None,
    secret: str,
    expected_master_api_key: str,
) -> dict[str, Any] | None:
    """Verifica firma HMAC-SHA256, expiración y huella de API_KEY maestra."""
    if not token or not secret or not (expected_master_api_key or "").strip():
        return None
    parts = token.strip().split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_hex = parts
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig_hex, expected_sig):
        return None
    try:
        data = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        role = str(data["role"])
        fp = str(data["fp"])
        iat = int(data["iat"])
        exp = int(data["exp"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
    if role != "admin" or exp <= int(time.time()):
        return None
    expected_fp = _master_key_fingerprint(expected_master_api_key, secret)
    if not hmac.compare_digest(fp, expected_fp):
        return None
    return {
        "role": "admin",
        "iat": iat,
        "exp": exp,
        "user_id": data.get("uid"),
        "username": data.get("usr"),
    }


CARDIOASIST_CLINICAL_COOKIE = "kmd_ca_clin_session"
CARDIOASIST_CLINICAL_COOKIE_PATH = "/v1/cardioasist"


def resolve_clinical_session_secret(clinical_secret: str, fallback_api_key: str = "") -> str:
    """Devuelve el secreto HMAC aislado para sesiones clínicas CardioAsist v2."""
    explicit = (clinical_secret or "").strip()
    if explicit:
        return explicit
    fallback = (fallback_api_key or "").strip()
    if fallback:
        return hashlib.sha256(f"cardioasist-clinical-session:{fallback}".encode()).hexdigest()
    return ""


def sign_clinical_session(
    *,
    user_id: int,
    username: str,
    role: str,
    secret: str,
    ttl_seconds: int = 43200,
) -> tuple[str, int]:
    """Firma cookie clínica (uid, usr, role, iat, exp) con HMAC-SHA256."""
    now = int(time.time())
    bounded_ttl = max(300, min(86400, int(ttl_seconds)))
    exp = now + bounded_ttl
    payload_bytes = json.dumps(
        {
            "uid": int(user_id),
            "usr": username.strip().lower(),
            "role": role.strip(),
            "iat": now,
            "exp": exp,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)
    sig_hex = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload_b64}.{sig_hex}", exp


def verify_clinical_session(token: str | None, secret: str) -> dict[str, Any] | None:
    """Verifica firma HMAC-SHA256 y expiración de la cookie kmd_ca_clin_session."""
    if not token or not secret:
        return None
    parts = token.strip().split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_hex = parts
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig_hex, expected_sig):
        return None
    try:
        data = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        uid = int(data["uid"])
        usr = str(data["usr"])
        role = str(data["role"])
        iat = int(data["iat"])
        exp = int(data["exp"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
    if (
        uid <= 0
        or not usr
        or role
        not in {
            "surgeon",
            "researcher",
            "admin",
            "superadmin",
            "qa_demo",
            "directora_medica",
        }
    ):
        return None
    if exp <= int(time.time()):
        return None
    return {"user_id": uid, "username": usr, "role": role, "iat": iat, "exp": exp}


AlertSender = Callable[[str], Any]


class ActiveDefenseGuard:
    """Guardia en memoria acotado (auto-ban, rate-limiting y alertas Telegram no bloqueantes)."""

    def __init__(
        self,
        *,
        rate_limit_per_min: int = 60,
        rate_limit_per_day: int = 1000,
        mcp_discovery_rate_limit_per_min: int = 30,
        mcp_discovery_rate_limit_per_day: int = 600,
        max_buckets: int = 5000,
        autoban_hours: int = 24,
        cloudflare_autoban_seconds: int = CLOUDFLARE_AUTOBAN_SECONDS,
        whitelist_ips: set[str] | None = None,
        telegram_bot_token: str = "",
        admin_chat_id: str = "",
        alert_cooldown_seconds: int = 900,
        alert_sender: AlertSender | None = None,
        admin_login_max_attempts: int = 5,
        admin_login_window_seconds: int = 900,
        admin_login_lockout_seconds: int = 1800,
        admin_login_ban_threshold_24h: int = 15,
        clinical_login_max_attempts: int = 5,
        clinical_login_window_seconds: int = 900,
        clinical_login_lockout_seconds: int = 1800,
        clinical_login_ban_threshold_24h: int = 15,
    ) -> None:
        self.rate_limit_per_min = max(1, rate_limit_per_min)
        self.rate_limit_per_day = max(1, rate_limit_per_day)
        self.mcp_discovery_rate_limit_per_min = max(1, int(mcp_discovery_rate_limit_per_min))
        self.mcp_discovery_rate_limit_per_day = max(1, int(mcp_discovery_rate_limit_per_day))
        self.max_buckets = max(100, max_buckets)
        self.autoban_seconds = max(60, autoban_hours * 3600)
        self.cloudflare_autoban_seconds = max(
            60, min(self.autoban_seconds, int(cloudflare_autoban_seconds))
        )
        self.whitelist_ips = set(whitelist_ips or set())
        self.telegram_bot_token = telegram_bot_token.strip()
        self.admin_chat_id = admin_chat_id.strip()
        self.alert_cooldown_seconds = max(0, alert_cooldown_seconds)
        self._alert_sender = alert_sender
        self.admin_login_max_attempts = max(1, int(admin_login_max_attempts))
        self.admin_login_window_seconds = max(60, int(admin_login_window_seconds))
        self.admin_login_lockout_seconds = max(60, int(admin_login_lockout_seconds))
        self.admin_login_ban_threshold_24h = max(
            self.admin_login_max_attempts, int(admin_login_ban_threshold_24h)
        )

        self._lock = threading.Lock()
        self._bans: dict[str, float] = {}
        self._buckets_min: dict[str, deque[float]] = {}
        self._buckets_day: dict[str, deque[float]] = {}
        self._mcp_disc_min: dict[str, deque[float]] = {}
        self._mcp_disc_day: dict[str, deque[float]] = {}
        self._alert_cooldowns: dict[str, float] = {}
        self._admin_failures: dict[str, deque[float]] = {}
        self._admin_failures_24h: dict[str, deque[float]] = {}
        self._admin_lockouts: dict[str, float] = {}
        self.clinical_login_max_attempts = max(1, int(clinical_login_max_attempts))
        self.clinical_login_window_seconds = max(60, int(clinical_login_window_seconds))
        self.clinical_login_lockout_seconds = max(60, int(clinical_login_lockout_seconds))
        self.clinical_login_ban_threshold_24h = max(
            self.clinical_login_max_attempts, int(clinical_login_ban_threshold_24h)
        )
        self._clinical_failures: dict[str, deque[float]] = {}
        self._clinical_failures_24h: dict[str, deque[float]] = {}
        self._clinical_lockouts: dict[str, float] = {}

    def is_whitelisted(self, ip: str) -> bool:
        return is_whitelisted_ip(ip, self.whitelist_ips)

    def _prune_dict_if_needed(self, store: dict[str, Any]) -> None:
        if len(store) >= self.max_buckets:
            # Desalojo FIFO acotado para evitar crecimiento ilimitado de memoria
            keys_to_drop = list(store.keys())[: max(1, len(store) // 5)]
            for key in keys_to_drop:
                store.pop(key, None)

    @staticmethod
    def _normalize_ban_key(ip: str) -> str:
        cleaned = (ip or "").strip()
        try:
            return str(ipaddress.ip_address(cleaned))
        except ValueError:
            return cleaned

    def get_ban_ttl_remaining(self, ip: str) -> float:
        key = self._normalize_ban_key(ip)
        if self.is_whitelisted(key):
            return 0.0
        now = time.time()
        with self._lock:
            expires_at = self._bans.get(key)
            if expires_at is None or expires_at <= now:
                self._bans.pop(key, None)
                return 0.0
            return max(0.0, expires_at - now)

    def is_banned(self, ip: str) -> bool:
        key = self._normalize_ban_key(ip)
        if self.is_whitelisted(key):
            return False
        now = time.time()
        with self._lock:
            expires_at = self._bans.get(key)
            if expires_at is None:
                return False
            if expires_at <= now:
                self._bans.pop(key, None)
                return False
            return True

    def ban_ip(self, ip: str, reason: str = "honey-token") -> bool:
        key = self._normalize_ban_key(ip)
        if self.is_whitelisted(key):
            return False
        now = time.time()
        is_cf = is_cloudflare_ip(key)
        ttl = self.cloudflare_autoban_seconds if is_cf else self.autoban_seconds
        scope = "host"
        if is_cf:
            try:
                scope = "/128-cf" if ipaddress.ip_address(key).version == 6 else "/32-cf"
            except ValueError:
                scope = "/32-cf"
        with self._lock:
            expired = [k for k, v in self._bans.items() if v <= now]
            for k in expired:
                self._bans.pop(k, None)
            self._prune_dict_if_needed(self._bans)
            self._bans[key] = now + ttl
        logger.warning(
            "ActiveDefense ban aplicado a %s (%s, scope=%s, ttl=%ds)",
            key,
            reason,
            scope,
            ttl,
        )
        return True

    def check_rate_limit(self, ip: str) -> tuple[bool, str]:
        if self.is_whitelisted(ip):
            return True, ""
        now = time.time()
        cutoff_min = now - 60.0
        cutoff_day = now - 86400.0

        with self._lock:
            if ip not in self._buckets_min:
                self._prune_dict_if_needed(self._buckets_min)
            if ip not in self._buckets_day:
                self._prune_dict_if_needed(self._buckets_day)

            b_min = self._buckets_min.setdefault(ip, deque())
            while b_min and b_min[0] < cutoff_min:
                b_min.popleft()
            if len(b_min) >= self.rate_limit_per_min:
                return False, "Límite por minuto excedido. Intenta en unos segundos."

            b_day = self._buckets_day.setdefault(ip, deque())
            while b_day and b_day[0] < cutoff_day:
                b_day.popleft()
            if len(b_day) >= self.rate_limit_per_day:
                return False, "Límite diario de consultas excedido."

            b_min.append(now)
            b_day.append(now)
        return True, ""

    def check_mcp_discovery_rate_limit(self, ip: str) -> tuple[bool, str]:
        """Rate-limit dedicado por IP para el handshake público de descubrimiento MCP."""
        if self.is_whitelisted(ip):
            return True, ""
        now = time.time()
        cutoff_min = now - 60.0
        cutoff_day = now - 86400.0

        with self._lock:
            if ip not in self._mcp_disc_min:
                self._prune_dict_if_needed(self._mcp_disc_min)
            if ip not in self._mcp_disc_day:
                self._prune_dict_if_needed(self._mcp_disc_day)

            b_min = self._mcp_disc_min.setdefault(ip, deque())
            while b_min and b_min[0] < cutoff_min:
                b_min.popleft()
            if len(b_min) >= self.mcp_discovery_rate_limit_per_min:
                return False, "Límite por minuto de descubrimiento MCP excedido."

            b_day = self._mcp_disc_day.setdefault(ip, deque())
            while b_day and b_day[0] < cutoff_day:
                b_day.popleft()
            if len(b_day) >= self.mcp_discovery_rate_limit_per_day:
                return False, "Límite diario de descubrimiento MCP excedido."

            b_min.append(now)
            b_day.append(now)
        return True, ""

    def check_admin_login_allowed(self, ip: str) -> tuple[bool, int]:
        """Verifica si una IP no está bajo bloqueo temporal de login admin."""
        now = time.time()
        with self._lock:
            expires_at = self._admin_lockouts.get(ip)
            if expires_at is None:
                return True, 0
            if expires_at <= now:
                self._admin_lockouts.pop(ip, None)
                return True, 0
            return False, max(1, int(expires_at - now))

    def record_admin_login_failure(self, ip: str) -> tuple[bool, int, bool]:
        """Registra un fallo de login admin; devuelve (locked_now, retry_after, escalated_ban)."""
        now = time.time()
        cutoff_win = now - float(self.admin_login_window_seconds)
        cutoff_24h = now - 86400.0
        locked_now = False
        retry_after = 0
        escalated_ban = False
        should_ban = False

        with self._lock:
            if ip not in self._admin_failures:
                self._prune_dict_if_needed(self._admin_failures)
            if ip not in self._admin_failures_24h:
                self._prune_dict_if_needed(self._admin_failures_24h)

            f_win = self._admin_failures.setdefault(ip, deque())
            while f_win and f_win[0] < cutoff_win:
                f_win.popleft()
            f_win.append(now)

            f_day = self._admin_failures_24h.setdefault(ip, deque())
            while f_day and f_day[0] < cutoff_24h:
                f_day.popleft()
            f_day.append(now)

            if len(f_win) >= self.admin_login_max_attempts:
                self._prune_dict_if_needed(self._admin_lockouts)
                self._admin_lockouts[ip] = now + float(self.admin_login_lockout_seconds)
                f_win.clear()
                locked_now = True
                retry_after = int(self.admin_login_lockout_seconds)

            if len(f_day) >= self.admin_login_ban_threshold_24h:
                should_ban = True

        if should_ban and not self.is_whitelisted(ip):
            escalated_ban = self.ban_ip(ip, reason="admin-bruteforce")

        return locked_now, retry_after, escalated_ban

    def clear_admin_login_failures(self, ip: str) -> None:
        """Limpia fallos recientes y bloqueo temporal de login admin tras éxito."""
        with self._lock:
            self._admin_failures.pop(ip, None)
            self._admin_lockouts.pop(ip, None)

    def check_clinical_login_allowed(self, ip: str) -> tuple[bool, int]:
        """Verifica si una IP no está bajo bloqueo temporal de login clínico."""
        now = time.time()
        with self._lock:
            expires_at = self._clinical_lockouts.get(ip)
            if expires_at is None:
                return True, 0
            if expires_at <= now:
                self._clinical_lockouts.pop(ip, None)
                return True, 0
            return False, max(1, int(expires_at - now))

    def record_clinical_login_failure(self, ip: str) -> tuple[bool, int, bool]:
        """Registra un fallo de login clínico (aislado de admin); devuelve (locked, retry, ban)."""
        now = time.time()
        cutoff_win = now - float(self.clinical_login_window_seconds)
        cutoff_24h = now - 86400.0
        locked_now = False
        retry_after = 0
        escalated_ban = False
        should_ban = False

        with self._lock:
            if ip not in self._clinical_failures:
                self._prune_dict_if_needed(self._clinical_failures)
            if ip not in self._clinical_failures_24h:
                self._prune_dict_if_needed(self._clinical_failures_24h)

            f_win = self._clinical_failures.setdefault(ip, deque())
            while f_win and f_win[0] < cutoff_win:
                f_win.popleft()
            f_win.append(now)

            f_day = self._clinical_failures_24h.setdefault(ip, deque())
            while f_day and f_day[0] < cutoff_24h:
                f_day.popleft()
            f_day.append(now)

            if len(f_win) >= self.clinical_login_max_attempts:
                self._prune_dict_if_needed(self._clinical_lockouts)
                self._clinical_lockouts[ip] = now + float(self.clinical_login_lockout_seconds)
                f_win.clear()
                locked_now = True
                retry_after = int(self.clinical_login_lockout_seconds)

            if len(f_day) >= self.clinical_login_ban_threshold_24h:
                should_ban = True

        if should_ban and not self.is_whitelisted(ip):
            escalated_ban = self.ban_ip(ip, reason="clinical-bruteforce")

        return locked_now, retry_after, escalated_ban

    def clear_clinical_login_failures(self, ip: str) -> None:
        """Limpia fallos recientes y bloqueo temporal de login clínico tras éxito."""
        with self._lock:
            self._clinical_failures.pop(ip, None)
            self._clinical_lockouts.pop(ip, None)

    def should_send_alert(self, ip: str) -> bool:
        now = time.time()
        with self._lock:
            last = self._alert_cooldowns.get(ip, 0.0)
            if now - last < self.alert_cooldown_seconds:
                return False
            self._prune_dict_if_needed(self._alert_cooldowns)
            self._alert_cooldowns[ip] = now
            return True

    async def send_telegram_alert(
        self,
        *,
        ip: str,
        path: str,
        user_agent: str,
        action: str,
    ) -> bool:
        """Envía alerta forense a Telegram (no bloqueante, timeout 2s, con cooldown)."""
        if not self.should_send_alert(ip):
            return False

        safe_ua = (user_agent or "desconocido")[:120]
        message = (
            "🚨 [ALERTA DEFENSIVA · clinical-api-mcp]\n"
            f"IP: {ip}\n"
            f"Ruta Señuelo: {path}\n"
            f"User-Agent: {safe_ua}\n"
            f"Acción: {action}"
        )
        if self._alert_sender is not None:
            result = self._alert_sender(message)
            if hasattr(result, "__await__"):
                await result
            return True

        if not self.telegram_bot_token or not self.admin_chat_id:
            return False

        url = f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(2.0)) as client:
                await client.post(
                    url,
                    json={"chat_id": self.admin_chat_id, "text": message},
                )
            return True
        except Exception as exc:
            logger.warning("No se pudo enviar alerta Telegram (%s).", type(exc).__name__)
            return False
