"""Catálogo versionado de fichas clínicas estructuradas por patología (4 bloques, Zero-PHI)."""

from __future__ import annotations

import re
import unicodedata
from copy import deepcopy
from typing import Any

PROTOCOLS_CATALOG_VERSION = "2026.12-piloto"
_REVIEW_DATE = "2026-12"
_VALIDATION_STATUS = "borrador_piloto_pendiente_validacion_clinica"
_DISCLAIMER = (
    "Ficha piloto generada con base en guías internacionales vigentes. "
    "Pendiente de validación clínica por la Dirección Médica; no sustituye el juicio clínico."
)


def _norm_text(value: str | None) -> str:
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(value).strip().lower())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped)


def _norm_code(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"[\s\.]+", "", str(value).strip().upper())


PATHOLOGY_PROTOCOLS: tuple[dict[str, Any], ...] = (
    {
        "id": "tvp",
        "title": "Trombosis Venosa Profunda (TVP)",
        "system": "Venoso",
        "scope": "Cirugía Vascular + Eco-Doppler",
        "branch_hint": "vascular",
        "cie10_prefixes": (
            ["I82.4", "I82.5", "I82.6", "I82.7", "I82.2", "I82.3", "I80.1", "I80.2"]
        ),
        "cie11_prefixes": ["BD71"],
        "keywords": [
            "trombosis venosa profunda",
            "tvp",
            "trombosis femoral",
            "trombosis poplitea",
            "trombosis iliofemoral",
            "deep vein thrombosis",
        ],
        "validation_status": "borrador_piloto_pendiente_validacion_clinica",
        "block_1_parameters": {
            "title": "1. Parámetros estructurados de la patología",
            "description": (
                "Variables seleccionables persistidas en el caso (sin texto libre PHI)."
            ),
            "fields": [
                {
                    "key": "factores_predisponentes",
                    "label": "Factores predisponentes",
                    "type": "multiselect",
                    "options": [
                        {
                            "value": "inmovilizacion",
                            "label": "Inmovilización / viaje prolongado",
                        },
                        {
                            "value": "cirugia_reciente",
                            "label": "Cirugía / trauma reciente (<3 m)",
                        },
                        {
                            "value": "cancer_activo",
                            "label": "Neoplasia activa",
                        },
                        {
                            "value": "embarazo_puerperio",
                            "label": "Embarazo / puerperio",
                        },
                        {
                            "value": "estrogenos",
                            "label": "Estrógenos / ACO",
                        },
                        {
                            "value": "trombofilia",
                            "label": "Trombofilia conocida",
                        },
                        {
                            "value": "tvp_previa",
                            "label": "TVP / EP previa",
                        },
                        {
                            "value": "cateter_central",
                            "label": "Catéter venoso central",
                        },
                        {
                            "value": "no_provocada",
                            "label": "No provocada (idiopática)",
                        },
                    ],
                },
                {
                    "key": "localizacion",
                    "label": "Localización anatómica",
                    "type": "select",
                    "options": [
                        {
                            "value": "proximal_iliofemoral",
                            "label": "Proximal (ilíaca / iliofemoral)",
                        },
                        {
                            "value": "proximal_femoropoplitea",
                            "label": "Proximal (femoral / poplítea)",
                        },
                        {
                            "value": "distal_gemelar_solea",
                            "label": "Distal (tibiales / peroneas / gemelares)",
                        },
                        {
                            "value": "miembro_superior",
                            "label": "Miembro superior (axilosubclavia)",
                        },
                    ],
                },
                {
                    "key": "caracter_oclusion",
                    "label": "Carácter de la trombosis",
                    "type": "select",
                    "options": [
                        {
                            "value": "oclusiva",
                            "label": "Oclusiva (sin flujo residual)",
                        },
                        {
                            "value": "suboclusiva",
                            "label": "Suboclusiva / no oclusiva (flujo parcial)",
                        },
                        {
                            "value": "flotante",
                            "label": "Extremo proximal libre / flotante",
                        },
                    ],
                },
                {
                    "key": "lateralidad",
                    "label": "Lateralidad",
                    "type": "select",
                    "options": [
                        {
                            "value": "izquierdo",
                            "label": "Izquierdo",
                        },
                        {
                            "value": "derecho",
                            "label": "Derecho",
                        },
                        {
                            "value": "bilateral",
                            "label": "Bilateral",
                        },
                    ],
                },
                {
                    "key": "evolucion",
                    "label": "Fase evolutiva",
                    "type": "select",
                    "options": [
                        {
                            "value": "aguda",
                            "label": "Aguda (<14 días)",
                        },
                        {
                            "value": "subaguda",
                            "label": "Subaguda (14–28 días)",
                        },
                        {
                            "value": "cronica",
                            "label": "Crónica / residual (>28 días)",
                        },
                    ],
                },
            ],
        },
        "block_2_ultrasound": {
            "title": "2. Hallazgos ecográficos a buscar y clasificación de severidad",
            "checklist": [
                {
                    "key": "no_compresibilidad",
                    "label": "Falta de compresibilidad venosa (criterio primario)",
                },
                {
                    "key": "eco_intraluminal",
                    "label": "Material ecogénico intraluminal y calibre dilatado",
                },
                {
                    "key": "doppler_ausencia_flujo",
                    "label": "Ausencia o reducción de flujo al Doppler color/espectral",
                },
                {
                    "key": "perdida_fasicidad",
                    "label": "Pérdida de fasicidad respiratoria y aumento distal",
                },
                {
                    "key": "extension_proximal",
                    "label": "Definir límite proximal exacto (unión SFJ / ilíaca / VCI)",
                },
                {
                    "key": "signos_cronicidad",
                    "label": "Valorar recanalización, sinequias o engrosamiento mural",
                },
            ],
            "severity_title": "Clasificación de severidad / riesgo",
            "severity_levels": [
                {
                    "value": "distal_baja",
                    "label": "Distal aislada (bajo riesgo)",
                    "criteria": (
                        "Limitada a venas infrapoplíteas, sin síntomas graves ni factores de "
                        "extensión."
                    ),
                },
                {
                    "value": "proximal_moderada",
                    "label": "Proximal (riesgo intermedio)",
                    "criteria": (
                        "Compromiso poplíteo o femoral común/superficial sin isquemia venosa."
                    ),
                },
                {
                    "value": "iliofemoral_grave",
                    "label": "Iliofemoral / extensa (alto riesgo)",
                    "criteria": (
                        "Compromiso ilíaco/VCI, flegmasia cerúlea/alba dolens o riesgo alto de "
                        "SPT/EP."
                    ),
                },
            ],
        },
        "block_3_imaging": {
            "title": "3. Estudio de imagen sugerido de ser necesario",
            "first_line": "Eco-Doppler venoso compresivo completo de miembro(s) afectado(s).",
            "suggested_when_needed": [
                {
                    "study": "Angio-TC pulmonar (CTPA)",
                    "indication": (
                        "Disnea, dolor torácico, taquicardia o hipoxemia (sospecha de TEP)."
                    ),
                },
                {
                    "study": "Venografía por TC o RM abdominopélvica",
                    "indication": (
                        "Sospecha de extensión ilíaca/VCI, compresión extrínseca (May-Thurner) o "
                        "masa pélvica."
                    ),
                },
                {
                    "study": "Dímero D + eco-Doppler seriado (5–7 días)",
                    "indication": (
                        "Estudio inicial dudoso o TVP distal manejada con vigilancia."
                    ),
                },
            ],
        },
        "block_4_therapy_control": {
            "title": "4. Pauta terapéutica y tiempo de control",
            "regimens": [
                {
                    "stratum": "Proximal (general)",
                    "regimen": (
                        "Anticoagulación terapéutica ≥3 meses (ACOD primera línea: "
                        "apixabán/rivaroxabán o HBPM→warfarina/dabigatrán)."
                    ),
                    "precautions": (
                        "Ajustar según función renal (CrCl), peso, sangrado activo y embarazo "
                        "(solo HBPM)."
                    ),
                },
                {
                    "stratum": "Distal aislada sintomática o riesgo de extensión",
                    "regimen": (
                        "Anticoagulación terapéutica 3 meses o eco-Doppler seriado en 5–7 días si "
                        "bajo riesgo hemorrágico/extensión."
                    ),
                    "precautions": (
                        "Anticoagular de inmediato si hay cáncer activo, Dímero D muy elevado o "
                        "progresión."
                    ),
                },
                {
                    "stratum": "Iliofemoral aguda grave / flegmasia",
                    "regimen": (
                        "HNF/HBPM inmediata y valorar trombólisis/trombectomía dirigida por "
                        "catéter en centros expertos."
                    ),
                    "precautions": "Monitorear perfusión distal y síndrome compartimental.",
                },
            ],
            "control_schedule": (
                "Reevaluación clínica 48–72 h si síntomas severos; eco-Doppler seriado 5–7 días "
                "en TVP distal bajo vigilancia; control clínico y de sangrado al mes y a los 3 "
                "meses (valorar duración extendida y eco residual basal al finalizar)."
            ),
            "sources": [
                (
                    "ESVS 2021 Clinical Practice Guidelines on the Management of Venous "
                    "Thrombosis (PMID 33334670)"
                ),
                "CHEST Guideline Antithrombotic Therapy for VTE Disease (2nd Update, 2021)",
            ],
            "review_date": "2026-12",
            "disclaimer": (
                "Ficha piloto generada con base en guías internacionales vigentes. Pendiente de "
                "validación clínica por la Dirección Médica; no sustituye el juicio clínico."
            ),
        },
    },
    {
        "id": "invaginacion_intestinal",
        "title": "Invaginación Intestinal",
        "system": "Abdomen agudo / quirúrgico",
        "scope": "Ecografía diagnóstica",
        "branch_hint": "vascular",
        "cie10_prefixes": ["K56.1"],
        "cie11_prefixes": ["DA93.2", "DB30.1"],
        "keywords": [
            "invaginacion intestinal",
            "invafinacion intestinal",
            "intususcepcion",
            "intussusception",
        ],
        "validation_status": "borrador_piloto_pendiente_validacion_clinica",
        "block_1_parameters": {
            "title": "1. Parámetros estructurados de la patología",
            "description": (
                "Variables seleccionables para caracterizar la invaginación (sin texto libre PHI)."
            ),
            "fields": [
                {
                    "key": "grupo_etario",
                    "label": "Grupo etario",
                    "type": "select",
                    "options": [
                        {
                            "value": "pediatrico_lt2",
                            "label": "Pediátrico (<2 años)",
                        },
                        {
                            "value": "pediatrico_2_17",
                            "label": "Pediátrico / escolar (2–17 años)",
                        },
                        {
                            "value": "adulto",
                            "label": "Adulto (≥18 años)",
                        },
                    ],
                },
                {
                    "key": "tipo_anatomico",
                    "label": "Tipo anatómico",
                    "type": "select",
                    "options": [
                        {
                            "value": "ileocolica",
                            "label": "Ileocólica",
                        },
                        {
                            "value": "ileoileal",
                            "label": "Ileoileal",
                        },
                        {
                            "value": "colocolica",
                            "label": "Colocólica",
                        },
                        {
                            "value": "indeterminada",
                            "label": "Indeterminada / compleja",
                        },
                    ],
                },
                {
                    "key": "longitud_mm",
                    "label": "Longitud del segmento invaginado (mm)",
                    "type": "number",
                    "unit": "mm",
                    "min": 5,
                    "max": 300,
                    "step": 1,
                },
                {
                    "key": "punto_guia",
                    "label": "Punto guía patológico",
                    "type": "select",
                    "options": [
                        {
                            "value": "no_identificado",
                            "label": "No identificado (idiopática probable)",
                        },
                        {
                            "value": "sospecha_adenitis",
                            "label": "Hiperplasia linfoide / adenitis",
                        },
                        {
                            "value": "polipo_masa",
                            "label": "Pólipo / divertículo Meckel / neoplasia",
                        },
                    ],
                },
                {
                    "key": "liquido_libre",
                    "label": "Líquido libre intraabdominal",
                    "type": "select",
                    "options": [
                        {
                            "value": "ausente",
                            "label": "Ausente",
                        },
                        {
                            "value": "escaso_simple",
                            "label": "Escaso / libre simple",
                        },
                        {
                            "value": "atrapado_complejo",
                            "label": "Atrapado entre asas o ecogénico",
                        },
                    ],
                },
                {
                    "key": "doppler_mural",
                    "label": "Flujo Doppler color en la pared invaginada",
                    "type": "select",
                    "options": [
                        {
                            "value": "presente",
                            "label": "Presente (buena perfusión)",
                        },
                        {
                            "value": "disminuido",
                            "label": "Disminuido",
                        },
                        {
                            "value": "ausente",
                            "label": "Ausente (alarma de isquemia)",
                        },
                    ],
                },
            ],
        },
        "block_2_ultrasound": {
            "title": "2. Hallazgos ecográficos a buscar y clasificación de severidad",
            "checklist": [
                {
                    "key": "signo_diana",
                    "label": "Imagen en diana / doble anillo (target sign) en transversal",
                },
                {
                    "key": "signo_seudorinon",
                    "label": "Signo del seudoriñón / sándwich en corte longitudinal",
                },
                {
                    "key": "medicion_diametro_longitud",
                    "label": "Medir diámetro transverso (>25–30 mm ileocólica) y longitud",
                },
                {
                    "key": "busqueda_punto_guia",
                    "label": "Buscar masa guía (pólipo, linfoma, Meckel, quiste duplicación)",
                },
                {
                    "key": "flujo_doppler",
                    "label": "Evaluar vascularización mural al Doppler color",
                },
                {
                    "key": "liquido_atrapado_ganglios",
                    "label": "Detectar líquido atrapado entre capas, ganglios o asa fija",
                },
            ],
            "severity_title": "Clasificación de severidad ecográfica",
            "severity_levels": [
                {
                    "value": "simple_no_complicada",
                    "label": "Simple / probablemente reducible",
                    "criteria": (
                        "Doppler mural preservado, sin líquido atrapado, sin signos de perforación."
                    ),
                },
                {
                    "value": "signos_riesgo",
                    "label": "Con signos de riesgo / duda de reducibilidad",
                    "criteria": (
                        "Líquido atrapado, pared engrosada, longitud >35 mm (ileoileal) o "
                        "sospecha de punto guía."
                    ),
                },
                {
                    "value": "complicada_isquemia",
                    "label": "Complicada / alarma isquémica",
                    "criteria": (
                        "Ausencia de flujo Doppler mural, obstrucción severa o sospecha de "
                        "necrosis/perforación."
                    ),
                },
            ],
        },
        "block_3_imaging": {
            "title": "3. Estudio de imagen sugerido de ser necesario",
            "first_line": (
                "Ecografía abdominal de alta resolución como primera línea diagnóstica."
            ),
            "suggested_when_needed": [
                {
                    "study": "TC abdominal con contraste IV",
                    "indication": (
                        "Adultos (alta asociación a neoplasia/punto guía), duda diagnóstica, "
                        "sospecha de complicación o reducción fallida."
                    ),
                },
                {
                    "study": "Enema neumático o hidrostático guiado (eco/fluoroscopia)",
                    "indication": (
                        "Pediátrico hemodinámicamente estable sin peritonitis ni perforación "
                        "(diagnóstico y terapéutico)."
                    ),
                },
                {
                    "study": "Radiografía simple de abdomen (bipedestación/decúbito)",
                    "indication": (
                        "Sospecha de perforación (neumoperitoneo) u obstrucción intestinal severa."
                    ),
                },
            ],
        },
        "block_4_therapy_control": {
            "title": "4. Pauta terapéutica y tiempo de control",
            "regimens": [
                {
                    "stratum": "Pediátrico estable sin signos de perforación",
                    "regimen": (
                        "Ayuno, hidratación IV, sonda nasogástrica si vómitos y reducción no "
                        "quirúrgica (enema neumático/hidrostático)."
                    ),
                    "precautions": (
                        "Interconsulta quirúrgica pediátrica previa; máximo intentos según "
                        "protocolo institucional."
                    ),
                },
                {
                    "stratum": "Ileoileal corta (<25–35 mm) asintomática / transitoria",
                    "regimen": (
                        "Observación clínica y control ecográfico breve (frecuente resolución "
                        "espontánea)."
                    ),
                    "precautions": "Reevaluar si dolor persistente o signos de obstrucción.",
                },
                {
                    "stratum": "Complicada, inestable, fallo de enema o adulto",
                    "regimen": (
                        "Estabilización hemodinámica y valoración quirúrgica urgente (en adultos "
                        "suele requerir resección por alto riesgo de punto guía)."
                    ),
                    "precautions": "Antibioticoterapia según sospecha de isquemia/perforación.",
                },
            ],
            "control_schedule": (
                "Observación intrahospitalaria 12–24 h tras reducción exitosa (riesgo de "
                "recurrencia precoz ~5–10%); ecografía de control inmediata si reaparece dolor "
                "cólico, letargia o rectorragia."
            ),
            "sources": [
                "ACR Appropriateness Criteria / ESPR Abdominal Imaging Recommendations",
                "WSES Consensus on Bowel Obstruction & Intussusception Management",
            ],
            "review_date": "2026-12",
            "disclaimer": (
                "Ficha piloto generada con base en guías internacionales vigentes. Pendiente de "
                "validación clínica por la Dirección Médica; no sustituye el juicio clínico."
            ),
        },
    },
    {
        "id": "tvs",
        "title": "Trombosis Venosa Superficial (TVS)",
        "system": "Venoso",
        "scope": "Cirugía Vascular + Eco-Doppler",
        "branch_hint": "vascular",
        "cie10_prefixes": ["I80.0", "I80.8", "I80.9"],
        "cie11_prefixes": ["BD70"],
        "keywords": (
            ["trombosis venosa superficial", "tromboflebitis superficial", "tvs", "safena"]
        ),
        "validation_status": "borrador_piloto_pendiente_validacion_clinica",
        "block_1_parameters": {
            "title": "1. Parámetros estructurados de la patología",
            "description": "Estratificación de riesgo ESVS para trombosis venosa superficial.",
            "fields": [
                {
                    "key": "vena_afectada",
                    "label": "Vena superficial afectada",
                    "type": "select",
                    "options": [
                        {
                            "value": "safena_mayor",
                            "label": "Safena mayor",
                        },
                        {
                            "value": "safena_menor",
                            "label": "Safena menor",
                        },
                        {
                            "value": "tributaria_varice",
                            "label": "Tributaria / várice",
                        },
                        {
                            "value": "miembro_superior",
                            "label": "Miembro superior (cefálica/basílica)",
                        },
                    ],
                },
                {
                    "key": "distancia_union_cm",
                    "label": "Distancia a la unión safeno-femoral/poplítea (cm)",
                    "type": "number",
                    "unit": "cm",
                    "min": 0,
                    "max": 80,
                    "step": 0.5,
                },
                {
                    "key": "longitud_trombo_cm",
                    "label": "Longitud del trombo (cm)",
                    "type": "number",
                    "unit": "cm",
                    "min": 0.5,
                    "max": 100,
                    "step": 0.5,
                },
                {
                    "key": "tvp_concomitante",
                    "label": "TVP concomitante en eco-Doppler",
                    "type": "select",
                    "options": [
                        {
                            "value": "no",
                            "label": "Descartada",
                        },
                        {
                            "value": "si",
                            "label": "Presente (manejar como TVP)",
                        },
                        {
                            "value": "no_evaluada",
                            "label": "Pendiente de evaluación",
                        },
                    ],
                },
                {
                    "key": "factores_riesgo",
                    "label": "Factores predisponentes",
                    "type": "multiselect",
                    "options": [
                        {
                            "value": "varices",
                            "label": "Várices / insuficiencia venosa crónica",
                        },
                        {
                            "value": "cancer_activo",
                            "label": "Neoplasia activa",
                        },
                        {
                            "value": "embarazo_puerperio",
                            "label": "Embarazo / puerperio",
                        },
                        {
                            "value": "inmovilizacion",
                            "label": "Inmovilización / viaje",
                        },
                        {
                            "value": "trombofilia",
                            "label": "Trombofilia / TVP previa",
                        },
                        {
                            "value": "cateter_pv",
                            "label": "Catéter periférico",
                        },
                    ],
                },
            ],
        },
        "block_2_ultrasound": {
            "title": "2. Hallazgos ecográficos a buscar y clasificación de severidad",
            "checklist": [
                {
                    "key": "no_compresibilidad_sup",
                    "label": "Incompresibilidad y material ecogénico en vena superficial",
                },
                {
                    "key": "distancia_sfj_spj",
                    "label": "Medir distancia exacta del ápex trombótico a SFJ / SPJ",
                },
                {
                    "key": "longitud_total",
                    "label": "Medir longitud total del trombo (<5 cm vs ≥5 cm)",
                },
                {
                    "key": "descartar_tvp",
                    "label": "Descartar TVP bilateral/ipsilateral y perforantes trombosadas",
                },
            ],
            "severity_title": "Estratificación de riesgo",
            "severity_levels": [
                {
                    "value": "bajo_riesgo",
                    "label": "Bajo riesgo",
                    "criteria": (
                        ">3 cm de SFJ/SPJ y <5 cm de longitud, sin TVP ni factores de alto riesgo."
                    ),
                },
                {
                    "value": "riesgo_intermedio",
                    "label": "Riesgo intermedio",
                    "criteria": ">3 cm de SFJ/SPJ y ≥5 cm de longitud, sin TVP.",
                },
                {
                    "value": "alto_riesgo",
                    "label": "Alto riesgo (manejo tipo TVP)",
                    "criteria": "≤3 cm de SFJ/SPJ o TVP/EP concomitante.",
                },
            ],
        },
        "block_3_imaging": {
            "title": "3. Estudio de imagen sugerido de ser necesario",
            "first_line": "Eco-Doppler venoso bilateral/completo (superficial y profundo).",
            "suggested_when_needed": [
                {
                    "study": "Eco-Doppler venoso de control (7–10 días)",
                    "indication": (
                        "TVS <5 cm manejada sin anticoagulación o síntomas que progresan."
                    ),
                },
                {
                    "study": "Angio-TC pulmonar",
                    "indication": (
                        "Sospecha clínica de TEP concomitante (disnea/dolor torácico)."
                    ),
                },
            ],
        },
        "block_4_therapy_control": {
            "title": "4. Pauta terapéutica y tiempo de control",
            "regimens": [
                {
                    "stratum": "Riesgo intermedio (>3 cm SFJ, ≥5 cm)",
                    "regimen": (
                        "Fondaparinux 2,5 mg SC cada 24 h por 45 días (alt.: rivaroxabán 10 mg "
                        "VO/día × 45 d o HBPM profiláctica/intermedia)."
                    ),
                    "precautions": (
                        "Evitar fondaparinux si CrCl <30 mL/min; compresión elástica y "
                        "deambulación."
                    ),
                },
                {
                    "stratum": "Alto riesgo (≤3 cm SFJ o TVP)",
                    "regimen": "Anticoagulación terapéutica 3 meses (esquema de TVP).",
                    "precautions": "Valorar riesgo hemorrágico.",
                },
                {
                    "stratum": "Bajo riesgo (>3 cm SFJ, <5 cm)",
                    "regimen": (
                        "AINE tópico/oral (si no contraindicado), compresas tibias y medias de "
                        "compresión."
                    ),
                    "precautions": "Reevaluar si progresa longitud o proximidad a SFJ.",
                },
            ],
            "control_schedule": (
                "Reevaluación clínica a las 48–72 h (o antes si dolor/edema creciente); "
                "eco-Doppler de control a los 7–10 días en bajo riesgo o ante duda de progresión."
            ),
            "sources": [
                "ESVS 2021 Clinical Practice Guidelines on Venous Thrombosis (PMID 33334670)",
                "Sheth et al., CMAJ 2026;198:E1615-7 (PMID 43149036)",
            ],
            "review_date": "2026-12",
            "disclaimer": (
                "Ficha piloto generada con base en guías internacionales vigentes. Pendiente de "
                "validación clínica por la Dirección Médica; no sustituye el juicio clínico."
            ),
        },
    },
    {
        "id": "eap_cronica",
        "title": "Enfermedad Arterial Periférica Crónica (EAP)",
        "system": "Cardiovascular / arterial periférica",
        "scope": "Cirugía Vascular + Eco-Doppler",
        "branch_hint": "vascular",
        "cie10_prefixes": ["I70.2", "I73.9"],
        "cie11_prefixes": ["BD40", "BD41"],
        "keywords": [
            "enfermedad arterial periferica",
            "eap",
            "aterosclerosis de extremidades",
            "claudicacion intermitente",
            "isquemia cronica",
        ],
        "validation_status": "borrador_piloto_pendiente_validacion_clinica",
        "block_1_parameters": {
            "title": "1. Parámetros estructurados de la patología",
            "description": (
                "Clasificación funcional, territorio y factores de riesgo de EAP crónica."
            ),
            "fields": [
                {
                    "key": "fontaine",
                    "label": "Estadio Fontaine",
                    "type": "select",
                    "options": [
                        {
                            "value": "I",
                            "label": "I — Asintomático",
                        },
                        {
                            "value": "IIa",
                            "label": "IIa — Claudicación >200 m",
                        },
                        {
                            "value": "IIb",
                            "label": "IIb — Claudicación <200 m",
                        },
                        {
                            "value": "III",
                            "label": "III — Dolor en reposo",
                        },
                        {
                            "value": "IV",
                            "label": "IV — Úlcera / gangrena",
                        },
                    ],
                },
                {
                    "key": "rutherford",
                    "label": "Categoría Rutherford",
                    "type": "select",
                    "options": [
                        {
                            "value": "0",
                            "label": "0 — Asintomático",
                        },
                        {
                            "value": "1",
                            "label": "1 — Claudicación leve",
                        },
                        {
                            "value": "2",
                            "label": "2 — Claudicación moderada",
                        },
                        {
                            "value": "3",
                            "label": "3 — Claudicación severa",
                        },
                        {
                            "value": "4",
                            "label": "4 — Dolor isquémico reposo",
                        },
                        {
                            "value": "5",
                            "label": "5 — Pérdida tisular menor",
                        },
                        {
                            "value": "6",
                            "label": "6 — Pérdida tisular mayor",
                        },
                    ],
                },
                {
                    "key": "territorio",
                    "label": "Territorio predominante",
                    "type": "select",
                    "options": [
                        {
                            "value": "aortoiliaco",
                            "label": "Aortoilíaco",
                        },
                        {
                            "value": "femoropopliteo",
                            "label": "Femoropoplíteo",
                        },
                        {
                            "value": "infrapopliteo",
                            "label": "Infrapoplíteo",
                        },
                        {
                            "value": "multinivel",
                            "label": "Multinivel",
                        },
                    ],
                },
                {
                    "key": "itb",
                    "label": "Índice tobillo-brazo (ITB)",
                    "type": "number",
                    "unit": "ratio",
                    "min": 0,
                    "max": 2.5,
                    "step": 0.01,
                },
                {
                    "key": "factores_riesgo",
                    "label": "Factores predisponentes",
                    "type": "multiselect",
                    "options": [
                        {
                            "value": "tabaquismo",
                            "label": "Tabaquismo",
                        },
                        {
                            "value": "dm",
                            "label": "Diabetes mellitus",
                        },
                        {
                            "value": "hta",
                            "label": "Hipertensión",
                        },
                        {
                            "value": "dislipidemia",
                            "label": "Dislipidemia",
                        },
                        {
                            "value": "erc",
                            "label": "Enfermedad renal crónica",
                        },
                    ],
                },
            ],
        },
        "block_2_ultrasound": {
            "title": "2. Hallazgos ecográficos a buscar y clasificación de severidad",
            "checklist": [
                {
                    "key": "ondas_espectrales",
                    "label": "Morfología de onda (trifásica normal vs bifásica/monofásica)",
                },
                {
                    "key": "ratio_psv",
                    "label": "Medir PSV y ratio PSV (≥2,0 sugiere estenosis ≥50%)",
                },
                {
                    "key": "calcificacion_placas",
                    "label": "Evaluar longitud de lesión, oclusiones crónicas y calcificación",
                },
                {
                    "key": "vasos_salida",
                    "label": "Valorar run-off distal (tibial anterior, posterior, peronea)",
                },
            ],
            "severity_title": "Clasificación hemodinámica / clínica",
            "severity_levels": [
                {
                    "value": "leve",
                    "label": "Leve",
                    "criteria": "ITB 0,70–0,89; estenosis focal sin dolor en reposo.",
                },
                {
                    "value": "moderada",
                    "label": "Moderada",
                    "criteria": "ITB 0,40–0,69; claudicación limitante.",
                },
                {
                    "value": "severa_clti",
                    "label": "Severa / CLTI",
                    "criteria": (
                        "ITB <0,40 (o no compresible >1,40 + IDB bajo), dolor en reposo o úlcera."
                    ),
                },
            ],
        },
        "block_3_imaging": {
            "title": "3. Estudio de imagen sugerido de ser necesario",
            "first_line": (
                "ITB (o IDB si calcificación) + eco-Doppler arterial de miembros inferiores."
            ),
            "suggested_when_needed": [
                {
                    "study": "Angio-TC o Angio-RM arterial",
                    "indication": (
                        "Planificación anatómica previa a revascularización o enfermedad "
                        "multinivel."
                    ),
                },
                {
                    "study": "Arteriografía digital (DSA)",
                    "indication": (
                        "CLTI cuando se planea intervención endovascular o hallazgos no "
                        "concluyentes."
                    ),
                },
            ],
        },
        "block_4_therapy_control": {
            "title": "4. Pauta terapéutica y tiempo de control",
            "regimens": [
                {
                    "stratum": "Todos los estadios (TMO)",
                    "regimen": (
                        "Cese tabáquico, estatina alta intensidad, control PA/glucemia, ejercicio "
                        "supervisado y antiagregación (ej. clopidogrel o AAS; valorar rivaroxabán "
                        "2,5 mg c/12 h + AAS en alto riesgo)."
                    ),
                    "precautions": (
                        "Evaluar riesgo hemorrágico antes de terapia antitrombótica dual."
                    ),
                },
                {
                    "stratum": "CLTI / dolor reposo / úlcera",
                    "regimen": (
                        "Valoración preferente de revascularización (endovascular o bypass) + "
                        "cuidado local de herida."
                    ),
                    "precautions": "Controlar infección y descarga plantar.",
                },
            ],
            "control_schedule": (
                "Control clínico y factores de riesgo a los 3–6 meses en EAP estable; al mes, 3 m "
                "y 6 m post-revascularización con ITB/eco-Doppler de permeabilidad."
            ),
            "sources": [
                (
                    "ESC 2024 Guidelines for the Management of Peripheral Arterial and Aortic "
                    "Diseases"
                ),
                "Global Vascular Guidelines on CLTI (ESVS/SVS/WFVS)",
            ],
            "review_date": "2026-12",
            "disclaimer": (
                "Ficha piloto generada con base en guías internacionales vigentes. Pendiente de "
                "validación clínica por la Dirección Médica; no sustituye el juicio clínico."
            ),
        },
    },
    {
        "id": "pie_diabetico",
        "title": "Pie Diabético (Isquemia / Neuroisquemia / Angiosoma)",
        "system": "Cardiovascular / arterial periférica",
        "scope": "Cirugía Vascular + Eco-Doppler",
        "branch_hint": "vascular",
        "cie10_prefixes": ["E11.5", "E10.5", "E11.621", "E10.621"],
        "cie11_prefixes": ["BD40.1", "5A11"],
        "keywords": ["pie diabetico", "ulcera diabetica", "angiosoma", "isquemia diabetica"],
        "validation_status": "borrador_piloto_pendiente_validacion_clinica",
        "block_1_parameters": {
            "title": "1. Parámetros estructurados de la patología",
            "description": "Estratificación WIfI y angiosoma en pie diabético.",
            "fields": [
                {
                    "key": "wifi_herida",
                    "label": "WIfI — Herida (W)",
                    "type": "select",
                    "options": [
                        {
                            "value": "0",
                            "label": "0 — Sin úlcera ni gangrena",
                        },
                        {
                            "value": "1",
                            "label": "1 — Úlcera pequeña/superficial",
                        },
                        {
                            "value": "2",
                            "label": "2 — Úlcera profunda / gangrena limitada dedos",
                        },
                        {
                            "value": "3",
                            "label": "3 — Úlcera extensa / gangrena extensa",
                        },
                    ],
                },
                {
                    "key": "wifi_isquemia",
                    "label": "WIfI — Isquemia (I)",
                    "type": "select",
                    "options": [
                        {
                            "value": "0",
                            "label": "0 — ITB ≥0,80 / TP ≥60 mmHg",
                        },
                        {
                            "value": "1",
                            "label": "1 — ITB 0,60–0,79 / TP 40–59",
                        },
                        {
                            "value": "2",
                            "label": "2 — ITB 0,40–0,59 / TP 30–39",
                        },
                        {
                            "value": "3",
                            "label": "3 — ITB ≤0,39 / TP <30",
                        },
                    ],
                },
                {
                    "key": "wifi_infeccion",
                    "label": "WIfI — Infección (fI)",
                    "type": "select",
                    "options": [
                        {
                            "value": "0",
                            "label": "0 — Sin signos de infección",
                        },
                        {
                            "value": "1",
                            "label": "1 — Leve (local ≤2 cm)",
                        },
                        {
                            "value": "2",
                            "label": "2 — Moderada (>2 cm o profunda)",
                        },
                        {
                            "value": "3",
                            "label": "3 — Grave (SIRS / sepsis)",
                        },
                    ],
                },
                {
                    "key": "angiosoma",
                    "label": "Angiosoma comprometido",
                    "type": "select",
                    "options": [
                        {
                            "value": "tibial_anterior_pedia",
                            "label": "Tibial anterior / pedia",
                        },
                        {
                            "value": "tibial_posterior_plantar",
                            "label": "Tibial posterior / plantar",
                        },
                        {
                            "value": "peronea_calcaneo",
                            "label": "Peronea / calcáneo lateral",
                        },
                        {
                            "value": "mixto",
                            "label": "Mixto / múltiples",
                        },
                    ],
                },
                {
                    "key": "idb",
                    "label": "Índice dedo-brazo (IDB)",
                    "type": "number",
                    "unit": "ratio",
                    "min": 0,
                    "max": 1.8,
                    "step": 0.01,
                },
                {
                    "key": "neuropatia",
                    "label": "Neuropatía / deformidad",
                    "type": "select",
                    "options": [
                        {
                            "value": "si",
                            "label": "Presente",
                        },
                        {
                            "value": "no",
                            "label": "Ausente",
                        },
                        {
                            "value": "charcot",
                            "label": "Sospecha de pie de Charcot",
                        },
                    ],
                },
            ],
        },
        "block_2_ultrasound": {
            "title": "2. Hallazgos ecográficos a buscar y clasificación de severidad",
            "checklist": [
                {
                    "key": "monckeberg",
                    "label": "Calcificación medial (Mönckeberg) que falsea el ITB",
                },
                {
                    "key": "arco_plantar",
                    "label": "Permeabilidad tibial distal, arteria pedia y arco plantar",
                },
                {
                    "key": "colecciones",
                    "label": "Descartar colecciones o abscesos profundos en planos del pie",
                },
                {
                    "key": "mapeo_venoso",
                    "label": "Evaluar safena mayor si se prevé bypass distal",
                },
            ],
            "severity_title": "Riesgo estimado de amputación (WIfI)",
            "severity_levels": [
                {
                    "value": "bajo",
                    "label": "Muy bajo / bajo",
                    "criteria": "WIfI estadio 1–2; manejo conservador/local + descarga.",
                },
                {
                    "value": "moderado",
                    "label": "Moderado",
                    "criteria": "WIfI estadio 3; revascularización temprana si isquemia.",
                },
                {
                    "value": "alto",
                    "label": "Alto",
                    "criteria": "WIfI estadio 4; amenaza mayor de extremidad, acción urgente.",
                },
            ],
        },
        "block_3_imaging": {
            "title": "3. Estudio de imagen sugerido de ser necesario",
            "first_line": (
                "ITB/IDB + eco-Doppler arterial distal + radiografía simple de pie (2 "
                "proyecciones)."
            ),
            "suggested_when_needed": [
                {
                    "study": "RM de pie con contraste",
                    "indication": (
                        "Sospecha de osteomielitis o absceso profundo no visible en Rx/eco."
                    ),
                },
                {
                    "study": "Angio-TC / Arteriografía digital guiada por angiosoma",
                    "indication": (
                        "Ulceración isquémica que no cicatriza o WIfI I≥1 para planificar "
                        "revascularización."
                    ),
                },
            ],
        },
        "block_4_therapy_control": {
            "title": "4. Pauta terapéutica y tiempo de control",
            "regimens": [
                {
                    "stratum": "Equipo multidisciplinario (base)",
                    "regimen": (
                        "Control glucémico, descarga plantar, desbridamiento, antibioterapia "
                        "dirigida si infección, estatina y antiagregación."
                    ),
                    "precautions": "Cultivo de tejido profundo (evitar hisopado superficial).",
                },
                {
                    "stratum": "Componente isquémico (I≥2 o úlcera estancada)",
                    "regimen": (
                        "Revascularización precoz dirigida al angiosoma cuando sea factible."
                    ),
                    "precautions": (
                        "Drenar infección grave antes o junto con revascularización."
                    ),
                },
            ],
            "control_schedule": (
                "Reevaluación clínica y de herida cada 48–72 h si infección; cada 2–4 semanas "
                "hasta cicatrización y control vascular trimestral en pacientes con WIfI ≥2."
            ),
            "sources": (
                ["IWGDF / ESVS / SVS Intersocietal Guidelines on PAD in Diabetes (2023–2024)"]
            ),
            "review_date": "2026-12",
            "disclaimer": (
                "Ficha piloto generada con base en guías internacionales vigentes. Pendiente de "
                "validación clínica por la Dirección Médica; no sustituye el juicio clínico."
            ),
        },
    },
    {
        "id": "obstruccion_arterial_aguda",
        "title": "Obstrucción Arterial Aguda (Isquemia Aguda de Miembro)",
        "system": "Cardiovascular / arterial periférica",
        "scope": "Cirugía Vascular + Eco-Doppler",
        "branch_hint": "vascular",
        "cie10_prefixes": ["I74"],
        "cie11_prefixes": ["BD42"],
        "keywords": [
            "obstruccion arterial aguda",
            "isquemia aguda de miembro",
            "embolia arterial",
            "trombosis arterial aguda",
        ],
        "validation_status": "borrador_piloto_pendiente_validacion_clinica",
        "block_1_parameters": {
            "title": "1. Parámetros estructurados de la patología",
            "description": "Clasificación urgente de Rutherford ALI y etiología probable.",
            "fields": [
                {
                    "key": "rutherford_ali",
                    "label": "Rutherford ALI",
                    "type": "select",
                    "options": [
                        {
                            "value": "I",
                            "label": "I — Viable",
                        },
                        {
                            "value": "IIa",
                            "label": "IIa — Amenazada marginalmente",
                        },
                        {
                            "value": "IIb",
                            "label": "IIb — Amenazada inmediatamente",
                        },
                        {
                            "value": "III",
                            "label": "III — Irreversible",
                        },
                    ],
                },
                {
                    "key": "etiologia",
                    "label": "Etiología sospechada",
                    "type": "select",
                    "options": [
                        {
                            "value": "embolica",
                            "label": "Embólica (ej. FA / cardioembólica)",
                        },
                        {
                            "value": "trombotica_nativa",
                            "label": "Trombótica sobre placa",
                        },
                        {
                            "value": "trombosis_injerto",
                            "label": "Trombosis de bypass / stent",
                        },
                        {
                            "value": "traumatica_diseccion",
                            "label": "Trauma / disección",
                        },
                    ],
                },
                {
                    "key": "tiempo_evolucion_h",
                    "label": "Tiempo de evolución (horas)",
                    "type": "number",
                    "unit": "h",
                    "min": 0.5,
                    "max": 336,
                    "step": 0.5,
                },
                {
                    "key": "territorio",
                    "label": "Territorio / nivel",
                    "type": "select",
                    "options": [
                        {
                            "value": "aortoiliaco",
                            "label": "Aortoilíaco",
                        },
                        {
                            "value": "femoropopliteo",
                            "label": "Femoropoplíteo",
                        },
                        {
                            "value": "infrapopliteo",
                            "label": "Infrapoplíteo",
                        },
                        {
                            "value": "miembro_superior",
                            "label": "Miembro superior",
                        },
                    ],
                },
            ],
        },
        "block_2_ultrasound": {
            "title": "2. Hallazgos ecográficos a buscar y clasificación de severidad",
            "checklist": [
                {
                    "key": "ausencia_doppler",
                    "label": (
                        "Ausencia de señal Doppler arterial y venosa distal (Rutherford III)"
                    ),
                },
                {
                    "key": "stop_intraluminal",
                    "label": "Nivel del stop / trombo o émbolo ecogénico intraluminal",
                },
                {
                    "key": "colateralidad",
                    "label": (
                        "Evaluar circulación colateral (escasas en embolia vs desarrolladas en "
                        "trombosis)"
                    ),
                },
                {
                    "key": "edema_muscular",
                    "label": "Valorar rigidez muscular / sospecha de síndrome compartimental",
                },
            ],
            "severity_title": "Urgencia según Rutherford ALI",
            "severity_levels": [
                {
                    "value": "I_viable",
                    "label": "Clase I (viable)",
                    "criteria": (
                        "Doppler arterial y venoso audible, sin déficit motor/sensitivo."
                    ),
                },
                {
                    "value": "IIa_marginal",
                    "label": "Clase IIa (marginal)",
                    "criteria": (
                        "Doppler arterial inaudible, venoso presente, pérdida sensitiva mínima en "
                        "dedos."
                    ),
                },
                {
                    "value": "IIb_inmediata",
                    "label": "Clase IIb (amenaza inmediata)",
                    "criteria": (
                        "Dolor en reposo + déficit motor leve/moderado; no retrasar "
                        "revascularización."
                    ),
                },
                {
                    "value": "III_irreversible",
                    "label": "Clase III (irreversible)",
                    "criteria": "Parálisis, anestesia, Doppler arterial y venoso ausentes.",
                },
            ],
        },
        "block_3_imaging": {
            "title": "3. Estudio de imagen sugerido de ser necesario",
            "first_line": (
                "Evaluación clínica + Doppler portátil / eco-Doppler de cama (no retrasar "
                "quirófano)."
            ),
            "suggested_when_needed": [
                {
                    "study": "Angio-TC arterial urgente",
                    "indication": (
                        "Solo en clases I y IIa estables para planificar abordaje sin demorar IIb."
                    ),
                },
                {
                    "study": "Arteriografía intraoperatoria / de rescate",
                    "indication": (
                        "Clase IIb directa a quirófano o sospecha de trombosis de injerto/stent."
                    ),
                },
            ],
        },
        "block_4_therapy_control": {
            "title": "4. Pauta terapéutica y tiempo de control",
            "regimens": [
                {
                    "stratum": "Medidas inmediatas",
                    "regimen": (
                        "Heparina no fraccionada IV inmediata (salvo contraindicación), "
                        "analgesia, protección térmica neutra e hidratación."
                    ),
                    "precautions": "Vigilar hiperpotasemia/mioglobinuria por reperfusión.",
                },
                {
                    "stratum": "Por clase Rutherford",
                    "regimen": (
                        "IIb: embolectomía/trombectomía o revascularización inmediata + "
                        "considerar fasciotomía. I–IIa: trombólisis dirigida o revascularización "
                        "preferente. III: valorar amputación primaria."
                    ),
                    "precautions": (
                        "No retrasar reperfusión en IIb por estudios no imprescindibles."
                    ),
                },
            ],
            "control_schedule": (
                "Vigilancia neurovascular y compartimental horaria las primeras 24–48 h "
                "post-reperfusión; eco-Doppler de permeabilidad a los 30 días y estudio de fuente "
                "cardioembólica."
            ),
            "sources": (
                ["ESVS 2020 Clinical Practice Guidelines on the Management of Acute Limb Ischaemia"]
            ),
            "review_date": "2026-12",
            "disclaimer": (
                "Ficha piloto generada con base en guías internacionales vigentes. Pendiente de "
                "validación clínica por la Dirección Médica; no sustituye el juicio clínico."
            ),
        },
    },
    {
        "id": "traumatismo_vascular",
        "title": "Traumatismo Vascular (Miembros y Área Cardíaca)",
        "system": "Cardiovascular / arterial periférica",
        "scope": "Cirugía Cardiovascular + Eco/Angio-TC",
        "branch_hint": "vascular",
        "cie10_prefixes": ["S75", "S85", "S45", "S55", "S65", "S26", "S25", "S35"],
        "cie11_prefixes": ["NB30", "NB50", "NC75", "NC95"],
        "keywords": [
            "traumatismo vascular",
            "trauma vascular",
            "herida vascular",
            "trauma cardiaco",
            "lesion arterial traumatica",
        ],
        "validation_status": "borrador_piloto_pendiente_validacion_clinica",
        "block_1_parameters": {
            "title": "1. Parámetros estructurados de la patología",
            "description": "Localización, mecanismo y signos duros/blandos en trauma vascular.",
            "fields": [
                {
                    "key": "localizacion",
                    "label": "Región anatómica",
                    "type": "select",
                    "options": [
                        {
                            "value": "miembro_inferior",
                            "label": "Miembro inferior",
                        },
                        {
                            "value": "miembro_superior",
                            "label": "Miembro superior",
                        },
                        {
                            "value": "area_cardiaca_torax",
                            "label": "Área cardíaca / mediastino / tórax",
                        },
                        {
                            "value": "cervical_abdomen",
                            "label": "Cervical / abdominal",
                        },
                    ],
                },
                {
                    "key": "mecanismo",
                    "label": "Mecanismo lesional",
                    "type": "select",
                    "options": [
                        {
                            "value": "penetrante_arma_blanca",
                            "label": "Penetrante (arma blanca)",
                        },
                        {
                            "value": "penetrante_proyectil",
                            "label": "Penetrante (proyectil / AF)",
                        },
                        {
                            "value": "cerrado",
                            "label": "Trauma cerrado / fractura",
                        },
                        {
                            "value": "iatrogenico",
                            "label": "Iatrogénico (punción / catéter)",
                        },
                    ],
                },
                {
                    "key": "signos_clinicos",
                    "label": "Signos presentes",
                    "type": "multiselect",
                    "options": [
                        {
                            "value": "hemorragia_activa",
                            "label": "Duro: hemorragia pulsátil activa",
                        },
                        {
                            "value": "hematoma_expansivo",
                            "label": "Duro: hematoma expansivo",
                        },
                        {
                            "value": "soplo_fremito",
                            "label": "Duro: soplo / frémito palpable",
                        },
                        {
                            "value": "ausencia_pulsos",
                            "label": "Duro: déficit pulso / isquemia distal",
                        },
                        {
                            "value": "taponamiento",
                            "label": "Duro: signos de taponamiento cardíaco",
                        },
                        {
                            "value": "blando_proximidad",
                            "label": "Blando: trayecto próximo / hematoma estable",
                        },
                    ],
                },
                {
                    "key": "iei",
                    "label": "Índice de extremidad lesionada (IEI)",
                    "type": "number",
                    "unit": "ratio",
                    "min": 0,
                    "max": 2,
                    "step": 0.01,
                },
            ],
        },
        "block_2_ultrasound": {
            "title": "2. Hallazgos ecográficos a buscar y clasificación de severidad",
            "checklist": [
                {
                    "key": "efast_pericardio",
                    "label": "eFAST pericárdico / pleural (derrame, taponamiento, colapso VD)",
                },
                {
                    "key": "yin_yang",
                    "label": "Flujo en remolino (yin-yang) sugestivo de pseudoaneurisma",
                },
                {
                    "key": "flap_intimal",
                    "label": "Flap intimal, trombo mural o interrupción arterial",
                },
                {
                    "key": "fav_traumatica",
                    "label": "Turbulencia/flujo arterializado venoso (FAV traumática)",
                },
            ],
            "severity_title": "Prioridad quirúrgica",
            "severity_levels": [
                {
                    "value": "estables_signos_blandos",
                    "label": "Estable con signos blandos / IEI <0,9",
                    "criteria": "Permite angio-TC dirigida para caracterizar lesión oculta.",
                },
                {
                    "value": "signos_duros_miembro",
                    "label": "Signos duros de miembro",
                    "criteria": (
                        "Exploración/control vascular urgente; evitar demoras innecesarias."
                    ),
                },
                {
                    "value": "inestable_cardiaco",
                    "label": "Inestable / sospecha trauma cardíaco",
                    "criteria": (
                        "Quirófano directo inmediato (control de daños / esternotomía-toracotomía)."
                    ),
                },
            ],
        },
        "block_3_imaging": {
            "title": "3. Estudio de imagen sugerido de ser necesario",
            "first_line": (
                "Evaluación primaria ATLS + eFAST inmediato (especialmente en área cardíaca/tórax)."
            ),
            "suggested_when_needed": [
                {
                    "study": "Angio-TC urgente",
                    "indication": (
                        "Paciente hemodinámicamente estable con signos blandos, IEI <0,9 o trauma "
                        "cerrado complejo."
                    ),
                },
                {
                    "study": (
                        "Arteriografía / ventana pericárdica / ecocardiograma transesofágico"
                    ),
                    "indication": (
                        "Lesión subclavia/aórtica dudosa o derrame pericárdico indeterminado."
                    ),
                },
            ],
        },
        "block_4_therapy_control": {
            "title": "4. Pauta terapéutica y tiempo de control",
            "regimens": [
                {
                    "stratum": "Hemorragia activa / inestabilidad",
                    "regimen": (
                        "Control de hemorragia (presión directa/torniquete en miembros), "
                        "reanimación de control de daños y cirugía inmediata (shunt temporal o "
                        "reparación)."
                    ),
                    "precautions": (
                        "Descartar lesión venosa y nerviosa asociada; fasciotomía si isquemia "
                        ">4–6 h."
                    ),
                },
                {
                    "stratum": "Lesión intimal mínima / estable",
                    "regimen": (
                        "Observación estrecha + antiagregación o reparación endovascular (stent "
                        "recubierto) según territorio."
                    ),
                    "precautions": (
                        "Evitar reparación tardía sin vigilancia de pseudoaneurisma."
                    ),
                },
            ],
            "control_schedule": (
                "Vigilancia estrecha de pulsos/eFAST seriados las primeras 24–48 h; eco-Doppler "
                "de permeabilidad a los 30 días (y 3–6 m si prótesis/stent)."
            ),
            "sources": [
                (
                    "ESVS / WSES Trauma Vascular Guidelines & Western Trauma Association (WTA) "
                    "Algorithms"
                ),
            ],
            "review_date": "2026-12",
            "disclaimer": (
                "Ficha piloto generada con base en guías internacionales vigentes. Pendiente de "
                "validación clínica por la Dirección Médica; no sustituye el juicio clínico."
            ),
        },
    },
    {
        "id": "acceso_vascular_renal",
        "title": "Acceso Vascular Difícil en Paciente Renal (Hemodiálisis)",
        "system": "Acceso vascular / renal",
        "scope": "Cirugía Vascular + Mapeo Eco-Doppler",
        "branch_hint": "vascular",
        "cie10_prefixes": ["N18.6", "Z99.2", "T82.4"],
        "cie11_prefixes": ["GB61.4", "GB61.5"],
        "keywords": [
            "acceso vascular dificil",
            "acceso vascular renal",
            "mapeo acceso vascular",
            "fistula hemodialisis",
            "agotamiento vascular renal",
        ],
        "validation_status": "borrador_piloto_pendiente_validacion_clinica",
        "block_1_parameters": {
            "title": "1. Parámetros estructurados de la patología",
            "description": "Mapeo preoperatorio y planificación ESKD Life-Plan.",
            "fields": [
                {
                    "key": "situacion",
                    "label": "Situación clínica del acceso",
                    "type": "select",
                    "options": [
                        {
                            "value": "creacion_inicial",
                            "label": "Creación inicial difícil",
                        },
                        {
                            "value": "fallo_previo",
                            "label": "Fallo / agotamiento de accesos previos",
                        },
                        {
                            "value": "estenosis_central",
                            "label": "Sospecha de estenosis venosa central",
                        },
                    ],
                },
                {
                    "key": "diametro_arterial_mm",
                    "label": "Diámetro arterial (mm)",
                    "type": "number",
                    "unit": "mm",
                    "min": 0.5,
                    "max": 12,
                    "step": 0.1,
                },
                {
                    "key": "diametro_venoso_mm",
                    "label": "Diámetro venoso con torniquete (mm)",
                    "type": "number",
                    "unit": "mm",
                    "min": 0.5,
                    "max": 15,
                    "step": 0.1,
                },
                {
                    "key": "cateteres_previos",
                    "label": "Catéteres centrales previos",
                    "type": "multiselect",
                    "options": [
                        {
                            "value": "yugular_der",
                            "label": "Yugular derecho",
                        },
                        {
                            "value": "yugular_izq",
                            "label": "Yugular izquierdo",
                        },
                        {
                            "value": "subclavio",
                            "label": "Subclavio (alto riesgo estenosis)",
                        },
                        {
                            "value": "femoral",
                            "label": "Femoral",
                        },
                    ],
                },
                {
                    "key": "lateralidad",
                    "label": "Extremidad evaluada",
                    "type": "select",
                    "options": [
                        {
                            "value": "izq_no_dom",
                            "label": "Izquierda (no dominante)",
                        },
                        {
                            "value": "der",
                            "label": "Derecha",
                        },
                    ],
                },
            ],
        },
        "block_2_ultrasound": {
            "title": "2. Hallazgos ecográficos a buscar y clasificación de severidad",
            "checklist": [
                {
                    "key": "calibre_arterial",
                    "label": (
                        "Diámetro arterial radial/braquial ≥2,0 mm y ausencia de calcificación "
                        "severa"
                    ),
                },
                {
                    "key": "calibre_venoso",
                    "label": (
                        "Diámetro venoso ≥2,5 mm (FAV) / ≥4,0 mm (injerto) y distensibilidad"
                    ),
                },
                {
                    "key": "continuidad_central",
                    "label": (
                        "Permeabilidad y fasicidad en subclavia/yugular (sin estenosis central)"
                    ),
                },
                {
                    "key": "profundidad_venosa",
                    "label": "Medir profundidad (<6 mm ideal para punción)",
                },
            ],
            "severity_title": "Factibilidad anatómica",
            "severity_levels": [
                {
                    "value": "favorable_autologa",
                    "label": "Favorable para FAV autóloga",
                    "criteria": "Arteria ≥2,0 mm, vena ≥2,5 mm continua sin estenosis central.",
                },
                {
                    "value": "limite_requiere_transposicion",
                    "label": "Limítrofe / alternativa compleja",
                    "criteria": (
                        "Venas profundas o cefálica agotada; valorar basílica transpuesta o "
                        "injerto."
                    ),
                },
                {
                    "value": "exhausto_central",
                    "label": "Agotamiento / estenosis central",
                    "criteria": (
                        "Múltiples catéteres previos o colateralidad cervical/torácica."
                    ),
                },
            ],
        },
        "block_3_imaging": {
            "title": "3. Estudio de imagen sugerido de ser necesario",
            "first_line": (
                "Mapeo eco-Doppler arterial y venoso bilateral de miembros superiores."
            ),
            "suggested_when_needed": [
                {
                    "study": "Venografía por TC/RM o flebografía central",
                    "indication": (
                        "Antecedente de catéter subclavio/múltiples CVC, edema de miembro o "
                        "pérdida de fasicidad."
                    ),
                },
                {
                    "study": "Arteriografía selectiva",
                    "indication": (
                        "Déficit de flujo arterial proximal o calcificación grave no caracterizada."
                    ),
                },
            ],
        },
        "block_4_therapy_control": {
            "title": "4. Pauta terapéutica y tiempo de control",
            "regimens": [
                {
                    "stratum": "Planificación ESKD Life-Plan",
                    "regimen": (
                        "Priorizar FAV autóloga distal→proximal (radiocefálica → braquiocefálica "
                        "→ transposición basílica); prótesis/injerto o catéter tunelizado como "
                        "alternativas."
                    ),
                    "precautions": (
                        "Preservar venas del brazo no dominante (evitar punciones y catéter "
                        "subclavio)."
                    ),
                },
                {
                    "stratum": "Criterios de maduración (regla de los 6)",
                    "regimen": (
                        "Qa ≥600 mL/min, diámetro ≥6 mm y profundidad ≤6 mm hacia las 6 semanas."
                    ),
                    "precautions": (
                        "Considerar intervención de maduración asistida si no progresa."
                    ),
                },
            ],
            "control_schedule": (
                "Revisión de herida y frémito a los 7–14 días; eco-Doppler de maduración a las "
                "4–6 semanas antes de autorizar primera punción."
            ),
            "sources": [
                "KDOQI 2019 Clinical Practice Guideline for Vascular Access",
                "ESVS 2018 Clinical Practice Guidelines on Vascular Access",
            ],
            "review_date": "2026-12",
            "disclaimer": (
                "Ficha piloto generada con base en guías internacionales vigentes. Pendiente de "
                "validación clínica por la Dirección Médica; no sustituye el juicio clínico."
            ),
        },
    },
    {
        "id": "fistula_av_aneurismatica",
        "title": "Fístula Arteriovenosa (FAV) Aneurismática",
        "system": "Acceso vascular / renal",
        "scope": "Cirugía Vascular + Eco-Doppler",
        "branch_hint": "vascular",
        "cie10_prefixes": ["I77.0", "T82.5", "I72.1", "I72.4"],
        "cie11_prefixes": ["BD54", "BD50"],
        "keywords": [
            "fistula aneurismatica",
            "fav aneurismatica",
            "aneurisma de fistula",
            "pseudoaneurisma fav",
        ],
        "validation_status": "borrador_piloto_pendiente_validacion_clinica",
        "block_1_parameters": {
            "title": "1. Parámetros estructurados de la patología",
            "description": (
                "Caracterización anatómica, riesgo cutáneo y alto gasto en FAV aneurismática."
            ),
            "fields": [
                {
                    "key": "tipo",
                    "label": "Tipo de dilatación",
                    "type": "select",
                    "options": [
                        {
                            "value": "aneurisma_verdadero",
                            "label": "Aneurisma venoso verdadero",
                        },
                        {
                            "value": "pseudoaneurisma",
                            "label": "Pseudoaneurisma (post-punción)",
                        },
                        {
                            "value": "mixto",
                            "label": "Mixto",
                        },
                    ],
                },
                {
                    "key": "diametro_mm",
                    "label": "Diámetro máximo (mm)",
                    "type": "number",
                    "unit": "mm",
                    "min": 6,
                    "max": 120,
                    "step": 1,
                },
                {
                    "key": "piel_suprayacente",
                    "label": "Estado de la piel suprayacente",
                    "type": "select",
                    "options": [
                        {
                            "value": "integra",
                            "label": "Íntegra y gruesa",
                        },
                        {
                            "value": "adelgazada_brillante",
                            "label": "Adelgazada / brillante / equimosis",
                        },
                        {
                            "value": "ulcerada_escara",
                            "label": "Úlcera, escara o sangrado previo (alarma)",
                        },
                    ],
                },
                {
                    "key": "flujo_qa_ml_min",
                    "label": "Flujo del acceso Qa (mL/min)",
                    "type": "number",
                    "unit": "mL/min",
                    "min": 100,
                    "max": 6000,
                    "step": 50,
                },
                {
                    "key": "complicaciones",
                    "label": "Hallazgos asociados",
                    "type": "multiselect",
                    "options": [
                        {
                            "value": "estenosis_salida",
                            "label": "Estenosis de salida / central",
                        },
                        {
                            "value": "trombo_mural",
                            "label": "Trombo mural",
                        },
                        {
                            "value": "robo_isquemico",
                            "label": "Síndrome de robo isquémico",
                        },
                        {
                            "value": "alto_gasto_ic",
                            "label": "Alto gasto / sobrecarga cardíaca",
                        },
                    ],
                },
            ],
        },
        "block_2_ultrasound": {
            "title": "2. Hallazgos ecográficos a buscar y clasificación de severidad",
            "checklist": [
                {
                    "key": "diametro_18mm",
                    "label": (
                        "Medir diámetro transverso (aneurisma FAV si ≥18 mm o ≥3× segmento normal)"
                    ),
                },
                {
                    "key": "cuello_yin_yang",
                    "label": "Identificar cuello y flujo yin-yang (pseudoaneurisma)",
                },
                {
                    "key": "estenosis_flujo_salida",
                    "label": "Evaluar estenosis de arco cefálico/salida venosa",
                },
                {
                    "key": "medir_qa",
                    "label": (
                        "Calcular volumen de flujo Qa en arteria braquial (>1500–2000 mL/min = "
                        "alto gasto)"
                    ),
                },
            ],
            "severity_title": "Riesgo de rotura / complicación",
            "severity_levels": [
                {
                    "value": "estable",
                    "label": "Estable / bajo riesgo",
                    "criteria": "Piel íntegra, sin úlcera ni crecimiento rápido, Qa adecuado.",
                },
                {
                    "value": "riesgo_moderado",
                    "label": "Riesgo moderado / programable",
                    "criteria": (
                        "Crecimiento progresivo, piel adelgazada, trombo mural o estenosis de "
                        "salida."
                    ),
                },
                {
                    "value": "alto_riesgo_urgente",
                    "label": "Alarma de rotura / urgente",
                    "criteria": (
                        "Úlcera, escara necrótica, sangrado centinela, infección o "
                        "pseudoaneurisma expansivo."
                    ),
                },
            ],
        },
        "block_3_imaging": {
            "title": "3. Estudio de imagen sugerido de ser necesario",
            "first_line": (
                "Eco-Doppler del acceso vascular completo (anastomosis, saco, salida y Qa)."
            ),
            "suggested_when_needed": [
                {
                    "study": "Fistulografía diagnóstica/terapéutica",
                    "indication": (
                        "Sospecha de estenosis de salida o arco venoso central causante de "
                        "hipertensión del saco."
                    ),
                },
                {
                    "study": "Angio-TC de venas centrales / ecocardiograma",
                    "indication": (
                        "Evaluar obstrucción torácica central o repercusión por alto gasto (Qa "
                        ">2000 mL/min)."
                    ),
                },
            ],
        },
        "block_4_therapy_control": {
            "title": "4. Pauta terapéutica y tiempo de control",
            "regimens": [
                {
                    "stratum": "Estable con piel íntegra",
                    "regimen": (
                        "Vigilancia, evitar puncionar sobre el saco aneurismático (rotar sitios) "
                        "y tratar estenosis de salida."
                    ),
                    "precautions": (
                        "Educar al paciente sobre compresión directa de emergencia si sangrado."
                    ),
                },
                {
                    "stratum": "Crecimiento, piel fina o alto gasto",
                    "regimen": (
                        "Remodelado quirúrgico / aneurismorrafia, reducción de flujo o ligadura "
                        "si daño severo."
                    ),
                    "precautions": (
                        "Si úlcera/sangrado centinela: reparación urgente / control de hemorragia."
                    ),
                },
            ],
            "control_schedule": (
                "Revisión inmediata si úlcera/sangrado; eco-Doppler de control cada 3–6 meses en "
                "FAV estable y a los 14–30 días tras aneurismorrafia o plastia."
            ),
            "sources": [
                "ESVS 2018 Clinical Practice Guidelines on Vascular Access",
                "KDOQI 2019 Vascular Access Guideline",
            ],
            "review_date": "2026-12",
            "disclaimer": (
                "Ficha piloto generada con base en guías internacionales vigentes. Pendiente de "
                "validación clínica por la Dirección Médica; no sustituye el juicio clínico."
            ),
        },
    },
    {
        "id": "estenosis_aortica",
        "title": "Estenosis Valvular Aórtica",
        "system": "Cardiovascular / valvular",
        "scope": "Cirugía Cardiovascular + Ecocardiografía",
        "branch_hint": "cardiac",
        "cie10_prefixes": ["I35.0", "I35.2"],
        "cie11_prefixes": ["BB60"],
        "keywords": ["estenosis aortica", "estenosis valvular aortica", "aortic stenosis"],
        "validation_status": "borrador_piloto_pendiente_validacion_clinica",
        "block_1_parameters": {
            "title": "1. Parámetros estructurados de la patología",
            "description": (
                "Cuantificación hemodinámica ecocardiográfica (sin texto libre PHI)."
            ),
            "fields": [
                {
                    "key": "vmax_m_s",
                    "label": "Velocidad pico Vmáx (m/s)",
                    "type": "number",
                    "unit": "m/s",
                    "min": 1,
                    "max": 8,
                    "step": 0.1,
                },
                {
                    "key": "gradiente_medio_mmhg",
                    "label": "Gradiente medio (mmHg)",
                    "type": "number",
                    "unit": "mmHg",
                    "min": 1,
                    "max": 150,
                    "step": 1,
                },
                {
                    "key": "ava_cm2",
                    "label": "Área valvular aórtica AVA (cm²)",
                    "type": "number",
                    "unit": "cm²",
                    "min": 0.2,
                    "max": 4,
                    "step": 0.05,
                },
                {
                    "key": "sintomas",
                    "label": "Síntomas cardinales",
                    "type": "multiselect",
                    "options": [
                        {
                            "value": "asintomatico",
                            "label": "Asintomático",
                        },
                        {
                            "value": "disnea",
                            "label": "Disnea / IC",
                        },
                        {
                            "value": "angina",
                            "label": "Angina",
                        },
                        {
                            "value": "sincope",
                            "label": "Síncope / presíncope",
                        },
                    ],
                },
            ],
        },
        "block_2_ultrasound": {
            "title": "2. Hallazgos ecográficos a buscar y clasificación de severidad",
            "checklist": [
                {
                    "key": "morfologia_valvula",
                    "label": "Tricúspide vs bicúspide y grado de calcificación",
                },
                {
                    "key": "vmax_grad_ava",
                    "label": "Medir Vmáx, gradiente medio y AVA (ecuación de continuidad)",
                },
                {
                    "key": "fevi_hvi",
                    "label": (
                        "Evaluar FEVI, hipertrofia VI, volumen sistólico indexado (SVi) y raíz "
                        "aórtica"
                    ),
                },
                {
                    "key": "otras_valvulopatias",
                    "label": (
                        "Descartar valvulopatía mitral/tricuspídea e hipertensión pulmonar"
                    ),
                },
            ],
            "severity_title": "Clasificación ecocardiográfica de severidad",
            "severity_levels": [
                {
                    "value": "leve",
                    "label": "Leve",
                    "criteria": "Vmáx 2,6–2,9 m/s, gradiente medio <20 mmHg, AVA >1,5 cm².",
                },
                {
                    "value": "moderada",
                    "label": "Moderada",
                    "criteria": (
                        "Vmáx 3,0–3,9 m/s, gradiente medio 20–39 mmHg, AVA 1,0–1,5 cm²."
                    ),
                },
                {
                    "value": "severa",
                    "label": "Severa",
                    "criteria": (
                        "Vmáx ≥4,0 m/s, gradiente medio ≥40 mmHg o AVA ≤1,0 cm² (valorar bajo "
                        "flujo-bajo gradiente)."
                    ),
                },
            ],
        },
        "block_3_imaging": {
            "title": "3. Estudio de imagen sugerido de ser necesario",
            "first_line": "Ecocardiograma transtorácico Doppler completo.",
            "suggested_when_needed": [
                {
                    "study": "Eco-estrés con dobutamina (baja dosis)",
                    "indication": "Bajo flujo / bajo gradiente con FEVI reducida (<50%).",
                },
                {
                    "study": "TC cardíaco sin contraste (score de calcio valvular)",
                    "indication": "Discordancia AVA vs gradiente con FEVI preservada.",
                },
                {
                    "study": "Angio-TC cardíaco + aortoilíaco",
                    "indication": (
                        "Planificación anatómica de TAVI o evaluación de aorta ascendente."
                    ),
                },
            ],
        },
        "block_4_therapy_control": {
            "title": "4. Pauta terapéutica y tiempo de control",
            "regimens": [
                {
                    "stratum": "Severa sintomática o FEVI <50%",
                    "regimen": (
                        "Evaluación por Heart Team para intervención valvular (SAVR o TAVI según "
                        "edad, anatomía y EuroSCORE II)."
                    ),
                    "precautions": "Evitar vasodilatadores agresivos en estenosis severa.",
                },
                {
                    "stratum": "Leve / moderada / severa asintomática",
                    "regimen": (
                        "Control estricto de factores cardiovasculares y seguimiento "
                        "ecocardiográfico seriado."
                    ),
                    "precautions": "Educar sobre síntomas de alarma (disnea, angina, síncope).",
                },
            ],
            "control_schedule": (
                "Ecocardiograma cada 6–12 meses en estenosis severa asintomática, cada 1–2 años "
                "en moderada y cada 3–5 años en leve."
            ),
            "sources": [
                "ESC/EACTS 2021 Guidelines for the Management of Valvular Heart Disease",
                "AHA/ACC 2020 Guideline for Valvular Heart Disease",
            ],
            "review_date": "2026-12",
            "disclaimer": (
                "Ficha piloto generada con base en guías internacionales vigentes. Pendiente de "
                "validación clínica por la Dirección Médica; no sustituye el juicio clínico."
            ),
        },
    },
)

