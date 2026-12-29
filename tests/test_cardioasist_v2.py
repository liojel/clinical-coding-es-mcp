"""Pruebas completas de CardioAsist v2: PHI AES-256-GCM, auth aislada, CRUD, stats y export."""

from __future__ import annotations

import io
import statistics
import zipfile
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.clients.aemps_cima import AempsCimaClient
from app.config import Settings
from app.main import create_app
from app.repositories.cardioasist_repo import _EXPORT_CASE_SQL_COLUMNS
from app.security import (
    ADMIN_SESSION_COOKIE,
    CARDIOASIST_CLINICAL_COOKIE,
    CARDIOASIST_SESSION_COOKIE,
    resolve_admin_session_secret,
    resolve_session_secret,
    sign_admin_session,
    sign_cardioasist_session,
)
from app.services.cima_service import CimaService
from app.services.coding_service import CodingService
from app.services.phi_crypto import (
    PhiCipher,
    generate_phi_key,
    hash_clinical_password,
    verify_clinical_password,
)
from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client


class FakeCardioAsistRepo:
    def __init__(self) -> None:
        self.users: dict[int, dict[str, Any]] = {}
        self.cases: dict[str, dict[str, Any]] = {}
        self.followups: list[dict[str, Any]] = []
        self.audits: list[dict[str, Any]] = []
        self._user_seq = 1
        self._case_seq = 1
        self._fu_seq = 1
        self._counters: dict[tuple[str, int], int] = {}

    def seed_user(
        self,
        *,
        username: str,
        password: str,
        role: str = "surgeon",
        display_name: str = "Dra. Cardio",
        must_change_password: bool = False,
        plan_tier: str = "founder_courtesy",
        audit_status: str = "approved",
        email: str | None = None,
        country: str = "VE",
        license_number: str | None = None,
        trial_ends_at: str | None = None,
        is_early_adopter: bool = False,
        is_demo: bool = False,
        komodo_username: str | None = None,
        komodo_phone: str | None = None,
    ) -> dict[str, Any]:
        uid = self._user_seq
        self._user_seq += 1
        rec = {
            "id": uid,
            "username": username.lower(),
            "display_name": display_name,
            "role": role,
            "password_hash": hash_clinical_password(password),
            "linked_api_key_id": None,
            "is_active": True,
            "must_change_password": must_change_password,
            "email": email,
            "country": country,
            "specialty": "Cirugía Cardiovascular",
            "license_number": license_number,
            "audit_status": audit_status,
            "plan_tier": plan_tier,
            "billing_cycle": None,
            "is_early_adopter": is_early_adopter,
            "is_demo": is_demo,
            "trial_case_limit": 5,
            "trial_ends_at": trial_ends_at,
            "subscription_expires_at": None,
            "audit_notes": None,
            "komodo_username": komodo_username,
            "komodo_phone": komodo_phone,
            "last_login_at": None,
            "created_at": datetime.now(UTC).isoformat(),
        }
        self.users[uid] = rec
        return rec

    async def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        for u in self.users.values():
            if u["username"] == username.strip().lower():
                return dict(u)
        return None

    async def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        for u in self.users.values():
            if u.get("email") and str(u["email"]).lower() == email.strip().lower():
                return dict(u)
        return None

    async def get_user_by_identifier(self, identifier: str) -> dict[str, Any] | None:
        ident = identifier.strip().lower()
        for u in self.users.values():
            if u["username"] == ident or (u.get("email") and str(u["email"]).lower() == ident):
                return dict(u)
        return None

    async def get_user_by_license(self, country: str, license_number: str) -> dict[str, Any] | None:
        import re

        norm = re.sub(r"[^A-Za-z0-9]", "", license_number).upper()
        for u in self.users.values():
            if (u.get("country") or "").upper() == country.strip().upper() and u.get(
                "license_number"
            ):
                ul = re.sub(r"[^A-Za-z0-9]", "", str(u["license_number"])).upper()
                if ul == norm:
                    return dict(u)
        return None

    async def get_user_by_komodo_link(
        self, *, phone: str | None = None, username: str | None = None
    ) -> dict[str, Any] | None:
        for u in self.users.values():
            if phone and u.get("komodo_phone") == phone.strip():
                return dict(u)
            if (
                username
                and u.get("komodo_username")
                and (str(u["komodo_username"]).lower() == username.strip().lower())
            ):
                return dict(u)
        return None

    async def create_user(self, **kwargs: Any) -> dict[str, Any]:
        uid = self._user_seq
        self._user_seq += 1
        rec = {
            "id": uid,
            "is_active": True,
            "is_early_adopter": False,
            "is_demo": False,
            "billing_cycle": None,
            "subscription_expires_at": None,
            "audit_notes": None,
            "linked_api_key_id": None,
            "last_login_at": None,
            "created_at": datetime.now(UTC).isoformat(),
            **kwargs,
        }
        rec["username"] = str(rec["username"]).lower()
        self.users[uid] = rec
        return {k: v for k, v in rec.items() if k != "password_hash"}

    async def count_active_cases_for_user(
        self, user_id: int, *, is_demo: bool | None = None
    ) -> int:
        return sum(
            1
            for c in self.cases.values()
            if c["owner_user_id"] == int(user_id)
            and c.get("deleted_at") is None
            and (is_demo is None or bool(c.get("is_demo")) == bool(is_demo))
        )

    async def count_early_adopters(self) -> int:
        return sum(1 for u in self.users.values() if u.get("is_early_adopter"))

    async def list_users_with_case_counts(
        self, *, audit_status: str | None = None, plan_tier: str | None = None
    ) -> list[dict[str, Any]]:
        out = []
        for u in self.users.values():
            if audit_status and u.get("audit_status") != audit_status:
                continue
            if plan_tier and u.get("plan_tier") != plan_tier:
                continue
            item = {k: v for k, v in u.items() if k != "password_hash"}
            item["case_count"] = await self.count_active_cases_for_user(u["id"], is_demo=False)
            item["demo_case_count"] = await self.count_active_cases_for_user(u["id"], is_demo=True)
            out.append(item)
        return out

    async def admin_update_user(
        self, user_id: int, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        u = self.users.get(int(user_id))
        if not u:
            return None
        for k, v in updates.items():
            u[k] = v.isoformat() if hasattr(v, "isoformat") else v
        return {k: v for k, v in u.items() if k != "password_hash"}

    async def create_password_reset_token(
        self, *, user_id: int, token_hash: str, issued_by: str, expires_at: Any
    ) -> None:
        if not hasattr(self, "resets"):
            self.resets: dict[str, dict[str, Any]] = {}
        self.resets[token_hash] = {
            "user_id": int(user_id),
            "issued_by": issued_by,
            "expires_at": expires_at,
            "used_at": None,
        }

    async def consume_password_reset_token(self, token_hash: str) -> dict[str, Any] | None:
        resets = getattr(self, "resets", {})
        rec = resets.get(token_hash)
        if not rec or rec["used_at"] is not None or rec["expires_at"] <= datetime.now(UTC):
            return None
        rec["used_at"] = datetime.now(UTC)
        return {"id": 1, "user_id": rec["user_id"], "issued_by": rec["issued_by"]}

    async def subscription_reference_exists(self, payment_reference: str) -> bool:
        subs = getattr(self, "subscriptions", [])
        return any(s["payment_reference"] == payment_reference for s in subs)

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
        from datetime import timedelta

        if not hasattr(self, "subscriptions"):
            self.subscriptions: list[dict[str, Any]] = []
        u = self.users[int(user_id)]
        eff_ea = bool(u.get("is_early_adopter"))
        eff_plan = plan_tier
        if grant_early_adopter and not eff_ea:
            if await self.count_early_adopters() < max_early_slots:
                eff_ea = True
                eff_plan = "early_adopter"
        now = datetime.now(UTC)
        base = now
        if u.get("subscription_expires_at"):
            prev = datetime.fromisoformat(str(u["subscription_expires_at"]).replace("Z", "+00:00"))
            if prev > now:
                base = prev
        exp = base + timedelta(days=duration_days)
        u["plan_tier"] = eff_plan
        u["billing_cycle"] = billing_cycle
        u["is_early_adopter"] = eff_ea
        u["subscription_expires_at"] = exp.isoformat()
        sub = {
            "id": len(self.subscriptions) + 1,
            "user_id": int(user_id),
            "plan_tier": eff_plan,
            "billing_cycle": billing_cycle,
            "payment_method": payment_method,
            "payment_reference": payment_reference,
            "amount_usd": amount_usd,
            "amount_ves": amount_ves,
            "bcv_rate": bcv_rate,
            "currency": currency,
            "status": "confirmed",
            "period_end": exp.isoformat(),
            "payer_wallet": payer_wallet,
            "meta": meta or {},
            "created_at": now.isoformat(),
        }
        self.subscriptions.append(sub)
        return dict(sub)

    async def list_subscriptions_summary(
        self, *, days: int = 30, limit: int = 50
    ) -> dict[str, Any]:
        subs = getattr(self, "subscriptions", [])
        return {
            "window_days": days,
            "totals": {
                "sub_count": len(subs),
                "total_usd": sum(float(s["amount_usd"]) for s in subs),
            },
            "recent_subscriptions": [
                {**s, "username": self.users[s["user_id"]]["username"]}
                for s in list(reversed(subs))[:limit]
            ],
        }

    async def get_user_by_id(self, user_id: int) -> dict[str, Any] | None:
        u = self.users.get(int(user_id))
        return dict(u) if u else None

    async def update_password(
        self, user_id: int, password_hash: str, *, must_change_password: bool = False
    ) -> bool:
        if user_id not in self.users:
            return False
        self.users[user_id]["password_hash"] = password_hash
        self.users[user_id]["must_change_password"] = must_change_password
        return True

    async def touch_last_login(self, user_id: int) -> None:
        if user_id in self.users:
            self.users[user_id]["last_login_at"] = datetime.now(UTC).isoformat()

    async def reserve_next_case_code(
        self, year: int, prefix: str = "CV", is_demo: bool = False
    ) -> str:
        prefix = "CM" if str(prefix).upper() in {"CM", "QA-CM"} else "CV"
        is_demo = bool(is_demo)
        key = (prefix, int(year), is_demo)
        n = self._counters.get(key, 0) + 1
        self._counters[key] = n
        code_prefix = f"QA-{prefix}" if is_demo else prefix
        return f"{code_prefix}-{int(year):04d}-{n:04d}"

    async def create_case(
        self, *, case_code: str, owner_user_id: int, data: dict[str, Any]
    ) -> dict[str, Any]:
        cid = self._case_seq
        self._case_seq += 1
        bmi = None
        w, h = data.get("weight_kg"), data.get("height_cm")
        if w and h and h > 0:
            bmi = round(float(w) / ((float(h) / 100.0) ** 2), 1)
        sdate = data.get("surgery_date")
        edate = data.get("evaluation_date")
        row = {
            **data,
            "id": cid,
            "case_code": case_code,
            "owner_user_id": owner_user_id,
            "is_demo": bool(data.get("is_demo", False)),
            "management_type": data.get("management_type") or "quirurgico",
            "surgery_date": sdate.isoformat() if isinstance(sdate, date) else sdate,
            "evaluation_date": edate.isoformat() if isinstance(edate, date) else edate,
            "bmi": bmi,
            "deleted_at": None,
        }
        self.cases[case_code] = row
        return dict(row)

    async def get_case_by_code(
        self,
        case_code: str,
        *,
        owner_user_id: int | None = None,
        is_demo: bool | None = None,
    ) -> dict[str, Any] | None:
        row = self.cases.get(case_code.strip().upper())
        if not row or row.get("deleted_at") is not None:
            return None
        if owner_user_id is not None and row["owner_user_id"] != owner_user_id:
            return None
        if is_demo is not None and bool(row.get("is_demo")) != bool(is_demo):
            return None
        return dict(row)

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
        out = []
        for row in self.cases.values():
            if row.get("deleted_at") is not None:
                continue
            if owner_user_id is not None and row["owner_user_id"] != owner_user_id:
                continue
            if is_demo is not None and bool(row.get("is_demo")) != bool(is_demo):
                continue
            if branch and row["branch"] != branch:
                continue
            if priority and row["priority"] != priority:
                continue
            if status and row["record_status"] != status:
                continue
            if management_type and row.get("management_type", "quirurgico") != management_type:
                continue
            if mrn_blind_idx and row.get("phi_mrn_blind_idx") != mrn_blind_idx:
                continue
            if (
                national_id_blind_idxs
                and row.get("phi_national_id_blind_idx") not in set(national_id_blind_idxs)
            ):
                continue
            idx_date = row.get("surgery_date") or row.get("evaluation_date") or ""
            if date_from and idx_date < date_from.isoformat():
                continue
            if date_to and idx_date > date_to.isoformat():
                continue
            out.append(dict(row))
        return out[offset : offset + limit]

    async def update_case(
        self,
        *,
        case_code: str,
        owner_user_id: int | None,
        updates: dict[str, Any],
        is_demo: bool | None = None,
    ) -> dict[str, Any] | None:
        row = self.cases.get(case_code.strip().upper())
        if not row or row.get("deleted_at") is not None:
            return None
        if owner_user_id is not None and row["owner_user_id"] != owner_user_id:
            return None
        if is_demo is not None and bool(row.get("is_demo")) != bool(is_demo):
            return None
        for k, v in updates.items():
            row[k] = v.isoformat() if isinstance(v, date) else v
        return dict(row)

    async def soft_delete_case(
        self,
        *,
        case_code: str,
        owner_user_id: int | None,
        is_demo: bool | None = None,
    ) -> bool:
        row = self.cases.get(case_code.strip().upper())
        if not row or row.get("deleted_at") is not None:
            return False
        if owner_user_id is not None and row["owner_user_id"] != owner_user_id:
            return False
        if is_demo is not None and bool(row.get("is_demo")) != bool(is_demo):
            return False
        row["deleted_at"] = datetime.now(UTC).isoformat()
        return True

    async def list_followups_for_case(self, case_id: int) -> list[dict[str, Any]]:
        return [dict(f) for f in self.followups if f["case_id"] == case_id]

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
        for f in self.followups:
            if (
                f["case_id"] == case_id
                and milestone in {"30d", "1m", "3m", "6m", "1a"}
                and f["milestone"] == milestone
            ):
                f.update(
                    {
                        "followup_date": followup_date.isoformat(),
                        "vital_status": vital_status,
                        "nyha_class": nyha_class,
                        "rutherford_grade": rutherford_grade,
                        "graft_patency": graft_patency,
                        "readmission": readmission,
                        "reintervention": reintervention,
                        "phi_notes_enc": phi_notes_enc,
                        "extra_data": extra_data or {},
                    }
                )
                target = f
                break
        else:
            target = {
                "id": self._fu_seq,
                "case_id": case_id,
                "milestone": milestone,
                "followup_date": followup_date.isoformat(),
                "vital_status": vital_status,
                "nyha_class": nyha_class,
                "rutherford_grade": rutherford_grade,
                "graft_patency": graft_patency,
                "readmission": readmission,
                "reintervention": reintervention,
                "phi_notes_enc": phi_notes_enc,
                "extra_data": extra_data or {},
            }
            self._fu_seq += 1
            self.followups.append(target)

        if milestone == "30d" and vital_status in {"vivo", "fallecido"}:
            for c in self.cases.values():
                if c["id"] == case_id and c.get("management_type", "quirurgico") == "quirurgico":
                    c["mortality_30d"] = vital_status == "fallecido"
        return dict(target)

    async def get_stats(
        self,
        *,
        owner_user_id: int | None = None,
        is_demo: bool | None = None,
        branch: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> dict[str, Any]:
        all_rows = await self.list_cases(
            owner_user_id=owner_user_id,
            is_demo=is_demo,
            branch=branch,
            date_from=date_from,
            date_to=date_to,
        )
        rows = [r for r in all_rows if r.get("management_type", "quirurgico") == "quirurgico"]
        med_rows = [r for r in all_rows if r.get("management_type") == "medico"]
        total = len(rows)
        card = [r for r in rows if r["branch"] == "cardiac"]
        vasc = [r for r in rows if r["branch"] == "vascular"]
        mort_eval = [r for r in rows if r.get("mortality_30d") is not None]
        mort_obs = [r for r in mort_eval if r.get("mortality_30d") is True]
        converted = sum(
            1
            for r in rows
            if r.get("evaluation_date") is not None
            or str(r.get("case_code") or "").startswith("CM-")
        )
        es_vals = [r["euroscore2_pct"] for r in card if r.get("euroscore2_pct") is not None]
        oe_eval = [
            r
            for r in card
            if r.get("euroscore2_pct") is not None and r.get("mortality_30d") is not None
        ]
        oe_obs_pct = (
            round(sum(1 for r in oe_eval if r["mortality_30d"]) / len(oe_eval) * 100.0, 2)
            if oe_eval
            else None
        )
        oe_exp_avg = (
            round(sum(r["euroscore2_pct"] for r in oe_eval) / len(oe_eval), 2) if oe_eval else None
        )
        oe_ratio = (
            round(oe_obs_pct / oe_exp_avg, 2) if (oe_obs_pct is not None and oe_exp_avg) else None
        )

        def _mm(field: str) -> dict[str, float | None]:
            vals = [float(r[field]) for r in rows if r.get(field) is not None]
            if not vals:
                return {"mean": None, "median": None}
            return {
                "mean": round(statistics.mean(vals), 2),
                "median": round(statistics.median(vals), 2),
            }

        def _comp(field: str) -> float:
            return round(sum(1 for r in rows if r.get(field)) / total * 100.0, 2) if total else 0.0

        return {
            "total_cases": total,
            "medical_cases": len(med_rows),
            "registry_total": total + len(med_rows),
            "medical_by_plan": {
                "tratamiento_medico": sum(
                    1 for r in med_rows if r.get("management_plan") == "tratamiento_medico"
                ),
                "vigilancia": sum(1 for r in med_rows if r.get("management_plan") == "vigilancia"),
                "derivacion": sum(1 for r in med_rows if r.get("management_plan") == "derivacion"),
                "pendiente_decision": sum(
                    1 for r in med_rows if r.get("management_plan") == "pendiente_decision"
                ),
                "sin_definir": sum(1 for r in med_rows if not r.get("management_plan")),
            },
            "medical_by_branch": {
                "cardiac": sum(1 for r in med_rows if r["branch"] == "cardiac"),
                "vascular": sum(1 for r in med_rows if r["branch"] == "vascular"),
            },
            "converted_to_surgery": converted,
            "by_branch": {"cardiac": len(card), "vascular": len(vasc)},
            "by_priority": {
                "electiva": sum(1 for r in rows if r["priority"] == "electiva"),
                "urgencia": sum(1 for r in rows if r["priority"] == "urgencia"),
                "emergencia": sum(1 for r in rows if r["priority"] == "emergencia"),
            },
            "by_month": [],
            "mortality": {
                "evaluated_n": len(mort_eval),
                "observed_n": len(mort_obs),
                "observed_30d_pct": round(len(mort_obs) / len(mort_eval) * 100.0, 2)
                if mort_eval
                else None,
                "expected_euroscore2_avg_pct": round(sum(es_vals) / len(es_vals), 2)
                if es_vals
                else None,
                "oe_evaluated_n": len(oe_eval),
                "oe_ratio": oe_ratio,
            },
            "complication_rates_pct": {
                "bleeding_reop": _comp("comp_bleeding_reop"),
                "postop_afib": _comp("comp_postop_afib"),
                "aki": _comp("comp_aki"),
                "infection_mediast": _comp("comp_infection_mediast"),
                "stroke_tia": _comp("comp_stroke_tia"),
                "graft_thrombosis": _comp("comp_graft_thrombosis"),
                "major_amputation": _comp("comp_major_amputation"),
            },
            "durations": {
                "surgery_duration_min": _mm("surgery_duration_min"),
                "cpb_time_min": _mm("cpb_time_min"),
                "cross_clamp_time_min": _mm("cross_clamp_time_min"),
                "icu_days": _mm("icu_days"),
                "hospital_los_days": _mm("hospital_los_days"),
                "ventilation_hours": _mm("ventilation_hours"),
            },
        }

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
        allowed_cols = [c.strip() for c in _EXPORT_CASE_SQL_COLUMNS.split(",")]
        rows = await self.list_cases(
            owner_user_id=owner_user_id,
            is_demo=is_demo,
            branch=branch,
            management_type=management_type,
            date_from=date_from,
            date_to=date_to,
        )
        return [{c: r.get(c) for c in allowed_cols} for r in rows]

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
        valid_cases = {
            r["id"]: r
            for r in await self.list_cases(
                owner_user_id=owner_user_id,
                is_demo=is_demo,
                branch=branch,
                management_type=management_type,
                date_from=date_from,
                date_to=date_to,
            )
        }
        out = []
        for f in self.followups:
            c = valid_cases.get(f["case_id"])
            if not c:
                continue
            ref_date = c.get("surgery_date") or c["evaluation_date"]
            delta = (date.fromisoformat(f["followup_date"]) - date.fromisoformat(ref_date)).days
            ed = f.get("extra_data") or {}
            out.append(
                {
                    "case_code": c["case_code"],
                    "milestone": f["milestone"],
                    "days_since_surgery": delta,
                    "management_type": c.get("management_type", "quirurgico"),
                    "fu_lvef_pct": ed.get("lvef_pct"),
                    "fu_clinical_status": ed.get("clinical_status"),
                    "fu_therapy_adherence": ed.get("therapy_adherence"),
                    "fu_therapy_change": ed.get("therapy_change"),
                    "vital_status": f["vital_status"],
                    "nyha_class": f["nyha_class"],
                    "rutherford_grade": f["rutherford_grade"],
                    "graft_patency": f["graft_patency"],
                    "readmission": f["readmission"],
                    "reintervention": f["reintervention"],
                }
            )
        return out

    async def record_audit(self, **kwargs: Any) -> None:
        self.audits.append(kwargs)


def _build_test_app() -> tuple[Any, FakeCardioAsistRepo, PhiCipher]:
    phi_key = generate_phi_key()
    cipher = PhiCipher(phi_key)
    repo = FakeCardioAsistRepo()
    repo.seed_user(username="dra.cardio", password="StrongPassword123!", role="surgeon")
    repo.seed_user(username="otra.doc", password="OtherPassword456!", role="surgeon")

    cfg = Settings(
        api_key="master_secret_for_ops_only",
        cardioasist_session_secret="colleague_hmac_secret_32b_value",
        admin_session_secret="admin_hmac_secret_32b_value_xyz",
        cardioasist_clinical_session_secret="clinical_hmac_secret_32b_value",
        cardioasist_phi_key=phi_key,
        cardioasist_cookie_secure=True,
        komodo_sso_secret="sso_test_secret_32b_value_for_tests",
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
    )
    return app, repo, cipher


def test_phi_cipher_aes256gcm_rotation_aad_and_scrypt() -> None:
    k1 = generate_phi_key()
    k2 = generate_phi_key()
    c1 = PhiCipher(k1)
    token = c1.encrypt_field("María Rodríguez", case_code="CV-2026-0001", field_name="full_name")
    assert token and token.startswith("v1:")
    assert "Rodríguez" not in token
    assert (
        c1.decrypt_field(token, case_code="CV-2026-0001", field_name="full_name")
        == "María Rodríguez"
    )

    # AAD manipulado debe fallar
    with pytest.raises(ValueError):
        c1.decrypt_field(token, case_code="CV-2026-0002", field_name="full_name")

    # Rotación con llave legacy
    c2 = PhiCipher(k2, legacy_keys_b64=k1)
    assert (
        c2.decrypt_field(token, case_code="CV-2026-0001", field_name="full_name")
        == "María Rodríguez"
    )

    # Blind index insensible a espacios/guiones/mayúsculas
    assert c1.blind_index("HC-001 234") == c1.blind_index("hc001234")

    # Hashing scrypt
    h = hash_clinical_password("ClaveSegura99!")
    assert h.startswith("scrypt$")
    assert verify_clinical_password("ClaveSegura99!", h) is True
    assert verify_clinical_password("Incorrecta99!", h) is False


def test_clinical_auth_isolation_csrf_and_bruteforce() -> None:
    app, _, _ = _build_test_app()
    cfg = app.state.settings

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        # Sin sesión -> 401 + no-store + noindex
        r = c.get("/v1/cardioasist/cases")
        assert r.status_code == 401
        assert "no-store" in r.headers.get("cache-control", "")
        assert "noindex" in r.headers.get("x-robots-tag", "")

        # Cookie de colega (kmd_ca_session) NO da acceso clínico
        col_tok = sign_cardioasist_session(
            1, resolve_session_secret(cfg.cardioasist_session_secret, cfg.api_key)
        )
        c.cookies.set(CARDIOASIST_SESSION_COOKIE, col_tok, path="/")
        assert c.get("/v1/cardioasist/cases").status_code == 401
        c.cookies.clear()

        # Cookie de admin (/ops/) NO da acceso clínico
        adm_tok, _ = sign_admin_session(
            cfg.api_key, resolve_admin_session_secret(cfg.admin_session_secret, cfg.api_key)
        )
        c.cookies.set(ADMIN_SESSION_COOKIE, adm_tok, path="/v1/admin")
        assert c.get("/v1/cardioasist/cases").status_code == 401
        c.cookies.clear()

        # Origen CSRF ajeno bloqueado
        bad_origin = c.post(
            "/v1/cardioasist/clinical/login",
            json={"username": "dra.cardio", "password": "StrongPassword123!"},
            headers={"Origin": "https://evil.example"},
        )
        assert bad_origin.status_code == 403

        # Anti-bruteforce: 5 fallos -> 429 lockout
        for i in range(5):
            rf = c.post(
                "/v1/cardioasist/clinical/login",
                json={"username": "dra.cardio", "password": "WrongPassword!"},
            )
            assert rf.status_code == (429 if i == 4 else 401)


def test_validation_error_suppresses_phi_input_and_full_crud_stats_export() -> None:
    app, repo, _ = _build_test_app()
    secret_name = "Paciente Super Secreto Prueba"
    secret_mrn = "HC-99887766"
    secret_hospital = "Clínica Privada XYZ"
    secret_note = "Nota evolutiva confidencial Dr. Fulano"

    with TestClient(app, base_url="https://salud.komodohosting.cloud") as c:
        login = c.post(
            "/v1/cardioasist/clinical/login",
            json={"username": "dra.cardio", "password": "StrongPassword123!"},
        )
        assert login.status_code == 200
        sc = login.headers.get("set-cookie", "")
        assert CARDIOASIST_CLINICAL_COOKIE in sc
        assert "httponly" in sc.lower()
        assert "secure" in sc.lower()
        assert "samesite=strict" in sc.lower()
        assert "path=/v1/cardioasist" in sc.lower()

        # Supresión de 'input' en RequestValidationError (422)
        bad_422 = c.post(
            "/v1/cardioasist/cases",
            json={
                "full_name": secret_name,
                "medical_record": secret_mrn,
                "age_years": 999,  # inválido
                "sex": "F",
                "branch": "cardiac",
                "priority": "electiva",
                "primary_dx_code": "I35.0",
                "primary_dx_label": "Estenosis aórtica",
                "surgery_date": "2026-12-20",
                "primary_proc_code": "02RF0JZ",
                "primary_proc_label": "Sustitución válvula aórtica",
                "approach": "esternotomia",
            },
        )
        assert bad_422.status_code == 422
        assert secret_name not in bad_422.text
        assert secret_mrn not in bad_422.text
        assert "input" not in bad_422.text

        # Crear caso CARDÍACO
        r_card = c.post(
            "/v1/cardioasist/cases",
            json={
                "record_status": "completed",
                "full_name": secret_name,
                "medical_record": secret_mrn,
                "hospital": secret_hospital,
                "age_years": 68,
                "sex": "M",
                "weight_kg": 80,
                "height_cm": 175,
                "branch": "cardiac",
                "priority": "electiva",
                "primary_dx_code": "I35.0",
                "primary_dx_label": "Estenosis aórtica",
                "comorb_hta": True,
                "euroscore2_pct": 5.0,
                "lvef_pct": 55,
                "nyha_class": 3,
                "surgery_date": "2026-12-10",
                "primary_proc_code": "02RF0JZ",
                "primary_proc_label": "Sustitución válvula aórtica",
                "approach": "esternotomia",
                "surgery_duration_min": 210,
                "cpb_time_min": 95,
                "cross_clamp_time_min": 72,
                "icu_days": 2.0,
                "hospital_los_days": 7.0,
                "comp_postop_afib": True,
                "discharge_status": "vivo",
                "evolution_notes": secret_note,
                "extra_protocol_data": {"biomarcador_estudio": "42.5"},
            },
        )
        assert r_card.status_code == 201
        card_case = r_card.json()["case"]
        cc1 = card_case["case_code"]
        assert cc1 == "CV-2026-0001"
        assert card_case["bmi"] == 26.1
        # En el almacén interno los campos PHI están cifrados (nunca en claro)
        raw_stored = repo.cases[cc1]
        assert secret_name not in str(raw_stored["phi_full_name_enc"])
        assert secret_mrn not in str(raw_stored["phi_medical_record_enc"])
        assert secret_note not in str(raw_stored["phi_evolution_notes_enc"])

        # Seguimiento 30d -> sincroniza mortality_30d = False
        rfu = c.post(
            f"/v1/cardioasist/cases/{cc1}/followups",
            json={
                "milestone": "30d",
                "followup_date": "2026-12-23",
                "vital_status": "vivo",
                "nyha_class": 1,
                "notes": "Control telefónico secreto",
            },
        )
        assert rfu.status_code == 200
        assert repo.cases[cc1]["mortality_30d"] is False

        # Crear caso VASCULAR
        r_vasc = c.post(
            "/v1/cardioasist/cases",
            json={
                "record_status": "completed",
                "full_name": "Otro Paciente Reservado",
                "medical_record": "HC-11223344",
                "hospital": "Centro Vascular B",
                "age_years": 72,
                "sex": "F",
                "branch": "vascular",
                "priority": "urgencia",
                "primary_dx_code": "I70.21",
                "primary_dx_label": "Isquemia crónica de extremidad",
                "vascular_territory": "femoropopliteo",
                "rutherford_grade": 4,
                "fontaine_stage": "III",
                "preop_abi": 0.42,
                "surgery_date": "2026-12-15",
                "primary_proc_code": "047K3DZ",
                "primary_proc_label": "Angioplastia femoral",
                "approach": "endovascular",
                "surgery_duration_min": 90,
                "icu_days": 0.5,
                "hospital_los_days": 3.0,
                "discharge_status": "vivo",
                "mortality_30d": False,
            },
        )
        assert r_vasc.status_code == 201
        cc2 = r_vasc.json()["case"]["case_code"]
        assert cc2 == "CV-2026-0002"

        # Consulta de referencia CIE-10 desde sesión clínica funciona sin segundo login
        ref_cie = c.get(
            "/v1/cardioasist/cie10/search", params={"query": "diabetes", "code_type": "diagnostico"}
        )
        assert ref_cie.status_code == 200

        # Estadísticas quirúrgicas
        st = c.get("/v1/cardioasist/stats")
        assert st.status_code == 200
        stats = st.json()
        assert stats["total_cases"] == 2
        assert stats["by_branch"] == {"cardiac": 1, "vascular": 1}
        assert stats["mortality"]["observed_30d_pct"] == 0.0
        assert stats["mortality"]["expected_euroscore2_avg_pct"] == 5.0
        assert stats["mortality"]["oe_ratio"] == 0.0
        assert stats["complication_rates_pct"]["postop_afib"] == 50.0
        assert stats["durations"]["surgery_duration_min"]["median"] == 150.0

        # Exportación XLSX anonimizada (3 hojas + proto_* + CERO PHI)
        ex_xlsx = c.get("/v1/cardioasist/export", params={"format": "xlsx"})
        assert ex_xlsx.status_code == 200
        wb = load_workbook(io.BytesIO(ex_xlsx.content), read_only=True)
        assert wb.sheetnames == ["Casos_Anonimizados", "Seguimientos", "Diccionario_Variables"]
        all_text_parts: list[str] = []
        for name in wb.sheetnames:
            for row in wb[name].iter_rows(values_only=True):
                all_text_parts.extend(str(x) for x in row if x is not None)
        joined_xlsx = " | ".join(all_text_parts)
        assert cc1 in joined_xlsx and cc2 in joined_xlsx
        assert "proto_biomarcador_estudio" in joined_xlsx
        for forbidden in (
            secret_name,
            secret_mrn,
            secret_hospital,
            secret_note,
            "Otro Paciente Reservado",
            "HC-11223344",
            "Control telefónico secreto",
        ):
            assert forbidden not in joined_xlsx

        # Exportación CSV y ZIP anonimizados
        ex_csv = c.get("/v1/cardioasist/export", params={"format": "csv"})
        assert ex_csv.status_code == 200
        csv_text = ex_csv.content.decode("utf-8-sig")
        assert cc1 in csv_text and "proto_biomarcador_estudio" in csv_text
        assert secret_name not in csv_text and secret_mrn not in csv_text

        ex_zip = c.get("/v1/cardioasist/export", params={"format": "zip"})
        assert ex_zip.status_code == 200
        with zipfile.ZipFile(io.BytesIO(ex_zip.content)) as zf:
            assert set(zf.namelist()) == {
                "casos_anonimizados.csv",
                "seguimientos_anonimizados.csv",
                "diccionario_variables.csv",
            }
            for fname in zf.namelist():
                txt = zf.read(fname).decode("utf-8-sig")
                assert secret_name not in txt and secret_mrn not in txt

        # OpenAPI público NO expone rutas clínicas privadas
        openapi = c.get("/openapi.json").json()
        assert not any(p.startswith("/v1/cardioasist/cases") for p in openapi["paths"])

        # Soft-delete y logout
        assert c.delete(f"/v1/cardioasist/cases/{cc2}").status_code == 200
        assert c.get(f"/v1/cardioasist/cases/{cc2}").status_code == 404
        assert c.post("/v1/cardioasist/clinical/logout").status_code == 200
        assert c.get("/v1/cardioasist/cases").status_code == 401
