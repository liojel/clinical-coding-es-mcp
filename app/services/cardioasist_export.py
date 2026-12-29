"""Exportación científica 100% anonimizada (.xlsx write_only + .csv/.zip) para SPSS/R/Jamovi."""

from __future__ import annotations

import csv
import io
import json
import re
import tempfile
import zipfile
from typing import Any

from openpyxl import Workbook

# Diccionario maestro de variables core (cero campos PHI)
CORE_VARIABLE_DICTIONARY: list[dict[str, str]] = [
    {
        "variable": "case_code",
        "etiqueta": "Código anonimizado del caso",
        "pestana": "1_identificacion",
        "tipo": "texto",
        "unidad": "-",
        "codificacion_valores": "CV-YYYY-NNNN",
        "origen": "core",
    },
    {
        "variable": "record_status",
        "etiqueta": "Estado del registro",
        "pestana": "1_identificacion",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": "draft|completed|archived",
        "origen": "core",
    },
    {
        "variable": "age_years",
        "etiqueta": "Edad",
        "pestana": "1_identificacion",
        "tipo": "numerica",
        "unidad": "años",
        "codificacion_valores": "0-120",
        "origen": "core",
    },
    {
        "variable": "sex",
        "etiqueta": "Sexo biológico",
        "pestana": "1_identificacion",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": "M=Masculino; F=Femenino; O=Otro",
        "origen": "core",
    },
    {
        "variable": "weight_kg",
        "etiqueta": "Peso",
        "pestana": "1_identificacion",
        "tipo": "numerica",
        "unidad": "kg",
        "codificacion_valores": "1-350",
        "origen": "core",
    },
    {
        "variable": "height_cm",
        "etiqueta": "Talla",
        "pestana": "1_identificacion",
        "tipo": "numerica",
        "unidad": "cm",
        "codificacion_valores": "30-250",
        "origen": "core",
    },
    {
        "variable": "bmi",
        "etiqueta": "Índice de masa corporal (IMC)",
        "pestana": "1_identificacion",
        "tipo": "numerica",
        "unidad": "kg/m2",
        "codificacion_valores": "calculado",
        "origen": "core",
    },
    {
        "variable": "branch",
        "etiqueta": "Rama cardiovascular",
        "pestana": "2_preoperatorio",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": "cardiac=Cardíaca; vascular=Vascular",
        "origen": "core",
    },
    {
        "variable": "management_type",
        "etiqueta": "Tipo de manejo (prefijo CV- quirúrgico / CM- médico)",
        "pestana": "2_preoperatorio",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": "quirurgico|medico",
        "origen": "core",
    },
    {
        "variable": "evaluation_date",
        "etiqueta": "Fecha de evaluación (caso médico)",
        "pestana": "2_preoperatorio",
        "tipo": "fecha",
        "unidad": "ISO",
        "codificacion_valores": "YYYY-MM-DD",
        "origen": "core",
    },
    {
        "variable": "management_plan",
        "etiqueta": "Plan de manejo (caso médico)",
        "pestana": "2_preoperatorio",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": "tratamiento_medico|vigilancia|derivacion|pendiente_decision",
        "origen": "core",
    },
    {
        "variable": "priority",
        "etiqueta": "Prioridad clínica",
        "pestana": "2_preoperatorio",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": "electiva|urgencia|emergencia",
        "origen": "core",
    },
    {
        "variable": "primary_dx_system",
        "etiqueta": "Sistema de codificación del diagnóstico principal",
        "pestana": "2_preoperatorio",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": "CIE10-DX=CIE-10-ES; CIE11=CIE-11 OMS",
        "origen": "core",
    },
    {
        "variable": "primary_dx_code",
        "etiqueta": "Diagnóstico principal (código CIE-10-DX o CIE-11)",
        "pestana": "2_preoperatorio",
        "tipo": "codigo",
        "unidad": "-",
        "codificacion_valores": "Según primary_dx_system",
        "origen": "core",
    },
    {
        "variable": "primary_dx_label",
        "etiqueta": "Descripción diagnóstico principal",
        "pestana": "2_preoperatorio",
        "tipo": "texto",
        "unidad": "-",
        "codificacion_valores": "-",
        "origen": "core",
    },
    {
        "variable": "secondary_dx_codes",
        "etiqueta": "Diagnósticos secundarios (códigos)",
        "pestana": "2_preoperatorio",
        "tipo": "texto",
        "unidad": "-",
        "codificacion_valores": "separados por ;",
        "origen": "core",
    },
    {
        "variable": "comorb_hta",
        "etiqueta": "Hipertensión arterial (HTA)",
        "pestana": "2_preoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comorb_dm",
        "etiqueta": "Diabetes mellitus (DM)",
        "pestana": "2_preoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comorb_dm_insulin",
        "etiqueta": "Diabetes insulinodependiente",
        "pestana": "2_preoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comorb_dyslipidemia",
        "etiqueta": "Dislipidemia",
        "pestana": "2_preoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comorb_smoking",
        "etiqueta": "Tabaquismo",
        "pestana": "2_preoperatorio",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": "nunca|exfumador|activo",
        "origen": "core",
    },
    {
        "variable": "comorb_ckd",
        "etiqueta": "Enfermedad renal crónica (ERC)",
        "pestana": "2_preoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "preop_creatinine_mg_dl",
        "etiqueta": "Creatinina pre-operatoria",
        "pestana": "2_preoperatorio",
        "tipo": "numerica",
        "unidad": "mg/dL",
        "codificacion_valores": "0.1-30",
        "origen": "core",
    },
    {
        "variable": "comorb_copd",
        "etiqueta": "EPOC",
        "pestana": "2_preoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comorb_afib",
        "etiqueta": "Fibrilación auricular previa",
        "pestana": "2_preoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comorb_prior_stroke",
        "etiqueta": "ACV previo",
        "pestana": "2_preoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comorb_prior_cv_surgery",
        "etiqueta": "Cirugía cardiovascular previa",
        "pestana": "2_preoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "lvef_pct",
        "etiqueta": "Fracción de eyección VI (FEVI)",
        "pestana": "2_preoperatorio",
        "tipo": "numerica",
        "unidad": "%",
        "codificacion_valores": "5-90",
        "origen": "core",
    },
    {
        "variable": "nyha_class",
        "etiqueta": "Clase funcional NYHA",
        "pestana": "2_preoperatorio",
        "tipo": "ordinal",
        "unidad": "-",
        "codificacion_valores": "1=I; 2=II; 3=III; 4=IV",
        "origen": "core",
    },
    {
        "variable": "euroscore2_pct",
        "etiqueta": "EuroSCORE II",
        "pestana": "2_preoperatorio",
        "tipo": "numerica",
        "unidad": "%",
        "codificacion_valores": "0-100",
        "origen": "core",
    },
    {
        "variable": "ccs_angina_class",
        "etiqueta": "Clase de angina CCS",
        "pestana": "2_preoperatorio",
        "tipo": "ordinal",
        "unidad": "-",
        "codificacion_valores": "0-4",
        "origen": "core",
    },
    {
        "variable": "preop_critical_state",
        "etiqueta": "Estado crítico pre-operatorio",
        "pestana": "2_preoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "vascular_territory",
        "etiqueta": "Territorio anatómico vascular",
        "pestana": "2_preoperatorio",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": (
            "aortico|carotideo|aortoiliaco|femoropopliteo|"
            "infrapopliteo|acceso_dialisis|venoso|otro"
        ),
        "origen": "core",
    },
    {
        "variable": "rutherford_grade",
        "etiqueta": "Clasificación Rutherford",
        "pestana": "2_preoperatorio",
        "tipo": "ordinal",
        "unidad": "-",
        "codificacion_valores": "0-6",
        "origen": "core",
    },
    {
        "variable": "fontaine_stage",
        "etiqueta": "Estadio Fontaine",
        "pestana": "2_preoperatorio",
        "tipo": "ordinal",
        "unidad": "-",
        "codificacion_valores": "I|IIa|IIb|III|IV",
        "origen": "core",
    },
    {
        "variable": "preop_abi",
        "etiqueta": "Índice tobillo-brazo (ITB)",
        "pestana": "2_preoperatorio",
        "tipo": "numerica",
        "unidad": "-",
        "codificacion_valores": "0-2.5",
        "origen": "core",
    },
    {
        "variable": "surgery_date",
        "etiqueta": "Fecha quirúrgica",
        "pestana": "3_intraoperatorio",
        "tipo": "fecha",
        "unidad": "ISO",
        "codificacion_valores": "YYYY-MM-DD",
        "origen": "core",
    },
    {
        "variable": "primary_proc_code",
        "etiqueta": "Procedimiento principal (CIE-10-PCS)",
        "pestana": "3_intraoperatorio",
        "tipo": "codigo",
        "unidad": "-",
        "codificacion_valores": "CIE-10-ES PCS",
        "origen": "core",
    },
    {
        "variable": "primary_proc_label",
        "etiqueta": "Descripción procedimiento principal",
        "pestana": "3_intraoperatorio",
        "tipo": "texto",
        "unidad": "-",
        "codificacion_valores": "-",
        "origen": "core",
    },
    {
        "variable": "associated_procs",
        "etiqueta": "Procedimientos asociados (códigos)",
        "pestana": "3_intraoperatorio",
        "tipo": "texto",
        "unidad": "-",
        "codificacion_valores": "separados por ;",
        "origen": "core",
    },
    {
        "variable": "approach",
        "etiqueta": "Abordaje quirúrgico",
        "pestana": "3_intraoperatorio",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": "esternotomia|minitoracotomia|abierto|endovascular|hibrido",
        "origen": "core",
    },
    {
        "variable": "surgery_duration_min",
        "etiqueta": "Duración total de cirugía",
        "pestana": "3_intraoperatorio",
        "tipo": "numerica",
        "unidad": "min",
        "codificacion_valores": "1-2400",
        "origen": "core",
    },
    {
        "variable": "cpb_time_min",
        "etiqueta": "Tiempo de CEC / bomba",
        "pestana": "3_intraoperatorio",
        "tipo": "numerica",
        "unidad": "min",
        "codificacion_valores": "0-1200",
        "origen": "core",
    },
    {
        "variable": "cross_clamp_time_min",
        "etiqueta": "Tiempo de pinzamiento aórtico",
        "pestana": "3_intraoperatorio",
        "tipo": "numerica",
        "unidad": "min",
        "codificacion_valores": "0-900",
        "origen": "core",
    },
    {
        "variable": "devices_json",
        "etiqueta": "Dispositivos / prótesis / stents",
        "pestana": "3_intraoperatorio",
        "tipo": "texto",
        "unidad": "-",
        "codificacion_valores": "JSON",
        "origen": "core",
    },
    {
        "variable": "estimated_blood_loss_ml",
        "etiqueta": "Sangrado estimado",
        "pestana": "3_intraoperatorio",
        "tipo": "numerica",
        "unidad": "mL",
        "codificacion_valores": "0-20000",
        "origen": "core",
    },
    {
        "variable": "rbc_units",
        "etiqueta": "Concentrado globular (U)",
        "pestana": "3_intraoperatorio",
        "tipo": "numerica",
        "unidad": "unidades",
        "codificacion_valores": "0-50",
        "origen": "core",
    },
    {
        "variable": "ffp_units",
        "etiqueta": "Plasma fresco congelado (U)",
        "pestana": "3_intraoperatorio",
        "tipo": "numerica",
        "unidad": "unidades",
        "codificacion_valores": "0-50",
        "origen": "core",
    },
    {
        "variable": "platelet_units",
        "etiqueta": "Plaquetas (U)",
        "pestana": "3_intraoperatorio",
        "tipo": "numerica",
        "unidad": "unidades",
        "codificacion_valores": "0-50",
        "origen": "core",
    },
    {
        "variable": "icu_days",
        "etiqueta": "Estancia en UCI",
        "pestana": "4_postoperatorio",
        "tipo": "numerica",
        "unidad": "días",
        "codificacion_valores": "0-365",
        "origen": "core",
    },
    {
        "variable": "hospital_los_days",
        "etiqueta": "Estancia hospitalaria total",
        "pestana": "4_postoperatorio",
        "tipo": "numerica",
        "unidad": "días",
        "codificacion_valores": "0-365",
        "origen": "core",
    },
    {
        "variable": "ventilation_hours",
        "etiqueta": "Ventilación mecánica",
        "pestana": "4_postoperatorio",
        "tipo": "numerica",
        "unidad": "horas",
        "codificacion_valores": "0-5000",
        "origen": "core",
    },
    {
        "variable": "comp_bleeding_reop",
        "etiqueta": "Sangrado / reintervención",
        "pestana": "4_postoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comp_postop_afib",
        "etiqueta": "FA post-operatoria",
        "pestana": "4_postoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comp_aki",
        "etiqueta": "Lesión renal aguda (IRA)",
        "pestana": "4_postoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comp_infection_mediast",
        "etiqueta": "Infección / mediastinitis",
        "pestana": "4_postoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comp_stroke_tia",
        "etiqueta": "ACV / AIT post-operatorio",
        "pestana": "4_postoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comp_graft_thrombosis",
        "etiqueta": "Trombosis / oclusión de injerto",
        "pestana": "4_postoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "comp_major_amputation",
        "etiqueta": "Amputación mayor",
        "pestana": "4_postoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí",
        "origen": "core",
    },
    {
        "variable": "discharge_status",
        "etiqueta": "Estado al alta",
        "pestana": "4_postoperatorio",
        "tipo": "categorica",
        "unidad": "-",
        "codificacion_valores": "vivo|fallecido|traslado|en_curso",
        "origen": "core",
    },
    {
        "variable": "mortality_30d",
        "etiqueta": "Mortalidad a 30 días",
        "pestana": "4_postoperatorio",
        "tipo": "binaria",
        "unidad": "-",
        "codificacion_valores": "0=No; 1=Sí; vacío=Pendiente",
        "origen": "core",
    },
]

