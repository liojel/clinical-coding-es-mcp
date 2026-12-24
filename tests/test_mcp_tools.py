"""Pruebas del servidor MCP (herramientas, Streamable HTTP y MCP_ALLOWED_HOSTS)."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.mcp_server.server import build_mcp_server
from app.services.cima_service import CimaService
from app.services.coding_service import CodingService

EXPECTED_TOOLS = {
    "validate_code",
    "search_cie10",
    "search_cie11",
    "search_loinc_es",
    "map_clinical_text",
    "search_medicamentos_cima",
    "get_ficha_tecnica_cima",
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
    list_payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    call_payload = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "validate_code",
            "arguments": {"code": "E11.9", "system": "CIE10-DX"},
        },
    }

    with TestClient(app) as c:
        assert c.get("/health").status_code == 200

        # Handshake y descubrimiento abiertos sin auth
        init_pub = c.post(
            "/mcp/",
            headers=base_headers,
            json={
                "jsonrpc": "2.0",
                "id": 10,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "liveness-bot", "version": "0.1"},
                },
            },
        )
        assert init_pub.status_code == 200
        assert init_pub.json()["result"]["serverInfo"]["name"] == "clinical-coding-es-mcp"

        ping_pub = c.post(
            "/mcp/",
            headers=base_headers,
            json={"jsonrpc": "2.0", "id": 11, "method": "ping", "params": {}},
        )
        assert ping_pub.status_code == 200

        notif_pub = c.post(
            "/mcp/",
            headers=base_headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        assert notif_pub.status_code == 202

        list_pub = c.post("/mcp/", headers=base_headers, json=list_payload)
        assert list_pub.status_code == 200
        assert {t["name"] for t in list_pub.json()["result"]["tools"]} == EXPECTED_TOOLS

        # GET /mcp/ sin auth -> 405 (evita abrir SSE infinito)
        get_pub = c.get("/mcp/", headers={"Host": "salud.komodohosting.cloud"})
        assert get_pub.status_code == 405
        assert get_pub.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
        assert "POST" in get_pub.headers.get("allow", "")

        # tools/call sin auth o con clave inválida -> 401
        unauth = c.post("/mcp/", headers=base_headers, json=call_payload)
        assert unauth.status_code == 401
        assert unauth.json()["error"]["code"] == "UNAUTHORIZED"

        bad_key = c.post(
            "/mcp/",
            headers={**base_headers, "X-API-Key": "clave-incorrecta"},
            json=call_payload,
        )
        assert bad_key.status_code == 401

        opt = c.options("/mcp/", headers={"Host": "salud.komodohosting.cloud"})
        assert opt.status_code != 401

        ok_key = c.post(
            "/mcp/",
            headers={**base_headers, "X-API-Key": "kmd_clin_test_key"},
            json=call_payload,
        )
        assert ok_key.status_code == 200
        parsed_key = json.loads(ok_key.json()["result"]["content"][0]["text"])
        assert parsed_key["is_valid"] is True

        ok_bearer = c.post(
            "/mcp/",
            headers={**base_headers, "Authorization": "Bearer kmd_clin_test_key"},
            json=call_payload,
        )
        assert ok_bearer.status_code == 200
        parsed_bearer = json.loads(ok_bearer.json()["result"]["content"][0]["text"])
        assert parsed_bearer["is_valid"] is True


def test_mcp_discovery_open_vs_tools_call_and_batch_402_with_rate_limit() -> None:
    from app.config import Settings
    from app.main import create_app
    from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client

    settings = Settings(
        api_key="kmd_clin_master_x402",
        x402_enabled=True,
        x402_pay_to_wallet="0x2222222222222222222222222222222222222222",
        mcp_discovery_rate_limit_per_min=3,
        mcp_discovery_rate_limit_per_day=20,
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
    ip1 = {**base_headers, "X-Real-IP": "203.0.113.55"}
    ip2 = {**base_headers, "X-Real-IP": "203.0.113.56"}

    call_payload = {
        "jsonrpc": "2.0",
        "id": 9,
        "method": "tools/call",
        "params": {
            "name": "validate_code",
            "arguments": {"code": "E11.9", "system": "CIE10-DX"},
        },
    }
    list_payload = {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}}

    with TestClient(app) as c:
        assert (
            c.post(
                "/mcp/",
                headers=ip1,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "mcpbeat", "version": "0.1"},
                    },
                },
            ).status_code
            == 200
        )
        assert (
            c.post(
                "/mcp/",
                headers=ip1,
                json={"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}},
            ).status_code
            == 200
        )
        r_list = c.post("/mcp/", headers=ip1, json=list_payload)
        assert r_list.status_code == 200
        assert {t["name"] for t in r_list.json()["result"]["tools"]} == EXPECTED_TOOLS

        # 4ª llamada de descubrimiento desde la misma IP -> 429 RATE_LIMITED
        r_limited = c.post("/mcp/", headers=ip1, json=list_payload)
        assert r_limited.status_code == 429
        assert r_limited.json()["error"]["code"] == "RATE_LIMITED"

        # Otra IP: notificaciones permitidas, pero tools/call, batch mixto y JSON malo -> 402
        assert (
            c.post(
                "/mcp/",
                headers=ip2,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            ).status_code
            == 202
        )

        r_call_402 = c.post("/mcp/", headers=ip2, json=call_payload)
        assert r_call_402.status_code == 402
        assert "PAYMENT-REQUIRED" in r_call_402.headers

        r_batch_402 = c.post("/mcp/", headers=ip2, json=[list_payload, call_payload])
        assert r_batch_402.status_code == 402
        assert "PAYMENT-REQUIRED" in r_batch_402.headers

        r_bad_json = c.post("/mcp/", headers=ip2, content=b"{invalid json")
        assert r_bad_json.status_code == 402

        r_empty = c.post("/mcp/", headers=ip2, content=b"")
        assert r_empty.status_code == 402

        # tools/list con clave inválida no se cuela por bypass
        r_bad_key = c.post(
            "/mcp/",
            headers={**ip2, "X-API-Key": "clave-invalida"},
            json=list_payload,
        )
        assert r_bad_key.status_code == 402

        # tools/call con API_KEY maestra -> 200
        r_ok = c.post(
            "/mcp/",
            headers={**ip2, "X-API-Key": "kmd_clin_master_x402"},
            json=call_payload,
        )
        assert r_ok.status_code == 200
        assert json.loads(r_ok.json()["result"]["content"][0]["text"])["is_valid"] is True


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


async def test_mcp_cima_direct_tool_calls(
    coding_service: CodingService,
    cima_service: CimaService,
) -> None:
    mcp = build_mcp_server(coding_service, cima_service=cima_service)

    _, search_out = await mcp.call_tool(
        "search_medicamentos_cima",
        {"query": "enalapril", "limit": 5},
    )
    search_payload = search_out if isinstance(search_out, dict) else json.loads(search_out)
    assert search_payload["code_system"] == "AEMPS-CIMA"
    assert search_payload["results"][0]["nregistro"] == "73300"

    _, search_err = await mcp.call_tool("search_medicamentos_cima", {})
    err_payload = search_err if isinstance(search_err, dict) else json.loads(search_err)
    assert err_payload["error"]["code"] == "INVALID_PARAMETER"

    _, ft_out = await mcp.call_tool(
        "get_ficha_tecnica_cima",
        {"nregistro": "73300", "secciones": "4.1,4.2"},
    )
    ft_payload = ft_out if isinstance(ft_out, dict) else json.loads(ft_out)
    assert ft_payload["code_system"] == "AEMPS-CIMA"
    assert ft_payload["segmentada"] is True
    assert "<" not in ft_payload["secciones"][0]["texto"]
    assert "sección 4.1" in ft_payload["secciones"][0]["texto"]
    assert "Nota de seguridad AEMPS" in ft_payload["resumen_whatsapp"]

    _, ft_err = await mcp.call_tool("get_ficha_tecnica_cima", {"nregistro": "999999"})
    ft_err_payload = ft_err if isinstance(ft_err, dict) else json.loads(ft_err)
    assert ft_err_payload["error"]["code"] == "MEDICAMENTO_NOT_FOUND"


def test_mcp_streamable_http_cima_tool_calls(client: TestClient) -> None:
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "Host": "salud.komodohosting.cloud",
    }

    r_search = client.post(
        "/mcp/",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "search_medicamentos_cima",
                "arguments": {"query": "enalapril", "limit": 2},
            },
        },
    )
    assert r_search.status_code == 200
    body_search = r_search.json()
    assert body_search["result"]["isError"] is False
    parsed_search = json.loads(body_search["result"]["content"][0]["text"])
    assert parsed_search["code_system"] == "AEMPS-CIMA"
    assert parsed_search["results"][0]["nregistro"] == "73300"

    r_ft = client.post(
        "/mcp/",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "get_ficha_tecnica_cima",
                "arguments": {"nregistro": "73300", "secciones": "4.1,4.2"},
            },
        },
    )
    assert r_ft.status_code == 200
    body_ft = r_ft.json()
    assert body_ft["result"]["isError"] is False
    parsed_ft = json.loads(body_ft["result"]["content"][0]["text"])
    assert parsed_ft["code_system"] == "AEMPS-CIMA"
    assert parsed_ft["segmentada"] is True
    assert "<" not in parsed_ft["secciones"][0]["texto"]
    assert "FT_73300.pdf" in parsed_ft["resumen_whatsapp"]


async def test_mcp_tool_descriptions_and_schemas_tdqs_grade_a(
    coding_service: CodingService,
    cima_service: CimaService,
) -> None:
    mcp = build_mcp_server(coding_service, cima_service=cima_service)
    tools = await mcp.list_tools()
    by_name = {t.name: t for t in tools}
    assert set(by_name) == EXPECTED_TOOLS

    for name, tool in by_name.items():
        assert tool.title and tool.title.strip(), f"{name}: falta title"
        assert tool.description and len(tool.description) >= 150, f"{name}: description corta"
        assert "\n        " not in tool.description, f"{name}: sangría cruda en description"
        assert tool.annotations is not None, f"{name}: faltan annotations"
        assert tool.annotations.readOnlyHint is True, f"{name}: readOnlyHint debe ser True"
        assert tool.annotations.destructiveHint is False, f"{name}: destructiveHint debe ser False"
        props = tool.inputSchema.get("properties", {})
        assert props, f"{name}: sin propiedades en inputSchema"
        for prop_name, prop_schema in props.items():
            assert prop_schema.get("description", "").strip(), (
                f"{name}.{prop_name}: falta description en inputSchema"
            )

    cie11_desc = by_name["search_cie11"].description or ""
    assert "CIE-11" in cie11_desc
    assert "WHO ICD-API" in cie11_desc
    assert "1 y 50" in cie11_desc
    assert "results[]" in cie11_desc
    assert "is_leaf" in cie11_desc
