"""CardioAsist v2.1: diagnóstico principal con CIE-11 (OMS) o CIE-10-ES DX."""

from __future__ import annotations

import csv
import io

from fastapi.testclient import TestClient

from tests.test_cardioasist_v2 import _build_test_app

_BASE_CASE = {
    "full_name": "Paciente Prueba Cie11",
    "medical_record": "HC-CIE11-001",
    "age_years": 60,
    "sex": "F",
    "branch": "vascular",
    "priority": "electiva",
    "primary_dx_code": "BD71.1",
    "primary_dx_label": "Trombosis venosa profunda de vena poplítea",
    "surgery_date": "2026-12-20",
    "primary_proc_code": "06BN0ZZ",
    "primary_proc_label": "Escisión vena",
    "approach": "abierto",
}


def _login(c: TestClient) -> None:
    r = c.post(
        "/v1/cardioasist/clinical/login",
        json={"username": "dra.cardio", "password": "StrongPassword123!"},
    )
    assert r.status_code == 200


def test_cie11_search_and_case_dx_system_roundtrip_and_export() -> None:
    app, _, _ = _build_test_app()
    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # Sin sesión clínica no hay acceso al buscador CIE-11
        no_auth = c.get(
            "/v1/cardioasist/cie10/search", params={"query": "diabetes", "system": "CIE11"}
        )
        assert no_auth.status_code == 401

        _login(c)
        r11 = c.get(
            "/v1/cardioasist/cie10/search", params={"query": "diabetes", "system": "CIE11"}
        )
        assert r11.status_code == 200
        body = r11.json()
        assert body["code_system"] == "CIE11"
        assert body["results"][0]["code"] == "5A11"
        assert "<em" not in body["results"][0]["title"]

        none11 = c.get(
            "/v1/cardioasist/cie10/search", params={"query": "zzzxxx", "system": "CIE11"}
        )
        assert none11.status_code == 200 and none11.json()["total"] == 0

        r10 = c.get("/v1/cardioasist/cie10/search", params={"query": "diabetes"})
        assert r10.status_code == 200
        assert r10.json()["code_system"] == "CIE10-DX"

        bad = c.get(
            "/v1/cardioasist/cie10/search", params={"query": "diabetes", "system": "ICD9"}
        )
        assert bad.status_code == 422

        # Caso con CIE-11 explícito y caso legado sin el campo (CIE10-DX por defecto)
        c11 = c.post(
            "/v1/cardioasist/cases", json={**_BASE_CASE, "primary_dx_system": "CIE11"}
        )
        assert c11.status_code == 201
        assert c11.json()["case"]["primary_dx_system"] == "CIE11"

        legacy = c.post(
            "/v1/cardioasist/cases",
            json={**_BASE_CASE, "medical_record": "HC-CIE11-002", "primary_dx_code": "I82.43"},
        )
        assert legacy.status_code == 201
        assert legacy.json()["case"]["primary_dx_system"] == "CIE10-DX"

        invalid = c.post(
            "/v1/cardioasist/cases", json={**_BASE_CASE, "primary_dx_system": "ICD9"}
        )
        assert invalid.status_code == 422
        assert "HC-CIE11-001" not in invalid.text

        # Exportación anonimizada incluye el sistema y nunca PHI
        ex = c.get("/v1/cardioasist/export", params={"format": "csv"})
        assert ex.status_code == 200
        text = ex.content.decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(text)))
        assert {r["primary_dx_system"] for r in rows} == {"CIE11", "CIE10-DX"}
        assert "Paciente Prueba Cie11" not in text and "HC-CIE11" not in text