FOLLOWUP_COLUMNS = [
    "case_code",
    "milestone",
    "days_since_surgery",
    "vital_status",
    "nyha_class",
    "rutherford_grade",
    "graft_patency",
    "readmission",
    "reintervention",
    "management_type",
    "fu_lvef_pct",
    "fu_clinical_status",
    "fu_therapy_adherence",
    "fu_therapy_change",
]

DICT_COLUMNS = [
    "variable",
    "etiqueta",
    "pestana",
    "tipo",
    "unidad",
    "codificacion_valores",
    "origen",
]

_BOOL_CORE_FIELDS = frozenset(
    {
        "comorb_hta",
        "comorb_dm",
        "comorb_dm_insulin",
        "comorb_dyslipidemia",
        "comorb_ckd",
        "comorb_copd",
        "comorb_afib",
        "comorb_prior_stroke",
        "comorb_prior_cv_surgery",
        "preop_critical_state",
        "comp_bleeding_reop",
        "comp_postop_afib",
        "comp_aki",
        "comp_infection_mediast",
        "comp_stroke_tia",
        "comp_graft_thrombosis",
        "comp_major_amputation",
        "mortality_30d",
    }
)

_FORBIDDEN_EXPORT_KEYS = frozenset(
    {
        "full_name",
        "medical_record",
        "national_id",
        "national_id_masked",
        "cedula",
        "numero_historia",
        "nombre_completo",
        "hospital",
        "evolution_notes",
        "notes",
        "phi_full_name_enc",
        "phi_medical_record_enc",
        "phi_national_id_enc",
        "phi_national_id_blind_idx",
        "phi_hospital_enc",
        "phi_mrn_blind_idx",
        "phi_evolution_notes_enc",
        "phi_notes_enc",
    }
)

