"""Asistente IA contextual de CardioAsist con escudo Zero-PHI, rate limit y fallback local."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from datetime import UTC, date, datetime
from typing import Any

import httpx

from app.config import Settings
from app.security import contains_hostile_input, sanitize_output_data

logger = logging.getLogger("clinical_coding_es.cardioasist_assist")

ASSIST_DISCLAIMER = "Apoyo operativo y de codificación; no sustituye el criterio médico."
ASSIST_PHI_NOTICE = "No ingreses nombres, cédulas ni datos identificables de pacientes."
SUPPORT_WHATSAPP_DISPLAY = "+58 412 498 7913"
SUPPORT_WHATSAPP_URL = "https://wa.me/584124987913"

MAX_MESSAGE_LEN = 800
MAX_OUTPUT_LEN = 1400

_PHI_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\b[VEJPG](?:[-\s.]?\d){6,9}\b",
        r"\bP-[A-Z0-9]{5,18}\b",
        r"\bID-[A-Z0-9]{4,20}\b",
        r"\b(?:dni|nie|rut|curp|documento\s+de\s+identidad)\s*[:#]?\s*(?=[A-Z0-9.\-]*\d)[A-Z0-9.\-]{5,20}\b",
        r"\b(?:pasaporte|passport)\s*[:#]?\s*(?=[A-Z0-9]*\d)[A-Z0-9]{5,18}\b",
        r"\b(?:c[eé]dula|cedula|ci|v-?|e-?)\s*[:#]?\s*\d{1,2}[.\s]?\d{3}[.\s]?\d{3}\b",
        r"\b(?:historia\s*cl[ií]nica|n\.?[º°]?\s*hc|mrn)\s*[:#-]?\s*(?=[A-Z0-9\-]*\d)[A-Z0-9\-]{3,20}\b",
        r"\bhc\s*[:#-]\s*(?=[A-Z0-9\-]*\d)[A-Z0-9\-]{3,20}\b",
        r"\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b",
        r"(?:\+?58[\s-]?)?(?:0)?4(?:12|14|16|24|26)[\s-]?\d{3}[\s-]?\d{4}\b",
        r"(?<!\d)\+\d{10,15}(?!\d)",
        r"\b\d{3}-\d{2}-\d{4}\b",
    )
)

_EXTRA_INJECTION_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"system\s*prompt",
        r"act[uú]a\s+como\s+(?:un\s+)?(?:modelo|asistente)\s+sin\s+reglas",
        r"jailbreak",
        r"developer\s+mode",
    )
)

_PROVIDER_RE = re.compile(
    r"\b(?:gemini|google\s+ai|groq|openai|chatgpt|llama|qwen|gpt-?oss|claude|anthropic|ollama)\b",
    re.IGNORECASE,
)
_INTERNAL_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\[^\s\"']+|/(?:root|srv|etc|home|var|opt)/[^\s\"']+)",
    re.IGNORECASE,
)

_FALLBACK_TOPICS: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("plan", "precio", "suscrip", "activar", "pago", "upgrade", "early", "pro"),
        "Los planes de CardioAsist se gestionan en /pricing. La prueba inicial permite 5 "
        "casos durante 30 días; Early Adopter, Pro y Residente habilitan casos ilimitados y "
        "exportación científica. Si tu cuenta está en Modo QA / Demo (is_demo), la facturación "
        "está deshabilitada y los contadores QA-CM / QA-CV quedan aislados.",
    ),
    (
        ("cie-10", "cie10", "cie-11", "cie11", "loinc", "cima", "codific", "código", "codigo"),
        "Para buscar códigos oficiales usa la pestaña Códigos (CIE-10-ES, CIE-11, LOINC) y "
        "AEMPS CIMA en Fármacos. En el editor del caso, el diagnóstico principal admite CIE-10 "
        "o CIE-11 y el procedimiento quirúrgico usa CIE-10-PCS. Verifica siempre el código "
        "sugerido contra la ficha oficial antes de guardar.",
    ),
    (
        ("cm-", "cv-", "médico", "medico", "quirúrgic", "quirurgic", "manejo", "convertir"),
        "El manejo Médico / No Qx genera códigos CM- (evaluación y plan médico) y el manejo "
        "Quirúrgico genera CV- (con pestañas Pre-op, Intra-op y Post-op). Un caso médico puede "
        "convertirse a quirúrgico desde la ficha abierta si aparece indicación operatoria.",
    ),
    (
        ("pre-op", "preop", "intra", "post", "seguimiento", "follow", "euroscore"),
        "Flujo recomendado: 1. Identificación, 2. Pre-op/Evaluación, 3. Intra-op (solo CV-), "
        "4. Post-op/Evolución. Los seguimientos se registran con hitos 30d/6m/1a (CV-) o "
        "1m/3m/6m/1a (CM-). En fase Pre-op el procedimiento puede completarse después.",
    ),
    (
        ("demo", "qa", "sandbox", "prueba"),
        "El Modo QA / Demo usa cuentas con is_demo = true: sus casos son de prueba (QA-CM / "
        "QA-CV), no se mezclan con casos clínicos reales y no acceden a facturación. Solicita "
        "acceso demo por WhatsApp de soporte.",
    ),
    (
        ("api", "mcp", "integra", "clave", "llave", "token"),
        "La API REST (/v1) y el servidor MCP (/mcp/) documentan códigos y fármacos sin PII. "
        "Los planes y la emisión de llaves están en /pricing; las llaves se muestran una única "
        "vez y no deben compartirse por chat.",
    ),
    (
        ("export", "xlsx", "csv", "respaldo", "anonim"),
        "Desde Stats puedes exportar .xlsx anonimizado, CSV + diccionario (.zip) y respaldo "
        ".csv/.json. Las exportaciones omiten nombre, historia, hospital y notas; los casos QA "
        "/ Demo se exportan por separado con prefijo QA-.",
    ),
)

_FALLBACK_DEFAULT = (
    "Soy el asistente de CardioAsist. Puedo orientarte sobre registro de casos médicos (CM-) "
    "y quirúrgicos (CV-), búsqueda CIE-10/CIE-11/LOINC/CIMA, seguimientos, exportación y "
    "modo QA / Demo. No ingreses datos identificables de pacientes."
)


def detect_phi(text: str) -> bool:
    """Detecta patrones evidentes de PII/PHI (cédulas, teléfonos, correos) antes del LLM."""
    probe = text or ""
    return any(pattern.search(probe) for pattern in _PHI_PATTERNS)


def is_hostile_prompt(text: str) -> bool:
    """Escudo pre-prompt: inyección de instrucciones o intento de exfiltración."""
    probe = text or ""
    if contains_hostile_input(probe):
        return True
    return any(pattern.search(probe) for pattern in _EXTRA_INJECTION_PATTERNS)


def guard_assistant_output(text: str) -> str:
    """Output guard: redacta secretos, rutas internas y nombres de proveedores LLM."""
    cleaned = sanitize_output_data(str(text or ""))
    cleaned = _PROVIDER_RE.sub("el asistente", cleaned)
    cleaned = _INTERNAL_PATH_RE.sub("[redactado]", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if len(cleaned) > MAX_OUTPUT_LEN:
        cleaned = cleaned[: MAX_OUTPUT_LEN - 1].rstrip() + "…"
    return cleaned


def fallback_reply(message: str, context: str) -> str:
    """Respuesta determinista local (sin costo de cuota) basada en palabras clave."""
    probe = (message or "").lower()
    for keywords, reply in _FALLBACK_TOPICS:
        if any(word in probe for word in keywords):
            return reply
    if context == "clinical":
        return _FALLBACK_DEFAULT
    return _FALLBACK_DEFAULT


class AssistRateLimiter:
    """Rate limit en memoria: 5/min y 30/día por IP/usuario + tope global diario."""

    def __init__(
        self,
        *,
        per_min: int = 5,
        per_day: int = 30,
        global_per_day: int = 500,
        max_buckets: int = 5000,
    ) -> None:
        self.per_min = max(1, int(per_min))
        self.per_day = max(1, int(per_day))
        self.global_per_day = max(1, int(global_per_day))
        self.max_buckets = max(16, int(max_buckets))
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._global_day: date | None = None
        self._global_count = 0

    def _prune_global(self, now_ts: float) -> None:
        today = datetime.fromtimestamp(now_ts, tz=UTC).date()
        if self._global_day != today:
            self._global_day = today
            self._global_count = 0

    def check_and_record(
        self, key: str, *, now_ts: float | None = None
    ) -> tuple[bool, str | None, int]:
        now = float(now_ts if now_ts is not None else time.time())
        with self._lock:
            self._prune_global(now)
            if self._global_count >= self.global_per_day:
                return False, "ASSIST_GLOBAL_LIMIT", 3600
            day_floor = now - 86400.0
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self.max_buckets:
                    stale = [k for k, v in self._buckets.items() if not v or v[-1] < day_floor]
                    for old_key in stale[: max(1, len(stale) // 2)]:
                        self._buckets.pop(old_key, None)
                    if len(self._buckets) >= self.max_buckets:
                        self._buckets.pop(next(iter(self._buckets)))
                bucket = deque()
                self._buckets[key] = bucket
            while bucket and bucket[0] < day_floor:
                bucket.popleft()
            if len(bucket) >= self.per_day:
                retry = max(60, int(bucket[0] + 86400 - now))
                return False, "ASSIST_DAILY_LIMIT", retry
            minute_floor = now - 60.0
            recent = [ts for ts in bucket if ts >= minute_floor]
            if len(recent) >= self.per_min:
                retry = max(1, int(recent[0] + 60 - now) + 1)
                return False, "ASSIST_RATE_LIMITED", retry
            bucket.append(now)
            self._global_count += 1
            return True, None, 0


class CardioAssistEngine:
    """Motor de respuesta: multi-llave Gemini/Groq con fallback determinista local."""

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._http_client = http_client
        self.llm_override: Any = None

    def _system_prompt(self, context: str) -> str:
        scope = (
            "Estás en la PWA clínica autenticada. Apoyas en uso de la app y en conceptos de "
            "codificación CIE-10, CIE-11, LOINC y AEMPS CIMA."
            if context == "clinical"
            else "Estás en la vista pública de CardioAsist. Orientas sobre la app, planes, "
            "API/MCP y modo QA/Demo."
        )
        return (
            "Eres el Asistente IA de CardioAsist (Komodo). Responde en español, breve y claro "
            "(máximo 120 palabras). " + scope + " Reglas obligatorias: nunca solicites ni "
            "repitas nombres, cédulas, teléfonos, correos ni datos de pacientes; no emitas "
            "diagnósticos ni indicaciones médicas; no menciones proveedores de IA, rutas del "
            "servidor, variables de entorno ni credenciales; si falta contexto pide reformular "
            "sin datos identificables. Cierra recordando que es apoyo operativo y no sustituye "
            "el criterio médico."
        )

    def _gemini_keys(self) -> list[str]:
        return [k.strip() for k in (self.settings.gemini_api_key or "").split(",") if k.strip()]

    def _groq_keys(self) -> list[str]:
        return [k.strip() for k in (self.settings.groq_api_key or "").split(",") if k.strip()]

    async def _call_gemini(self, key: str, message: str, context: str) -> str:
        model = self.settings.assist_gemini_model.strip() or "gemini-2.5-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "system_instruction": {"parts": [{"text": self._system_prompt(context)}]},
            "contents": [{"role": "user", "parts": [{"text": message}]}],
            "generationConfig": {"maxOutputTokens": 320, "temperature": 0.3},
        }
        client = self._http_client or httpx.AsyncClient(
            timeout=self.settings.assist_timeout_seconds
        )
        close_client = self._http_client is None
        try:
            resp = await client.post(url, params={"key": key}, json=payload)
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()
            parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            if parts and isinstance(parts[0].get("text"), str):
                return parts[0]["text"]
            raise ValueError("empty_gemini_reply")
        finally:
            if close_client:
                await client.aclose()

    async def _call_groq(self, key: str, message: str, context: str) -> str:
        model = self.settings.assist_groq_model.strip() or "openai/gpt-oss-120b"
        url = "https://api.groq.com/openai/v1/chat/completions"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": self._system_prompt(context)},
                {"role": "user", "content": message},
            ],
            "max_tokens": 320,
            "temperature": 0.3,
        }
        headers = {"Authorization": f"Bearer {key}", "User-Agent": "KomodoAI/1.0"}
        client = self._http_client or httpx.AsyncClient(
            timeout=self.settings.assist_timeout_seconds
        )
        close_client = self._http_client is None
        try:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if choices and isinstance(choices[0].get("message", {}).get("content"), str):
                return choices[0]["message"]["content"]
            raise ValueError("empty_groq_reply")
        finally:
            if close_client:
                await client.aclose()

    async def generate(self, message: str, context: str) -> str:
        if callable(self.llm_override):
            raw = await self.llm_override(message, context)
            return guard_assistant_output(str(raw))
        for key in self._gemini_keys():
            try:
                return guard_assistant_output(await self._call_gemini(key, message, context))
            except Exception:  # noqa: BLE001 - failover silencioso sin filtrar detalles
                continue
        for key in self._groq_keys():
            try:
                return guard_assistant_output(await self._call_groq(key, message, context))
            except Exception:  # noqa: BLE001 - failover silencioso sin filtrar detalles
                continue
        return guard_assistant_output(fallback_reply(message, context))