_PROTOCOLS_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in PATHOLOGY_PROTOCOLS}


def _summary_item(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": p["id"],
        "title": p["title"],
        "system": p["system"],
        "scope": p["scope"],
        "branch_hint": p["branch_hint"],
        "cie10_prefixes": list(p["cie10_prefixes"]),
        "cie11_prefixes": list(p["cie11_prefixes"]),
        "validation_status": p["validation_status"],
    }


def list_protocols_summary(*, include_full: bool = False) -> dict[str, Any]:
    systems: dict[str, list[dict[str, Any]]] = {}
    items: list[dict[str, Any]] = []
    for p in PATHOLOGY_PROTOCOLS:
        s = _summary_item(p)
        items.append(s)
        systems.setdefault(p["system"], []).append(s)
    out: dict[str, Any] = {
        "catalog_version": PROTOCOLS_CATALOG_VERSION,
        "count": len(items),
        "systems": systems,
        "available": items,
    }
    if include_full:
        out["protocols"] = [deepcopy(p) for p in PATHOLOGY_PROTOCOLS]
    return out


def get_protocol_by_id(protocol_id: str | None) -> dict[str, Any] | None:
    if not protocol_id:
        return None
    hit = _PROTOCOLS_BY_ID.get(str(protocol_id).strip().lower())
    return deepcopy(hit) if hit else None