_FORBIDDEN_PROTO_SUBSTRINGS = ("nombre", "cedula", "national_id", "mrn", "nota", "note", "hospital")


def _safe_proto_key(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", str(raw).strip().lower()).strip("_")
    return cleaned or "campo"


def _is_forbidden_proto_key(key: str) -> bool:
    sk = _safe_proto_key(key)
    if sk in _FORBIDDEN_EXPORT_KEYS:
        return True
    return any(sub in sk for sub in _FORBIDDEN_PROTO_SUBSTRINGS)


def _extract_safe_extra(extra: Any) -> dict[str, Any]:
    norm_extra: dict[str, Any] = {}
    if not isinstance(extra, dict):
        return norm_extra
    for k, v in extra.items():
        if k == "_pathology_protocol":
            if isinstance(v, dict):
                pid = v.get("protocol_id")
                if pid:
                    norm_extra["patologia_protocolo"] = str(pid)
                sev = v.get("severity")
                if sev:
                    norm_extra["patologia_severidad"] = str(sev)
                params = v.get("params")
                if isinstance(params, dict):
                    for pk, pv in params.items():
                        if _is_forbidden_proto_key(str(pk)):
                            continue
                        sk_p = f"pat_{_safe_proto_key(str(pk))}"
                        norm_extra[sk_p] = pv
            continue
        sk = _safe_proto_key(str(k))
        if sk in _FORBIDDEN_EXPORT_KEYS:
            continue
        norm_extra[sk] = v
    return norm_extra


def _fmt_bool(val: Any) -> int | str:
    if val is None:
        return ""
    return 1 if bool(val) else 0


def _fmt_code_list(raw: Any) -> str:
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    items: list[str] = []
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict):
                code = str(entry.get("code") or "").strip()
                if code:
                    items.append(code)
            elif entry is not None:
                items.append(str(entry).strip())
    return "; ".join(items)


