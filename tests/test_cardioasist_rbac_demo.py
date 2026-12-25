"""CardioAsist RBAC / Zero-PHI: aislamiento por rol, sandbox QA/Demo y contadores separados."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient

from tests.test_cardioasist_v2 import _build_test_app

PASSWORD = "StrongPassword123!"
SSO_NONCE_SEQ = 0


def _login(c: TestClient, username: str, password: str = PASSWORD) -> None:
    r = c.post(
        "/v1/cardioasist/clinical/login",
        json={"username": username, "password": password},
    )
    assert r.status_code == 200, r.text


def _case_payload(
    *,
    full_name: str,
    mrn: str,
    management_type: str = "medico",
) -> dict:
    payload = {
        "record_status": "draft",
        "full_name": full_name,
        "medical_record": mrn,
        "age_years": 65,
        "sex": "F",
        "branch": "cardiac",
        "priority": "electiva",
        "management_type": management_type,
        "primary_dx_code": "I35.0",
        "primary_dx_label": "Estenosis aórtica",
    }
    if management_type == "medico":
        payload.update(
            {
                "evaluation_date": "2026-12-20",
                "management_plan": "tratamiento_medico",
            }
        )
    else:
        payload.update(
            {
                "surgery_date": "2026-12-20",
                "primary_proc_code": "02RF0JZ",
                "primary_proc_label": "Sustitución válvula aórtica",
                "approach": "esternotomia",
            }
        )
    return payload


def _seed_team(repo) -> None:
    repo.seed_user(
        username="fhstudio",
        password=PASSWORD,
        display_name="FHStudio QA Demo",
        role="qa_demo",
        plan_tier="demo",
        audit_status="approved",
        is_demo=True,
        komodo_username="FHStudio",
    )
    repo.seed_user(
        username="ariana",
        password=PASSWORD,
        display_name="Ariana QA Demo",
        role="qa_demo",
        plan_tier="demo",
        audit_status="approved",
        is_demo=True,
        komodo_username="ariana",
    )
    repo.seed_user(
        username="komodocto",
        password=PASSWORD,
        display_name="KomodoCTO Gabriel",
        role="superadmin",
        plan_tier="founder_courtesy",
        audit_status="approved",
        komodo_username="KomodoCTO",
    )
    repo.seed_user(
        username="dra.sso",
        password=PASSWORD,
        display_name="Dra SSO",
        role="surgeon",
        plan_tier="founder_courtesy",
        audit_status="approved",
        komodo_username="TaniaSSO",
    )


def _sso_token(secret: str, username: str, phone: str = "04240000001") -> str:
    global SSO_NONCE_SEQ
    SSO_NONCE_SEQ += 1
    payload = {
        "phone": phone,
        "name": username,
        "username": username,
        "iat": int(time.time()),
        "exp": int(time.time()) + 120,
        "nonce": f"rbac_nonce_{SSO_NONCE_SEQ}",
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(raw + b"." + sig.encode("ascii")).decode("ascii").rstrip("=")


def test_rbac_demo_isolation_counters_stats_export_and_billing() -> None:
    app, repo, _ = _build_test_app()
    _seed_team(repo)

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # 1. Médica real: CM- / CV- productivos
        _login(c, "dra.cardio")
        cm1 = c.post(
            "/v1/cardioasist/cases",
            json=_case_payload(full_name="Paciente Real Uno", mrn="HC-REAL-001"),
        )
        assert cm1.status_code == 201
        assert cm1.json()["case"]["case_code"] == "CM-2026-0001"
        cv1 = c.post(
            "/v1/cardioasist/cases",
            json=_case_payload(
                full_name="Paciente Real Dos", mrn="HC-REAL-002", management_type="quirurgico"
            ),
        )
        assert cv1.status_code == 201
        assert cv1.json()["case"]["case_code"] == "CV-2026-0001"
        assert c.post("/v1/cardioasist/clinical/logout").status_code == 200

        # 2. Sandbox QA/Demo: solo sus propios casos QA-CM / QA-CV
        _login(c, "fhstudio")
        me = c.get("/v1/cardioasist/clinical/me").json()
        assert me["role"] == "qa_demo" and me["is_demo"] is True
        assert me["entitlements"]["plan_tier"] == "demo"
        assert me["entitlements"]["is_demo"] is True
        assert me["entitlements"]["is_sandbox"] is True
        assert me["entitlements"]["can_create_case"] is True

        qa_cm = c.post(
            "/v1/cardioasist/cases",
            json=_case_payload(full_name="Demo QA Medico", mrn="QA-DEMO-MED-1"),
        )
        assert qa_cm.status_code == 201
        assert qa_cm.json()["case"]["case_code"] == "QA-CM-2026-0001"
        assert qa_cm.json()["case"]["is_demo"] is True
        qa_cv = c.post(
            "/v1/cardioasist/cases",
            json=_case_payload(
                full_name="Demo QA Quirurgico",
                mrn="QA-DEMO-QX-1",
                management_type="quirurgico",
            ),
        )
        assert qa_cv.status_code == 201
        assert qa_cv.json()["case"]["case_code"] == "QA-CV-2026-0001"

        qa_list = c.get("/v1/cardioasist/cases").json()
        assert qa_list["count"] == 2
        assert all(it["case_code"].startswith("QA-") for it in qa_list["cases"])
        assert c.get("/v1/cardioasist/cases", params={"q": "REAL-001"}).json()["count"] == 0

        # Acceso cruzado a PHI real -> 404 sin fuga
        assert c.get("/v1/cardioasist/cases/CM-2026-0001").status_code == 404
        assert c.get("/v1/cardioasist/cases/CV-2026-0001").status_code == 404
        assert (
            c.put("/v1/cardioasist/cases/CM-2026-0001", json={"hospital": "X"}).status_code == 404
        )
        assert c.delete("/v1/cardioasist/cases/CM-2026-0001").status_code == 404
        assert (
            c.post(
                "/v1/cardioasist/cases/CM-2026-0001/followups",
                json={
                    "milestone": "30d",
                    "followup_date": "2026-12-23",
                    "vital_status": "vivo",
                },
            ).status_code
            == 404
        )

        # Billing / upgrade bloqueado para cuentas demo
        for method, path, body in (
            ("GET", "/v1/cardioasist/subscription/plans", None),
            ("GET", "/v1/cardioasist/subscription/pago-movil/info", None),
            (
                "POST",
                "/v1/cardioasist/subscription/pago-movil/verify",
                {"plan_tier": "pro", "billing_cycle": "annual", "reference": "12345678"},
            ),
            (
                "POST",
                "/v1/cardioasist/subscription/crypto/verify",
                {
                    "plan_tier": "pro",
                    "billing_cycle": "annual",
                    "token": "USDC",
                    "tx_hash": "0x" + "a" * 64,
                },
            ),
        ):
            r = c.request(method, path, json=body)
            assert r.status_code == 403 and r.json()["error"]["code"] == "DEMO_ACCOUNT"

        # Export demo: solo QA-* (sin PHI/códigos reales)
        ex_demo = c.get("/v1/cardioasist/export", params={"format": "json"})
        assert ex_demo.status_code == 200
        demo_codes = {x["case_code"] for x in ex_demo.json()["cases"]}
        assert demo_codes == {"QA-CM-2026-0001", "QA-CV-2026-0001"}
        assert '"CM-2026-0001"' not in ex_demo.text and "Paciente Real" not in ex_demo.text
        assert "cardioasist_demo" in ex_demo.headers.get("content-disposition", "")
        assert c.get("/v1/cardioasist/export", params={"format": "xlsx"}).status_code == 200

        # Stats demo solo reflejan su sandbox
        st_demo = c.get("/v1/cardioasist/stats").json()
        assert st_demo["total_cases"] == 1 and st_demo["medical_cases"] == 1
        assert st_demo["registry_total"] == 2

        # Login /ops/ rechazado para qa_demo
        c.post("/v1/cardioasist/clinical/logout")
        admin_bad = c.post("/v1/admin/login", json={"username": "fhstudio", "password": PASSWORD})
        assert admin_bad.status_code == 401

        # 3. Médica real continúa correlativos productivos intactos y no ve demo
        _login(c, "dra.cardio")
        cm2 = c.post(
            "/v1/cardioasist/cases",
            json=_case_payload(full_name="Paciente Real Tres", mrn="HC-REAL-003"),
        )
        assert cm2.status_code == 201
        assert cm2.json()["case"]["case_code"] == "CM-2026-0002"
        cv2 = c.post(
            "/v1/cardioasist/cases",
            json=_case_payload(
                full_name="Paciente Real Cuatro", mrn="HC-REAL-004", management_type="quirurgico"
            ),
        )
        assert cv2.status_code == 201
        assert cv2.json()["case"]["case_code"] == "CV-2026-0002"

        real_list = c.get("/v1/cardioasist/cases").json()
        assert real_list["count"] == 4
        assert all(not it["case_code"].startswith("QA-") for it in real_list["cases"])
        assert c.get("/v1/cardioasist/cases/QA-CM-2026-0001").status_code == 404
        assert c.get("/v1/cardioasist/cases", params={"q": "Demo QA"}).json()["count"] == 0

        st_real = c.get("/v1/cardioasist/stats").json()
        assert st_real["total_cases"] == 2 and st_real["medical_cases"] == 2
        assert st_real["registry_total"] == 4

        ex_real = c.get("/v1/cardioasist/export", params={"format": "json"})
        assert ex_real.status_code == 200
        real_codes = {x["case_code"] for x in ex_real.json()["cases"]}
        assert real_codes == {"CM-2026-0001", "CV-2026-0001", "CM-2026-0002", "CV-2026-0002"}
        assert "QA-" not in ex_real.text and "Demo QA" not in ex_real.text
        assert "cardioasist_demo" not in ex_real.headers.get("content-disposition", "")
        c.post("/v1/cardioasist/clinical/logout")

        # 4. Superadmin operativo (/ops/) sin acceso a PHI de médicos en casos
        _login(c, "komodocto")
        su_me = c.get("/v1/cardioasist/clinical/me").json()
        assert su_me["role"] == "superadmin" and su_me["is_demo"] is False
        assert c.get("/v1/cardioasist/cases").json()["count"] == 0
        assert c.get("/v1/cardioasist/cases/CM-2026-0001").status_code == 404
        assert c.get("/v1/cardioasist/cases/QA-CM-2026-0001").status_code == 404


def test_rbac_sso_roles_and_ops_demo_management() -> None:
    app, repo, _ = _build_test_app()
    _seed_team(repo)
    secret = app.state.settings.komodo_sso_secret

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        for username, expected_role, expected_demo in (
            ("FHStudio", "qa_demo", True),
            ("ariana", "qa_demo", True),
            ("KomodoCTO", "superadmin", False),
            ("TaniaSSO", "surgeon", False),
        ):
            r = c.post(
                "/v1/cardioasist/clinical/sso",
                json={"sso_token": _sso_token(secret, username)},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["role"] == expected_role
            assert body["is_demo"] is expected_demo
            assert body["account_mode"] == ("demo" if expected_demo else "clinical")
            assert c.get("/v1/cardioasist/clinical/me").status_code == 200
            c.post("/v1/cardioasist/clinical/logout")

        # /ops/ lista usuarios con is_demo y conteos separados; demo no contamina
        c.post("/v1/cardioasist/clinical/logout")
        adm = c.post("/v1/admin/login", json={"username": "komodocto", "password": PASSWORD})
        assert adm.status_code == 200
        listed = c.get("/v1/admin/clinical/users")
        assert listed.status_code == 200
        data = listed.json()
        assert data["summary"]["demo_users"] == 2
        by_user = {u["username"]: u for u in data["users"]}
        assert by_user["fhstudio"]["is_demo"] is True
        assert by_user["fhstudio"]["role"] == "qa_demo"
        assert "demo_case_count" in by_user["fhstudio"]
        assert by_user["dra.cardio"]["is_demo"] is False
        assert by_user["komodocto"]["role"] == "superadmin"

        # PATCH /ops/: convertir a demo y salir de demo mantiene coherencia
        uid = by_user["dra.sso"]["id"]
        to_demo = c.patch(f"/v1/admin/clinical/users/{uid}", json={"is_demo": True})
        assert to_demo.status_code == 200, to_demo.text
        u_demo = to_demo.json()["user"]
        assert (
            u_demo["is_demo"] is True
            and u_demo["role"] == "qa_demo"
            and u_demo["plan_tier"] == "demo"
        )
        back = c.patch(
            f"/v1/admin/clinical/users/{uid}",
            json={"is_demo": False, "role": "surgeon"},
        )
        assert back.status_code == 200, back.text
        u_clin = back.json()["user"]
        assert u_clin["is_demo"] is False and u_clin["role"] == "surgeon"
        assert u_clin["plan_tier"] != "demo"
        conflict = c.patch(
            f"/v1/admin/clinical/users/{uid}",
            json={"is_demo": True, "role": "surgeon"},
        )
        assert conflict.status_code == 400