def match_protocol(
    *,
    code: str | None = None,
    label: str | None = None,
    protocol_id: str | None = None,
) -> dict[str, Any] | None:
    """Empareja una ficha por protocol_id, prefijo CIE-10/CIE-11 más específico o palabra clave."""
    if protocol_id:
        direct = get_protocol_by_id(protocol_id)
        if direct is not None:
            return direct

    ncode = _norm_code(code)
    if ncode:
        best_p: dict[str, Any] | None = None
        best_len = 0
        for p in PATHOLOGY_PROTOCOLS:
            for pref in (*p["cie10_prefixes"], *p["cie11_prefixes"]):
                npref = _norm_code(pref)
                if npref and ncode.startswith(npref) and len(npref) > best_len:
                    best_len = len(npref)
                    best_p = p
        if best_p is not None:
            return deepcopy(best_p)

    nlabel = _norm_text(label)
    if nlabel:
        best_kw_p: dict[str, Any] | None = None
        best_kw_len = 0
        for p in PATHOLOGY_PROTOCOLS:
            for kw in p["keywords"]:
                nkw = _norm_text(kw)
                if not nkw:
                    continue
                if len(nkw) <= 4:
                    matched = re.search(rf"\b{re.escape(nkw)}\b", nlabel) is not None
                else:
                    matched = nkw in nlabel
                if matched and len(nkw) > best_kw_len:
                    best_kw_len = len(nkw)
                    best_kw_p = p
        if best_kw_p is not None:
            return deepcopy(best_kw_p)

    return None


