"""Repositorio PostgreSQL parametrizado para CardioAsist v2 (Registro Quirúrgico CV)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

CASE_MUTABLE_COLUMNS = (
    "record_status",
    "phi_full_name_enc",
    "phi_medical_record_enc",
    "phi_hospital_enc",
    "phi_mrn_blind_idx",
    "age_years",
    "sex",
    "weight_kg",
    "height_cm",
    "branch",
    "priority",
    "primary_dx_code",
    "primary_dx_label",
    "secondary_dx_codes",
    "comorb_hta",
    "comorb_dm",
    "comorb_dm_insulin",
    "comorb_dyslipidemia",
    "comorb_smoking",
    "comorb_ckd",
    "preop_creatinine_mg_dl",
    "comorb_copd",
    "comorb_afib",
    "comorb_prior_stroke",
    "comorb_prior_cv_surgery",
    "lvef_pct",
    "nyha_class",
    "euroscore2_pct",
    "ccs_angina_class",
    "preop_critical_state",
    "vascular_territory",
    "rutherford_grade",
    "fontaine_stage",
    "preop_abi",
    "surgery_date",
    "primary_proc_code",
    "primary_proc_label",
    "associated_procs",
    "approach",
    "surgery_duration_min",
    "cpb_time_min",
    "cross_clamp_time_min",
    "devices_json",
    "estimated_blood_loss_ml",
    "rbc_units",
    "ffp_units",
    "platelet_units",
    "icu_days",
    "hospital_los_days",
    "ventilation_hours",
    "comp_bleeding_reop",
    "comp_postop_afib",
    "comp_aki",
    "comp_infection_mediast",
    "comp_stroke_tia",
    "comp_graft_thrombosis",
    "comp_major_amputation",
    "discharge_status",
    "mortality_30d",
    "phi_evolution_notes_enc",
    "extra_protocol_data",
)

JSONB_CASE_COLUMNS = frozenset(
    {"secondary_dx_codes", "associated_procs", "devices_json", "extra_protocol_data"}
)

# Columnas estrictamente no-PHI para exportación científica
_EXPORT_CASE_SQL_COLUMNS = (
    "case_code, record_status, age_years, sex, weight_kg, height_cm, bmi, "
    "branch, priority, primary_dx_code, primary_dx_label, secondary_dx_codes, "
    "comorb_hta, comorb_dm, comorb_dm_insulin, comorb_dyslipidemia, comorb_smoking, "
    "comorb_ckd, preop_creatinine_mg_dl, comorb_copd, comorb_afib, comorb_prior_stroke, "
    "comorb_prior_cv_surgery, lvef_pct, nyha_class, euroscore2_pct, ccs_angina_class, "
    "preop_critical_state, vascular_territory, rutherford_grade, fontaine_stage, preop_abi, "
    "surgery_date, primary_proc_code, primary_proc_label, associated_procs, approach, "
    "surgery_duration_min, cpb_time_min, cross_clamp_time_min, devices_json, "
    "estimated_blood_loss_ml, rbc_units, ffp_units, platelet_units, "
    "icu_days, hospital_los_days, ventilation_hours, "
    "comp_bleeding_reop, comp_postop_afib, comp_aki, comp_infection_mediast, "
    "comp_stroke_tia, comp_graft_thrombosis, comp_major_amputation, "
    "discharge_status, mortality_30d, extra_protocol_data"
)


def _to_json_safe(val: Any) -> Any:
    if isinstance(val, Decimal):
        return float(val)
    if isinstance(val, date):
        return val.isoformat()
    if hasattr(val, "isoformat"):
        return val.isoformat()
    return val


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {k: _to_json_safe(v) for k, v in dict(row._mapping).items()}


def _prep_param(col: str, val: Any) -> Any:
    if col in JSONB_CASE_COLUMNS:
        if val is None:
            return "{}" if col == "extra_protocol_data" else "[]"
        return json.dumps(val, ensure_ascii=False)
    return val


class CardioAsistRepository:
    """Acceso asíncrono parametrizado a las tablas cardioasist_* (PostgreSQL 16)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    # ------------------------------------------------------------------
    # Usuarios clínicos
    # ------------------------------------------------------------------
    async def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        sql = text(
            "SELECT id, username, display_name, role, password_hash, linked_api_key_id, "
            "is_active, must_change_password, last_login_at, created_at, updated_at "
            "FROM public.cardioasist_users WHERE lower(username) = lower(:username) LIMIT 1"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, {"username": username.strip()})).first()
            return _row_to_dict(row) if row else None

    async def get_user_by_id(self, user_id: int) -> dict[str, Any] | None:
        sql = text(
            "SELECT id, username, display_name, role, password_hash, linked_api_key_id, "
            "is_active, must_change_password, last_login_at, created_at, updated_at "
            "FROM public.cardioasist_users WHERE id = :user_id LIMIT 1"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, {"user_id": int(user_id)})).first()
            return _row_to_dict(row) if row else None

    async def list_users(self) -> list[dict[str, Any]]:
        sql = text(
            "SELECT id, username, display_name, role, linked_api_key_id, "
            "is_active, must_change_password, last_login_at, created_at, updated_at "
            "FROM public.cardioasist_users ORDER BY id ASC"
        )
        async with self._session_factory() as session:
            rows = (await session.execute(sql)).all()
            return [_row_to_dict(r) for r in rows]

    async def create_user(
        self,
        *,
        username: str,
        display_name: str,
        password_hash: str,
        role: str = "surgeon",
        linked_api_key_id: int | None = None,
        must_change_password: bool = True,
    ) -> dict[str, Any]:
        sql = text(
            "INSERT INTO public.cardioasist_users "
            "(username, display_name, role, password_hash, "
            "linked_api_key_id, must_change_password) "
            "VALUES (:username, :display_name, :role, :password_hash, "
            ":linked_api_key_id, :must_change_password) "
            "RETURNING id, username, display_name, role, linked_api_key_id, "
            "is_active, must_change_password, last_login_at, created_at, updated_at"
        )
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    sql,
                    {
                        "username": username.strip().lower(),
                        "display_name": display_name.strip(),
                        "role": role,
                        "password_hash": password_hash,
                        "linked_api_key_id": linked_api_key_id,
                        "must_change_password": bool(must_change_password),
                    },
                )
            ).first()
            await session.commit()
            return _row_to_dict(row)

    async def update_password(
        self,
        user_id: int,
        password_hash: str,
        *,
        must_change_password: bool = False,
    ) -> bool:
        sql = text(
            "UPDATE public.cardioasist_users "
            "SET password_hash = :password_hash, "
            "must_change_password = :must_change_password, "
            "updated_at = now() "
            "WHERE id = :user_id"
        )
        async with self._session_factory() as session:
            res = await session.execute(
                sql,
                {
                    "user_id": int(user_id),
                    "password_hash": password_hash,
                    "must_change_password": bool(must_change_password),
                },
            )
            await session.commit()
            return (res.rowcount or 0) > 0

    async def set_user_active(self, user_id: int, is_active: bool) -> bool:
        sql = text(
            "UPDATE public.cardioasist_users "
            "SET is_active = :is_active, updated_at = now() "
            "WHERE id = :user_id"
        )
        async with self._session_factory() as session:
            res = await session.execute(
                sql,
                {"user_id": int(user_id), "is_active": bool(is_active)},
            )
            await session.commit()
            return (res.rowcount or 0) > 0

    async def touch_last_login(self, user_id: int) -> None:
        sql = text(
            "UPDATE public.cardioasist_users "
            "SET last_login_at = now(), updated_at = now() WHERE id = :user_id"
        )
        async with self._session_factory() as session:
            await session.execute(sql, {"user_id": int(user_id)})
            await session.commit()

    # ------------------------------------------------------------------
    # Generador atómico CV-YYYY-NNNN + CRUD de casos
    # ------------------------------------------------------------------
    async def reserve_next_case_code(self, year: int) -> str:
        sql = text(
            "INSERT INTO public.cardioasist_case_counters (case_year, last_seq) "
            "VALUES (:y, 1) "
            "ON CONFLICT (case_year) DO UPDATE "
            "SET last_seq = public.cardioasist_case_counters.last_seq + 1 "
            "RETURNING last_seq"
        )
        async with self._session_factory() as session:
            seq = int((await session.execute(sql, {"y": int(year)})).scalar_one())
            await session.commit()
        return f"CV-{int(year):04d}-{seq:04d}"

    async def create_case(
        self,
        *,
        case_code: str,
        owner_user_id: int,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        cols = ["case_code", "owner_user_id", *CASE_MUTABLE_COLUMNS]
        placeholders = []
        params: dict[str, Any] = {
            "case_code": case_code,
            "owner_user_id": int(owner_user_id),
        }
        for col in cols:
            if col in JSONB_CASE_COLUMNS:
                placeholders.append(f"CAST(:{col} AS jsonb)")
            else:
                placeholders.append(f":{col}")
            if col not in params:
                params[col] = _prep_param(col, data.get(col))

        sql = text(
            f"INSERT INTO public.cardioasist_cases ({', '.join(cols)}) "
            f"VALUES ({', '.join(placeholders)}) "
            "RETURNING *"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, params)).first()
            await session.commit()
            return _row_to_dict(row)

    async def get_case_by_code(
        self,
        case_code: str,
        *,
        owner_user_id: int | None = None,
    ) -> dict[str, Any] | None:
        where = "case_code = :case_code AND deleted_at IS NULL"
        params: dict[str, Any] = {"case_code": case_code.strip().upper()}
        if owner_user_id is not None:
            where += " AND owner_user_id = :owner_user_id"
            params["owner_user_id"] = int(owner_user_id)
        sql = text(f"SELECT * FROM public.cardioasist_cases WHERE {where} LIMIT 1")
        async with self._session_factory() as session:
            row = (await session.execute(sql, params)).first()
            return _row_to_dict(row) if row else None

    async def list_cases(
        self,
        *,
        owner_user_id: int | None = None,
        branch: str | None = None,
        priority: str | None = None,
        status: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        mrn_blind_idx: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = ["deleted_at IS NULL"]
        params: dict[str, Any] = {
            "limit": max(1, min(500, int(limit))),
            "offset": max(0, int(offset)),
        }
        if owner_user_id is not None:
            clauses.append("owner_user_id = :owner_user_id")
            params["owner_user_id"] = int(owner_user_id)
        if branch:
            clauses.append("branch = :branch")
            params["branch"] = branch
        if priority:
            clauses.append("priority = :priority")
            params["priority"] = priority
        if status:
            clauses.append("record_status = :status")
            params["status"] = status
        if date_from:
            clauses.append("surgery_date >= :date_from")
            params["date_from"] = date_from
        if date_to:
            clauses.append("surgery_date <= :date_to")
            params["date_to"] = date_to
        if mrn_blind_idx:
            clauses.append("phi_mrn_blind_idx = :mrn_blind_idx")
            params["mrn_blind_idx"] = mrn_blind_idx

        sql = text(
            "SELECT * FROM public.cardioasist_cases "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY surgery_date DESC, id DESC "
            "LIMIT :limit OFFSET :offset"
        )
        async with self._session_factory() as session:
            rows = (await session.execute(sql, params)).all()
            return [_row_to_dict(r) for r in rows]

    async def update_case(
        self,
        *,
        case_code: str,
        owner_user_id: int | None,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        sets: list[str] = []
        params: dict[str, Any] = {"case_code": case_code.strip().upper()}
        for col, val in updates.items():
            if col not in CASE_MUTABLE_COLUMNS:
                continue
            if col in JSONB_CASE_COLUMNS:
                sets.append(f"{col} = CAST(:{col} AS jsonb)")
            else:
                sets.append(f"{col} = :{col}")
            params[col] = _prep_param(col, val)

        if not sets:
            return await self.get_case_by_code(case_code, owner_user_id=owner_user_id)

        sets.append("updated_at = now()")
        where = "case_code = :case_code AND deleted_at IS NULL"
        if owner_user_id is not None:
            where += " AND owner_user_id = :owner_user_id"
            params["owner_user_id"] = int(owner_user_id)

        sql = text(
            f"UPDATE public.cardioasist_cases SET {', '.join(sets)} WHERE {where} RETURNING *"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, params)).first()
            await session.commit()
            return _row_to_dict(row) if row else None

    async def soft_delete_case(
        self,
        *,
        case_code: str,
        owner_user_id: int | None,
    ) -> bool:
        where = "case_code = :case_code AND deleted_at IS NULL"
        params: dict[str, Any] = {"case_code": case_code.strip().upper()}
        if owner_user_id is not None:
            where += " AND owner_user_id = :owner_user_id"
            params["owner_user_id"] = int(owner_user_id)
        sql = text(
            "UPDATE public.cardioasist_cases "
            f"SET deleted_at = now(), updated_at = now() WHERE {where}"
        )
        async with self._session_factory() as session:
            res = await session.execute(sql, params)
            await session.commit()
            return (res.rowcount or 0) > 0

    # ------------------------------------------------------------------
    # Seguimientos longitudinales (30d / 6m / 1a / otro)
    # ------------------------------------------------------------------
    async def list_followups_for_case(self, case_id: int) -> list[dict[str, Any]]:
        sql = text(
            "SELECT id, case_id, milestone, followup_date, vital_status, "
            "nyha_class, rutherford_grade, graft_patency, readmission, reintervention, "
            "phi_notes_enc, extra_data, created_at, updated_at "
            "FROM public.cardioasist_followups "
            "WHERE case_id = :case_id ORDER BY followup_date DESC, id DESC"
        )
        async with self._session_factory() as session:
            rows = (await session.execute(sql, {"case_id": int(case_id)})).all()
            return [_row_to_dict(r) for r in rows]

    async def upsert_followup(
        self,
        *,
        case_id: int,
        milestone: str,
        followup_date: date,
        vital_status: str,
        nyha_class: int | None,
        rutherford_grade: int | None,
        graft_patency: str | None,
        readmission: bool,
        reintervention: bool,
        phi_notes_enc: str | None,
        extra_data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        params = {
            "case_id": int(case_id),
            "milestone": milestone,
            "followup_date": followup_date,
            "vital_status": vital_status,
            "nyha_class": nyha_class,
            "rutherford_grade": rutherford_grade,
            "graft_patency": graft_patency,
            "readmission": bool(readmission),
            "reintervention": bool(reintervention),
            "phi_notes_enc": phi_notes_enc,
            "extra_data": json.dumps(extra_data or {}, ensure_ascii=False),
        }
        async with self._session_factory() as session:
            if milestone in {"30d", "6m", "1a"}:
                sql = text(
                    "INSERT INTO public.cardioasist_followups "
                    "(case_id, milestone, followup_date, vital_status, nyha_class, "
                    "rutherford_grade, graft_patency, readmission, reintervention, "
                    "phi_notes_enc, extra_data) "
                    "VALUES (:case_id, :milestone, :followup_date, :vital_status, :nyha_class, "
                    ":rutherford_grade, :graft_patency, :readmission, :reintervention, "
                    ":phi_notes_enc, CAST(:extra_data AS jsonb)) "
                    "ON CONFLICT (case_id, milestone) WHERE milestone IN ('30d', '6m', '1a') "
                    "DO UPDATE SET "
                    "followup_date = EXCLUDED.followup_date, "
                    "vital_status = EXCLUDED.vital_status, "
                    "nyha_class = EXCLUDED.nyha_class, "
                    "rutherford_grade = EXCLUDED.rutherford_grade, "
                    "graft_patency = EXCLUDED.graft_patency, "
                    "readmission = EXCLUDED.readmission, "
                    "reintervention = EXCLUDED.reintervention, "
                    "phi_notes_enc = EXCLUDED.phi_notes_enc, "
                    "extra_data = EXCLUDED.extra_data, "
                    "updated_at = now() "
                    "RETURNING *"
                )
            else:
                sql = text(
                    "INSERT INTO public.cardioasist_followups "
                    "(case_id, milestone, followup_date, vital_status, nyha_class, "
                    "rutherford_grade, graft_patency, readmission, reintervention, "
                    "phi_notes_enc, extra_data) "
                    "VALUES (:case_id, :milestone, :followup_date, :vital_status, :nyha_class, "
                    ":rutherford_grade, :graft_patency, :readmission, :reintervention, "
                    ":phi_notes_enc, CAST(:extra_data AS jsonb)) "
                    "RETURNING *"
                )
            row = (await session.execute(sql, params)).first()

            # Sincronizar mortality_30d en el caso cuando el hito es 30d
            if milestone == "30d" and vital_status in {"vivo", "fallecido"}:
                mort_flag = vital_status == "fallecido"
                await session.execute(
                    text(
                        "UPDATE public.cardioasist_cases "
                        "SET mortality_30d = :m, updated_at = now() WHERE id = :cid"
                    ),
                    {"m": mort_flag, "cid": int(case_id)},
                )
            await session.commit()
            return _row_to_dict(row)

    # ------------------------------------------------------------------
    # Estadísticas quirúrgicas agregadas
    # ------------------------------------------------------------------
    async def get_stats(
        self,
        *,
        owner_user_id: int | None = None,
        branch: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> dict[str, Any]:
        clauses = ["deleted_at IS NULL"]
        params: dict[str, Any] = {}
        if owner_user_id is not None:
            clauses.append("owner_user_id = :owner_user_id")
            params["owner_user_id"] = int(owner_user_id)
        if branch:
            clauses.append("branch = :branch")
            params["branch"] = branch
        if date_from:
            clauses.append("surgery_date >= :date_from")
            params["date_from"] = date_from
        if date_to:
            clauses.append("surgery_date <= :date_to")
            params["date_to"] = date_to
        where_sql = " AND ".join(clauses)

        sql_summary = text(
            f"SELECT "
            f"COUNT(*)::int AS total_cases, "
            f"COUNT(*) FILTER (WHERE branch = 'cardiac')::int AS cardiac_cases, "
            f"COUNT(*) FILTER (WHERE branch = 'vascular')::int AS vascular_cases, "
            f"COUNT(*) FILTER (WHERE priority = 'electiva')::int AS electiva_cases, "
            f"COUNT(*) FILTER (WHERE priority = 'urgencia')::int AS urgencia_cases, "
            f"COUNT(*) FILTER (WHERE priority = 'emergencia')::int AS emergencia_cases, "
            f"COUNT(*) FILTER (WHERE mortality_30d IS NOT NULL)::int AS mort_eval_n, "
            f"COUNT(*) FILTER (WHERE mortality_30d = true)::int AS mort_obs_n, "
            f"AVG(euroscore2_pct) FILTER ("
            f"WHERE branch = 'cardiac' AND euroscore2_pct IS NOT NULL"
            f") AS expected_euroscore2_avg_pct, "
            f"COUNT(*) FILTER ("
            f"WHERE branch = 'cardiac' AND euroscore2_pct IS NOT NULL "
            f"AND mortality_30d IS NOT NULL"
            f")::int AS oe_eval_n, "
            f"COUNT(*) FILTER ("
            f"WHERE branch = 'cardiac' AND euroscore2_pct IS NOT NULL "
            f"AND mortality_30d = true"
            f")::int AS oe_obs_n, "
            f"AVG(euroscore2_pct) FILTER ("
            f"WHERE branch = 'cardiac' AND euroscore2_pct IS NOT NULL "
            f"AND mortality_30d IS NOT NULL"
            f") AS oe_exp_avg_pct, "
            f"COUNT(*) FILTER (WHERE comp_bleeding_reop = true)::int AS c_bleeding_reop, "
            f"COUNT(*) FILTER (WHERE comp_postop_afib = true)::int AS c_postop_afib, "
            f"COUNT(*) FILTER (WHERE comp_aki = true)::int AS c_aki, "
            f"COUNT(*) FILTER (WHERE comp_infection_mediast = true)::int AS c_infection_mediast, "
            f"COUNT(*) FILTER (WHERE comp_stroke_tia = true)::int AS c_stroke_tia, "
            f"COUNT(*) FILTER (WHERE comp_graft_thrombosis = true)::int AS c_graft_thrombosis, "
            f"COUNT(*) FILTER (WHERE comp_major_amputation = true)::int AS c_major_amputation, "
            f"AVG(surgery_duration_min) AS avg_surgery_duration_min, "
            f"percentile_cont(0.5) WITHIN GROUP (ORDER BY surgery_duration_min) "
            f"AS med_surgery_duration_min, "
            f"AVG(cpb_time_min) FILTER (WHERE cpb_time_min IS NOT NULL) AS avg_cpb_time_min, "
            f"percentile_cont(0.5) WITHIN GROUP (ORDER BY cpb_time_min) "
            f"FILTER (WHERE cpb_time_min IS NOT NULL) AS med_cpb_time_min, "
            f"AVG(cross_clamp_time_min) FILTER (WHERE cross_clamp_time_min IS NOT NULL) "
            f"AS avg_cross_clamp_time_min, "
            f"percentile_cont(0.5) WITHIN GROUP (ORDER BY cross_clamp_time_min) "
            f"FILTER (WHERE cross_clamp_time_min IS NOT NULL) AS med_cross_clamp_time_min, "
            f"AVG(icu_days) AS avg_icu_days, "
            f"percentile_cont(0.5) WITHIN GROUP (ORDER BY icu_days) AS med_icu_days, "
            f"AVG(hospital_los_days) AS avg_hospital_los_days, "
            f"percentile_cont(0.5) WITHIN GROUP (ORDER BY hospital_los_days) "
            f"AS med_hospital_los_days, "
            f"AVG(ventilation_hours) AS avg_ventilation_hours, "
            f"percentile_cont(0.5) WITHIN GROUP (ORDER BY ventilation_hours) "
            f"AS med_ventilation_hours "
            f"FROM public.cardioasist_cases WHERE {where_sql}"
        )
        sql_monthly = text(
            f"SELECT to_char(date_trunc('month', surgery_date), 'YYYY-MM') AS ym, "
            f"COUNT(*)::int AS total, "
            f"COUNT(*) FILTER (WHERE branch = 'cardiac')::int AS cardiac, "
            f"COUNT(*) FILTER (WHERE branch = 'vascular')::int AS vascular "
            f"FROM public.cardioasist_cases WHERE {where_sql} "
            f"GROUP BY 1 ORDER BY 1 DESC LIMIT 12"
        )
        async with self._session_factory() as session:
            srow = (await session.execute(sql_summary, params)).first()
            mrows = (await session.execute(sql_monthly, params)).all()

        s = _row_to_dict(srow) if srow else {}
        total = int(s.get("total_cases") or 0)

        def _pct(num: int, den: int) -> float | None:
            return round((num / den) * 100.0, 2) if den > 0 else None

        def _r(val: Any) -> float | None:
            return round(float(val), 2) if val is not None else None

        mort_eval = int(s.get("mort_eval_n") or 0)
        mort_obs = int(s.get("mort_obs_n") or 0)
        obs_mort_pct = _pct(mort_obs, mort_eval)

        oe_eval = int(s.get("oe_eval_n") or 0)
        oe_obs = int(s.get("oe_obs_n") or 0)
        oe_exp_avg = _r(s.get("oe_exp_avg_pct"))
        oe_obs_pct = _pct(oe_obs, oe_eval)
        oe_ratio = (
            round(oe_obs_pct / oe_exp_avg, 2)
            if (oe_obs_pct is not None and oe_exp_avg is not None and oe_exp_avg > 0)
            else None
        )

        return {
            "total_cases": total,
            "by_branch": {
                "cardiac": int(s.get("cardiac_cases") or 0),
                "vascular": int(s.get("vascular_cases") or 0),
            },
            "by_priority": {
                "electiva": int(s.get("electiva_cases") or 0),
                "urgencia": int(s.get("urgencia_cases") or 0),
                "emergencia": int(s.get("emergencia_cases") or 0),
            },
            "by_month": [_row_to_dict(r) for r in reversed(mrows)],
            "mortality": {
                "evaluated_n": mort_eval,
                "observed_n": mort_obs,
                "observed_30d_pct": obs_mort_pct,
                "expected_euroscore2_avg_pct": _r(s.get("expected_euroscore2_avg_pct")),
                "oe_evaluated_n": oe_eval,
                "oe_ratio": oe_ratio,
            },
            "complication_rates_pct": {
                "bleeding_reop": _pct(int(s.get("c_bleeding_reop") or 0), total) or 0.0,
                "postop_afib": _pct(int(s.get("c_postop_afib") or 0), total) or 0.0,
                "aki": _pct(int(s.get("c_aki") or 0), total) or 0.0,
                "infection_mediast": _pct(int(s.get("c_infection_mediast") or 0), total) or 0.0,
                "stroke_tia": _pct(int(s.get("c_stroke_tia") or 0), total) or 0.0,
                "graft_thrombosis": _pct(int(s.get("c_graft_thrombosis") or 0), total) or 0.0,
                "major_amputation": _pct(int(s.get("c_major_amputation") or 0), total) or 0.0,
            },
            "durations": {
                "surgery_duration_min": {
                    "mean": _r(s.get("avg_surgery_duration_min")),
                    "median": _r(s.get("med_surgery_duration_min")),
                },
                "cpb_time_min": {
                    "mean": _r(s.get("avg_cpb_time_min")),
                    "median": _r(s.get("med_cpb_time_min")),
                },
                "cross_clamp_time_min": {
                    "mean": _r(s.get("avg_cross_clamp_time_min")),
                    "median": _r(s.get("med_cross_clamp_time_min")),
                },
                "icu_days": {
                    "mean": _r(s.get("avg_icu_days")),
                    "median": _r(s.get("med_icu_days")),
                },
                "hospital_los_days": {
                    "mean": _r(s.get("avg_hospital_los_days")),
                    "median": _r(s.get("med_hospital_los_days")),
                },
                "ventilation_hours": {
                    "mean": _r(s.get("avg_ventilation_hours")),
                    "median": _r(s.get("med_ventilation_hours")),
                },
            },
        }

    # ------------------------------------------------------------------
    # Exportación 100% anonimizada (NUNCA selecciona columnas phi_*)
    # ------------------------------------------------------------------
    async def list_cases_for_export(
        self,
        *,
        owner_user_id: int | None = None,
        branch: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["deleted_at IS NULL"]
        params: dict[str, Any] = {}
        if owner_user_id is not None:
            clauses.append("owner_user_id = :owner_user_id")
            params["owner_user_id"] = int(owner_user_id)
        if branch:
            clauses.append("branch = :branch")
            params["branch"] = branch
        if date_from:
            clauses.append("surgery_date >= :date_from")
            params["date_from"] = date_from
        if date_to:
            clauses.append("surgery_date <= :date_to")
            params["date_to"] = date_to

        sql = text(
            f"SELECT {_EXPORT_CASE_SQL_COLUMNS} "
            f"FROM public.cardioasist_cases WHERE {' AND '.join(clauses)} "
            "ORDER BY surgery_date ASC, case_code ASC"
        )
        async with self._session_factory() as session:
            rows = (await session.execute(sql, params)).all()
            return [_row_to_dict(r) for r in rows]

    async def list_followups_for_export(
        self,
        *,
        owner_user_id: int | None = None,
        branch: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["c.deleted_at IS NULL"]
        params: dict[str, Any] = {}
        if owner_user_id is not None:
            clauses.append("c.owner_user_id = :owner_user_id")
            params["owner_user_id"] = int(owner_user_id)
        if branch:
            clauses.append("c.branch = :branch")
            params["branch"] = branch
        if date_from:
            clauses.append("c.surgery_date >= :date_from")
            params["date_from"] = date_from
        if date_to:
            clauses.append("c.surgery_date <= :date_to")
            params["date_to"] = date_to

        sql = text(
            "SELECT c.case_code, f.milestone, "
            "(f.followup_date - c.surgery_date)::int AS days_since_surgery, "
            "f.vital_status, f.nyha_class, f.rutherford_grade, f.graft_patency, "
            "f.readmission, f.reintervention "
            "FROM public.cardioasist_followups f "
            "JOIN public.cardioasist_cases c ON c.id = f.case_id "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY c.case_code ASC, f.followup_date ASC"
        )
        async with self._session_factory() as session:
            rows = (await session.execute(sql, params)).all()
            return [_row_to_dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Auditoría cero-PHI
    # ------------------------------------------------------------------
    async def record_audit(
        self,
        *,
        user_id: int | None,
        action: str,
        case_code: str | None = None,
        client_ip_hash: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        sql = text(
            "INSERT INTO public.cardioasist_audit_log "
            "(user_id, action, case_code, client_ip_hash, meta) "
            "VALUES (:user_id, :action, :case_code, :client_ip_hash, CAST(:meta AS jsonb))"
        )
        async with self._session_factory() as session:
            await session.execute(
                sql,
                {
                    "user_id": int(user_id) if user_id is not None else None,
                    "action": action,
                    "case_code": case_code,
                    "client_ip_hash": client_ip_hash,
                    "meta": json.dumps(meta or {}, ensure_ascii=False),
                },
            )
            await session.commit()
