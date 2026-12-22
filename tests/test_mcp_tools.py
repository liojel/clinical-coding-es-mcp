"""Pruebas del servidor MCP (herramientas, Streamable HTTP y MCP_ALLOWED_HOSTS)."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.mcp_server.server import build_mcp_server
from app.services.coding_service import CodingService

EXPECTED_TOOLS = {
    "validate_code",
    "search_cie10",
    "search_cie11",
    "search_loinc_es",
    "map_clinical_text",
}


async def test_mcp_registers_exact_contract_tools(coding_service: CodingService) -> None:
    mcp = build_mcp_server(coding_service)
    tools = await mcp.list_tools()
    tool_names = {tool.name for tool in tools}
    assert tool_names == EXPECTED_TOOLS


async def test_mcp_direct_tool_calls_return_metadata(coding_service: CodingService) -> None:
    mcp = build_mcp_server(coding_service)

    _, structured_val = await mcp.call_tool(
        "validate_code",
        {"code": "E11.9", "system": "CIE10-DX"},
    )
    payload_val = structured_val if isinstance(structured_val, dict) else json.loads(structured_val)
    assert payload_val["is_valid"] is True
    assert payload_val["code_system"] == "CIE10-DX"
    assert "notice" in payload_val

    _, structured_err = await mcp.call_tool(
        "validate_code",
        {"code": "E11.9", "system": "INVALIDO"},
    )
    payload_err = structured_err if isinstance(structured_err, dict) else json.loads(structured_err)
    assert payload_err["error"]["code"] == "INVALID_CODE_SYSTEM"


def test_mcp_streamable_http_tools_list_and_call(client: TestClient) -> None:
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "Host": "salud.komodohosting.cloud",
    }

    init_resp = client.post(
        "/mcp/",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-client", "version": "1.0.0"},
            },
        },
    )
    assert init_resp.status_code == 200
    init_body = init_resp.json()
    assert init_body["result"]["serverInfo"]["name"] == "clinical-coding-es-mcp"

    list_resp = client.post(
        "/mcp/",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {},
        },
    )
    assert list_resp.status_code == 200
    names = {t["name"] for t in list_resp.json()["result"]["tools"]}
    assert names == EXPECTED_TOOLS

    call_resp = client.post(
        "/mcp/",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "search_loinc_es",
                "arguments": {"query": "glucemia", "region": "ar", "limit": 5},
            },
        },
    )
    assert call_resp.status_code == 200
    call_body = call_resp.json()
    assert call_body["result"]["isError"] is False
    text_content = call_body["result"]["content"][0]["text"]
    parsed = json.loads(text_content)
    assert parsed["region"] == "ar"
    assert parsed["results"][0]["loinc_num"] == "2345-7"


def test_mcp_rejects_disallowed_host_header(client: TestClient) -> None:
    resp = client.post(
        "/mcp/",
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Host": "evil.example.com",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert resp.status_code == 421


def test_mcp_requires_auth_when_api_key_configured() -> None:
    from app.config import Settings
    from app.main import create_app
    from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client

    settings = Settings(
        api_key="kmd_clin_test_key",
        mcp_allowed_hosts="salud.komodohosting.cloud,127.0.0.1:*,localhost:*",
    )
    service = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=settings,
    )
    app = create_app(settings=settings, coding_service=service)
    base_headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "Host": "salud.komodohosting.cloud",
    }
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}

    with TestClient(app) as c:
        assert c.get("/health").status_code == 200

        unauth = c.post("/mcp/", headers=base_headers, json=payload)
        assert unauth.status_code == 401
        assert unauth.json()["error"]["code"] == "UNAUTHORIZED"

        bad_key = c.post(
            "/mcp/",
            headers={**base_headers, "X-API-Key": "clave-incorrecta"},
            json=payload,
        )
        assert bad_key.status_code == 401

        opt = c.options("/mcp/", headers={"Host": "salud.komodohosting.cloud"})
        assert opt.status_code != 401

        ok_key = c.post(
            "/mcp/",
            headers={**base_headers, "X-API-Key": "kmd_clin_test_key"},
            json=payload,
        )
        assert ok_key.status_code == 200
        assert {t["name"] for t in ok_key.json()["result"]["tools"]} == EXPECTED_TOOLS

        ok_bearer = c.post(
            "/mcp/",
            headers={**base_headers, "Authorization": "Bearer kmd_clin_test_key"},
            json=payload,
        )
        assert ok_bearer.status_code == 200
        assert {t["name"] for t in ok_bearer.json()["result"]["tools"]} == EXPECTED_TOOLS


def test_mcp_stdio_entrypoint_initialize_and_list_tools() -> None:
    import subprocess
    import sys

    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-stdio", "version": "1.0.0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    stdin_payload = "\n".join(json.dumps(msg) for msg in messages) + "\n"

    proc = subprocess.run(
        [sys.executable, "-u", "-m", "app.mcp_server"],
        input=stdin_payload,
        text=True,
        capture_output=True,
        timeout=20,
        check=True,
    )

    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    by_id = {resp["id"]: resp for resp in responses if "id" in resp}
    assert by_id[1]["result"]["serverInfo"]["name"] == "clinical-coding-es-mcp"
    tool_names = {tool["name"] for tool in by_id[2]["result"]["tools"]}
    assert tool_names == EXPECTED_TOOLS
