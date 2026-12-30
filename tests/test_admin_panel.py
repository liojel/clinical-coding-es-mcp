"""Pruebas del panel admin /ops/, sesión kmd_admin_session, anti-bruteforce y CRUD llaves."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import ADMIN_SESSION_COOKIE, ADMIN_SESSION_COOKIE_PATH, ActiveDefenseGuard
from app.services.coding_service import CodingService
from app.services.crypto_billing import generate_api_key
from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client

OPS_STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "ops"


class FakeAdminBillingRepo:
    def __init__(self) -> None:
        self._by_id: dict[int, dict[str, Any]] = {}
        self._by_hash: dict[str, int] = {}
        self._seq = 1

    def seed_key(
        self,
        *,
        label: str = "Dra. Ana",
        channel: str = "cardioasist_colleague",
        plan: str = "custom",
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
            "plan": plan,
            "monthly_quota": quota,
            "requests_used": 0,
            "is_active": is_active,
            "client_label": label,
            "client_channel": channel,
            "scopes": ["clinical", "cima"],
            "payer_wallet": None,
            "created_at": now,
            "expires_at": now + timedelta(days=days),
            "last_used_at": None,
        }
        self._by_hash[key_hash] = kid
        return raw, kid

    def _to_public(self, r: dict[str, Any]) -> dict[str, Any]:
        used = int(r["requests_used"])
        quota = int(r["monthly_quota"])
        exp = r["expires_at"]
        if not r["is_active"]:
            status = "revoked"
        elif exp <= datetime.now(UTC):
            status = "expired"
        elif used >= quota:
            status = "quota_exceeded"
        else:
            status = "active"
        return {
            "api_key_id": r["id"],
            "key_prefix": r["key_prefix"],
            "plan": r["plan"],
            "monthly_quota": quota,
            "requests_used": used,
            "requests_remaining": max(0, quota - used),
            "is_active": bool(r["is_active"]),
            "status": status,
            "client_label": r["client_label"],
            "client_channel": r["client_channel"],
            "scopes": list(r["scopes"]),
            "payer_wallet_masked": None,
            "created_at": r["created_at"].isoformat(),
            "expires_at": exp.isoformat(),
            "last_used_at": r["last_used_at"].isoformat() if r["last_used_at"] else None,
        }

    async def get_api_key_status(self, key_hash: str) -> dict[str, Any] | None:
        kid = self._by_hash.get(key_hash)
        return self._to_public(self._by_id[kid]) if kid is not None else None

    async def get_api_key_by_id(self, api_key_id: int) -> dict[str, Any] | None:
        row = self._by_id.get(api_key_id)
        return self._to_public(row) if row is not None else None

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

    async def create_admin_api_key(
        self,
        *,
        key_prefix: str,
        key_hash: str,
        client_label: str,
        monthly_quota: int = 3000,
        duration_days: int = 120,
        client_channel: str = "cardioasist_colleague",
        plan: str = "custom",
        scopes: list[str] | None = None,
    ) -> dict[str, Any]:
        kid = self._seq
        self._seq += 1
        now = datetime.now(UTC)
        row = {
            "id": kid,
            "api_key_id": kid,
            "key_prefix": key_prefix,
            "key_hash": key_hash,
            "plan": plan,
            "monthly_quota": monthly_quota,
            "requests_used": 0,
            "is_active": True,
            "client_label": client_label,
            "client_channel": client_channel,
            "scopes": scopes or ["clinical", "cima"],
            "payer_wallet": None,
            "created_at": now,
            "expires_at": now + timedelta(days=duration_days),
            "last_used_at": None,
        }
        self._by_id[kid] = row
        self._by_hash[key_hash] = kid
        return self._to_public(row)

    async def list_api_keys(self, channel: str | None = None) -> list[dict[str, Any]]:
        rows = list(self._by_id.values())
        if channel:
            rows = [r for r in rows if r["client_channel"] == channel]
        return [self._to_public(r) for r in reversed(rows)]

    async def revoke_api_key(
        self,
        *,
        key_prefix: str | None = None,
        api_key_id: int | None = None,
    ) -> int:
        if api_key_id is not None:
            row = self._by_id.get(api_key_id)
            if row is None:
                return 0
            row["is_active"] = False
            return 1
        return 0

    async def get_payment_orders_summary(
        self,
        *,
        days: int = 30,
        limit: int = 50,
    ) -> dict[str, Any]:
        return {
            "window_days": days,
            "totals": {"order_count": 2, "total_amount_usd": 15.008},
            "by_network": [
                {"network": "bsc-usdt", "order_count": 1, "total_amount_usd": 15.0},
                {"network": "base-x402", "order_count": 1, "total_amount_usd": 0.008},
            ],
            "recent_orders": [
                {
                    "id": 1,
                    "tx_hash": "0x" + "a" * 64,
                    "network": "bsc-usdt",
                    "plan": "pro",
                    "amount_usd": 15.0,
                    "payer_wallet_masked": "0x1234...abcd",
                    "api_key_id": 1,
                    "key_prefix": "kmd_clin_test01",
                    "client_label": "Cliente Demo",
                    "created_at": datetime.now(UTC).isoformat(),
                }
            ][:limit],
        }


class FakeAdminUsageRepo:
    async def record_daily_usage(self, **kwargs: Any) -> None:
        return None

    async def get_summary(self, days: int = 7) -> dict[str, Any]:
        return {
            "window_days": days,
            "totals": {
                "requests": 100,
                "cache_hits": 60,
                "cache_hit_rate": 0.6,
                "errors": 5,
                "payment_challenges_402": 18,
                "method_not_allowed_405": 12,
                "errors_4xx": 4,
                "errors_5xx": 1,
                "avg_latency_ms": 42.3,
            },
            "by_endpoint": [
                {
                    "endpoint": "/mcp",
                    "requests": 30,
                    "cache_hits": 0,
                    "errors": 0,
                    "payment_challenges_402": 18,
                    "method_not_allowed_405": 12,
                    "errors_4xx": 0,
                    "errors_5xx": 0,
                    "avg_latency_ms": 55.1,
                }
            ],
            "by_channel": [
                {
                    "channel": "cardioasist_colleague",
                    "requests": 70,
                    "cache_hits": 60,
                    "cache_hit_rate": 0.8571,
                    "errors": 2,
                    "payment_challenges_402": 0,
                    "method_not_allowed_405": 0,
                    "errors_4xx": 2,
                    "errors_5xx": 0,
                    "avg_latency_ms": 36.8,
                }
            ],
            "by_client": [],
            "by_day": [
                {
                    "date": "2026-12-22",
                    "requests": 100,
                    "cache_hits": 60,
                    "errors": 5,
                    "payment_challenges_402": 18,
                    "method_not_allowed_405": 12,
                    "errors_4xx": 4,
                    "errors_5xx": 1,
                }
            ],
        }


class FakeCacheRepo:
    def __init__(self, table: str, total_rows: int) -> None:
        self._table = table
        self._total = total_rows

    async def get_stats(self) -> dict[str, Any]:
        return {
            "available": True,
            "table": self._table,
            "total_rows": self._total,
            "valid_rows": self._total,
            "expired_rows": 0,
            "payload_bytes": 4096,
            "table_bytes": 32768,
            "oldest_created_at": "2026-12-22T00:00:00+00:00",
            "newest_created_at": "2026-12-22T12:00:00+00:00",
            "by_operation": [
                {
                    "operation": "search",
                    "total_rows": self._total,
                    "valid_rows": self._total,
                    "expired_rows": 0,
                }
            ],
        }

    async def get(self, cache_key: str) -> Any | None:
        return None

    async def get_with_stale(self, cache_key: str) -> dict[str, Any] | None:
        return None

    async def set(self, *args: Any, **kwargs: Any) -> None:
        return None


def _build_admin_app(
    *,
    master_key: str = "master_ops_secret_key_123456",
    alerts: list[str] | None = None,
) -> tuple[Any, FakeAdminBillingRepo, ActiveDefenseGuard]:
    settings = Settings(
        api_key=master_key,
        admin_session_secret="admin_hmac_test_secret_32_bytes_ok",
        admin_cookie_secure=True,
        admin_login_max_attempts=5,
        admin_login_window_seconds=900,
        admin_login_lockout_seconds=1800,
        cardioasist_session_secret="cardio_hmac_test_secret_32_bytes_ok",
        cardioasist_cookie_secure=True,
        public_base_url="https://salud.komodohosting.cloud",
    )
    alert_list = alerts if alerts is not None else []
    guard = ActiveDefenseGuard(
        rate_limit_per_min=100,
        rate_limit_per_day=1000,
        alert_cooldown_seconds=0,
        alert_sender=lambda msg: alert_list.append(msg),
        admin_login_max_attempts=5,
        admin_login_window_seconds=900,
        admin_login_lockout_seconds=1800,
    )
    billing_repo = FakeAdminBillingRepo()
    coding_service = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=settings,
    )
    app = create_app(
        settings=settings,
        coding_service=coding_service,
        defense_guard=guard,
        billing_repo=billing_repo,
        usage_repo=FakeAdminUsageRepo(),
        cima_cache_repo=FakeCacheRepo("public.cima_cache", 12),
        icd11_cache_repo=FakeCacheRepo("public.icd11_cache", 7),
    )
    return app, billing_repo, guard


def test_ops_static_assets_headers_size_and_hidden_from_openapi() -> None:
    app, _, _ = _build_admin_app()
    total_bytes = sum(p.stat().st_size for p in OPS_STATIC_DIR.iterdir() if p.is_file())
    assert total_bytes < 60_000, f"Panel /ops/ excede 60 KB: {total_bytes} bytes"

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        redir = c.get("/ops", follow_redirects=False)
        assert redir.status_code in (307, 308)
        assert redir.headers["location"].endswith("/ops/")

        for path in ("/ops/", "/ops/styles.css", "/ops/app.js"):
            resp = c.get(path)
            assert resp.status_code == 200, path
            csp = resp.headers.get("content-security-policy", "")
            assert "default-src 'self'" in csp
            assert "script-src 'self'" in csp
            assert "style-src 'self'" in csp
            robots = resp.headers.get("x-robots-tag", "")
            assert "noindex" in robots and "nofollow" in robots
            assert resp.headers.get("x-frame-options") == "DENY"
            assert resp.headers.get("x-content-type-options") == "nosniff"
            if path == "/ops/":
                assert "noindex, nofollow" in resp.text
                assert "innerHTML" not in resp.text
                assert 'id="kpi-402"' in resp.text
                assert 'id="kpi-4xx-sub"' in resp.text
                assert "<th>405</th>" in resp.text
                assert "app.js?v=5" in resp.text

        assert "innerHTML" not in (OPS_STATIC_DIR / "app.js").read_text(encoding="utf-8")
        assert c.get("/ops/..%2F.env").status_code == 404
        assert c.get("/ops/no-existe.js").status_code == 404

        root_json = c.get("/").json()
        assert "/ops" not in str(root_json)
        assert "/v1/admin" not in str(root_json)

        openapi = c.get("/openapi.json").json()
        assert not any(
            p.startswith("/v1/admin") or p.startswith("/ops") for p in openapi.get("paths", {})
        )


def test_admin_session_isolation_csrf_and_key_rotation() -> None:
    app, repo, _ = _build_admin_app(master_key="master_v1_secret_key")
    colleague_key, _ = repo.seed_key(label="Dra. Test", quota=3000)

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # Sin auth -> bootstrap 200 (authenticated=False) y 401 en el resto
        boot0 = c.get("/v1/admin/bootstrap")
        assert boot0.status_code == 200
        assert boot0.json()["authenticated"] is False
        for ep in (
            "/v1/admin/session",
            "/v1/admin/usage/summary",
            "/v1/admin/keys",
            "/v1/admin/orders",
            "/v1/admin/cache/stats",
        ):
            assert c.get(ep).status_code == 401, ep

        # Llave de cliente y cookie CardioAsist NO acceden a /v1/admin/*
        assert (
            c.get("/v1/admin/keys", headers={"X-API-Key": colleague_key}).status_code == 401
        )
        ca_login = c.post("/v1/cardioasist/session", json={"api_key": colleague_key})
        assert ca_login.status_code == 200
        assert c.get("/v1/admin/keys").status_code == 401
        assert c.get("/v1/admin/usage/summary").status_code == 401

        # Login admin válido emite cookie aislada HttpOnly; Secure; SameSite=Strict; Path=/v1/admin
        login = c.post("/v1/admin/session", json={"api_key": "master_v1_secret_key"})
        assert login.status_code == 200
        set_cookie = login.headers.get("set-cookie", "").lower()
        assert f"{ADMIN_SESSION_COOKIE}=" in set_cookie
        assert "httponly" in set_cookie
        assert "secure" in set_cookie
        assert "samesite=strict" in set_cookie
        assert f"path={ADMIN_SESSION_COOKIE_PATH}" in set_cookie
        assert "max-age=43200" in set_cookie
        assert c.get("/v1/admin/session").status_code == 200
        boot1 = c.get("/v1/admin/bootstrap")
        assert boot1.status_code == 200
        assert boot1.json()["authenticated"] is True

        # Anti-CSRF: Origin externo rechazado con 403 en mutación con cookie
        csrf_bad = c.post(
            "/v1/admin/keys",
            json={"client_label": "Intruso"},
            headers={"Origin": "https://evil.example"},
        )
        assert csrf_bad.status_code == 403

        # Flujo completo de dashboard y CRUD llaves con cookie
        summary = c.get("/v1/admin/usage/summary", params={"days": 7})
        assert summary.status_code == 200
        s_body = summary.json()
        assert s_body["totals"]["payment_challenges_402"] == 18
        assert s_body["totals"]["method_not_allowed_405"] == 12
        assert s_body["totals"]["errors_4xx"] == 4
        assert s_body["totals"]["errors_5xx"] == 1
        assert s_body["by_channel"][0]["channel"] == "cardioasist_colleague"
        assert s_body["by_endpoint"][0]["endpoint"] == "/mcp"
        assert s_body["by_endpoint"][0]["method_not_allowed_405"] == 12

        created = c.post(
            "/v1/admin/keys",
            json={
                "client_label": "Dr. Cardio Demo",
                "client_channel": "cardioasist_colleague",
                "plan": "custom",
                "monthly_quota": 3000,
                "duration_days": 90,
            },
            headers={"Origin": "https://salud.komodohosting.cloud"},
        )
        assert created.status_code == 201
        assert created.headers.get("cache-control") == "no-store"
        new_key_data = created.json()
        assert new_key_data["api_key"].startswith("kmd_clin_")
        new_id = new_key_data["api_key_id"]

        listing = c.get("/v1/admin/keys", params={"channel": "cardioasist_colleague"})
        assert listing.status_code == 200
        assert listing.json()["count"] == 2

        rev = c.post(f"/v1/admin/keys/{new_id}/revoke")
        assert rev.status_code == 200
        assert rev.json()["revoked"] is True
        assert c.post("/v1/admin/keys/99999/revoke").status_code == 404

        orders = c.get("/v1/admin/orders", params={"days": 30})
        assert orders.status_code == 200
        assert orders.json()["totals"]["order_count"] == 2

        caches = c.get("/v1/admin/cache/stats")
        assert caches.status_code == 200
        assert caches.json()["cima_cache"]["total_rows"] == 12
        assert caches.json()["icd11_cache"]["total_rows"] == 7

        # Rotar API_KEY maestra invalida inmediatamente la cookie previa
        app.state.settings.api_key = "master_v2_rotated_key"
        assert c.get("/v1/admin/keys").status_code == 401

        # Restaurar y validar logout explícito
        app.state.settings.api_key = "master_v1_secret_key"
        c.post("/v1/admin/session", json={"api_key": "master_v1_secret_key"})
        out = c.post("/v1/admin/logout")
        assert out.status_code == 200
        assert out.json()["authenticated"] is False
        assert c.get("/v1/admin/session").status_code == 401


def test_admin_login_bruteforce_lockout_and_telegram_alert() -> None:
    alerts: list[str] = []
    app, _, _ = _build_admin_app(master_key="super_master_key_ok", alerts=alerts)

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        headers = {"X-Real-IP": "198.51.100.200"}
        for i in range(4):
            resp = c.post(
                "/v1/admin/session",
                json={"api_key": f"wrong_key_{i}_padding"},
                headers=headers,
            )
            assert resp.status_code == 401, i

        fifth = c.post(
            "/v1/admin/session",
            json={"api_key": "wrong_key_5_padding"},
            headers=headers,
        )
        assert fifth.status_code == 429
        assert fifth.json()["error"]["code"] == "ADMIN_LOGIN_LOCKED"
        assert int(fifth.headers.get("retry-after", "0")) >= 1
        assert len(alerts) == 1
        assert "198.51.100.200" in alerts[0]

        # Incluso con la llave correcta sigue bloqueada durante el lockout
        blocked_valid = c.post(
            "/v1/admin/session",
            json={"api_key": "super_master_key_ok"},
            headers=headers,
        )
        assert blocked_valid.status_code == 429


def test_admin_password_login_reset_change_and_surgeon_denied() -> None:
    import json

    import httpx

    from tests.test_cardioasist_v2 import FakeCardioAsistRepo

    mail_calls: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if "api.mailjet.com" in str(req.url):
            mail_calls.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"Messages": [{"Status": "success"}]})
        return httpx.Response(404)

    settings = Settings(
        api_key="master_ops_pw_secret_key",
        admin_session_secret="admin_hmac_pw_secret_32_bytes_ok",
        admin_cookie_secure=True,
        mailjet_api_key="mj_k",
        mailjet_secret_key="mj_s",
        public_base_url="https://salud.komodohosting.cloud",
    )
    ca_repo = FakeCardioAsistRepo()
    ca_repo.seed_user(
        username="pyriel",
        password="InitAdminPassword1!",
        role="superadmin",
        display_name="Liojel Peñalver",
        email="liojel@example.com",
        plan_tier="founder_courtesy",
        audit_status="approved",
    )
    ca_repo.seed_user(
        username="dra.cardio",
        password="SurgeonPassword1!",
        role="surgeon",
        display_name="Dra. Cardio",
        email="dra@example.com",
        plan_tier="founder_courtesy",
        audit_status="approved",
    )
    coding = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=settings,
    )
    app = create_app(
        settings=settings,
        coding_service=coding,
        billing_repo=FakeAdminBillingRepo(),
        usage_repo=FakeAdminUsageRepo(),
        cardioasist_repo=ca_repo,
        billing_http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # 1. Cirujano (no admin) NUNCA entra a /ops/
        assert (
            c.post(
                "/v1/admin/login",
                json={"username": "dra.cardio", "password": "SurgeonPassword1!"},
            ).status_code
            == 401
        )
        # 2. Forgot password ignora surgeon (no envía correo)
        assert (
            c.post("/v1/admin/forgot-password", json={"identifier": "dra.cardio"}).status_code
            == 200
        )
        assert len(mail_calls) == 0

        # 3. Superadmin pyriel entra con usuario y contraseña
        ok = c.post(
            "/v1/admin/login",
            json={"username": "pyriel", "password": "InitAdminPassword1!"},
        )
        assert ok.status_code == 200
        assert ok.json()["username"] == "pyriel"
        assert c.get("/v1/admin/bootstrap").json()["username"] == "pyriel"
        assert c.get("/v1/admin/keys").status_code == 200
        assert c.get("/v1/admin/clinical/users").status_code == 200

        # 4. Change password desde /ops/
        assert (
            c.post(
                "/v1/admin/change-password",
                json={
                    "current_password": "InitAdminPassword1!",
                    "new_password": "UpdatedAdminPassword2!",
                },
            ).status_code
            == 200
        )
        c.post("/v1/admin/logout")
        assert (
            c.post(
                "/v1/admin/login",
                json={"username": "pyriel", "password": "InitAdminPassword1!"},
            ).status_code
            == 401
        )
        assert (
            c.post(
                "/v1/admin/login",
                json={"username": "pyriel", "password": "UpdatedAdminPassword2!"},
            ).status_code
            == 200
        )

        # 5. Forgot & Reset password por Mailjet (/ops/#reset=...)
        fg = c.post("/v1/admin/forgot-password", json={"identifier": "pyriel"})
        assert fg.status_code == 200 and len(mail_calls) == 1
        body = mail_calls[0]["Messages"][0]["TextPart"]
        assert "/ops/#reset=" in body
        tok = body.split("/ops/#reset=")[1].splitlines()[0].strip()
        assert (
            c.post(
                "/v1/admin/reset-password",
                json={"token": tok, "new_password": "ResetAdminPassword3!"},
            ).status_code
            == 200
        )
        assert (
            c.post(
                "/v1/admin/reset-password",
                json={"token": tok, "new_password": "ReuseAdminPassword4!"},
            ).status_code
            == 400
        )
        assert (
            c.post(
                "/v1/admin/login",
                json={"username": "pyriel", "password": "ResetAdminPassword3!"},
            ).status_code
            == 200
        )

        # 6. 422 en /v1/admin/login suprime 'input' (anti-fuga contraseña)
        bad422 = c.post("/v1/admin/login", json={"username": "pyriel", "password": "123"})
        assert bad422.status_code == 422
        assert "123" not in bad422.text and "input" not in bad422.text
