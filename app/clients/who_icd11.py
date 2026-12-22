"""Cliente HTTP asíncrono WHO ICD-API v2 (modo remoto OAuth2 con caché PG o modo local)."""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from typing import Any, Literal, Protocol
from urllib.parse import quote

import httpx

from app.exceptions import UpstreamUnavailableError

_HTML_TAG_RE = re.compile(r"<[^>]+>")


class Icd11CacheProtocol(Protocol):
    async def get(self, cache_key: str) -> Any | None: ...

    async def set(
        self,
        cache_key: str,
        *,
        operation: str,
        release: str,
        lookup_value: str,
        payload: Any,
        ttl_hours: int = 168,
    ) -> None: ...


def strip_html(text: str) -> str:
    """Elimina etiquetas HTML (como <em>) devueltas por el buscador de WHO ICD-API."""
    return _HTML_TAG_RE.sub("", text).strip()


def _normalize_lookup_key(value: str) -> str:
    cleaned = unicodedata.normalize("NFKD", (value or "").strip().lower())
    cleaned = "".join(ch for ch in cleaned if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", cleaned).strip()


def _normalize_score(raw_score: Any) -> float:
    try:
        score = float(raw_score)
    except (TypeError, ValueError):
        return 0.0
    if score < 0.0:
        return 0.0
    if score > 1.0:
        return round(min(1.0, score / (score + 1.0)), 4)
    return round(score, 4)


def _extract_lang_value(value: Any) -> str | None:
    if isinstance(value, str):
        return strip_html(value)
    if isinstance(value, dict):
        return strip_html(str(value.get("@value", ""))) or None
    return None


class WhoIcd11Client:
    """Cliente normalizado para WHO ICD-API v2 (remota con OAuth2+caché o local)."""

    def __init__(
        self,
        *,
        base_url: str,
        release: str = "2026-01",
        mode: Literal["remote", "local"] = "remote",
        token_url: str = "https://icdaccessmanagement.who.int/connect/token",
        client_id: str = "",
        client_secret: str = "",
        timeout_seconds: float = 10.0,
        source: str = "Organización Mundial de la Salud — ICD-API v2 (CC BY-ND 3.0 IGO)",
        cache_repo: Icd11CacheProtocol | None = None,
        cache_ttl_hours: int = 168,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.release = release
        self.mode = mode
        self.token_url = token_url
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.timeout_seconds = timeout_seconds
        self.source = source
        self.cache_repo = cache_repo
        self.cache_ttl_hours = max(1, cache_ttl_hours)
        self._external_client = http_client is not None
        self._client = http_client or httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_seconds),
        )
        self._base_headers = {
            "Accept": "application/json",
            "Accept-Language": "es",
            "API-Version": "v2",
        }
        self._token_lock = asyncio.Lock()
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0

    async def aclose(self) -> None:
        """Cierra el cliente HTTP si fue creado internamente."""
        if not self._external_client:
            await self._client.aclose()

    async def _get_access_token(self) -> str:
        """Obtiene y cachea el token OAuth2 client_credentials de la OMS."""
        now = time.time()
        if self._access_token and now < self._token_expires_at - 60.0:
            return self._access_token

        async with self._token_lock:
            now = time.time()
            if self._access_token and now < self._token_expires_at - 60.0:
                return self._access_token

            if not self.client_id or not self.client_secret:
                raise UpstreamUnavailableError(
                    service="who-icd11",
                    message=(
                        "Credenciales OAuth2 de WHO ICD-API no configuradas "
                        "(WHO_ICD11_CLIENT_ID / WHO_ICD11_CLIENT_SECRET)."
                    ),
                )

            try:
                response = await self._client.post(
                    self.token_url,
                    data={"grant_type": "client_credentials", "scope": "icdapi_access"},
                    auth=(self.client_id, self.client_secret),
                    headers={"Accept": "application/json"},
                )
            except httpx.HTTPError as exc:
                raise UpstreamUnavailableError(
                    service="who-icd11",
                    message="No se pudo autenticar contra WHO ICD-API (OAuth2).",
                ) from exc

            if response.status_code != 200:
                raise UpstreamUnavailableError(
                    service="who-icd11",
                    message=(
                        "WHO ICD-API OAuth2 rechazó la autenticación "
                        f"(HTTP {response.status_code})."
                    ),
                )

            try:
                payload = response.json()
                token = str(payload["access_token"]).strip()
                expires_in = int(payload.get("expires_in", 3600))
            except (KeyError, ValueError, TypeError) as exc:
                raise UpstreamUnavailableError(
                    service="who-icd11",
                    message="Respuesta OAuth2 inválida de WHO ICD-API.",
                ) from exc

            self._access_token = token
            self._token_expires_at = time.time() + max(120, expires_in)
            return token

    async def _build_headers(self) -> dict[str, str]:
        headers = dict(self._base_headers)
        if self.mode == "remote":
            token = await self._get_access_token()
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _get_json(self, path: str, params: dict[str, Any] | None = None) -> tuple[int, Any]:
        headers = await self._build_headers()
        url = path if self._client.base_url.host else f"{self.base_url}{path}"
        try:
            response = await self._client.get(url, params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise UpstreamUnavailableError(
                service="who-icd11",
                message=(
                    "No se pudo conectar con WHO ICD-API (CIE-11). "
                    "Verifica conectividad y configuración de modo remoto/local."
                ),
            ) from exc

        if response.status_code == 401 and self.mode == "remote":
            # Invalida token cacheado y reintenta una vez.
            self._access_token = None
            headers = await self._build_headers()
            try:
                response = await self._client.get(url, params=params, headers=headers)
            except httpx.HTTPError as exc:
                raise UpstreamUnavailableError(
                    service="who-icd11",
                    message="Error al reintentar consulta autenticada contra WHO ICD-API.",
                ) from exc

        if response.status_code == 404:
            return 404, None
        if response.status_code >= 500:
            raise UpstreamUnavailableError(
                service="who-icd11",
                message=f"WHO ICD-API respondió con error {response.status_code}.",
            )
        if response.status_code >= 400:
            raise UpstreamUnavailableError(
                service="who-icd11",
                message=f"Solicitud rechazada por WHO ICD-API (HTTP {response.status_code}).",
            )
        try:
            return response.status_code, response.json()
        except ValueError as exc:
            raise UpstreamUnavailableError(
                service="who-icd11",
                message="La respuesta de WHO ICD-API no es JSON válido.",
            ) from exc

    async def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Busca entidades CIE-11 en español con caché persistente en PostgreSQL."""
        query_norm = _normalize_lookup_key(query)
        cache_key = f"search:{self.release}:{query_norm}"
        if self.cache_repo is not None:
            cached = await self.cache_repo.get(cache_key)
            if isinstance(cached, list):
                return cached[:limit]

        path = f"/icd/release/11/{self.release}/mms/search"
        params = {
            "q": query,
            "useFlexisearch": "true",
            "flatResults": "true",
        }
        status_code, payload = await self._get_json(path, params=params)
        if status_code == 404 or not isinstance(payload, dict):
            return []

        entities = payload.get("destinationEntities") or []
        results: list[dict[str, Any]] = []
        for entity in entities[:50]:
            code = str(entity.get("theCode") or "").strip()
            title = strip_html(str(entity.get("title") or ""))
            if not code and not title:
                continue
            results.append(
                {
                    "code": code,
                    "title": title,
                    "uri": entity.get("id"),
                    "chapter": entity.get("chapter"),
                    "is_leaf": entity.get("isLeaf"),
                    "score": _normalize_score(entity.get("score")),
                    "source": self.source,
                }
            )

        if self.cache_repo is not None:
            await self.cache_repo.set(
                cache_key,
                operation="search",
                release=self.release,
                lookup_value=query_norm,
                payload=results,
                ttl_hours=self.cache_ttl_hours,
            )
        return results[:limit]

    async def validate_code(self, code: str) -> dict[str, Any]:
        """Valida un código CIE-11 mediante MMS codeinfo con caché persistente."""
        normalized = code.strip().upper()
        cache_key = f"validate:{self.release}:{normalized}"
        if self.cache_repo is not None:
            cached = await self.cache_repo.get(cache_key)
            if isinstance(cached, dict):
                return cached

        encoded = quote(normalized, safe="")
        path = f"/icd/release/11/{self.release}/mms/codeinfo/{encoded}"
        status_code, payload = await self._get_json(path)
        if status_code == 404 or not isinstance(payload, dict):
            result = {
                "normalized_code": normalized,
                "is_valid": False,
                "billable": None,
                "title": None,
                "parent_code": None,
                "hierarchy": [],
                "notes": {},
            }
            if self.cache_repo is not None:
                await self.cache_repo.set(
                    cache_key,
                    operation="validate",
                    release=self.release,
                    lookup_value=normalized,
                    payload=result,
                    ttl_hours=min(24, self.cache_ttl_hours),
                )
            return result

        stem_id = payload.get("stemId")
        title: str | None = None
        is_leaf: bool | None = None
        hierarchy: list[str] = []
        if isinstance(stem_id, str) and "/icd/release/11/" in stem_id:
            stem_path = stem_id[stem_id.index("/icd/release/11/") :]
            entity_status, entity_payload = await self._get_json(stem_path)
            if entity_status == 200 and isinstance(entity_payload, dict):
                title = _extract_lang_value(entity_payload.get("title"))
                if "child" in entity_payload:
                    is_leaf = not bool(entity_payload.get("child"))
                parents = entity_payload.get("parent") or []
                if isinstance(parents, list):
                    hierarchy = [str(p) for p in parents]

        if is_leaf is None:
            is_leaf = bool(payload.get("code")) and not bool(payload.get("hasChildren"))

        result = {
            "normalized_code": str(payload.get("code") or normalized).strip().upper(),
            "is_valid": True,
            "billable": is_leaf,
            "title": title,
            "parent_code": hierarchy[0] if hierarchy else None,
            "hierarchy": hierarchy,
            "notes": {
                "stem_id": stem_id,
                "linearization_uri": payload.get("linearizationUri"),
                "simplified_code": payload.get("simplifiedCode"),
            },
        }
        if self.cache_repo is not None:
            await self.cache_repo.set(
                cache_key,
                operation="validate",
                release=self.release,
                lookup_value=normalized,
                payload=result,
                ttl_hours=self.cache_ttl_hours,
            )
        return result
