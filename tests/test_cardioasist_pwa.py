"""Pruebas de CardioAsist PWA (estáticos, CSP, tamaño) y sesión segura HttpOnly."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.clients.aemps_cima import AempsCimaClient
from app.config import Settings
from app.main import create_app
from app.security import CARDIOASIST_SESSION_COOKIE
from app.services.cima_service import CimaService
from app.services.coding_service import CodingService
from app.services.crypto_billing import generate_api_key
from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client

STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "cardioasist"


class FakeColleagueBillingRepo:
    def __init__(self) -> None:
        self._by_id: dict[int, dict[str, Any]] = {}
        self._by_hash: dict[str, int] = {}
        self._seq = 1

    def seed_key(
        self,
        *,
        label: str = "Dra. Ana",
        quota: int = 3000,
        days: int = 120,
        is_active: bool = True,
    ) -> tuple[str, int]:
        raw, prefix, key_hash = generate_api_key()
        kid = self._seq
        self._seq += 1
        now = datetime.now(UTC)
        self._by_id[kid] = {
            "id": kid,
            "api_key_id": kid,
            "key_prefix": prefix,
            "key_hash": key_hash,
            "plan": "custom",
            "monthly_quota": quota,
            "requests_used": 0,
            "is_active": is_active,
            "client_label": label,
            "client_channel": "cardioasist_colleague",
            "created_at": now,
            "expires_at": now + timedelta(days=days),
            "last_used_at": None,
        }
        self._by_hash[key_hash] = kid
        return raw, kid

    def _status_dict(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "api_key_id": row["id"],
            "key_prefix": row["key_prefix"],
            "plan": row["plan"],
            "monthly_quota": row["monthly_quota"],
            "requests_used": row["requests_used"],
            "requests_remaining": max(0, row["monthly_quota"] - row["requests_used"]),
            "is_active": row["is_active"],
            "client_label": row["client_label"],
            "client_channel": row["client_channel"],
            "created_at": row["created_at"].isoformat(),
            "expires_at": row["expires_at"].isoformat(),
            "last_used_at": row["last_used_at"].isoformat() if row["last_used_at"] else None,
        }

    def revoke(self, kid: int) -> None:
        self._by_id[kid]["is_active"] = False

    async def get_api_key_status(self, key_hash: str) -> dict[str, Any] | None:
        kid = self._by_hash.get(key_hash)
        if kid is None:
            return None
        return self._status_dict(self._by_id[kid])

    async def get_api_key_by_id(self, api_key_id: int) -> dict[str, Any] | None:
        row = self._by_id.get(api_key_id)
        return self._status_dict(row) if row is not None else None

    async def consume_api_key_quota(self, key_hash: str) -> dict[str, Any]:
        kid = self._by_hash.get(key_hash)
        if kid is None:
            return {"status": "not_found"}
        return await self.consume_api_key_quota_by_id(kid)

    async def consume_api_key_quota_by_id(self, api_key_id: int) -> dict[str, Any]:
        row = self._by_id.get(api_key_id)
        if row is None:
            return {"status": "not_found"}
        if not row["is_active"]:
            return {"status": "inactive"}
        if row["expires_at"] <= datetime.now(UTC):
            return {"status": "expired"}
        if row["requests_used"] >= row["monthly_quota"]:
            return {"status": "quota_exceeded"}
        row["requests_used"] += 1
        row["last_used_at"] = datetime.now(UTC)
        return {
            "status": "valid",
            "api_key_id": row["id"],
            "plan": row["plan"],
            "monthly_quota": row["monthly_quota"],
            "requests_used": row["requests_used"],
            "expires_at": row["expires_at"].isoformat(),
        }


def _make_app(
    *,
    x402_enabled: bool = False,
    cookie_secure: bool = True,
) -> tuple[Any, FakeColleagueBillingRepo]:
    settings = Settings(
        api_key="master_secret_key",
        cardioasist_session_secret="test_hmac_session_secret_value_32b",
        cardioasist_cookie_secure=cookie_secure,
        x402_enabled=x402_enabled,
        x402_pay_to_wallet="0x1111111111111111111111111111111111111111" if x402_enabled else "",
    )
    billing_repo = FakeColleagueBillingRepo()

    def cima_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "totalFilas": 1,
                "pagina": 1,
                "resultados": [
                    {
                        "nregistro": "73300",
                        "nombre": "ENALAPRIL CINFA 10 mg",
                        "dosis": "10 mg",
                        "comerc": True,
                        "receta": True,
                        "docs": [],
                    }
                ],
            },
        )

    http_client = httpx.AsyncClient(
        base_url="https://cima.aemps.es/cima/rest",
        transport=httpx.MockTransport(cima_handler),
    )
    cima_service = CimaService(
        cima_client=AempsCimaClient(http_client=http_client),
        settings=settings,
    )
    coding_service = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=settings,
    )
    app = create_app(
        settings=settings,
        coding_service=coding_service,
        cima_service=cima_service,
        billing_repo=billing_repo,
    )
    return app, billing_repo


def test_cardioasist_pwa_assets_headers_size_and_no_traversal() -> None:
    import json
    import struct

    app, _ = _make_app()
    total_bytes = sum(p.stat().st_size for p in STATIC_DIR.iterdir() if p.is_file())
    assert total_bytes < 150_000, f"PWA excede 150 KB: {total_bytes} bytes"

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        redir = c.get("/cardioasist", follow_redirects=False)
        assert redir.status_code in (307, 308)
        assert redir.headers["location"].endswith("/cardioasist/")

        for path in (
            "/cardioasist/",
            "/cardioasist/styles.css",
            "/cardioasist/app.js",
            "/cardioasist/clinical.js",
            "/cardioasist/manifest.webmanifest",
            "/cardioasist/sw.js",
            "/cardioasist/icon.svg",
            "/cardioasist/icon-192.png",
            "/cardioasist/icon-512.png",
            "/cardioasist/protocols/protocols.js",
            "/cardioasist/protocols/protocols.css",
        ):
            resp = c.get(path)
            assert resp.status_code == 200, path
            assert "default-src 'self'" in resp.headers.get("content-security-policy", "")
            assert resp.headers.get("x-content-type-options") == "nosniff"
            assert resp.headers.get("referrer-policy") == "no-referrer"
            assert "noindex" in resp.headers.get("x-robots-tag", "")
            if path.endswith("sw.js"):
                assert resp.headers.get("service-worker-allowed") == "/cardioasist/"
                assert "cardioasist-shell-v17" in resp.text
                assert "/cardioasist/clinical.js?v=17" in resp.text
                assert "/cardioasist/app.js?v=16" in resp.text
                assert "/cardioasist/styles.css?v=14" in resp.text
                assert "/cardioasist/assist/fab.js?v=14" in resp.text
                assert "/cardioasist/assist/widget.js" not in resp.text
                assert "/cardioasist/protocols/" not in resp.text
                assert "/v1/cardioasist/" in resp.text
                assert "no-store" in resp.headers.get("cache-control", "")
                assert "max-age=0" in resp.headers.get("cache-control", "")
                assert "/cardioasist/icon-192.png" in resp.text
                assert "/cardioasist/icon-512.png" in resp.text
            if path.endswith(("app.js", "clinical.js", "styles.css")):
                assert "no-cache" in resp.headers.get("cache-control", "")
                assert "max-age=0" in resp.headers.get("cache-control", "")
            if path.endswith("manifest.webmanifest"):
                assert "application/manifest+json" in resp.headers.get("content-type", "")
                manifest = json.loads(resp.text)
                png_icons = {
                    (ic["sizes"], ic["type"], ic["purpose"])
                    for ic in manifest["icons"]
                    if ic["type"] == "image/png"
                }
                assert ("192x192", "image/png", "any") in png_icons
                assert ("192x192", "image/png", "maskable") in png_icons
                assert ("512x512", "image/png", "any") in png_icons
                assert ("512x512", "image/png", "maskable") in png_icons
            if path.endswith("icon-192.png"):
                assert resp.headers.get("content-type") == "image/png"
                assert resp.content[:8] == b"\x89PNG\r\n\x1a\n"
                assert struct.unpack(">II", resp.content[16:24]) == (192, 192)
            if path.endswith("icon-512.png"):
                assert resp.headers.get("content-type") == "image/png"
                assert resp.content[:8] == b"\x89PNG\r\n\x1a\n"
                assert struct.unpack(">II", resp.content[16:24]) == (512, 512)
            if path == "/cardioasist/":
                assert "no-store" in resp.headers.get("cache-control", "")
                assert "max-age=0" in resp.headers.get("cache-control", "")
                assert c.head(path).status_code == 200
                assert 'id="install-btn" type="button" class="btn-install">Instalar<' in resp.text
                assert "/cardioasist/app.js?v=16" in resp.text
                assert "/cardioasist/clinical.js?v=17" in resp.text
                assert "ID · DNI / Otro país" in resp.text
                assert "V · Cédula" in resp.text
                assert "/cardioasist/styles.css?v=14" in resp.text
                assert "/cardioasist/assist/fab.js?v=14" in resp.text
                assert "/cardioasist/assist/widget.js" not in resp.text
                assert "/cardioasist/protocols/" not in resp.text
                assert 'id="f-nid-type"' in resp.text
                assert 'id="f-nid-num"' in resp.text
                assert 'id="dx-protocol-slot"' in resp.text
                assert 'id="demo-banner"' in resp.text
                assert "Modo QA / Demo" in resp.text
                assert 'id="case-form" autocomplete="off" novalidate' in resp.text
                assert 'id="case-form-error"' in resp.text
                assert resp.text.index('id="dx-search"') < resp.text.index('id="medical-plan-box"')
                assert resp.text.index('id="mgmt-med-btn"') < resp.text.index('id="mgmt-surg-btn"')
                assert 'id="mgmt-med-btn" type="button" class="mode-btn active"' in resp.text
                assert 'id="f-mgmt" type="hidden" value="medico"' in resp.text
                assert "dx-search-bar" in resp.text
                assert 'id="f-mgmt"' in resp.text
                assert 'id="f-eval-date"' in resp.text
                assert 'id="fu-clin-status"' in resp.text
                assert 'id="clinical-register-form"' in resp.text
                assert 'id="upgrade-panel"' in resp.text
                assert 'data-tab="registry">Registro<' in resp.text
                assert 'data-tab="stats">Stats<' in resp.text
                assert 'id="clinical-gate-card"' in resp.text
                assert 'href="/cardioasist/icon-192.png"' in resp.text
                assert 'id="install-guide"' in resp.text
            if path.endswith("app.js"):
                assert "updateViaCache" in resp.text
                assert "controllerchange" in resp.text
            if path.endswith("clinical.js"):
                assert "validateCaseForm" in resp.text
                assert "case-form-error" in resp.text
                assert '$("f-mgmt").value = "medico"' in resp.text
                assert "demo-banner" in resp.text
                assert "Modo QA" in resp.text
                assert "national_id_masked" in resp.text
                assert "ensureProtocolsMod" in resp.text

        assert c.get("/cardioasist/protocols/no-existe.js").status_code == 404
        assert c.get("/cardioasist/..%2F..%2F.env").status_code == 404
        assert c.get("/cardioasist/no-existe.js").status_code == 404


def test_cardioasist_session_cookie_quota_revocation_and_logout() -> None:
    app, repo = _make_app(x402_enabled=True, cookie_secure=True)
    raw_key, kid = repo.seed_key(label="Dr. Pérez", quota=3000)

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # Tráfico externo sin cookie ni key sigue recibiendo 402 (x402 intacto)
        ext = c.get("/v1/medicamentos/search", params={"query": "enalapril"})
        assert ext.status_code == 402

        # Intercambio por cookie HttpOnly
        login = c.post("/v1/cardioasist/session", json={"api_key": raw_key})
        assert login.status_code == 200
        info = login.json()
        assert info["authenticated"] is True
        assert info["client_label"] == "Dr. Pérez"
        assert info["monthly_quota"] == 3000

        set_cookie = login.headers.get("set-cookie", "")
        assert f"{CARDIOASIST_SESSION_COOKIE}=" in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "secure" in set_cookie.lower()
        assert "samesite=strict" in set_cookie.lower()
        assert "max-age=2592000" in set_cookie.lower()

        # Check sesión no consume cuota
        me = c.get("/v1/cardioasist/session")
        assert me.status_code == 200
        assert me.json()["requests_used"] == 0

        # Consultas autenticadas vía cookie descuentan cuota del api_key_id real
        r1 = c.get("/v1/medicamentos/search", params={"query": "enalapril"})
        assert r1.status_code == 200
        r2 = c.get("/v1/cie10/search", params={"query": "diabetes"})
        assert r2.status_code == 200
        assert repo._by_id[kid]["requests_used"] == 2

        # Revocar llave -> 401 SESSION_REVOKED (NO cae a 402) y borra cookie
        repo.revoke(kid)
        revoked = c.get("/v1/medicamentos/search", params={"query": "enalapril"})
        assert revoked.status_code == 401
        assert revoked.json()["error"]["code"] == "SESSION_REVOKED"
        assert "max-age=0" in revoked.headers.get("set-cookie", "").lower()

        # Logout explícito limpia cookie y GET session devuelve 401
        logout = c.post("/v1/cardioasist/logout")
        assert logout.status_code == 200
        assert logout.json()["authenticated"] is False
        assert c.get("/v1/cardioasist/session").status_code == 401
