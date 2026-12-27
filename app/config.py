"""Configuración tipada desde variables de entorno (sin secretos hardcodeados)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_NOTICE = (
    "Datos oficiales de referencia para codificación clínica. "
    "No constituyen diagnóstico ni consejo médico."
)


class Settings(BaseSettings):
    """Parámetros de configuración de la aplicación (Opción B — Komodo-Hosting-V2)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "API + MCP de Codificación Clínica en Español"
    app_version: str = "0.3.0"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://clinical_user:changeme@komodo-db:5432/clinical_coding"

    # WHO ICD-API (CIE-11 en español)
    who_icd11_mode: Literal["remote", "local"] = "remote"
    who_icd11_base_url: str = "https://id.who.int"
    who_icd11_token_url: str = "https://icdaccessmanagement.who.int/connect/token"
    who_icd11_client_id: str = ""
    who_icd11_client_secret: str = ""
    who_icd11_release: str = "2026-01"
    who_icd11_timeout_seconds: float = 10.0
    who_icd11_cache_ttl_hours: int = 168

    # AEMPS CIMA (medicamentos España — API REST pública gratuita con caché PG)
    cima_base_url: str = "https://cima.aemps.es/cima/rest"
    cima_timeout_seconds: float = 10.0
    cima_cache_ttl_search_hours: int = 72
    cima_cache_ttl_detail_hours: int = 72
    cima_cache_ttl_ft_hours: int = 168
    cima_default_source: str = (
        "Agencia Española de Medicamentos y Productos Sanitarios (AEMPS — CIMA)"
    )
    cima_default_version: str = "CIMA REST API v1"

    # Seguridad MCP (anti DNS rebinding) y prueba de dominio Official MCP Registry
    mcp_allowed_hosts: str = "salud.komodohosting.cloud,127.0.0.1:*,localhost:*"
    mcp_registry_auth_proof: str = ""

    # Active Defense Komodo
    rate_limit_per_min: int = 60
    rate_limit_per_day: int = 1000
    mcp_discovery_rate_limit_per_min: int = 30
    mcp_discovery_rate_limit_per_day: int = 600
    rate_limit_max_buckets: int = 5000
    autoban_hours: int = 24
    trusted_whitelist_ips: str = ""
    telegram_bot_token: str = ""
    admin_chat_id: str = ""
    cors_allowed_origins: str = ""

    # Metadatos y fuentes oficiales
    cie10_default_edition: str = "CIE-10-ES 6ª edición (Enero 2026)"
    cie10_default_source: str = "Ministerio de Sanidad de España (eCIEmaps)"
    loinc_default_version: str = "2.83"
    loinc_default_source: str = "Regenstrief Institute — LOINC Linguistic Variant"
    who_icd11_source: str = "Organización Mundial de la Salud — ICD-API v2 (CC BY-ND 3.0 IGO)"

    # Autenticación opcional
    api_key: str = ""
    rapidapi_proxy_secret: str = ""

    # Sesión segura CardioAsist PWA (cookie HttpOnly firmada con HMAC-SHA256)
    cardioasist_session_secret: str = ""
    cardioasist_session_ttl_seconds: int = 2592000
    cardioasist_cookie_secure: bool = True

    # CardioAsist v2 — Registro Quirúrgico CV (PHI AES-256-GCM + sesión clínica dedicada)
    cardioasist_phi_key: str = ""
    cardioasist_phi_legacy_keys: str = ""
    cardioasist_clinical_session_secret: str = ""
    cardioasist_clinical_session_ttl_seconds: int = 43200
    cardioasist_clinical_login_max_attempts: int = 5
    cardioasist_clinical_login_window_seconds: int = 900
    cardioasist_clinical_login_lockout_seconds: int = 1800
    cardioasist_clinical_login_ban_threshold_24h: int = 15

    # Sesión segura Panel Admin /ops/ (cookie HttpOnly independiente + anti-bruteforce)
    admin_session_secret: str = ""
    admin_session_ttl_seconds: int = 43200
    admin_cookie_secure: bool = True
    admin_login_max_attempts: int = 5
    admin_login_window_seconds: int = 900
    admin_login_lockout_seconds: int = 1800
    admin_login_ban_threshold_24h: int = 15

    # Monetización soberana 100% sin PayPal (USDT/USDC BEP-20 + DePay + x402 USDC Base + BDV)
    public_base_url: str = "https://salud.komodohosting.cloud"
    pay_usdt_bsc_wallet: str = ""
    pay_usdt_bsc_contract: str = "0x55d398326f99059fF775485246999027B3197955"
    pay_usdc_bsc_contract: str = "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d"
    pay_bsc_rpc_urls: str = (
        "https://bsc-dataseed.binance.org,"
        "https://bsc.publicnode.com,"
        "https://bsc-dataseed1.defibit.io"
    )
    depay_integration_id: str = ""
    x402_enabled: bool = False
    x402_pay_to_wallet: str = ""
    x402_facilitator_url: str = "https://facilitator.payai.network"
    x402_network: str = "eip155:8453"
    x402_usdc_asset: str = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"

    # CardioAsist v2 — Mailjet reset, Pago Móvil BDV y puente SSO Komodo
    enable_cardioasist_pago_movil: bool = False
    mailjet_api_key: str = ""
    mailjet_secret_key: str = ""
    mailjet_sender_email: str = "soporte@komodohosting.cloud"
    mailjet_sender_name: str = "CardioAsist · Komodo"
    komodo_sso_secret: str = ""
    komodo_pronosticos_internal_url: str = "http://php-pronosticos-komodohosting-cloud/api.php"
    komodo_pronosticos_public_url: str = "https://pronosticos.komodohosting.cloud/api.php"
    cardioasist_trial_case_limit: int = 5
    cardioasist_trial_days: int = 30
    cardioasist_early_adopter_max_slots: int = 50

    # Asistente IA CardioAsist (multi-llave en .env, sin exponer secretos)
    gemini_api_key: str = ""
    groq_api_key: str = ""
    assist_gemini_model: str = "gemini-2.5-flash"
    assist_groq_model: str = "openai/gpt-oss-120b"
    assist_timeout_seconds: float = 15.0
    assist_rate_limit_per_min: int = 5
    assist_rate_limit_per_day: int = 30
    assist_global_limit_per_day: int = 500

    notice: str = DEFAULT_NOTICE

    @property
    def parsed_mcp_allowed_hosts(self) -> list[str]:
        hosts = [item.strip() for item in self.mcp_allowed_hosts.split(",") if item.strip()]
        return hosts or ["127.0.0.1:*", "localhost:*"]

    @property
    def parsed_whitelist_ips(self) -> set[str]:
        return {item.strip() for item in self.trusted_whitelist_ips.split(",") if item.strip()}

    @property
    def parsed_cors_origins(self) -> list[str]:
        return [
            item.strip().rstrip("/")
            for item in self.cors_allowed_origins.split(",")
            if item.strip() and item.strip() != "*"
        ]

    @property
    def parsed_bsc_rpc_urls(self) -> list[str]:
        return [item.strip() for item in self.pay_bsc_rpc_urls.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    """Devuelve la instancia cacheada de configuración."""
    return Settings()
