"""Pruebas CardioAsist v2.4: Bloque A (Cédula AES-256-GCM) y Bloque B (Fichas 4 bloques)."""

from __future__ import annotations

import io
import zipfile
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.services.phi_crypto import (
    PhiCipher,
    format_and_validate_national_id,
    generate_phi_key,
    mask_national_id,
)
from tests.test_cardioasist_v2 import _build_test_app

PASSWORD = "StrongPassword123!"


def _login(c: TestClient, username: str, password: str = PASSWORD) -> None:
    r = c.post(
        "/v1/cardioasist/clinical/login",
        json={"username": username, "password": password},
    )
    assert r.status_code == 200, r.text


def _base_case(
    *,
    full_name: str,
    mrn: str,
    national_id: str | None = None,
    dx_code: str = "I82.4",
    dx_label: str = "Trombosis venosa profunda",
    branch: str = "vascular",
    extra_protocol_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "record_status": "draft",
        "full_name": full_name,
        "medical_record": mrn,
        "age_years": 58,
        "sex": "F",
        "branch": branch,
        "priority": "urgencia",
        "management_type": "medico",
        "evaluation_date": "2026-12-28",
        "management_plan": "tratamiento_medico",
        "primary_dx_code": dx_code,
        "primary_dx_label": dx_label,
        "extra_protocol_data": extra_protocol_data or {},
    }
    if national_id is not None:
        payload["national_id"] = national_id
    return payload


def test_national_id_crypto_validation_domain_separation_and_mask() -> None:
    c = PhiCipher(generate_phi_key())

    assert format_and_validate_national_id("v 12.345.678") == "V-12345678"
    assert format_and_validate_national_id("12345678") == "V-12345678"
    assert format_and_validate_national_id("E-82.345.678") == "E-82345678"
    assert format_and_validate_national_id("p ab-123456") == "P-AB123456"
    assert format_and_validate_national_id("ID-12.345.678-A") == "ID-12345678A"
    assert format_and_validate_national_id("id X-1234567-L") == "ID-X1234567L"
    assert format_and_validate_national_id("ID 1098765432") == "ID-1098765432"
    assert format_and_validate_national_id("   ") is None
    assert format_and_validate_national_id(None) is None

    for bad in ("V-12", "X-12345678", "P-ABCDEF", "ID-ABCD", "abc"):
        with pytest.raises(ValueError):
            format_and_validate_national_id(bad)

    # Blind index insensible a formato y dominio separado respecto a MRN
    b1 = c.blind_index_national_id("V-12.345.678")
    b2 = c.blind_index_national_id("12345678")
    assert b1 == b2
    assert b1 != c.blind_index("V-12345678")
    assert c.blind_index_national_id("E-12345678") != b1
    # Prefijo internacional ID alfanumérico (DNI/NIE/RUT/CC)
    bi1 = c.blind_index_national_id("ID-12.345.678-A")
    bi2 = c.blind_index_national_id("ID-12345678A")
    assert bi1 == bi2
    assert bi1 in c.blind_index_national_id_candidates("12345678A")
    assert b1 in c.blind_index_national_id_candidates("12345678")
    assert c.blind_index_national_id("E-12345678") in c.blind_index_national_id_candidates(
        "12345678"
    )
    assert bi1 != b1

    # Cifrado AES-256-GCM con AAD ligada al case_code y field_name
    tok = c.encrypt_field("V-12345678", case_code="CM-2026-0001", field_name="national_id")
    assert tok and tok.startswith("v1:") and "12345678" not in tok
    assert (
        c.decrypt_field(tok, case_code="CM-2026-0001", field_name="national_id") == "V-12345678"
    )
    with pytest.raises(ValueError):
        c.decrypt_field(tok, case_code="CM-2026-0002", field_name="national_id")
    with pytest.raises(ValueError):
        c.decrypt_field(tok, case_code="CM-2026-0001", field_name="medical_record")

    assert mask_national_id("V-12345678") == "V-****5678"
    assert mask_national_id("P-AB123456") == "P-****3456"
    assert mask_national_id("ID-12345678A") == "ID-*****678A"
    assert mask_national_id(None) is None


