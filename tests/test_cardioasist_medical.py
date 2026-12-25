"""CardioAsist v2.2: casos con patología médica / no quirúrgica (CM-) y seguimiento propio."""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import date

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from tests.test_cardioasist_v2 import _build_test_app


def _login(c: TestClient) -> None:
    r = c.post(
        "/v1/cardioasist/clinical/login",
        json={"username": "dra.cardio", "password": "StrongPassword123!"},
    )
    assert r.status_code == 200


def test_medical_cases_cm_prefix_followup_conversion_stats_and_export() -> None:
    app, repo, _ = _build_test_app()
    secret_name = "Paciente Medico Confidencial"
    secret_mrn = "HC-MED-7788"
    secret_note = "Control medico confidencial sin cirugia"

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        _login(c)

        # Validaciones 422 sin filtrar PHI
        bad_med = c.post(
            "/v1/cardioasist/cases",
            json={
                "full_name": secret_name,
                "medical_record": secret_mrn,
                "age_years": 999,
                "sex": "F",
                "branch": "cardiac",
                "priority": "electiva",
                "management_type": "medico",
                "evaluation_date": "2026-12-01",
                "primary_dx_code": "BD10",
                "primary_dx_system": "CIE11",
                "primary_dx_label": "Insuficiencia cardíaca congestiva",
            },
        )
        assert bad_med.status_code == 422
        assert secret_name not in bad_med.text and secret_mrn not in bad_med.text

        bad_surg = c.post(
            "/v1/cardioasist/cases",
            json={
                "full_name": secret_name,
                "medical_record": secret_mrn,
                "age_years": 64,
                "sex": "F",
                "branch": "cardiac",
                "priority": "electiva",
                "management_type": "quirurgico",
                "primary_dx_code": "",
                "primary_dx_label": "Estenosis aórtica",
            },
        )
        assert bad_surg.status_code == 422
        assert secret_name not in bad_surg.text and secret_mrn not in bad_surg.text

        # Alta de caso médico CM-2026-0001 sin campos quirúrgicos
        r_med = c.post(
            "/v1/cardioasist/cases",
            json={
                "record_status": "completed",
                "full_name": secret_name,
                "medical_record": secret_mrn,
                "hospital": "Consulta Externa Privada",
                "age_years": 64,
                "sex": "F",
                "branch": "cardiac",
                "priority": "electiva",
                "management_type": "medico",
                "evaluation_date": "2026-12-01",
                "management_plan": "tratamiento_medico",
                "primary_dx_code": "BD10",
                "primary_dx_system": "CIE11",
                "primary_dx_label": "Insuficiencia cardíaca congestiva",
                "lvef_pct": 38,
                "nyha_class": 3,
                "evolution_notes": secret_note,
            },
        )
        assert r_med.status_code == 201
        cm1 = r_med.json()["case"]["case_code"]
        assert cm1 == "CM-2026-0001"
        assert r_med.json()["case"]["surgery_date"] is None
        assert r_med.json()["case"]["approach"] is None

        # Contador independiente para casos quirúrgicos CV-2026-0001
        r_surg = c.post(
            "/v1/cardioasist/cases",
            json={
                "record_status": "completed",
                "full_name": "Paciente Quirurgico Uno",
                "medical_record": "HC-QX-0001",
                "age_years": 70,
                "sex": "M",
                "branch": "vascular",
                "priority": "urgencia",
                "management_type": "quirurgico",
                "primary_dx_code": "I71.4",
                "primary_dx_label": "Aneurisma de aorta abdominal",
                "surgery_date": "2026-12-10",
                "primary_proc_code": "04V03DZ",
                "primary_proc_label": "Reparación endovascular de aorta abdominal",
                "approach": "endovascular",
                "surgery_duration_min": 120,
                "mortality_30d": False,
            },
        )
        assert r_surg.status_code == 201
        cv1 = r_surg.json()["case"]["case_code"]
        assert cv1 == "CV-2026-0001"

        # Validación de extra_data inválido en seguimiento médico
        bad_fu = c.post(
            f"/v1/cardioasist/cases/{cm1}/followups",
            json={
                "milestone": "1m",
                "followup_date": "2026-12-20",
                "vital_status": "vivo",
                "notes": secret_note,
                "extra_data": {"clinical_status": "invalido_xyz"},
            },
        )
        assert bad_fu.status_code == 422
        assert secret_note not in bad_fu.text

        # Seguimiento médico propio (1m, upsert idempotente + 3m + 30d no toca mortality_30d)
        fu_1m = c.post(
            f"/v1/cardioasist/cases/{cm1}/followups",
            json={
                "milestone": "1m",
                "followup_date": "2026-12-20",
                "vital_status": "vivo",
                "nyha_class": 2,
                "readmission": False,
                "notes": secret_note,
                "extra_data": {
                    "clinical_status": "mejoria",
                    "therapy_adherence": "buena",
                    "therapy_change": "ajuste_dosis",
                    "lvef_pct": 42,
                },
            },
        )
        assert fu_1m.status_code == 200
        fu_1m_upd = c.post(
            f"/v1/cardioasist/cases/{cm1}/followups",
            json={
                "milestone": "1m",
                "followup_date": "2026-12-21",
                "vital_status": "vivo",
                "nyha_class": 2,
                "readmission": False,
                "extra_data": {
                    "clinical_status": "estable",
                    "therapy_adherence": "buena",
                    "therapy_change": "sin_cambios",
                    "lvef_pct": 45,
                },
            },
        )
        assert fu_1m_upd.status_code == 200
        fu_3m = c.post(
            f"/v1/cardioasist/cases/{cm1}/followups",
            json={
                "milestone": "3m",
                "followup_date": "2026-12-23",
                "vital_status": "vivo",
                "nyha_class": 3,
                "readmission": True,
                "extra_data": {
                    "clinical_status": "indicacion_quirurgica",
                    "therapy_adherence": "buena",
                    "therapy_change": "pase_a_cirugia",
                    "lvef_pct": 35,
                },
            },
        )
        assert fu_3m.status_code == 200
        fu_30d = c.post(
            f"/v1/cardioasist/cases/{cm1}/followups",
            json={
                "milestone": "30d",
                "followup_date": "2026-12-23",
                "vital_status": "vivo",
            },
        )
        assert fu_30d.status_code == 200
        assert repo.cases[cm1].get("mortality_30d") is None
        detail_med = c.get(f"/v1/cardioasist/cases/{cm1}").json()
        assert len([f for f in detail_med["followups"] if f["milestone"] == "1m"]) == 1

        # Filtro por management_type
        only_med = c.get("/v1/cardioasist/cases", params={"management_type": "medico"}).json()
        assert only_med["count"] == 1 and only_med["cases"][0]["case_code"] == cm1
        only_qx = c.get("/v1/cardioasist/cases", params={"management_type": "quirurgico"}).json()
        assert only_qx["count"] == 1 and only_qx["cases"][0]["case_code"] == cv1

        # Estadísticas antes de conversión
        st1 = c.get("/v1/cardioasist/stats").json()
        assert st1["total_cases"] == 1
        assert st1["medical_cases"] == 1
        assert st1["registry_total"] == 2
        assert st1["medical_by_plan"]["tratamiento_medico"] == 1
        assert st1["medical_by_branch"] == {"cardiac": 1, "vascular": 0}
        assert st1["converted_to_surgery"] == 0

        # Exportación filtrada solo médicos (CSV / XLSX / ZIP) sin PHI
        ex_csv = c.get(
            "/v1/cardioasist/export", params={"format": "csv", "management_type": "medico"}
        )
        assert ex_csv.status_code == 200
        rows_csv = list(csv.DictReader(io.StringIO(ex_csv.content.decode("utf-8-sig"))))
        assert len(rows_csv) == 1
        assert rows_csv[0]["case_code"] == cm1
        assert rows_csv[0]["management_type"] == "medico"
        assert rows_csv[0]["management_plan"] == "tratamiento_medico"
        assert rows_csv[0]["evaluation_date"] == "2026-12-01"
        assert secret_name not in ex_csv.text and secret_mrn not in ex_csv.text

        ex_xlsx = c.get(
            "/v1/cardioasist/export", params={"format": "xlsx", "management_type": "medico"}
        )
        wb = load_workbook(io.BytesIO(ex_xlsx.content), read_only=True)
        fu_rows = list(wb["Seguimientos"].iter_rows(values_only=True))
        fu_header = list(fu_rows[0])
        assert "management_type" in fu_header
        assert "fu_lvef_pct" in fu_header
        assert "fu_clinical_status" in fu_header
        assert "fu_therapy_adherence" in fu_header
        assert "fu_therapy_change" in fu_header
        joined = " ".join(str(x) for r in fu_rows for x in r if x is not None)
        assert "pase_a_cirugia" in joined and "indicacion_quirurgica" in joined
        assert secret_note not in joined and secret_name not in joined

        ex_zip = c.get("/v1/cardioasist/export", params={"format": "zip"})
        with zipfile.ZipFile(io.BytesIO(ex_zip.content)) as zf:
            fu_zip_txt = zf.read("seguimientos_anonimizados.csv").decode("utf-8-sig")
            assert "fu_therapy_change" in fu_zip_txt and "ajuste_dosis" not in fu_zip_txt
            assert "sin_cambios" in fu_zip_txt

        # Validación 422 en actualización (campo obligatorio vacío)
        bad_conv = c.put(f"/v1/cardioasist/cases/{cm1}", json={"primary_dx_code": ""})
        assert bad_conv.status_code == 422

        # Conversión de CM-2026-0001 a quirúrgico preserva case_code, PHI y seguimientos

        conv = c.put(
            f"/v1/cardioasist/cases/{cm1}",
            json={
                "management_type": "quirurgico",
                "surgery_date": "2026-12-23",
                "primary_proc_code": "02RF0JZ",
                "primary_proc_label": "Sustitución válvula mitral",
                "approach": "esternotomia",
            },
        )
        assert conv.status_code == 200
        converted_case = conv.json()["case"]
        assert converted_case["case_code"] == cm1
        assert converted_case["evaluation_date"] == "2026-12-01"
        assert converted_case["full_name"] == secret_name
        assert converted_case["medical_record"] == secret_mrn
        assert len(c.get(f"/v1/cardioasist/cases/{cm1}").json()["followups"]) == 3

        st2 = c.get("/v1/cardioasist/stats").json()
        assert st2["total_cases"] == 2
        assert st2["medical_cases"] == 0
        assert st2["converted_to_surgery"] == 1


