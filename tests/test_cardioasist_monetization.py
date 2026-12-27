"""Pruebas de monetización Bloque 1 y Bloque 2, registro, reset Mailjet, SSO y /ops/ clínico."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.clients.aemps_cima import AempsCimaClient
from app.config import Settings
from app.main import create_app
from app.services.cardioasist_billing import (
    EARLY_ADOPTER_MAX_SLOTS,
    validate_komodo_sso_token,
)
from app.services.cima_service import CimaService
from app.services.coding_service import CodingService
from app.services.crypto_billing import ERC20_TRANSFER_TOPIC
from app.services.phi_crypto import PhiCipher, generate_phi_key
from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client
from tests.test_cardioasist_v2 import FakeCardioAsistRepo

USDC_BSC = "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d"
USDT_BSC = "0x55d398326f99059fF775485246999027B3197955"
WALLET = "0x69416a92f5c3debe922f7b0a404addaf288ab571"
SSO_SECRET = "test_komodo_sso_secret_for_unit_tests_32b"
MASTER_KEY = "master_ops_key_for_monetization_tests"


def _make_app(
    *,
    http_handler: Any | None = None,
) -> tuple[Any, FakeCardioAsistRepo]:
    phi_key = generate_phi_key()
    cipher = PhiCipher(phi_key)
    repo = FakeCardioAsistRepo()
    cfg = Settings(
        api_key=MASTER_KEY,
        cardioasist_session_secret="colleague_hmac_32b_value_ok",
        admin_session_secret="admin_hmac_32b_value_ok",
        cardioasist_clinical_session_secret="clinical_hmac_32b_value_ok",
        cardioasist_phi_key=phi_key,
        cardioasist_cookie_secure=True,
        pay_usdt_bsc_wallet=WALLET,
        pay_usdc_bsc_contract=USDC_BSC,
        pay_usdt_bsc_contract=USDT_BSC,
        komodo_sso_secret=SSO_SECRET,
        mailjet_api_key="mj_test_key",
        mailjet_secret_key="mj_test_secret",
        public_base_url="https://salud.komodohosting.cloud",
    )
    http_client = (
        httpx.AsyncClient(transport=httpx.MockTransport(http_handler))
        if http_handler is not None
        else None
    )
    coding = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=cfg,
    )
    cima = CimaService(cima_client=AempsCimaClient(), settings=cfg)
    app = create_app(
        settings=cfg,
        coding_service=coding,
        cima_service=cima,
        cardioasist_repo=repo,
        phi_cipher=cipher,
        billing_http_client=http_client,
    )
    return app, repo


def _case_payload(n: int) -> dict[str, Any]:
    return {
        "record_status": "completed",
        "full_name": f"Paciente Privado {n}",
        "medical_record": f"HC-{n:05d}",
        "hospital": "Hospital Privado Test",
        "age_years": 65,
        "sex": "M",
        "branch": "cardiac",
        "priority": "electiva",
        "primary_dx_code": "I35.0",
        "primary_dx_label": "Estenosis aórtica",
        "euroscore2_pct": 4.0,
        "surgery_date": "2026-12-20",
        "primary_proc_code": "02RF0JZ",
        "primary_proc_label": "Sustitución válvula aórtica",
        "approach": "esternotomia",
        "surgery_duration_min": 180,
        "mortality_30d": False,
    }


def _make_sso_token(phone: str, name: str = "Liojel", nonce: str = "abc12345") -> str:
    payload = {
        "phone": phone,
        "name": name,
        "iat": int(time.time()),
        "exp": int(time.time()) + 120,
        "nonce": nonce,
    }
    raw_json = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(SSO_SECRET.encode("utf-8"), raw_json, hashlib.sha256).hexdigest()
    return (
        base64.urlsafe_b64encode(raw_json + b"." + sig.encode("ascii"))
        .decode("ascii")
        .rstrip("=")
    )


def _bsc_receipt(contract: str, amount_usd: float, to_wallet: str = WALLET) -> dict[str, Any]:
    raw_val = int(round(amount_usd * 10**18))
    topic_to = "0x" + "0" * 24 + to_wallet.lower().removeprefix("0x")
    topic_from = "0x" + "0" * 24 + "1" * 40
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "status": "0x1",
            "from": "0x" + "1" * 40,
            "blockNumber": "0x12345",
            "logs": [
                {
                    "address": contract,
                    "topics": [ERC20_TRANSFER_TOPIC, topic_from, topic_to],
                    "data": hex(raw_val),
                }
            ],
        },
    }


def test_register_license_isolation_trial_limits_and_zero_lockin() -> None:
    app, repo = _make_app()
    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # Rechazar colegiado trivial
        bad = c.post(
            "/v1/cardioasist/clinical/register",
            json={
                "display_name": "Curioso",
                "username": "curioso1",
                "email": "curioso@example.com",
                "password": "StrongPassword123!",
                "country": "VE",
                "specialty": "Cardio",
                "license_number": "1111",
            },
        )
        assert bad.status_code == 400

        # Registrar médico 1 (activo de inmediato en pending_audit + trial)
        r1 = c.post(
            "/v1/cardioasist/clinical/register",
            json={
                "display_name": "Dra. Ana Uno",
                "username": "dra.uno",
                "email": "ana@example.com",
                "password": "StrongPassword123!",
                "country": "VE",
                "specialty": "Cirugía Cardiovascular",
                "license_number": "MPPS-12345",
            },
        )
        assert r1.status_code == 201
        u1 = r1.json()
        assert u1["audit_status"] == "pending_audit"
        assert u1["plan_tier"] == "trial"
        assert u1["entitlements"]["case_limit"] == 5

        # Colegiado duplicado normalizado rechazado (409)
        dup = c.post(
            "/v1/cardioasist/clinical/register",
            json={
                "display_name": "Otra",
                "username": "dra.otra",
                "email": "otra@example.com",
                "password": "StrongPassword123!",
                "country": "VE",
                "specialty": "Vascular",
                "license_number": "mpps 12345",
            },
        )
        assert dup.status_code == 409

        # Cargar 5 casos permitidos en Prueba
        created_codes = []
        for i in range(1, 6):
            rc = c.post("/v1/cardioasist/cases", json=_case_payload(i))
            assert rc.status_code == 201, rc.text
            created_codes.append(rc.json()["case"]["case_code"])

        # Caso 6 bloqueado con HTTP 402
        sixth = c.post("/v1/cardioasist/cases", json=_case_payload(6))
        assert sixth.status_code == 402
        assert sixth.json()["error"]["code"] == "UPGRADE_REQUIRED"

        # Lectura y edición de los 5 existentes siguen funcionando
        assert c.get(f"/v1/cardioasist/cases/{created_codes[0]}").status_code == 200
        assert (
            c.put(
                f"/v1/cardioasist/cases/{created_codes[0]}",
                json={"hospital": "Hospital Editado"},
            ).status_code
            == 200
        )

        # Stats: analítica avanzada / O:E bloqueada en Prueba
        st = c.get("/v1/cardioasist/stats")
        assert st.status_code == 200
        assert st.json()["advanced_locked"] is True
        assert st.json()["mortality"]["oe_ratio"] is None
        assert st.json()["complication_rates_pct"] == {}

        # Exportación científica (.xlsx / .zip) bloqueada (402); CSV y JSON (Zero Lock-In) OK
        assert c.get("/v1/cardioasist/export", params={"format": "xlsx"}).status_code == 402
        assert c.get("/v1/cardioasist/export", params={"format": "zip"}).status_code == 402
        raw_csv = c.get("/v1/cardioasist/export", params={"format": "csv"})
        assert raw_csv.status_code == 200
        assert "Paciente Privado 1" not in raw_csv.text
        raw_json = c.get("/v1/cardioasist/export", params={"format": "json"})
        assert raw_json.status_code == 200
        assert len(raw_json.json()["cases"]) == 5
        assert "Paciente Privado 1" not in raw_json.text

        # Aislamiento estricto: médico 2 no ve ni edita casos de médico 1
        c.post("/v1/cardioasist/clinical/logout")
        r2 = c.post(
            "/v1/cardioasist/clinical/register",
            json={
                "display_name": "Dr. Dos",
                "username": "dr.dos",
                "email": "dos@example.com",
                "password": "StrongPassword123!",
                "country": "ES",
                "specialty": "Vascular",
                "license_number": "COL-98765",
            },
        )
        assert r2.status_code == 201
        assert c.get("/v1/cardioasist/cases").json()["count"] == 0
        assert c.get(f"/v1/cardioasist/cases/{created_codes[0]}").status_code == 404

        # Día 31 vencido también bloquea creación (402) manteniendo lectura
        repo.users[r2.json()["user_id"]]["trial_ends_at"] = (
            datetime.now(UTC) - timedelta(days=1)
        ).isoformat()
        exp_case = c.post("/v1/cardioasist/cases", json=_case_payload(99))
        assert exp_case.status_code == 402
        assert exp_case.json()["error"]["details"]["reason"] == "TRIAL_EXPIRED"


def test_payments_early_adopter_cap_bdv_usdc_usdt_and_no_paypal() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if "action=datos_pago_movil_hosting" in url:
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "bcv_usd_rate": 50.0,
                    "banco": "0102",
                    "banco_nombre": "Banco de Venezuela",
                    "cedula": "V-10.307.503",
                    "telefono": "0424-9172266",
                },
            )
        if "action=conciliar_pago_hosting" in url:
            return httpx.Response(200, json={"status": "success"})
        body = json.loads(req.content.decode("utf-8"))
        tx = body["params"][0]
        if tx.endswith("a"):
            return httpx.Response(200, json=_bsc_receipt(USDC_BSC, 119.0))
        return httpx.Response(200, json=_bsc_receipt(USDT_BSC, 179.0))

    app, repo = _make_app(http_handler=handler)
    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        reg = c.post(
            "/v1/cardioasist/clinical/register",
            json={
                "display_name": "Dra. Pago",
                "username": "dra.pago",
                "email": "pago@example.com",
                "password": "StrongPassword123!",
                "country": "VE",
                "specialty": "Cardio",
                "license_number": "MPPS-55555",
            },
        )
        assert reg.status_code == 201

        # Verificar cero menciones a PayPal en planes y en estáticos PWA
        plans = c.get("/v1/cardioasist/subscription/plans")
        assert plans.status_code == 200
        assert "paypal" not in plans.text.lower()
        assert plans.json()["default_cycle"] == "annual"
        static_dir = Path(__file__).resolve().parent.parent / "app" / "static" / "cardioasist"
        for f in static_dir.iterdir():
            if f.suffix in {".html", ".js", ".css", ".webmanifest"}:
                assert "paypal" not in f.read_text(encoding="utf-8").lower()

        # Con flag en false: planes sin PM, info sin PII y verify 400
        assert plans.json()["enable_pago_movil"] is False
        pm_info_off = c.get("/v1/cardioasist/subscription/pago-movil/info")
        assert pm_info_off.status_code == 200
        pm_off_json = pm_info_off.json()
        assert pm_off_json["enable_pago_movil"] is False
        assert "cedula" not in pm_off_json
        assert "telefono" not in pm_off_json
        assert "banco" not in pm_off_json
        pm_verify_off = c.post(
            "/v1/cardioasist/subscription/pago-movil/verify",
            json={
                "plan_tier": "early_adopter",
                "billing_cycle": "annual",
                "reference": "98765432",
            },
        )
        assert pm_verify_off.status_code == 400
        assert pm_verify_off.json()["error"]["code"] == "PAGO_MOVIL_DISABLED"

        # Llenar 5 casos -> bloquear #6 -> habilitar flag y activar con Pago Móvil BDV
        for i in range(1, 6):
            assert c.post("/v1/cardioasist/cases", json=_case_payload(i)).status_code == 201
        assert c.post("/v1/cardioasist/cases", json=_case_payload(6)).status_code == 402

        app.state.settings.enable_cardioasist_pago_movil = True
        pm_info = c.get("/v1/cardioasist/subscription/pago-movil/info")
        assert pm_info.status_code == 200
        assert pm_info.json()["amounts_ves"]["early_adopter"]["annual"] == 5950.0

        pm_ok = c.post(
            "/v1/cardioasist/subscription/pago-movil/verify",
            json={
                "plan_tier": "early_adopter",
                "billing_cycle": "annual",
                "reference": "98765432",
            },
        )
        assert pm_ok.status_code == 200
        assert pm_ok.json()["activated"] is True
        assert pm_ok.json()["entitlements"]["plan_tier"] == "early_adopter"
        assert pm_ok.json()["entitlements"]["is_early_adopter"] is True

        # Reusar misma referencia -> 409
        pm_dup = c.post(
            "/v1/cardioasist/subscription/pago-movil/verify",
            json={
                "plan_tier": "early_adopter",
                "billing_cycle": "annual",
                "reference": "98765432",
            },
        )
        assert pm_dup.status_code == 409

        # Ahora el caso #6 y exportación .xlsx/.zip funcionan
        assert c.post("/v1/cardioasist/cases", json=_case_payload(6)).status_code == 201
        assert c.get("/v1/cardioasist/export", params={"format": "xlsx"}).status_code == 200
        z = c.get("/v1/cardioasist/export", params={"format": "zip"})
        assert z.status_code == 200
        assert "diccionario_variables.csv" in zipfile.ZipFile(io.BytesIO(z.content)).namelist()
        assert c.get("/v1/cardioasist/stats").json()["advanced_locked"] is False

        # Pago USDC BEP-20 (UE/MiCA)
        tx_usdc = "0x" + "1" * 63 + "a"
        cu = c.post(
            "/v1/cardioasist/subscription/crypto/verify",
            json={
                "plan_tier": "early_adopter",
                "billing_cycle": "annual",
                "token": "USDC",
                "tx_hash": tx_usdc,
            },
        )
        assert cu.status_code == 200
        assert cu.json()["subscription"]["payment_method"] == "bsc_usdc"
        assert (
            c.post(
                "/v1/cardioasist/subscription/crypto/verify",
                json={
                    "plan_tier": "early_adopter",
                    "billing_cycle": "annual",
                    "token": "USDC",
                    "tx_hash": tx_usdc,
                },
            ).status_code
            == 409
        )

        # Agotar 50 cupos Early Adopter -> nuevo usuario recibe error en EA, pero puede pagar Pro
        for k in range(EARLY_ADOPTER_MAX_SLOTS):
            repo.seed_user(
                username=f"ea{k}",
                password="StrongPassword123!",
                is_early_adopter=True,
                plan_tier="early_adopter",
            )
        c.post("/v1/cardioasist/clinical/logout")
        c.post(
            "/v1/cardioasist/clinical/register",
            json={
                "display_name": "Dr. Late",
                "username": "dr.late",
                "email": "late@example.com",
                "password": "StrongPassword123!",
                "country": "CO",
                "specialty": "Vascular",
                "license_number": "COL-77777",
            },
        )
        # Residente sin validar rechazado
        assert (
            c.post(
                "/v1/cardioasist/subscription/crypto/verify",
                json={
                    "plan_tier": "resident",
                    "billing_cycle": "annual",
                    "token": "USDT",
                    "tx_hash": "0x" + "2" * 63 + "b",
                },
            ).status_code
            == 400
        )
        # Early Adopter agotado -> rechazado
        assert (
            c.post(
                "/v1/cardioasist/subscription/crypto/verify",
                json={
                    "plan_tier": "early_adopter",
                    "billing_cycle": "annual",
                    "token": "USDT",
                    "tx_hash": "0x" + "2" * 63 + "b",
                },
            ).status_code
            == 400
        )
        # Pro USDT funciona
        pro_ok = c.post(
            "/v1/cardioasist/subscription/crypto/verify",
            json={
                "plan_tier": "pro",
                "billing_cycle": "annual",
                "token": "USDT",
                "tx_hash": "0x" + "2" * 63 + "b",
            },
        )
        assert pro_ok.status_code == 200
        assert pro_ok.json()["entitlements"]["plan_tier"] == "pro"


def test_mailjet_reset_ops_admin_and_komodo_sso() -> None:
    mail_calls: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if "api.mailjet.com" in str(req.url):
            mail_calls.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"Messages": [{"Status": "success"}]})
        return httpx.Response(404)

    app, repo = _make_app(http_handler=handler)
    repo.seed_user(
        username="pyriel",
        password="OriginalPassword123!",
        role="superadmin",
        display_name="Liojel Peñalver",
        email="pyriel@example.com",
        plan_tier="founder_courtesy",
        audit_status="approved",
        komodo_username="pyriel",
        komodo_phone="04249172266",
    )

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # 1. Forgot password vía Mailjet
        fg = c.post("/v1/cardioasist/clinical/forgot-password", json={"identifier": "pyriel"})
        assert fg.status_code == 200
        assert len(mail_calls) == 1
        text_body = mail_calls[0]["Messages"][0]["TextPart"]
        assert "#reset=" in text_body
        tok = text_body.split("#reset=")[1].splitlines()[0].strip()

        # Reset 1 uso exitoso y segundo intento falla
        assert (
            c.post(
                "/v1/cardioasist/clinical/reset-password",
                json={"token": tok, "new_password": "NewPassword456!"},
            ).status_code
            == 200
        )
        assert (
            c.post(
                "/v1/cardioasist/clinical/reset-password",
                json={"token": tok, "new_password": "ThirdPassword789!"},
            ).status_code
            == 400
        )

        # 2. SSO Komodo (vinculada OK, replay rechazado, no vinculada 403)
        sso_tok = _make_sso_token("04249172266", nonce="n_unit_01")
        assert (
            c.post("/v1/cardioasist/clinical/sso", json={"sso_token": sso_tok}).status_code == 200
        )
        # Login superadmin (pyriel) debe mantener sesión válida en /cases, /bootstrap y /stats
        assert (
            c.post(
                "/v1/cardioasist/clinical/login",
                json={"username": "pyriel", "password": "NewPassword456!"},
            ).status_code
            == 200
        )
        assert c.get("/v1/cardioasist/cases").status_code == 200
        boot = c.get("/v1/cardioasist/bootstrap")
        assert boot.status_code == 200 and boot.json()["authenticated"] is True
        st_sa = c.get("/v1/cardioasist/stats")
        assert st_sa.status_code == 200 and st_sa.json()["advanced_locked"] is False
        assert (
            c.post("/v1/cardioasist/clinical/sso", json={"sso_token": sso_tok}).status_code == 401
        )
        unlinked = _make_sso_token("04140000000", nonce="n_unit_02")
        assert (
            c.post("/v1/cardioasist/clinical/sso", json={"sso_token": unlinked}).status_code == 403
        )
        assert validate_komodo_sso_token("bad.token", SSO_SECRET) is None

        # 3. Endpoints /ops/ Usuarios Clínicos
        hdr = {"X-API-Key": MASTER_KEY}
        ul = c.get("/v1/admin/clinical/users", headers=hdr)
        assert ul.status_code == 200
        assert ul.json()["summary"]["total_users"] == 1
        uid = ul.json()["users"][0]["id"]

        patched = c.patch(
            f"/v1/admin/clinical/users/{uid}",
            json={"audit_status": "resident_verified", "audit_notes": "Verificado en test"},
            headers=hdr,
        )
        assert patched.status_code == 200
        assert patched.json()["user"]["audit_status"] == "resident_verified"

        rl = c.post(f"/v1/admin/clinical/users/{uid}/reset-link", headers=hdr)
        assert rl.status_code == 201
        assert "#reset=" in rl.json()["reset_url"]

        subs = c.get("/v1/admin/clinical/subscriptions", headers=hdr)
        assert subs.status_code == 200


def test_bootstrap_returns_200_without_401_noise() -> None:
    app, repo = _make_app()
    repo.seed_user(
        username="dra.boot",
        password="BootPassword123!",
        role="surgeon",
        plan_tier="founder_courtesy",
        audit_status="approved",
    )
    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # Sin sesión: bootstrap responde 200 (cero líneas rojas en consola)
        b0 = c.get("/v1/cardioasist/bootstrap")
        assert b0.status_code == 200
        assert b0.json()["authenticated"] is False
        assert b0.json()["mode"] is None
        # /clinical/me y /session mantienen 401 intactos
        assert c.get("/v1/cardioasist/clinical/me").status_code == 401
        assert c.get("/v1/cardioasist/session").status_code == 401

        # Con sesión clínica: bootstrap hidrata perfil + entitlements
        assert (
            c.post(
                "/v1/cardioasist/clinical/login",
                json={"username": "dra.boot", "password": "BootPassword123!"},
            ).status_code
            == 200
        )
        b1 = c.get("/v1/cardioasist/bootstrap")
        assert b1.status_code == 200
        assert b1.json()["authenticated"] is True
        assert b1.json()["mode"] == "clinical"
        assert b1.json()["clinical"]["username"] == "dra.boot"

        # Tras logout vuelve a 200 authenticated=False
        assert c.post("/v1/cardioasist/clinical/logout").status_code == 200
        b2 = c.get("/v1/cardioasist/bootstrap")
        assert b2.status_code == 200
        assert b2.json()["authenticated"] is False