def test_national_id_crud_search_rbac_exports_and_assist_zero_phi() -> None:
    app, repo, _ = _build_test_app()
    repo.seed_user(
        username="fhstudio",
        password=PASSWORD,
        display_name="FHStudio QA Demo",
        role="qa_demo",
        plan_tier="demo",
        audit_status="approved",
        is_demo=True,
    )

    secret_nid_raw = "V-18.456.789"
    secret_nid_norm = "V-18456789"
    secret_nid_digits = "18456789"
    secret_pass = "P-ZX998877"

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        _login(c, "dra.cardio")

        # Cédula inválida -> 422 sin eco
        bad_422 = c.post(
            "/v1/cardioasist/cases",
            json=_base_case(
                full_name="Paciente Invalido",
                mrn="HC-BAD-1",
                national_id="X-999999",
            ),
        )
        assert bad_422.status_code == 422
        assert "X-999999" not in bad_422.text
        assert "input" not in bad_422.text

        # Caso previo sin cédula (retrocompatibilidad aditiva)
        r_no_nid = c.post(
            "/v1/cardioasist/cases",
            json=_base_case(full_name="Sin Cedula", mrn="HC-OLD-001"),
        )
        assert r_no_nid.status_code == 201
        old_code = r_no_nid.json()["case"]["case_code"]
        assert r_no_nid.json()["case"]["national_id"] is None
        assert r_no_nid.json()["case"]["national_id_masked"] is None

        # Caso con cédula venezolana
        r_nid = c.post(
            "/v1/cardioasist/cases",
            json=_base_case(
                full_name="Paciente Cedula Real",
                mrn="HC-NID-001",
                national_id=secret_nid_raw,
            ),
        )
        assert r_nid.status_code == 201
        nid_code = r_nid.json()["case"]["case_code"]
        assert r_nid.json()["case"]["national_id"] == secret_nid_norm
        assert r_nid.json()["case"]["national_id_masked"] == "V-****6789"

        # En almacenamiento está cifrada y con blind index
        raw_stored = repo.cases[nid_code]
        assert secret_nid_digits not in str(raw_stored["phi_national_id_enc"])
        assert len(raw_stored["phi_national_id_blind_idx"]) == 64

        # Búsqueda por ?national_id= y ?q= encuentra el caso y solo devuelve masked en listado
        for params in (
            {"national_id": secret_nid_norm},
            {"national_id": secret_nid_digits},
            {"q": secret_nid_digits},
            {"q": secret_nid_raw},
        ):
            res = c.get("/v1/cardioasist/cases", params=params)
            assert res.status_code == 200, params
            body = res.json()
            assert body["count"] == 1, (params, body)
            item = body["cases"][0]
            assert item["case_code"] == nid_code
            assert item["national_id_masked"] == "V-****6789"
            assert "national_id" not in item

        # Detalle sí incluye national_id descifrado
        det = c.get(f"/v1/cardioasist/cases/{nid_code}").json()["case"]
        assert det["national_id"] == secret_nid_norm
        assert det["national_id_masked"] == "V-****6789"

        # PUT actualiza a pasaporte y permite buscarlo
        upd = c.put(f"/v1/cardioasist/cases/{old_code}", json={"national_id": secret_pass})
        assert upd.status_code == 200
        assert upd.json()["case"]["national_id"] == secret_pass
        assert (
            c.get("/v1/cardioasist/cases", params={"national_id": secret_pass}).json()["count"] == 1
        )

        # Prefijo internacional ID (DNI alfanumérico) + búsqueda con y sin prefijo
        r_intl = c.post(
            "/v1/cardioasist/cases",
            json=_base_case(
                full_name="Paciente Internacional DNI",
                mrn="HC-INTL-01",
                national_id="ID-12.345.678-A",
            ),
        )
        assert r_intl.status_code == 201
        intl_code = r_intl.json()["case"]["case_code"]
        assert r_intl.json()["case"]["national_id"] == "ID-12345678A"
        assert r_intl.json()["case"]["national_id_masked"] == "ID-*****678A"
        for params in (
            {"national_id": "ID-12345678A"},
            {"national_id": "12345678A"},
            {"q": "12345678A"},
        ):
            rr_intl = c.get("/v1/cardioasist/cases", params=params)
            assert rr_intl.status_code == 200 and rr_intl.json()["count"] == 1
            assert rr_intl.json()["cases"][0]["case_code"] == intl_code
            assert rr_intl.json()["cases"][0]["national_id_masked"] == "ID-*****678A"
            assert "national_id" not in rr_intl.json()["cases"][0]

        # Exportaciones XLSX / CSV / ZIP / JSON -> PII=0 (sin cédula, ni enmascarada ni hash)
        for fmt in ("xlsx", "csv", "zip", "json"):
            ex = c.get("/v1/cardioasist/export", params={"format": fmt})
            assert ex.status_code == 200, fmt
            blob = ex.content
            if fmt == "xlsx":
                wb = load_workbook(io.BytesIO(blob), read_only=True)
                txt = " ".join(
                    str(v)
                    for name in wb.sheetnames
                    for row in wb[name].iter_rows(values_only=True)
                    for v in row
                    if v is not None
                )
            elif fmt == "zip":
                with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                    txt = " ".join(zf.read(n).decode("utf-8-sig") for n in zf.namelist())
            else:
                txt = blob.decode("utf-8-sig", errors="replace")
            for forbidden in (
                secret_nid_raw,
                secret_nid_norm,
                secret_nid_digits,
                "V-****6789",
                secret_pass,
                "P-****8877",
                "12345678A",
                "ID-12345678A",
                "ID-*****678A",
                raw_stored["phi_national_id_blind_idx"],
            ):
                assert forbidden not in txt, (fmt, forbidden)

        # Aislamiento RBAC: otro médico no encuentra por cédula ni ve el caso
        c.post("/v1/cardioasist/clinical/logout")
        _login(c, "otra.doc", "OtherPassword456!")
        assert (
            c.get("/v1/cardioasist/cases", params={"national_id": secret_nid_digits}).json()[
                "count"
            ]
            == 0
        )
        assert c.get("/v1/cardioasist/cases", params={"q": secret_nid_digits}).json()["count"] == 0
        assert c.get(f"/v1/cardioasist/cases/{nid_code}").status_code == 404

        # Aislamiento qa_demo: no ve cédula real; sí ve su propia cédula demo
        c.post("/v1/cardioasist/clinical/logout")
        _login(c, "fhstudio")
        assert (
            c.get("/v1/cardioasist/cases", params={"national_id": secret_nid_digits}).json()[
                "count"
            ]
            == 0
        )
        r_demo = c.post(
            "/v1/cardioasist/cases",
            json=_base_case(
                full_name="Demo Cedula",
                mrn="QA-MRN-1",
                national_id="E-82345678",
            ),
        )
        assert r_demo.status_code == 201
        assert r_demo.json()["case"]["case_code"].startswith("QA-")
        assert (
            c.get("/v1/cardioasist/cases", params={"national_id": "82345678"}).json()["count"] == 1
        )

        # Chat IA bloquea cédulas V/E, pasaporte P, ID internacional, DNI y N.º HC
        app.state.assist_limiter.per_min = 20
        for msg in (
            "Paciente con V-18.456.789",
            "Extranjero E-82345678",
            "Pasaporte AB123456",
            "P-ZX998877",
            "ID-12345678A",
            "DNI 12345678A",
            "Historia clínica HC-998877",
        ):
            rr = c.post("/v1/cardioasist/assist/chat", json={"message": msg})
            assert rr.status_code == 400, (msg, rr.text)
            assert rr.json()["error"]["code"] == "PHI_DETECTED"
            assert "18.456.789" not in rr.text
            assert "ZX998877" not in rr.text
            assert "998877" not in rr.text


