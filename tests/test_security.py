"""Pruebas de endurecimiento Komodo Active Defense (CF anti-spoof, whitelist, Output Guard)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from starlette.requests import Request

from app.config import Settings
from app.main import create_app
from app.security import (
    ActiveDefenseGuard,
    get_real_client_ip,
    is_whitelisted_ip,
    sanitize_output_data,
)
from app.services.coding_service import CodingService
from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client


def _make_request(headers: dict[str, str], client_host: str = "198.51.100.10") -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/v1/validate",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": (client_host, 12345),
    }
    return Request(scope)


def test_cloudflare_anti_spoofing_in_get_real_client_ip() -> None:
    # Salto TCP no pertenece a Cloudflare -> ignora CF-Connecting-IP falsificado
    direct_req = _make_request(
        {"CF-Connecting-IP": "1.2.3.4", "X-Real-IP": "198.51.100.99"}
    )
    assert get_real_client_ip(direct_req) == "198.51.100.99"

    # Salto TCP real pertenece a Cloudflare -> acepta CF-Connecting-IP
    cf_req = _make_request(
        {"CF-Connecting-IP": "203.0.113.55", "X-Real-IP": "173.245.48.10"}
    )
    assert get_real_client_ip(cf_req) == "203.0.113.55"


def test_whitelist_protects_komodo_nodes_and_private_ranges() -> None:
    extra = {"203.0.113.10", "198.51.100.20"}
    assert is_whitelisted_ip("203.0.113.10", extra_ips=extra) is True
    assert is_whitelisted_ip("198.51.100.20", extra_ips=extra) is True
    assert is_whitelisted_ip("172.18.0.1") is True
    assert is_whitelisted_ip("127.0.0.1") is True
    assert is_whitelisted_ip("198.51.100.42") is False


def test_output_guard_redacts_secrets_and_internal_urls() -> None:
    payload = {
        "a": "key=AIzaSy1234567890abcdefghijklmno",
        "b": "dsn=postgresql+psycopg://user:secret@komodo-db:5432/clinical_coding",
        "c": ["upstream=http://who-icd11/icd/release/11", "path=/root/komodo-hosting/.env"],
    }
    cleaned = sanitize_output_data(payload)
    serialized = str(cleaned)
    assert "AIzaSy" not in serialized
    assert "postgresql+psycopg://" not in serialized
    assert "http://who-icd11" not in serialized
    assert "/root/komodo" not in serialized
    assert "[redactado]" in serialized


def test_honey_token_triggers_autoban_and_telegram_alert() -> None:
    alerts: list[str] = []
    settings = Settings(rate_limit_per_min=20, trusted_whitelist_ips="203.0.113.10")
    guard = ActiveDefenseGuard(
        rate_limit_per_min=20,
        whitelist_ips={"203.0.113.10"},
        alert_sender=lambda msg: alerts.append(msg),
    )
    service = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=settings,
    )
    app = create_app(settings=settings, coding_service=service, defense_guard=guard)
    with TestClient(app) as c:
        # Atacante externo toca Honey-Token
        trap = c.get("/.env_backup", headers={"X-Real-IP": "198.51.100.42"})
        assert trap.status_code == 403
        assert trap.json()["error"]["code"] == "ACCESS_DENIED"
        assert guard.is_banned("198.51.100.42") is True
        assert len(alerts) == 1
        assert "198.51.100.42" in alerts[0]

        # Petición legítima posterior desde IP baneada sigue bloqueada
        blocked = c.get(
            "/v1/validate",
            params={"code": "E11.9", "system": "CIE10-DX"},
            headers={"X-Real-IP": "198.51.100.42"},
        )
        assert blocked.status_code == 403

        # IP en whitelist interna tocando señuelo recibe 404 pero NO se autobanea
        internal = c.get("/.env_backup", headers={"X-Real-IP": "203.0.113.10"})
        assert internal.status_code == 404
        assert guard.is_banned("203.0.113.10") is False


def test_rate_limit_returns_429_for_external_ip() -> None:
    settings = Settings(rate_limit_per_min=2)
    guard = ActiveDefenseGuard(rate_limit_per_min=2, rate_limit_per_day=10)
    service = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=settings,
    )
    app = create_app(settings=settings, coding_service=service, defense_guard=guard)
    with TestClient(app) as c:
        headers = {"X-Real-IP": "203.0.113.77"}
        params = {"code": "E11.9", "system": "CIE10-DX"}
        assert c.get("/v1/validate", params=params, headers=headers).status_code == 200
        assert c.get("/v1/validate", params=params, headers=headers).status_code == 200
        limited = c.get("/v1/validate", params=params, headers=headers)
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "RATE_LIMITED"
