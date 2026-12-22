"""Pruebas de monetización soberana 100% sin PayPal (USDT BEP-20 + api_keys + x402)."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.coding_service import CodingService
from app.services.crypto_billing import ERC20_TRANSFER_TOPIC, hash_api_key
from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client

DUMMY_BSC_WALLET = "0x1111111111111111111111111111111111111111"
DUMMY_X402_WALLET = "0x2222222222222222222222222222222222222222"
DUMMY_CONTRACT = "0x55d398326f99059fF775485246999027B3197955"
DUMMY_TX = "0x" + "a" * 64


class FakeBillingRepo:
    """Repositorio en memoria para probar cuotas, anti-doble gasto y x402."""

    def __init__(self) -> None:
        self.keys: dict[str, dict[str, Any]] = {}
        self.orders: dict[str, dict[str, Any]] = {}

    async def tx_hash_exists(self, tx_hash: str) -> bool:
        return tx_hash.lower() in self.orders

    async def create_order_and_api_key(
        self,
        *,
        key_prefix: str,
        key_hash: str,
        plan: str,
        monthly_quota: int,
        expires_at: datetime,
        tx_hash: str,
        network: str,
        amount_usd: float,
        payer_wallet: str | None,
        recipient_wallet: str,
        payer_email: str | None = None,
        raw_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.keys[key_hash] = {
            "key_prefix": key_prefix,
            "plan": plan,
            "monthly_quota": monthly_quota,
            "requests_used": 0,
            "is_active": True,
            "created_at": datetime.now(UTC),
            "expires_at": expires_at,
            "last_used_at": None,
        }
        self.orders[tx_hash.lower()] = {
            "network": network,
            "plan": plan,
            "amount_usd": amount_usd,
            "payer_wallet": payer_wallet,
            "recipient_wallet": recipient_wallet,
        }
        return {"api_key_id": len(self.keys), "expires_at": expires_at.isoformat()}

    async def consume_api_key_quota(self, key_hash: str) -> dict[str, Any]:
        rec = self.keys.get(key_hash)
        if rec is None:
            return {"status": "not_found"}
        if not rec["is_active"]:
            return {"status": "inactive"}
        if rec["expires_at"] <= datetime.now(UTC):
            return {"status": "expired", "expires_at": rec["expires_at"].isoformat()}
        if rec["requests_used"] >= rec["monthly_quota"]:
            return {
                "status": "quota_exceeded",
                "plan": rec["plan"],
                "monthly_quota": rec["monthly_quota"],
                "requests_used": rec["requests_used"],
            }
        rec["requests_used"] += 1
        rec["last_used_at"] = datetime.now(UTC)
        return {
            "status": "valid",
            "plan": rec["plan"],
            "monthly_quota": rec["monthly_quota"],
            "requests_used": rec["requests_used"],
            "expires_at": rec["expires_at"].isoformat(),
        }

    async def get_api_key_status(self, key_hash: str) -> dict[str, Any] | None:
        rec = self.keys.get(key_hash)
        if rec is None:
            return None
        return {
            "key_prefix": rec["key_prefix"],
            "plan": rec["plan"],
            "monthly_quota": rec["monthly_quota"],
            "requests_used": rec["requests_used"],
            "requests_remaining": max(0, rec["monthly_quota"] - rec["requests_used"]),
            "is_active": rec["is_active"],
            "created_at": rec["created_at"].isoformat(),
            "expires_at": rec["expires_at"].isoformat(),
            "last_used_at": rec["last_used_at"].isoformat() if rec["last_used_at"] else None,
        }

    async def record_x402_order(self, *, tx_hash: str, **kwargs: Any) -> None:
        self.orders.setdefault(tx_hash.lower(), {"network": "base-x402", **kwargs})


def _make_usdt_receipt(amount_usd: float, to_wallet: str = DUMMY_BSC_WALLET, status: str = "0x1"):
    wei_value = int(amount_usd * 10**18)
    to_topic = "0x" + ("0" * 24) + to_wallet.lower()[2:]
    from_topic = "0x" + ("0" * 24) + ("3" * 40)
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "status": status,
            "blockNumber": "0x200",
            "from": "0x" + ("3" * 40),
            "logs": [
                {
                    "address": DUMMY_CONTRACT,
                    "topics": [ERC20_TRANSFER_TOPIC, from_topic, to_topic],
                    "data": hex(wei_value),
                }
            ],
        },
    }


def _build_app(
    *,
    billing_repo: FakeBillingRepo | None = None,
    transport_handler=None,
    x402_enabled: bool = True,
):
    settings = Settings(
        api_key="master_secret_key",
        pay_usdt_bsc_wallet=DUMMY_BSC_WALLET,
        pay_usdt_bsc_contract=DUMMY_CONTRACT,
        pay_bsc_rpc_urls="https://mock-bsc-rpc.local",
        x402_enabled=x402_enabled,
        x402_pay_to_wallet=DUMMY_X402_WALLET,
        x402_facilitator_url="https://mock-facilitator.local",
    )
    service = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=settings,
    )
    http_client = (
        httpx.AsyncClient(transport=httpx.MockTransport(transport_handler))
        if transport_handler is not None
        else None
    )
    return create_app(
        settings=settings,
        coding_service=service,
        billing_repo=billing_repo or FakeBillingRepo(),
        billing_http_client=http_client,
    )


def test_pricing_and_billing_plans_are_public() -> None:
    app = _build_app()
    with TestClient(app) as client:
        page = client.get("/pricing")
        assert page.status_code == 200
        assert "text/html" in page.headers["content-type"]
        assert "100% sin PayPal" in page.text
        assert DUMMY_BSC_WALLET in page.text

        plans = client.get("/v1/billing/plans")
        assert plans.status_code == 200
        body = plans.json()
        assert [p["plan"] for p in body["plans"]] == ["pro", "ultra", "mega"]
        assert body["x402"]["enabled"] is True
        assert body["x402"]["network"] == "eip155:8453"


def test_verify_usdt_issues_key_prevents_replay_and_enforces_quota() -> None:
    repo = FakeBillingRepo()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_make_usdt_receipt(15.0))

    app = _build_app(billing_repo=repo, transport_handler=handler, x402_enabled=False)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/billing/verify-usdt",
            json={"plan": "pro", "tx_hash": DUMMY_TX, "email": "dev@example.com"},
        )
        assert resp.status_code == 201
        issued = resp.json()
        assert issued["api_key"].startswith("kmd_clin_")
        assert issued["monthly_quota"] == 5000

        # Anti-doble gasto
        replay = client.post(
            "/v1/billing/verify-usdt",
            json={"plan": "pro", "tx_hash": DUMMY_TX},
        )
        assert replay.status_code == 409
        assert replay.json()["error"]["code"] == "TX_ALREADY_USED"

        # Consumir llave emitida y consultar /v1/billing/me
        key = issued["api_key"]
        val_ok = client.get(
            "/v1/validate",
            params={"code": "E11.9", "system": "CIE10-DX"},
            headers={"X-API-Key": key},
        )
        assert val_ok.status_code == 200
        me = client.get("/v1/billing/me", headers={"X-API-Key": key})
        assert me.status_code == 200
        assert me.json()["requests_used"] == 1
        assert me.json()["requests_remaining"] == 4999

        # Agotar cuota -> 429 QUOTA_EXCEEDED
        repo.keys[hash_api_key(key)]["requests_used"] = 5000
        exhausted = client.get(
            "/v1/validate",
            params={"code": "E11.9", "system": "CIE10-DX"},
            headers={"X-API-Key": key},
        )
        assert exhausted.status_code == 429
        assert exhausted.json()["error"]["code"] == "QUOTA_EXCEEDED"


def test_verify_usdt_rejects_bad_amount_failed_tx_and_bad_hash() -> None:
    def low_amount(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_make_usdt_receipt(5.0))

    with TestClient(_build_app(transport_handler=low_amount)) as c_low:
        r_low = c_low.post("/v1/billing/verify-usdt", json={"plan": "pro", "tx_hash": DUMMY_TX})
        assert r_low.status_code == 400
        assert r_low.json()["error"]["code"] == "TX_INSUFFICIENT_AMOUNT"

    def failed_tx(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_make_usdt_receipt(15.0, status="0x0"))

    with TestClient(_build_app(transport_handler=failed_tx)) as c_fail:
        r_fail = c_fail.post("/v1/billing/verify-usdt", json={"plan": "pro", "tx_hash": DUMMY_TX})
        assert r_fail.status_code == 400
        assert r_fail.json()["error"]["code"] == "TX_FAILED"

    with TestClient(_build_app()) as c_bad:
        r_bad = c_bad.post(
            "/v1/billing/verify-usdt",
            json={"plan": "pro", "tx_hash": "0x" + "z" * 64},
        )
        assert r_bad.status_code == 400
        assert r_bad.json()["error"]["code"] == "INVALID_PARAMETER"


def test_x402_returns_402_then_settles_and_rejects_invalid() -> None:
    tx_settled = "0x" + "b" * 64

    def facilitator_ok(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/verify"):
            return httpx.Response(200, json={"isValid": True, "payer": "0x" + "9" * 40})
        return httpx.Response(
            200,
            json={"success": True, "transaction": tx_settled, "payer": "0x" + "9" * 40},
        )

    valid_sig = base64.b64encode(
        json.dumps({"x402Version": 2, "scheme": "exact", "payload": {}}).encode("utf-8")
    ).decode("ascii")

    repo = FakeBillingRepo()
    with TestClient(_build_app(billing_repo=repo, transport_handler=facilitator_ok)) as client:
        # 1. Sin auth ni firma -> 402 PAYMENT-REQUIRED
        challenge = client.get("/v1/validate", params={"code": "E11.9", "system": "CIE10-DX"})
        assert challenge.status_code == 402
        hdr = challenge.headers.get("PAYMENT-REQUIRED")
        assert hdr
        decoded = json.loads(base64.b64decode(hdr).decode("utf-8"))
        assert decoded["x402Version"] == 2
        assert decoded["accepts"][0]["network"] == "eip155:8453"
        assert decoded["accepts"][0]["amount"] == "5000"
        assert decoded["accepts"][0]["payTo"] == DUMMY_X402_WALLET

        # 2. Con firma válida -> 200 PAYMENT-RESPONSE
        paid = client.get(
            "/v1/validate",
            params={"code": "E11.9", "system": "CIE10-DX"},
            headers={"PAYMENT-SIGNATURE": valid_sig},
        )
        assert paid.status_code == 200
        pay_resp = paid.headers.get("PAYMENT-RESPONSE")
        assert pay_resp
        settle_decoded = json.loads(base64.b64decode(pay_resp).decode("utf-8"))
        assert settle_decoded["success"] is True
        assert settle_decoded["transaction"] == tx_settled

    def facilitator_reject(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"isValid": False, "invalidReason": "insufficient_funds"})

    with TestClient(_build_app(transport_handler=facilitator_reject)) as client_rej:
        rej = client_rej.get(
            "/v1/validate",
            params={"code": "E11.9", "system": "CIE10-DX"},
            headers={"PAYMENT-SIGNATURE": valid_sig},
        )
        assert rej.status_code == 402


def test_expired_api_key_returns_401_key_expired() -> None:
    repo = FakeBillingRepo()
    raw = "kmd_clin_expired_test_key"
    repo.keys[hash_api_key(raw)] = {
        "key_prefix": raw[:16],
        "plan": "pro",
        "monthly_quota": 5000,
        "requests_used": 0,
        "is_active": True,
        "created_at": datetime.now(UTC) - timedelta(days=40),
        "expires_at": datetime.now(UTC) - timedelta(days=1),
        "last_used_at": None,
    }
    with TestClient(_build_app(billing_repo=repo, x402_enabled=False)) as client:
        r = client.get(
            "/v1/validate",
            params={"code": "E11.9", "system": "CIE10-DX"},
            headers={"X-API-Key": raw},
        )
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "KEY_EXPIRED"