def sanitize_protocol_payload(raw_proto: Any) -> dict[str, Any] | None:
    """Valida y sanea _pathology_protocol antes de persistir en extra_protocol_data JSONB."""
    if not isinstance(raw_proto, dict):
        return None
    pid = str(raw_proto.get("protocol_id") or "").strip().lower()
    if pid not in _PROTOCOLS_BY_ID:
        return None
    proto_def = _PROTOCOLS_BY_ID[pid]
    allowed_fields = {f["key"]: f for f in proto_def["block_1_parameters"]["fields"]}
    allowed_eco = {item["key"] for item in proto_def["block_2_ultrasound"]["checklist"]}
    allowed_sev = {lvl["value"] for lvl in proto_def["block_2_ultrasound"]["severity_levels"]}

    clean_params: dict[str, Any] = {}
    raw_params = raw_proto.get("params")
    if isinstance(raw_params, dict):
        for k, v in raw_params.items():
            fdef = allowed_fields.get(str(k))
            if not fdef or v is None or v == "":
                continue
            ftype = fdef["type"]
            if ftype == "multiselect" and isinstance(v, list):
                valid_opts = {o["value"] for o in fdef.get("options", [])}
                picked = [str(x) for x in v if str(x) in valid_opts][:20]
                if picked:
                    clean_params[k] = picked
            elif ftype == "select":
                valid_opts = {o["value"] for o in fdef.get("options", [])}
                sv = str(v).strip()
                if sv in valid_opts:
                    clean_params[k] = sv
            elif ftype == "number" and not isinstance(v, bool):
                try:
                    num = float(v)
                except (TypeError, ValueError):
                    continue
                if "min" in fdef and num < float(fdef["min"]):
                    continue
                if "max" in fdef and num > float(fdef["max"]):
                    continue
                clean_params[k] = int(num) if num.is_integer() else round(num, 3)

    clean_eco: list[str] = []
    raw_eco = raw_proto.get("eco_findings")
    if isinstance(raw_eco, list):
        clean_eco = [str(x) for x in raw_eco if str(x) in allowed_eco][:20]

    severity = str(raw_proto.get("severity") or "").strip()
    if severity not in allowed_sev:
        severity = ""

    out: dict[str, Any] = {
        "protocol_id": pid,
        "version": PROTOCOLS_CATALOG_VERSION,
        "params": clean_params,
        "eco_findings": clean_eco,
    }
    if severity:
        out["severity"] = severity
    return out
