"""Pruebas de empaquetado comercial: OpenAPI/RapidAPI, Smithery, Glama y Apify Standby Proxy."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent


def test_rapidapi_openapi_json_is_valid_and_complete() -> None:
    openapi_path = ROOT / "deploy" / "rapidapi" / "openapi.json"
    schema = json.loads(openapi_path.read_text(encoding="utf-8"))

    assert schema["info"]["version"] == "0.3.0"
    assert schema["servers"][0]["url"] == "https://salud.komodohosting.cloud"
    assert set(schema["components"]["securitySchemes"]) == {"ApiKeyAuth", "BearerAuth"}
    for path in (
        "/v1/validate",
        "/v1/cie10/search",
        "/v1/cie11/search",
        "/v1/loinc/search",
        "/v1/map",
        "/v1/medicamentos/search",
    ):
        assert path in schema["paths"]
    for forbidden in ("/v1/admin", "/v1/cardioasist", "/ops"):
        assert not any(p.startswith(forbidden) for p in schema["paths"])


def test_smithery_glama_and_apify_manifests_are_valid() -> None:
    smithery = yaml.safe_load((ROOT / "smithery.yaml").read_text(encoding="utf-8"))
    assert smithery["startCommand"]["type"] == "http"
    assert "apiKey" in smithery["startCommand"]["configSchema"]["required"]

    server_meta = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    assert server_meta["version"] == "0.3.0"

    glama = json.loads((ROOT / "glama.json").read_text(encoding="utf-8"))
    assert glama["$schema"] == "https://glama.ai/mcp/schemas/server.json"
    assert len(glama["maintainers"]) >= 1

    actor = json.loads((ROOT / "deploy" / "apify" / ".actor" / "actor.json").read_text("utf-8"))
    assert actor["usesStandbyMode"] is True
    assert actor["webServerMcpPath"] == "/mcp"
    assert actor["payPerEvent"] is True

    ppe = json.loads(
        (ROOT / "deploy" / "apify" / ".actor" / "pay_per_event.json").read_text("utf-8")
    )
    assert set(ppe["events"]) == {
        "validate-code",
        "search-cie10",
        "search-cie11",
        "search-loinc-es",
        "map-clinical-text",
        "search-medicamentos-cima",
        "get-ficha-tecnica-cima",
    }


def test_apify_proxy_forwards_key_and_charges_ppe() -> None:
    proxy_path = ROOT / "deploy" / "apify" / "proxy_actor.py"
    spec = importlib.util.spec_from_file_location("apify_proxy_actor", proxy_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    charged: list[str] = []

    async def fake_charge(event_name: str) -> None:
        charged.append(event_name)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-API-Key") == "secret-upstream"
        if request.url.path == "/v1/validate":
            return httpx.Response(200, json={"is_valid": True, "normalized_code": "E11.9"})
        if request.url.path == "/mcp/":
            return httpx.Response(
                200,
                json={"jsonrpc": "2.0", "id": 1, "result": {"content": [], "isError": False}},
            )
        return httpx.Response(404, json={"error": "not found"})

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    proxy_app = module.create_proxy_app(
        upstream_url="https://salud.komodohosting.cloud",
        upstream_api_key="secret-upstream",
        http_client=http_client,
        charge_callback=fake_charge,
    )
    with TestClient(proxy_app) as c:
        probe = c.get("/", headers={"x-apify-container-server-readiness-probe": "1"})
        assert probe.status_code == 200

        rest = c.get("/v1/validate", params={"code": "E11.9", "system": "CIE10-DX"})
        assert rest.status_code == 200

        mcp = c.post(
            "/mcp/",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "search_cie11", "arguments": {"query": "diabetes"}},
            },
        )
        assert mcp.status_code == 200

    assert charged == ["validate-code", "search-cie11"]
