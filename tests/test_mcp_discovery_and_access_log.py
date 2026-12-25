"""Pruebas de log acotado de User-Agent en /mcp y manifiestos públicos .well-known MCP."""

from __future__ import annotations

import json
import logging
import re

from fastapi.testclient import TestClient

from app.security import (
    extract_mcp_rpc_method,
    sanitize_mcp_rpc_method,
    sanitize_mcp_user_agent,
)

EXPECTED_TOOLS = {
    "validate_code",
    "search_cie10",
    "search_cie11",
    "search_loinc_es",
    "map_clinical_text",
    "search_medicamentos_cima",
    "get_ficha_tecnica_cima",
}


def test_sanitize_mcp_user_agent_strips_controls_redacts_and_truncates() -> None:
    raw_ua = "mcpbeat/0.1\r\nInjected: evil\t\x00 " + "A" * 200
    safe = sanitize_mcp_user_agent(raw_ua)
    assert len(safe) <= 120
    assert safe.startswith("mcpbeat/0.1 Injected: evil")
    assert "A" * 50 in safe
    for forbidden in ("\r", "\n", "\t", "\x00"):
        assert forbidden not in safe

    assert sanitize_mcp_user_agent(None) == "-"
    assert sanitize_mcp_user_agent("   \r\n\t ") == "-"

    secret_ua = "crawler kmd_clin_SuperSecretValue123 Bearer abcdefghijkLMNOP"
    redacted = sanitize_mcp_user_agent(secret_ua)
    assert "kmd_clin_SuperSecretValue123" not in redacted
    assert "abcdefghijkLMNOP" not in redacted
    assert "[redactado]" in redacted


def test_extract_mcp_rpc_method_only_returns_safe_method_name() -> None:
    assert extract_mcp_rpc_method(b"") == "-"
    assert extract_mcp_rpc_method(b"not-json") == "-"
    assert (
        extract_mcp_rpc_method(b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}')
        == "tools/list"
    )
    assert extract_mcp_rpc_method(b'[{"method":"ping"},{"method":"tools/list"}]') == "batch"
    assert extract_mcp_rpc_method(b'{"method":"tools/call\\r\\nINJECTED"}') == "tools/callINJECTED"
    assert sanitize_mcp_rpc_method("bad method<script>") == "badmethodscript"
    assert sanitize_mcp_rpc_method(None) == "-"


def test_mcp_access_log_records_sanitized_ua_and_rpc_method(
    client: TestClient,
    caplog,
) -> None:
    caplog.set_level(logging.INFO, logger="clinical_coding_es")
    evil_ua = "mcpbeat/0.1\r\nInjected: evil\t\x00 " + "Z" * 200
    resp = client.post(
        "/mcp/",
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Host": "salud.komodohosting.cloud",
            "User-Agent": evil_ua,
            "X-Real-IP": "203.0.113.77",
            "X-API-Key": "kmd_clin_do_not_log_this_key",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "cli-info-no-debe-loguearse", "version": "1.0.0"},
            },
        },
    )
    assert resp.status_code == 200

    lines = [rec.getMessage() for rec in caplog.records if "mcp_access" in rec.getMessage()]
    assert lines
    line = lines[-1]
    assert "method=POST" in line
    assert "status=200" in line
    assert "rpc=initialize" in line
    assert "mcpbeat/0.1" in line
    assert "cli-info-no-debe-loguearse" not in line
    assert "kmd_clin_do_not_log_this_key" not in line
    assert "203.0.113.77" not in line
    for forbidden in ("\r", "\n", "\t", "\x00"):
        assert forbidden not in line

    match = re.search(r'ua=(".*")$', line)
    assert match is not None
    logged_ua = json.loads(match.group(1))
    assert len(logged_ua) <= 120


def test_mcp_access_log_records_get_405_without_rpc_method(
    client: TestClient,
    caplog,
) -> None:
    caplog.set_level(logging.INFO, logger="clinical_coding_es")
    resp = client.get(
        "/mcp/",
        headers={
            "Host": "salud.komodohosting.cloud",
            "User-Agent": "GlamaBot/2.0 (https://glama.ai)",
        },
    )
    assert resp.status_code == 405

    lines = [rec.getMessage() for rec in caplog.records if "mcp_access" in rec.getMessage()]
    assert lines
    line = lines[-1]
    assert "method=GET" in line
    assert "status=405" in line
    assert "rpc=-" in line
    assert "GlamaBot/2.0" in line


def test_well_known_mcp_discovery_manifests(client: TestClient) -> None:
    for path in ("/.well-known/mcp.json", "/.well-known/mcp/server-card.json"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert resp.headers["content-type"].startswith("application/json")
        cache_control = resp.headers.get("cache-control", "")
        assert "public" in cache_control and "max-age=" in cache_control
        assert resp.headers.get("x-content-type-options") == "nosniff"

        manifest = resp.json()
        assert manifest["$schema"].startswith("https://static.modelcontextprotocol.io/")
        assert manifest["name"] == "cloud.komodohosting.salud/clinical-coding-es-mcp"
        assert manifest["version"] == "0.3.0"
        assert manifest["endpoint"] == "https://salud.komodohosting.cloud/mcp/"
        assert manifest["remotes"] == [
            {
                "type": "streamable-http",
                "url": "https://salud.komodohosting.cloud/mcp/",
            }
        ]
        tools = manifest["tools"]
        assert {tool["name"] for tool in tools} == EXPECTED_TOOLS
        assert len(tools) == 7
        for tool in tools:
            assert tool["title"]
            assert tool["description"]

        auth = manifest["authentication"]
        assert auth["api_key"]["enabled"] is True
        assert "X-API-Key" in auth["api_key"]["headers"]
        assert auth["x402"]["protocol"] == "x402"
        assert "x402" in auth
        assert "tools/call" in auth["paid_methods"]

        body = resp.text
        for forbidden in (
            "/ops",
            "/v1/admin",
            "/v1/cardioasist",
            "DATABASE_URL",
            "WHO_ICD11_CLIENT_SECRET",
            "postgresql://",
        ):
            assert forbidden not in body


def test_well_known_glama_json_and_openapi_hides_discovery_routes(
    client: TestClient,
) -> None:
    resp = client.get("/.well-known/glama.json")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")
    assert "public" in resp.headers.get("cache-control", "")
    payload = resp.json()
    assert payload["$schema"] == "https://glama.ai/mcp/schemas/server.json"
    assert "liojel" in payload["maintainers"]

    schema = client.get("/openapi.json").json()
    for path in (
        "/.well-known/mcp.json",
        "/.well-known/mcp/server-card.json",
        "/.well-known/glama.json",
        "/.well-known/mcp-registry-auth",
    ):
        assert path not in schema["paths"]
