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
        errs = sum(
            1
            for e in self.events
            if int(e.get("status_code", 200)) >= 400 and int(e.get("status_code", 200)) != 402
        )
        c402 = sum(1 for e in self.events if int(e.get("status_code", 200)) == 402)
        return {
            "window_days": days,
            "totals": {
                "requests": reqs,
                "cache_hits": hits,
                "cache_hit_rate": round(hits / reqs, 4) if reqs else 0.0,
                "errors": errs,
                "payment_challenges_402": c402,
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
                "requests": 100,
                "cache_hits": 10,
                "errors": 3,
                "payment_challenges_402": 90,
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
    assert captured[-1][1]["error_count"] == 0

    await repo.record_daily_usage(
        actor_type="public",
        api_key_id=None,
        endpoint="/v1/validate",
        status_code=401,
        latency_ms=1,
    )
    assert captured[-1][1]["error_count"] == 1

    summary = await repo.get_summary(days=7)
    assert summary["totals"]["payment_challenges_402"] == 90
    assert summary["totals"]["errors_4xx"] == 2
    assert summary["totals"]["errors_5xx"] == 1
    assert summary["totals"]["errors"] == 3
    assert any("payment_challenges_402" in sql for sql, _ in captured)