def test_pathology_protocols_4_blocks_matching_persistence_and_export() -> None:
    app, _, _ = _build_test_app()
    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # Sin auth -> 401 y oculto de OpenAPI
        assert c.get("/v1/cardioasist/protocols").status_code == 401
        assert c.get("/v1/cardioasist/protocols/match", params={"code": "I82.4"}).status_code == 401
        openapi = c.get("/openapi.json").json()
        assert not any(p.startswith("/v1/cardioasist/protocols") for p in openapi["paths"])

        _login(c, "dra.cardio")

        cat = c.get("/v1/cardioasist/protocols", params={"full": "true"})
        assert cat.status_code == 200
        cdata = cat.json()
        assert cdata["count"] >= 10
        assert "Venoso" in cdata["systems"]
        assert "Abdomen agudo / quirúrgico" in cdata["systems"]

        # Verificar que cada ficha piloto tiene los 4 bloques obligatorios no vacíos
        for p in cdata["protocols"]:
            b1 = p["block_1_parameters"]
            b2 = p["block_2_ultrasound"]
            b3 = p["block_3_imaging"]
            b4 = p["block_4_therapy_control"]
            assert b1["fields"], p["id"]
            assert b2["checklist"] and b2["severity_levels"], p["id"]
            assert b3["first_line"] and b3["suggested_when_needed"], p["id"]
            assert b4["regimens"] and b4["control_schedule"] and b4["sources"], p["id"]
            assert b4["review_date"], p["id"]

        # Emparejamiento para las 10 patologías piloto (código y/o texto)
        cases_match = [
            ({"code": "I82.4"}, "tvp"),
            ({"label": "Trombosis venosa profunda femoral"}, "tvp"),
            ({"code": "K56.1"}, "invaginacion_intestinal"),
            ({"label": "Invaginación intestinal ileocólica"}, "invaginacion_intestinal"),
            ({"code": "I80.0"}, "tvs"),
            ({"code": "I70.2"}, "eap_cronica"),
            ({"code": "E11.5"}, "pie_diabetico"),
            ({"code": "I74.3"}, "obstruccion_arterial_aguda"),
            ({"code": "S75"}, "traumatismo_vascular"),
            ({"code": "N18.6"}, "acceso_vascular_renal"),
            ({"code": "I77.0"}, "fistula_av_aneurismatica"),
            ({"code": "I35.0"}, "estenosis_aortica"),
        ]
        for query, expected_id in cases_match:
            mr = c.get("/v1/cardioasist/protocols/match", params=query)
            assert mr.status_code == 200, query
            mb = mr.json()
            assert mb["matched"] is True, query
            assert mb["protocol"]["id"] == expected_id, (query, mb["protocol"]["id"])

        # Persistencia de TVP + variable libre y sanitización de claves no permitidas
        tvp_extra = {
            "nota_estudio_libre": "ok_var",
            "_pathology_protocol": {
                "protocol_id": "tvp",
                "params": {
                    "factores_predisponentes": ["inmovilizacion", "cirugia_reciente"],
                    "localizacion": "proximal_iliofemoral",
                    "caracter_oclusion": "oclusiva",
                    "campo_inventado_phi": "Nombre Secreto No Debe Guardarse",
                },
                "eco_findings": ["no_compresibilidad", "doppler_ausencia_flujo"],
                "severity": "iliofemoral_grave",
            },
        }
        r_tvp = c.post(
            "/v1/cardioasist/cases",
            json=_base_case(
                full_name="Paciente TVP Piloto",
                mrn="HC-TVP-01",
                national_id="V-15555666",
                extra_protocol_data=tvp_extra,
            ),
        )
        assert r_tvp.status_code == 201
        tvp_code = r_tvp.json()["case"]["case_code"]
        stored_proto = r_tvp.json()["case"]["extra_protocol_data"]["_pathology_protocol"]
        assert stored_proto["protocol_id"] == "tvp"
        assert stored_proto["params"]["localizacion"] == "proximal_iliofemoral"
        assert stored_proto["severity"] == "iliofemoral_grave"
        assert "campo_inventado_phi" not in stored_proto["params"]
        assert r_tvp.json()["case"]["extra_protocol_data"]["nota_estudio_libre"] == "ok_var"

        # Persistencia Invaginación intestinal + PUT preservando variables libres
        inv_extra = {
            "var_libre": "1",
            "_pathology_protocol": {
                "protocol_id": "invaginacion_intestinal",
                "params": {
                    "grupo_etario": "pediatrico_lt2",
                    "tipo_anatomico": "ileocolica",
                    "longitud_mm": 38,
                    "doppler_mural": "presente",
                },
                "eco_findings": ["signo_diana", "signo_seudorinon"],
                "severity": "signos_riesgo",
            },
        }
        r_inv = c.post(
            "/v1/cardioasist/cases",
            json=_base_case(
                full_name="Paciente Invag",
                mrn="HC-INV-01",
                dx_code="K56.1",
                dx_label="Invaginación intestinal",
                extra_protocol_data=inv_extra,
            ),
        )
        assert r_inv.status_code == 201
        inv_code = r_inv.json()["case"]["case_code"]
        upd = c.put(
            f"/v1/cardioasist/cases/{inv_code}",
            json={"extra_protocol_data": {**inv_extra, "var_libre": "2"}},
        )
        assert upd.status_code == 200
        assert upd.json()["case"]["extra_protocol_data"]["var_libre"] == "2"
        assert (
            upd.json()["case"]["extra_protocol_data"]["_pathology_protocol"]["protocol_id"]
            == "invaginacion_intestinal"
        )
        assert tvp_code != inv_code

        # Exportación CSV/XLSX anonimizada incluye proto_patologia_* y CERO cédula / nombre
        ex_csv = c.get("/v1/cardioasist/export", params={"format": "csv"})
        assert ex_csv.status_code == 200
        csv_txt = ex_csv.content.decode("utf-8-sig")
        assert "proto_patologia_protocolo" in csv_txt
        assert "proto_patologia_severidad" in csv_txt
        assert "proto_pat_localizacion" in csv_txt
        assert "proximal_iliofemoral" in csv_txt
        assert "invaginacion_intestinal" in csv_txt
        assert "15555666" not in csv_txt and "Paciente TVP Piloto" not in csv_txt
        assert "Nombre Secreto" not in csv_txt