def _fmt_scalar(val: Any) -> Any:
    if val is None:
        return ""
    if isinstance(val, bool):
        return 1 if val else 0
    if isinstance(val, (int, float)):
        return val
    if isinstance(val, (list, dict)):
        return json.dumps(val, ensure_ascii=False)
    return str(val)


def prepare_anonymized_dataset(
    cases: list[dict[str, Any]],
    followups: list[dict[str, Any]],
) -> tuple[list[str], list[list[Any]], list[list[Any]], list[dict[str, str]]]:
    """Prepara filas anonimizadas, seguimientos y diccionario dinámico incluyendo JSONB proto_*."""
    proto_keys: list[str] = []
    seen_proto: set[str] = set()
    normalized_extras: list[dict[str, Any]] = []
    for row in cases:
        norm_extra = _extract_safe_extra(row.get("extra_protocol_data") or {})
        normalized_extras.append(norm_extra)
        for sk in norm_extra:
            if sk not in seen_proto:
                seen_proto.add(sk)
                proto_keys.append(sk)
    proto_keys.sort()

    core_cols = [entry["variable"] for entry in CORE_VARIABLE_DICTIONARY]
    proto_cols = [f"proto_{k}" for k in proto_keys]
    headers = core_cols + proto_cols

    case_rows: list[list[Any]] = []
    for row, norm_extra in zip(cases, normalized_extras, strict=False):
        vals: list[Any] = []
        for col in core_cols:
            raw_val = row.get(col)
            if col in _BOOL_CORE_FIELDS:
                vals.append(_fmt_bool(raw_val))
            elif col in {"secondary_dx_codes", "associated_procs"}:
                vals.append(_fmt_code_list(raw_val))
            elif col == "devices_json":
                vals.append(_fmt_scalar(raw_val) if raw_val else "")
            else:
                vals.append(_fmt_scalar(raw_val))

        for sk in proto_keys:
            vals.append(_fmt_scalar(norm_extra.get(sk)))
        case_rows.append(vals)

    followup_rows: list[list[Any]] = []
    for fu in followups:
        followup_rows.append(
            [
                _fmt_scalar(fu.get("case_code")),
                _fmt_scalar(fu.get("milestone")),
                _fmt_scalar(fu.get("days_since_surgery")),
                _fmt_scalar(fu.get("vital_status")),
                _fmt_scalar(fu.get("nyha_class")),
                _fmt_scalar(fu.get("rutherford_grade")),
                _fmt_scalar(fu.get("graft_patency")),
                _fmt_bool(fu.get("readmission")),
                _fmt_bool(fu.get("reintervention")),
                _fmt_scalar(fu.get("management_type")),
                _fmt_scalar(fu.get("fu_lvef_pct")),
                _fmt_scalar(fu.get("fu_clinical_status")),
                _fmt_scalar(fu.get("fu_therapy_adherence")),
                _fmt_scalar(fu.get("fu_therapy_change")),
            ]
        )

    dictionary = list(CORE_VARIABLE_DICTIONARY)
    for sk in proto_keys:
        dictionary.append(
            {
                "variable": f"proto_{sk}",
                "etiqueta": f"Variable protocolo: {sk}",
                "pestana": "4_protocolo_jsonb",
                "tipo": "libre",
                "unidad": "-",
                "codificacion_valores": "JSONB extra_protocol_data",
                "origen": "protocolo_jsonb",
            }
        )
    return headers, case_rows, followup_rows, dictionary


