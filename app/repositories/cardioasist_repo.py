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
    "is_demo",
    "phi_full_name_enc",
    "phi_medical_record_enc",
    "phi_hospital_enc",
    "phi_mrn_blind_idx",
    "phi_national_id_enc",
    "phi_national_id_blind_idx",
    "age_years",
    "sex",
    "weight_kg",
    "height_cm",
    "branch",
    "priority",
    "primary_dx_code",
    "primary_dx_label",
    "primary_dx_system",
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
    "management_type",
    "evaluation_date",
    "management_plan",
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
    "branch, priority, primary_dx_system, primary_dx_code, primary_dx_label, secondary_dx_codes, "
    "comorb_hta, comorb_dm, comorb_dm_insulin, comorb_dyslipidemia, comorb_smoking, "
    "comorb_ckd, preop_creatinine_mg_dl, comorb_copd, comorb_afib, comorb_prior_stroke, "
    "comorb_prior_cv_surgery, lvef_pct, nyha_class, euroscore2_pct, ccs_angina_class, "
    "preop_critical_state, vascular_territory, rutherford_grade, fontaine_stage, preop_abi, "
    "management_type, evaluation_date, management_plan, "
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


_USER_SELECT_COLS = (
    "id, username, display_name, role, password_hash, linked_api_key_id, "
    "is_active, must_change_password, email, country, specialty, license_number, "
    "audit_status, plan_tier, billing_cycle, is_early_adopter, is_demo, trial_case_limit, "
    "trial_ends_at, subscription_expires_at, audit_notes, komodo_username, komodo_phone, "
    "last_login_at, created_at, updated_at"
)

_USER_PUBLIC_COLS = (
    "id, username, display_name, role, linked_api_key_id, "
    "is_active, must_change_password, email, country, specialty, license_number, "
    "audit_status, plan_tier, billing_cycle, is_early_adopter, is_demo, trial_case_limit, "
    "trial_ends_at, subscription_expires_at, audit_notes, komodo_username, komodo_phone, "
    "last_login_at, created_at, updated_at"
)


