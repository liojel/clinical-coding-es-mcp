"""Pruebas del gate x402 en /mcp: discovery publico y tools/call pagado."""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.coding_service import CodingService
from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client
from tests.test_billing_x402 import DUMMY_X402_WALLET, FakeBillingRepo

MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "Host": "salud.komodohosting.cloud",
}


def _build_x402_app():
    settings = Settings(
        api_key="master_secret_key",
        x402_enabled=True,
        x402_pay_to_wallet=DUMMY_X402_WALLET,
        x402_facilitator_url="https://mock-facilitator.local",
        mcp_allowed_hosts="salud.komodohosting.cloud,127.0.0.1:*,localhost:*",
    )
    service = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=settings,
    )
    http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200))
    )
    return create_app(
        settings=settings,
        coding_service=service,
        billing_repo=FakeBillingRepo(),
        billing_http_client=http_client,
    )


def _rpc(client: TestClient, method: str, params: dict | None = None):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        payload["params"] = params
    return client.post("/mcp/", headers=MCP_HEADERS, json=payload)


def test_mcp_discovery_methods_bypass_x402_gate() -> None:
    with TestClient(_build_x402_app()) as client:
        for method in (
            "prompts/list",
            "resources/list",
            "resources/templates/list",
            "server/discover",
        ):
            resp = _rpc(client, method, {})
            assert resp.status_code == 200, (method, resp.status_code, resp.text)
            body = resp.json()
            assert body.get("jsonrpc") == "2.0"
            if method == "server/discover":
                assert "result" in body and "error" not in body
                assert body["result"]["name"] == "cloud.komodohosting.salud/clinical-coding-es-mcp"
                assert len(body["result"]["tools"]) == 7
            else:
                assert "result" in body or body.get("error", {}).get("code") in (
                    -32601,
                    -32600,
                    -32602,
                )


def test_mcp_initialize_and_tools_list_stay_public() -> None:
    with TestClient(_build_x402_app()) as client:
        init = _rpc(
            client,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-mcp-gate", "version": "1.0.0"},
            },
        )
        assert init.status_code == 200
        assert "result" in init.json()

        tools = _rpc(client, "tools/list", {})
        assert tools.status_code == 200
        assert tools.json()["result"]["tools"]


def test_mcp_tools_call_requires_x402_payment() -> None:
    with TestClient(_build_x402_app()) as client:
        resp = _rpc(
            client,
            "tools/call",
            {"name": "validate_code", "arguments": {"code": "E11.9"}},
        )
        assert resp.status_code == 402
        assert resp.headers.get("PAYMENT-REQUIRED")
        body = resp.json()
        assert body["x402Version"] == 2
        assert body["accepts"][0]["network"] == "eip155:8453"