def build_xlsx_export(
    cases: list[dict[str, Any]],
    followups: list[dict[str, Any]],
) -> tempfile.SpooledTemporaryFile[bytes]:
    """Genera un archivo .xlsx en streaming (write_only=True) con 3 hojas anonimizadas."""
    headers, case_rows, followup_rows, dictionary = prepare_anonymized_dataset(cases, followups)
    wb = Workbook(write_only=True)

    ws_cases = wb.create_sheet(title="Casos_Anonimizados")
    ws_cases.append(headers)
    for row in case_rows:
        ws_cases.append(row)

    ws_fu = wb.create_sheet(title="Seguimientos")
    ws_fu.append(FOLLOWUP_COLUMNS)
    for row in followup_rows:
        ws_fu.append(row)

    ws_dict = wb.create_sheet(title="Diccionario_Variables")
    ws_dict.append(DICT_COLUMNS)
    for entry in dictionary:
        ws_dict.append([entry[col] for col in DICT_COLUMNS])

    buf: tempfile.SpooledTemporaryFile[bytes] = tempfile.SpooledTemporaryFile(
        max_size=2 * 1024 * 1024
    )
    wb.save(buf)
    buf.seek(0)
    return buf


def build_csv_export(
    cases: list[dict[str, Any]],
    followups: list[dict[str, Any]],
) -> tempfile.SpooledTemporaryFile[bytes]:
    """Genera un CSV UTF-8 con BOM únicamente con casos anonimizados (SPSS/R/Jamovi)."""
    headers, case_rows, _, _ = prepare_anonymized_dataset(cases, followups)
    buf: tempfile.SpooledTemporaryFile[bytes] = tempfile.SpooledTemporaryFile(
        max_size=2 * 1024 * 1024
    )
    text_buf = io.StringIO()
    writer = csv.writer(text_buf)
    writer.writerow(headers)
    writer.writerows(case_rows)
    buf.write(text_buf.getvalue().encode("utf-8-sig"))
    buf.seek(0)
    return buf