class CardioAsistRepository:
    """Acceso asíncrono parametrizado a las tablas cardioasist_* (PostgreSQL 16)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    # ------------------------------------------------------------------
    # Usuarios clínicos
    # ------------------------------------------------------------------
    async def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        sql = text(
            f"SELECT {_USER_SELECT_COLS} "
            "FROM public.cardioasist_users WHERE lower(username) = lower(:username) LIMIT 1"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, {"username": username.strip()})).first()
            return _row_to_dict(row) if row else None

    async def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        sql = text(
            f"SELECT {_USER_SELECT_COLS} "
            "FROM public.cardioasist_users "
            "WHERE email IS NOT NULL AND lower(email) = lower(:email) LIMIT 1"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, {"email": email.strip()})).first()
            return _row_to_dict(row) if row else None

    async def get_user_by_identifier(self, identifier: str) -> dict[str, Any] | None:
        clean = identifier.strip()
        sql = text(
            f"SELECT {_USER_SELECT_COLS} "
            "FROM public.cardioasist_users "
            "WHERE lower(username) = lower(:ident) "
            "OR (email IS NOT NULL AND lower(email) = lower(:ident)) "
            "LIMIT 1"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, {"ident": clean})).first()
            return _row_to_dict(row) if row else None

    async def get_user_by_license(self, country: str, license_number: str) -> dict[str, Any] | None:
        sql = text(
            f"SELECT {_USER_SELECT_COLS} "
            "FROM public.cardioasist_users "
            "WHERE upper(country) = upper(:country) "
            "AND license_number IS NOT NULL "
            "AND upper(regexp_replace(license_number, '[^A-Za-z0-9]', '', 'g')) = "
            "upper(regexp_replace(:lic, '[^A-Za-z0-9]', '', 'g')) "
            "LIMIT 1"
        )
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    sql, {"country": country.strip(), "lic": license_number.strip()}
                )
            ).first()
            return _row_to_dict(row) if row else None

    async def get_user_by_komodo_link(
        self, *, phone: str | None = None, username: str | None = None
    ) -> dict[str, Any] | None:
        clean_phone = (phone or "").strip()
        clean_user = (username or "").strip()
        if not clean_phone and not clean_user:
            return None
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if clean_phone:
            clauses.append("(komodo_phone IS NOT NULL AND komodo_phone = :phone)")
            params["phone"] = clean_phone
        if clean_user:
            clauses.append("(komodo_username IS NOT NULL AND lower(komodo_username) = lower(:ku))")
            params["ku"] = clean_user
        sql = text(
            f"SELECT {_USER_SELECT_COLS} FROM public.cardioasist_users "
            f"WHERE {' OR '.join(clauses)} LIMIT 1"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, params)).first()
            return _row_to_dict(row) if row else None

    async def get_user_by_id(self, user_id: int) -> dict[str, Any] | None:
        sql = text(
            f"SELECT {_USER_SELECT_COLS} FROM public.cardioasist_users WHERE id = :user_id LIMIT 1"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, {"user_id": int(user_id)})).first()
            return _row_to_dict(row) if row else None

    async def list_users(self) -> list[dict[str, Any]]:
        sql = text(f"SELECT {_USER_PUBLIC_COLS} FROM public.cardioasist_users ORDER BY id ASC")
        async with self._session_factory() as session:
            rows = (await session.execute(sql)).all()
            return [_row_to_dict(r) for r in rows]

    async def list_users_with_case_counts(
        self,
        *,
        audit_status: str | None = None,
        plan_tier: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if audit_status:
            clauses.append("u.audit_status = :audit_status")
            params["audit_status"] = audit_status
        if plan_tier:
            clauses.append("u.plan_tier = :plan_tier")
            params["plan_tier"] = plan_tier
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = text(
            "SELECT u.id, u.username, u.display_name, u.role, u.is_active, "
            "u.email, u.country, u.specialty, u.license_number, u.audit_status, "
            "u.plan_tier, u.billing_cycle, u.is_early_adopter, u.is_demo, u.trial_case_limit, "
            "u.trial_ends_at, u.subscription_expires_at, u.audit_notes, "
            "u.komodo_username, u.komodo_phone, u.last_login_at, u.created_at, "
            "COUNT(c.id) FILTER (WHERE c.is_demo = false)::int AS case_count, "
            "COUNT(c.id) FILTER (WHERE c.is_demo = true)::int AS demo_case_count "
            "FROM public.cardioasist_users u "
            "LEFT JOIN public.cardioasist_cases c "
            "  ON c.owner_user_id = u.id AND c.deleted_at IS NULL "
            f"{where_sql} "
            "GROUP BY u.id "
            "ORDER BY u.created_at DESC, u.id DESC"
        )
        async with self._session_factory() as session:
            rows = (await session.execute(sql, params)).all()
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
        email: str | None = None,
        country: str = "VE",
        specialty: str = "Cirugía Cardiovascular",
        license_number: str | None = None,
        audit_status: str = "pending_audit",
        plan_tier: str = "trial",
        trial_case_limit: int = 5,
        trial_ends_at: Any | None = None,
        komodo_username: str | None = None,
        komodo_phone: str | None = None,
        is_demo: bool = False,
    ) -> dict[str, Any]:
        sql = text(
            "INSERT INTO public.cardioasist_users "
            "(username, display_name, role, password_hash, linked_api_key_id, "
            "must_change_password, email, country, specialty, license_number, "
            "audit_status, plan_tier, is_early_adopter, is_demo, trial_case_limit, "
            "trial_ends_at, komodo_username, komodo_phone) "
            "VALUES (:username, :display_name, :role, :password_hash, :linked_api_key_id, "
            ":must_change_password, :email, :country, :specialty, :license_number, "
            ":audit_status, :plan_tier, :is_early_adopter, :is_demo, :trial_case_limit, "
            ":trial_ends_at, :komodo_username, :komodo_phone) "
            f"RETURNING {_USER_PUBLIC_COLS}"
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
                        "email": email.strip().lower() if email else None,
                        "country": (country or "VE").strip().upper(),
                        "specialty": (specialty or "Cirugía Cardiovascular").strip(),
                        "license_number": license_number.strip() if license_number else None,
                        "audit_status": audit_status,
                        "plan_tier": plan_tier,
                        "is_early_adopter": False,
                        "is_demo": bool(is_demo),
                        "trial_case_limit": int(trial_case_limit),
                        "trial_ends_at": trial_ends_at,
                        "komodo_username": komodo_username.strip() if komodo_username else None,
                        "komodo_phone": komodo_phone.strip() if komodo_phone else None,
                    },
                )
            ).first()
            await session.commit()
            return _row_to_dict(row)

    async def admin_update_user(
        self,
        user_id: int,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        allowed = {
            "role",
            "is_demo",
            "audit_status",
            "plan_tier",
            "billing_cycle",
            "is_early_adopter",
            "trial_case_limit",
            "trial_ends_at",
            "subscription_expires_at",
            "is_active",
            "audit_notes",
            "komodo_username",
            "komodo_phone",
            "specialty",
            "license_number",
        }
        sets: list[str] = []
        params: dict[str, Any] = {"user_id": int(user_id)}
        for col, val in updates.items():
            if col not in allowed:
                continue
            sets.append(f"{col} = :{col}")
            params[col] = val
        if not sets:
            row = await self.get_user_by_id(user_id)
            if row:
                row.pop("password_hash", None)
            return row
        sets.append("updated_at = now()")
        sql = text(
            f"UPDATE public.cardioasist_users SET {', '.join(sets)} "
            f"WHERE id = :user_id RETURNING {_USER_PUBLIC_COLS}"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, params)).first()
            await session.commit()
            return _row_to_dict(row) if row else None

    async def count_active_cases_for_user(
        self, user_id: int, *, is_demo: bool | None = None
    ) -> int:
        where = "WHERE owner_user_id = :uid AND deleted_at IS NULL"
        params: dict[str, Any] = {"uid": int(user_id)}
        if is_demo is not None:
            where += " AND is_demo = :is_demo"
            params["is_demo"] = bool(is_demo)
        sql = text(f"SELECT COUNT(*)::int FROM public.cardioasist_cases {where}")
        async with self._session_factory() as session:
            return int((await session.execute(sql, params)).scalar_one())

    async def count_early_adopters(self) -> int:
        sql = text(
            "SELECT COUNT(*)::int FROM public.cardioasist_users "
            "WHERE is_early_adopter = true AND is_demo = false"
        )
        async with self._session_factory() as session:
            return int((await session.execute(sql)).scalar_one())

    # ------------------------------------------------------------------
    # Tokens de restablecimiento de contraseña
    # ------------------------------------------------------------------
    async def create_password_reset_token(
        self,
        *,
        user_id: int,
        token_hash: str,
        issued_by: str,
        expires_at: Any,
    ) -> None:
        sql = text(
            "INSERT INTO public.cardioasist_password_resets "
            "(user_id, token_hash, issued_by, expires_at) "
            "VALUES (:user_id, :token_hash, :issued_by, :expires_at)"
        )
        async with self._session_factory() as session:
            await session.execute(
                sql,
                {
                    "user_id": int(user_id),
                    "token_hash": token_hash,
                    "issued_by": issued_by,
                    "expires_at": expires_at,
                },
            )
            await session.commit()

    async def consume_password_reset_token(self, token_hash: str) -> dict[str, Any] | None:
        sql = text(
            "UPDATE public.cardioasist_password_resets "
            "SET used_at = now() "
            "WHERE token_hash = :token_hash "
            "AND used_at IS NULL "
            "AND expires_at > now() "
            "RETURNING id, user_id, issued_by"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, {"token_hash": token_hash})).first()
            await session.commit()
            return _row_to_dict(row) if row else None

    # ------------------------------------------------------------------
    # Suscripciones y activación atómica (Bloque 2, SIN PayPal)
    # ------------------------------------------------------------------
    async def subscription_reference_exists(self, payment_reference: str) -> bool:
        sql = text(
            "SELECT 1 FROM public.cardioasist_subscriptions WHERE payment_reference = :ref LIMIT 1"
        )
        async with self._session_factory() as session:
            row = (await session.execute(sql, {"ref": payment_reference.strip()})).first()
            return row is not None

    async def activate_subscription(
        self,
        *,
        user_id: int,
        plan_tier: str,
        billing_cycle: str,
        payment_method: str,
        payment_reference: str,
        amount_usd: float,
        currency: str,
        duration_days: int,
        grant_early_adopter: bool = False,
        max_early_slots: int = 50,
        amount_ves: float | None = None,
        bcv_rate: float | None = None,
        payer_wallet: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self._session_factory() as session:
            user_row = (
                await session.execute(
                    text(
                        "SELECT id, is_early_adopter, subscription_expires_at "
                        "FROM public.cardioasist_users WHERE id = :uid FOR UPDATE"
                    ),
                    {"uid": int(user_id)},
                )
            ).first()
            if user_row is None:
                raise ValueError("Usuario no encontrado.")

            already_ea = bool(user_row._mapping["is_early_adopter"])
            effective_ea = already_ea
            effective_plan = plan_tier
            if grant_early_adopter and not already_ea:
                used = int(
                    (
                        await session.execute(
                            text(
                                "SELECT COUNT(*)::int FROM public.cardioasist_users "
                                "WHERE is_early_adopter = true"
                            )
                        )
                    ).scalar_one()
                )
                if used < int(max_early_slots):
                    effective_ea = True
                    effective_plan = "early_adopter"
                elif effective_plan == "early_adopter":
                    raise ValueError("Los 50 cupos Early Adopter ya están agotados.")

            # Calcular nuevo vencimiento acumulando si aún tiene suscripción vigente
            upd = (
                await session.execute(
                    text(
                        "UPDATE public.cardioasist_users "
                        "SET plan_tier = :plan_tier, "
                        "billing_cycle = :billing_cycle, "
                        "is_early_adopter = :is_ea, "
                        "subscription_expires_at = "
                        "GREATEST(COALESCE(subscription_expires_at, now()), now()) "
                        "+ make_interval(days => :days), "
                        "updated_at = now() "
                        "WHERE id = :uid "
                        "RETURNING subscription_expires_at"
                    ),
                    {
                        "uid": int(user_id),
                        "plan_tier": effective_plan,
                        "billing_cycle": billing_cycle,
                        "is_ea": effective_ea,
                        "days": int(duration_days),
                    },
                )
            ).first()
            period_end = upd._mapping["subscription_expires_at"]

            sub_row = (
                await session.execute(
                    text(
                        "INSERT INTO public.cardioasist_subscriptions "
                        "(user_id, plan_tier, billing_cycle, payment_method, payment_reference, "
                        "amount_usd, amount_ves, bcv_rate, currency, status, period_end, "
                        "payer_wallet, meta) "
                        "VALUES (:user_id, :plan_tier, :billing_cycle, :payment_method, "
                        ":payment_reference, :amount_usd, :amount_ves, :bcv_rate, :currency, "
                        "'confirmed', :period_end, :payer_wallet, CAST(:meta AS jsonb)) "
                        "RETURNING *"
                    ),
                    {
                        "user_id": int(user_id),
                        "plan_tier": effective_plan,
                        "billing_cycle": billing_cycle,
                        "payment_method": payment_method,
                        "payment_reference": payment_reference.strip(),
                        "amount_usd": round(float(amount_usd), 2),
                        "amount_ves": round(float(amount_ves), 2)
                        if amount_ves is not None
                        else None,
                        "bcv_rate": round(float(bcv_rate), 4) if bcv_rate is not None else None,
                        "currency": currency.strip().upper(),
                        "period_end": period_end,
                        "payer_wallet": payer_wallet,
                        "meta": json.dumps(meta or {}, ensure_ascii=False),
                    },
                )
            ).first()
            await session.commit()
            return _row_to_dict(sub_row)

    async def list_subscriptions_summary(
        self, *, days: int = 30, limit: int = 50
    ) -> dict[str, Any]:
        sql_tot = text(
            "SELECT COUNT(*)::int AS sub_count, "
            "COALESCE(SUM(amount_usd), 0)::float AS total_usd "
            "FROM public.cardioasist_subscriptions "
            "WHERE status = 'confirmed' AND created_at >= now() - make_interval(days => :days)"
        )
        sql_recent = text(
            "SELECT s.id, s.user_id, u.username, u.display_name, s.plan_tier, "
            "s.billing_cycle, s.payment_method, s.payment_reference, s.amount_usd, "
            "s.amount_ves, s.bcv_rate, s.currency, s.status, s.period_end, s.created_at "
            "FROM public.cardioasist_subscriptions s "
            "JOIN public.cardioasist_users u ON u.id = s.user_id "
            "ORDER BY s.created_at DESC, s.id DESC LIMIT :limit"
        )
        async with self._session_factory() as session:
            tot_row = (await session.execute(sql_tot, {"days": int(days)})).first()
            recent_rows = (await session.execute(sql_recent, {"limit": int(limit)})).all()
        totals = _row_to_dict(tot_row) if tot_row else {"sub_count": 0, "total_usd": 0.0}
        return {
            "window_days": int(days),
            "totals": totals,
            "recent_subscriptions": [_row_to_dict(r) for r in recent_rows],
        }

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
    async def reserve_next_case_code(
        self, year: int, prefix: str = "CV", is_demo: bool = False
    ) -> str:
        prefix = "CM" if str(prefix).upper() in {"CM", "QA-CM"} else "CV"
        is_demo = bool(is_demo)
        code_prefix = f"QA-{prefix}" if is_demo else prefix
        sql = text(
            "INSERT INTO public.cardioasist_case_counters "
            "(is_demo, prefix, case_year, last_seq) "
            "VALUES (:is_demo, :p, :y, 1) "
            "ON CONFLICT (is_demo, prefix, case_year) DO UPDATE "
            "SET last_seq = public.cardioasist_case_counters.last_seq + 1 "
            "RETURNING last_seq"
        )
        async with self._session_factory() as session:
            seq = int(
                (
                    await session.execute(sql, {"is_demo": is_demo, "p": prefix, "y": int(year)})
                ).scalar_one()
            )
            await session.commit()
        return f"{code_prefix}-{int(year):04d}-{seq:04d}"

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
        is_demo: bool | None = None,
    ) -> dict[str, Any] | None:
        where = "case_code = :case_code AND deleted_at IS NULL"
        params: dict[str, Any] = {"case_code": case_code.strip().upper()}
        if owner_user_id is not None:
            where += " AND owner_user_id = :owner_user_id"
            params["owner_user_id"] = int(owner_user_id)
        if is_demo is not None:
            where += " AND is_demo = :is_demo"
            params["is_demo"] = bool(is_demo)
        sql = text(f"SELECT * FROM public.cardioasist_cases WHERE {where} LIMIT 1")
        async with self._session_factory() as session:
            row = (await session.execute(sql, params)).first()
            return _row_to_dict(row) if row else None

    async def list_cases(
        self,
        *,
        owner_user_id: int | None = None,
        is_demo: bool | None = None,
        branch: str | None = None,
        priority: str | None = None,
        status: str | None = None,
        management_type: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        mrn_blind_idx: str | None = None,
        national_id_blind_idxs: list[str] | None = None,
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
        if is_demo is not None:
            clauses.append("is_demo = :is_demo")
            params["is_demo"] = bool(is_demo)
        if branch:
            clauses.append("branch = :branch")
            params["branch"] = branch
        if priority:
            clauses.append("priority = :priority")
            params["priority"] = priority
        if status:
            clauses.append("record_status = :status")
            params["status"] = status
        if management_type:
            clauses.append("management_type = :management_type")
            params["management_type"] = management_type
        if date_from:
            clauses.append("COALESCE(surgery_date, evaluation_date) >= :date_from")
            params["date_from"] = date_from
        if date_to:
            clauses.append("COALESCE(surgery_date, evaluation_date) <= :date_to")
            params["date_to"] = date_to
        if mrn_blind_idx:
            clauses.append("phi_mrn_blind_idx = :mrn_blind_idx")
            params["mrn_blind_idx"] = mrn_blind_idx
        if national_id_blind_idxs:
            if len(national_id_blind_idxs) == 1:
                clauses.append("phi_national_id_blind_idx = :nid_idx_0")
                params["nid_idx_0"] = national_id_blind_idxs[0]
            else:
                ph_names = []
                for idx_i, val_i in enumerate(national_id_blind_idxs):
                    pname = f"nid_idx_{idx_i}"
                    ph_names.append(f":{pname}")
                    params[pname] = val_i
                clauses.append(f"phi_national_id_blind_idx IN ({', '.join(ph_names)})")

        sql = text(
            "SELECT * FROM public.cardioasist_cases "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY COALESCE(surgery_date, evaluation_date) DESC, id DESC "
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
        is_demo: bool | None = None,
    ) -> dict[str, Any] | None:
        sets: list[str] = []
        params: dict[str, Any] = {"case_code": case_code.strip().upper()}
        for col, val in updates.items():
            if col not in CASE_MUTABLE_COLUMNS or col == "is_demo":
                continue
            if col in JSONB_CASE_COLUMNS:
                sets.append(f"{col} = CAST(:{col} AS jsonb)")
            else:
                sets.append(f"{col} = :{col}")
            params[col] = _prep_param(col, val)

        if not sets:
            return await self.get_case_by_code(
                case_code, owner_user_id=owner_user_id, is_demo=is_demo
            )

        sets.append("updated_at = now()")
        where = "case_code = :case_code AND deleted_at IS NULL"
        if owner_user_id is not None:
            where += " AND owner_user_id = :owner_user_id"
            params["owner_user_id"] = int(owner_user_id)
        if is_demo is not None:
            where += " AND is_demo = :is_demo"
            params["is_demo"] = bool(is_demo)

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
        is_demo: bool | None = None,
    ) -> bool:
        where = "case_code = :case_code AND deleted_at IS NULL"
        params: dict[str, Any] = {"case_code": case_code.strip().upper()}
        if owner_user_id is not None:
            where += " AND owner_user_id = :owner_user_id"
            params["owner_user_id"] = int(owner_user_id)
        if is_demo is not None:
            where += " AND is_demo = :is_demo"
            params["is_demo"] = bool(is_demo)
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
            if milestone in {"30d", "1m", "3m", "6m", "1a"}:
                sql = text(
                    "INSERT INTO public.cardioasist_followups "
                    "(case_id, milestone, followup_date, vital_status, nyha_class, "
                    "rutherford_grade, graft_patency, readmission, reintervention, "
                    "phi_notes_enc, extra_data) "
                    "VALUES (:case_id, :milestone, :followup_date, :vital_status, :nyha_class, "
                    ":rutherford_grade, :graft_patency, :readmission, :reintervention, "
                    ":phi_notes_enc, CAST(:extra_data AS jsonb)) "
                    "ON CONFLICT (case_id, milestone) "
                    "WHERE milestone IN ('30d', '1m', '3m', '6m', '1a') "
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
                        "SET mortality_30d = :m, updated_at = now() "
                        "WHERE id = :cid AND management_type = 'quirurgico'"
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
        is_demo: bool | None = None,
        branch: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> dict[str, Any]:
        clauses = ["deleted_at IS NULL"]
        params: dict[str, Any] = {}
        if owner_user_id is not None:
            clauses.append("owner_user_id = :owner_user_id")
            params["owner_user_id"] = int(owner_user_id)
        if is_demo is not None:
            clauses.append("is_demo = :is_demo")
            params["is_demo"] = bool(is_demo)
        if branch:
            clauses.append("branch = :branch")
            params["branch"] = branch
        if date_from:
            clauses.append("COALESCE(surgery_date, evaluation_date) >= :date_from")
            params["date_from"] = date_from
        if date_to:
            clauses.append("COALESCE(surgery_date, evaluation_date) <= :date_to")
            params["date_to"] = date_to
        where_all_sql = " AND ".join(clauses)
        where_sql = " AND ".join([*clauses, "management_type = 'quirurgico'"])

        sql_medical = text(
            "SELECT COUNT(*)::int AS medical_cases, "
            "COUNT(*) FILTER (WHERE branch = 'cardiac')::int AS med_cardiac, "
            "COUNT(*) FILTER (WHERE branch = 'vascular')::int AS med_vascular, "
            "COUNT(*) FILTER (WHERE management_plan = 'tratamiento_medico')::int AS plan_medico, "
            "COUNT(*) FILTER (WHERE management_plan = 'vigilancia')::int AS plan_vigilancia, "
            "COUNT(*) FILTER (WHERE management_plan = 'derivacion')::int AS plan_derivacion, "
            "COUNT(*) FILTER (WHERE management_plan = 'pendiente_decision')::int "
            "AS plan_pendiente, "
            "COUNT(*) FILTER (WHERE management_plan IS NULL)::int AS plan_sin_definir "
            f"FROM public.cardioasist_cases WHERE {where_all_sql} AND management_type = 'medico'"
        )
        sql_summary = text(
            f"SELECT "
            f"COUNT(*)::int AS total_cases, "
            f"COUNT(*) FILTER (WHERE evaluation_date IS NOT NULL OR case_code LIKE 'CM-%')::int "
            f"AS converted_cases, "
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
            f"SELECT to_char(date_trunc('month', COALESCE(surgery_date, evaluation_date)), "
            f"'YYYY-MM') AS ym, "
            f"COUNT(*)::int AS total, "
            f"COUNT(*) FILTER (WHERE branch = 'cardiac')::int AS cardiac, "
            f"COUNT(*) FILTER (WHERE branch = 'vascular')::int AS vascular "
            f"FROM public.cardioasist_cases WHERE {where_sql} "
            f"GROUP BY 1 ORDER BY 1 DESC LIMIT 12"
        )
        async with self._session_factory() as session:
            srow = (await session.execute(sql_summary, params)).first()
            mrows = (await session.execute(sql_monthly, params)).all()
            medrow = (await session.execute(sql_medical, params)).first()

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

        med = _row_to_dict(medrow) if medrow else {}
        medical_cases = int(med.get("medical_cases") or 0)

        return {
            "total_cases": total,
            "medical_cases": medical_cases,
            "registry_total": total + medical_cases,
            "medical_by_plan": {
                "tratamiento_medico": int(med.get("plan_medico") or 0),
                "vigilancia": int(med.get("plan_vigilancia") or 0),
                "derivacion": int(med.get("plan_derivacion") or 0),
                "pendiente_decision": int(med.get("plan_pendiente") or 0),
                "sin_definir": int(med.get("plan_sin_definir") or 0),
            },
            "medical_by_branch": {
                "cardiac": int(med.get("med_cardiac") or 0),
                "vascular": int(med.get("med_vascular") or 0),
            },
            "converted_to_surgery": int(s.get("converted_cases") or 0),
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
        is_demo: bool | None = None,
        branch: str | None = None,
        management_type: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["deleted_at IS NULL"]
        params: dict[str, Any] = {}
        if owner_user_id is not None:
            clauses.append("owner_user_id = :owner_user_id")
            params["owner_user_id"] = int(owner_user_id)
        if is_demo is not None:
            clauses.append("is_demo = :is_demo")
            params["is_demo"] = bool(is_demo)
        if branch:
            clauses.append("branch = :branch")
            params["branch"] = branch
        if management_type:
            clauses.append("management_type = :management_type")
            params["management_type"] = management_type
        if date_from:
            clauses.append("COALESCE(surgery_date, evaluation_date) >= :date_from")
            params["date_from"] = date_from
        if date_to:
            clauses.append("COALESCE(surgery_date, evaluation_date) <= :date_to")
            params["date_to"] = date_to

        sql = text(
            f"SELECT {_EXPORT_CASE_SQL_COLUMNS} "
            f"FROM public.cardioasist_cases WHERE {' AND '.join(clauses)} "
            "ORDER BY COALESCE(surgery_date, evaluation_date) ASC, case_code ASC"
        )
        async with self._session_factory() as session:
            rows = (await session.execute(sql, params)).all()
            return [_row_to_dict(r) for r in rows]

    async def list_followups_for_export(
        self,
        *,
        owner_user_id: int | None = None,
        is_demo: bool | None = None,
        branch: str | None = None,
        management_type: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["c.deleted_at IS NULL"]
        params: dict[str, Any] = {}
        if owner_user_id is not None:
            clauses.append("c.owner_user_id = :owner_user_id")
            params["owner_user_id"] = int(owner_user_id)
        if is_demo is not None:
            clauses.append("c.is_demo = :is_demo")
            params["is_demo"] = bool(is_demo)
        if branch:
            clauses.append("c.branch = :branch")
            params["branch"] = branch
        if management_type:
            clauses.append("c.management_type = :management_type")
            params["management_type"] = management_type
        if date_from:
            clauses.append("COALESCE(c.surgery_date, c.evaluation_date) >= :date_from")
            params["date_from"] = date_from
        if date_to:
            clauses.append("COALESCE(c.surgery_date, c.evaluation_date) <= :date_to")
            params["date_to"] = date_to

        sql = text(
            "SELECT c.case_code, f.milestone, "
            "(f.followup_date - COALESCE(c.surgery_date, c.evaluation_date))::int "
            "AS days_since_surgery, "
            "c.management_type, "
            "f.extra_data->>'lvef_pct' AS fu_lvef_pct, "
            "f.extra_data->>'clinical_status' AS fu_clinical_status, "
            "f.extra_data->>'therapy_adherence' AS fu_therapy_adherence, "
            "f.extra_data->>'therapy_change' AS fu_therapy_change, "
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
