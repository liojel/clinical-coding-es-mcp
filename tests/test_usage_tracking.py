"""Pruebas de tracking agregado de uso de API (cero PII) y endpoint admin."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.clients.aemps_cima import AempsCimaClient
from app.config import Settings
from app.main import create_app
from app.repositories.usage_repo import normalize_usage_endpoint
from app.services.cima_service import CimaService
from app.services.coding_service import CodingService
from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client
from tests.test_cardioasist_pwa import FakeColleagueBillingRepo


class FakeUsageRepo:
    def __init__(self, *, fail_record: bool = False) -> None:
        self.events: list[dict[str, Any]] = []
        self.fail_record = fail_record

    async def record_daily_usage(self, **kwargs: Any) -> None:
        if self.fail_record:
            raise RuntimeError("DB down simulada")
        self.events.append(kwargs)

    async def get_summary(self, days: int = 7) -> dict[str, Any]:
        reqs = len(self.events)
        hits = sum(1 for e in self.events if e.get("cache_hit"))
        c402 = sum(1 for e in self.events if int(e.get("status_code", 200)) == 402)
        c405 = sum(1 for e in self.events if int(e.get("status_code", 200)) == 405)
        errs = sum(
            1
            for e in self.events
            if int(e.get("status_code", 200)) >= 400
            and int(e.get("status_code", 200)) not in (402, 405)
        )
        return {
            "window_days": days,
            "totals": {
                "requests": reqs,
                "cache_hits": hits,
                "cache_hit_rate": round(hits / reqs, 4) if reqs else 0.0,
                "errors": errs,
                "payment_challenges_402": c402,
                "method_not_allowed_405": c405,
                "errors_4xx": errs,
                "errors_5xx": 0,
                "avg_latency_ms": 12.5 if reqs else 0.0,
            },
            "by_endpoint": [],
            "by_channel": [],
            "by_client": [],
            "by_day": [],
        }


def test_normalize_usage_endpoint_strips_queries_and_ids() -> None:
    assert (
        normalize_usage_endpoint("/v1/medicamentos/73300/ficha?secciones=4.1")
        == "/v1/medicamentos/{nregistro}/ficha"
    )
    assert normalize_usage_endpoint("/v1/medicamentos/73300") == "/v1/medicamentos/{nregistro}"
    assert normalize_usage_endpoint("/v1/medicamentos/search?query=enalapril") == (
        "/v1/medicamentos/search"
    )
    assert normalize_usage_endpoint("/mcp/") == "/mcp"
    assert normalize_usage_endpoint("/mcp/", route_path="/") == "/mcp"
    assert normalize_usage_endpoint("/mcp", route_path="/") == "/mcp"
    assert (
        normalize_usage_endpoint(
            "/v1/medicamentos/73300/ficha",
            route_path="/v1/medicamentos/{nregistro}/ficha",
        )
        == "/v1/medicamentos/{nregistro}/ficha"
    )


def test_usage_tracking_hook_and_admin_summary_auth() -> None:
    settings = Settings(
        api_key="master_admin_secret",
        cardioasist_session_secret="test_hmac_session_secret_value_32b",
    )
    billing_repo = FakeColleagueBillingRepo()
    colleague_key, colleague_id = billing_repo.seed_key(label="Dra. Laura", quota=3000)
    usage_repo = FakeUsageRepo()

    def cima_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"totalFilas": 1, "pagina": 1, "resultados": []},
        )

    cima_service = CimaService(
        cima_client=AempsCimaClient(
            http_client=httpx.AsyncClient(
                base_url="https://cima.aemps.es/cima/rest",
                transport=httpx.MockTransport(cima_handler),
            )
        ),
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
        usage_repo=usage_repo,
    )

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # Llamada no autorizada se contabiliza sin query strings
        unauth = c.get("/v1/cie10/search", params={"query": "dato-clinico-secreto"})
        assert unauth.status_code == 401

        # Llamada con llave de colega
        ok_col = c.get(
            "/v1/medicamentos/search",
            params={"query": "enalapril"},
            headers={"X-API-Key": colleague_key},
        )
        assert ok_col.status_code == 200

        # Endpoint admin rechaza sin clave, con llave de colega y con cookie
        assert c.get("/v1/admin/usage/summary").status_code == 401
        assert (
            c.get("/v1/admin/usage/summary", headers={"X-API-Key": colleague_key}).status_code
            == 401
        )
        login = c.post("/v1/cardioasist/session", json={"api_key": colleague_key})
        assert login.status_code == 200
        assert c.get("/v1/admin/usage/summary").status_code == 401

        # Endpoint admin acepta solo API_KEY maestra
        summary = c.get(
            "/v1/admin/usage/summary",
            params={"days": 7},
            headers={"X-API-Key": "master_admin_secret"},
        )
        assert summary.status_code == 200
        body = summary.json()
        assert body["window_days"] == 7
        assert body["totals"]["requests"] >= 2
        assert body["totals"]["errors"] >= 1

    # Verificar cero PII en eventos registrados
    serialized = str(usage_repo.events)
    assert "dato-clinico-secreto" not in serialized
    assert "enalapril" not in serialized
    assert any(
        e["actor_type"] == "api_key"
        and e["api_key_id"] == colleague_id
        and e["endpoint"] == "/v1/medicamentos/search"
        for e in usage_repo.events
    )


async def test_usage_tracking_error_does_not_break_request() -> None:
    settings = Settings(api_key="master_secret")
    usage_repo = FakeUsageRepo(fail_record=True)
    coding_service = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=settings,
    )
    app = create_app(
        settings=settings,
        coding_service=coding_service,
        usage_repo=usage_repo,
    )
    with TestClient(app) as c:
        resp = c.get(
            "/v1/validate",
            params={"code": "E11.9", "system": "CIE10-DX"},
            headers={"X-API-Key": "master_secret"},
        )
        assert resp.status_code == 200
    await asyncio.sleep(0)


async def test_usage_repo_402_not_counted_as_error_and_summary_sql() -> None:
    from app.repositories.usage_repo import UsageRepository

    captured: list[tuple[str, dict[str, Any]]] = []

    class FakeResult:
        def mappings(self):
            return self

        def one(self):
            return {
                "requests": 115,
                "cache_hits": 10,
                "errors": 3,
                "payment_challenges_402": 90,
                "method_not_allowed_405": 15,
                "errors_4xx": 2,
                "errors_5xx": 1,
                "total_latency_ms": 500,
            }

        def all(self):
            return []

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, stmt, params):
            captured.append((str(stmt), dict(params)))
            return FakeResult()

        async def commit(self):
            return None

    repo = UsageRepository(lambda: FakeSession())  # type: ignore[arg-type,return-value]
    await repo.record_daily_usage(
        actor_type="x402",
        api_key_id=None,
        endpoint="/mcp",
        status_code=402,
        latency_ms=1,
    )
    assert captured[-1][1]["status_class"] == "4xx"
    assert captured[-1][1]["status_405_count"] == 0
    assert captured[-1][1]["error_count"] == 0

    await repo.record_daily_usage(
        actor_type="public",
        api_key_id=None,
        endpoint="/mcp",
        status_code=405,
        latency_ms=2,
    )
    assert captured[-1][1]["status_class"] == "4xx"
    assert captured[-1][1]["status_405_count"] == 1
    assert captured[-1][1]["error_count"] == 0

    for code in (400, 401, 422):
        await repo.record_daily_usage(
            actor_type="public",
            api_key_id=None,
            endpoint="/v1/validate",
            status_code=code,
            latency_ms=1,
        )
        assert captured[-1][1]["status_class"] == "4xx"
        assert captured[-1][1]["status_405_count"] == 0
        assert captured[-1][1]["error_count"] == 1

    summary = await repo.get_summary(days=7)
    assert summary["totals"]["payment_challenges_402"] == 90
    assert summary["totals"]["method_not_allowed_405"] == 15
    assert summary["totals"]["errors_4xx"] == 2
    assert summary["totals"]["errors_5xx"] == 1
    assert summary["totals"]["errors"] == 3
    assert any("payment_challenges_402" in sql for sql, _ in captured)
    assert any("status_405_count" in sql for sql, _ in captured)
    assert any("method_not_allowed_405" in sql for sql, _ in captured)


def test_usage_405_separated_from_actionable_4xx_end_to_end() -> None:
    class AggregatingUsageRepo:
        def __init__(self) -> None:
            self.rows: dict[tuple[str, str, str], dict[str, int]] = {}

        async def record_daily_usage(
            self,
            *,
            actor_type: str,
            api_key_id: int | None,
            endpoint: str,
            status_code: int,
            latency_ms: int,
            cache_hit: bool = False,
        ) -> None:
            s_class = "5xx" if status_code >= 500 else "4xx" if status_code >= 400 else "2xx"
            key = (actor_type, endpoint, s_class)
            row = self.rows.setdefault(
                key, {"request_count": 0, "status_405_count": 0, "error_count": 0}
            )
            row["request_count"] += 1
            if status_code == 405:
                row["status_405_count"] += 1
            elif status_code >= 400 and status_code != 402:
                row["error_count"] += 1

        async def get_summary(self, days: int = 7) -> dict[str, Any]:
            reqs = sum(r["request_count"] for r in self.rows.values())
            c405 = sum(r["status_405_count"] for r in self.rows.values())
            err_4xx = sum(
                max(r["request_count"] - r["status_405_count"], 0)
                for (actor, _ep, sc), r in self.rows.items()
                if sc == "4xx" and actor != "x402"
            )
            return {
                "window_days": days,
                "totals": {
                    "requests": reqs,
                    "cache_hits": 0,
                    "cache_hit_rate": 0.0,
                    "errors": err_4xx,
                    "payment_challenges_402": 0,
                    "method_not_allowed_405": c405,
                    "errors_4xx": err_4xx,
                    "errors_5xx": 0,
                    "avg_latency_ms": 1.0,
                },
                "by_endpoint": [],
                "by_channel": [],
                "by_client": [],
                "by_day": [],
            }

    settings = Settings(api_key="master_admin_secret_405")
    usage_repo = AggregatingUsageRepo()
    coding_service = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=settings,
    )
    app = create_app(settings=settings, coding_service=coding_service, usage_repo=usage_repo)

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        assert c.get("/mcp/").status_code == 405
        assert c.get("/v1/billing/verify-usdt").status_code == 405
        assert c.get("/v1/cie10/search", params={"query": "diabetes"}).status_code == 401
        assert c.post("/v1/billing/verify-usdt", json={"plan": "pro"}).status_code == 422
        assert (
            c.post(
                "/mcp/",
                content=b"{malformed",
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                    "X-API-Key": "master_admin_secret_405",
                },
            ).status_code
            == 400
        )

        summary = c.get(
            "/v1/admin/usage/summary",
            params={"days": 7},
            headers={"X-API-Key": "master_admin_secret_405"},
        )
        assert summary.status_code == 200
        totals = summary.json()["totals"]
        assert totals["requests"] == 5
        assert totals["method_not_allowed_405"] == 2
        assert totals["errors_4xx"] == 3
        assert totals["errors"] == 3