def test_preop_surgical_and_medical_creation_without_intraop_or_eval_date() -> None:
    app, _, _ = _build_test_app()

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        _login(c)

        # Quirúrgico en fase Pre-op: sin datos de la pestaña 3 (fecha Qx, PCS, abordaje)
        preop = c.post(
            "/v1/cardioasist/cases",
            json={
                "full_name": "Paciente Preop Quirurgico",
                "medical_record": "HC-PREOP-001",
                "age_years": 66,
                "sex": "M",
                "branch": "cardiac",
                "priority": "electiva",
                "management_type": "quirurgico",
                "primary_dx_code": "I35.0",
                "primary_dx_label": "Estenosis aórtica",
            },
        )
        assert preop.status_code == 201
        body = preop.json()["case"]
        assert body["case_code"].startswith("CV-")
        assert body["surgery_date"] is None
        assert body["primary_proc_code"] is None
        assert body["approach"] is None

        found = c.get("/v1/cardioasist/cases", params={"q": "PREOP-001"}).json()
        assert found["count"] == 1
        assert found["cases"][0]["case_code"] == body["case_code"]

        # Los datos intra-operatorios pueden completarse luego con PUT
        upd = c.put(
            f"/v1/cardioasist/cases/{body['case_code']}",
            json={
                "surgery_date": "2026-12-26",
                "primary_proc_code": "02RF0JZ",
                "primary_proc_label": "Sustitución válvula aórtica",
                "approach": "esternotomia",
            },
        )
        assert upd.status_code == 200
        assert upd.json()["case"]["primary_proc_code"] == "02RF0JZ"

        # Médico sin fecha de evaluación: se prellena con la fecha de hoy
        med = c.post(
            "/v1/cardioasist/cases",
            json={
                "full_name": "Paciente Medico Sin Fecha",
                "medical_record": "HC-MED-NODATE",
                "age_years": 71,
                "sex": "F",
                "branch": "cardiac",
                "priority": "electiva",
                "management_type": "medico",
                "primary_dx_code": "BD10",
                "primary_dx_system": "CIE11",
                "primary_dx_label": "Insuficiencia cardíaca congestiva",
            },
        )
        assert med.status_code == 201
        mbody = med.json()["case"]
        assert mbody["case_code"].startswith("CM-")
        assert mbody["evaluation_date"] == date.today().isoformat()

        found_med = c.get("/v1/cardioasist/cases", params={"q": "NODATE"}).json()
        assert found_med["count"] == 1
        assert found_med["cases"][0]["case_code"] == mbody["case_code"]