def build_csv_zip_export(
    cases: list[dict[str, Any]],
    followups: list[dict[str, Any]],
) -> tempfile.SpooledTemporaryFile[bytes]:
    """Genera un ZIP con casos, seguimientos y diccionario de variables en UTF-8 BOM."""
    headers, case_rows, followup_rows, dictionary = prepare_anonymized_dataset(cases, followups)
    buf: tempfile.SpooledTemporaryFile[bytes] = tempfile.SpooledTemporaryFile(
        max_size=2 * 1024 * 1024
    )

    def _to_csv_bytes(cols: list[str], rows: list[list[Any]]) -> bytes:
        s = io.StringIO()
        w = csv.writer(s)
        w.writerow(cols)
        w.writerows(rows)
        return s.getvalue().encode("utf-8-sig")

    dict_rows = [[entry[col] for col in DICT_COLUMNS] for entry in dictionary]
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("casos_anonimizados.csv", _to_csv_bytes(headers, case_rows))
        zf.writestr("seguimientos_anonimizados.csv", _to_csv_bytes(FOLLOWUP_COLUMNS, followup_rows))
        zf.writestr("diccionario_variables.csv", _to_csv_bytes(DICT_COLUMNS, dict_rows))
    buf.seek(0)
    return buf


def build_raw_json_export(
    cases: list[dict[str, Any]],
    followups: list[dict[str, Any]],
) -> tempfile.SpooledTemporaryFile[bytes]:
    """Genera un respaldo plano JSON UTF-8 anonimizado (Zero Lock-In para plan Prueba)."""
    headers, case_rows, followup_rows, _ = prepare_anonymized_dataset(cases, followups)
    payload = {
        "schema": "cardioasist_raw_backup_v1",
        "anonymized": True,
        "cases": [dict(zip(headers, row, strict=False)) for row in case_rows],
        "followups": [dict(zip(FOLLOWUP_COLUMNS, row, strict=False)) for row in followup_rows],
    }
    buf: tempfile.SpooledTemporaryFile[bytes] = tempfile.SpooledTemporaryFile(
        max_size=2 * 1024 * 1024
    )
    buf.write(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
    buf.seek(0)
    return buf
