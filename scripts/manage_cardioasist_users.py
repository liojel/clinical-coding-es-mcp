"""CLI administrativa para provisionar y gestionar usuarios clínicos de CardioAsist v2."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.db import DatabaseManager  # noqa: E402
from app.repositories.cardioasist_repo import CardioAsistRepository  # noqa: E402
from app.services.phi_crypto import hash_clinical_password  # noqa: E402


def _read_or_generate_password(args: argparse.Namespace) -> tuple[str, str | None]:
    if getattr(args, "password_file", None):
        pwd = Path(args.password_file).read_text(encoding="utf-8").strip()
        if len(pwd) < 8:
            raise SystemExit("La contraseña en --password-file debe tener al menos 8 caracteres.")
        return pwd, None
    out_path = getattr(args, "generate_password_to", None)
    if out_path:
        pwd = secrets.token_urlsafe(18)
        target = Path(out_path)
        fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"{pwd}\n")
        return pwd, str(target)
    raise SystemExit("Indica --password-file o --generate-password-to (cero secretos por argv).")


async def _run(args: argparse.Namespace) -> int:
    cfg = get_settings()
    db = DatabaseManager(cfg.database_url)
    repo = CardioAsistRepository(db.session_factory)
    try:
        if args.command == "create":
            existing = await repo.get_user_by_username(args.username)
            if existing is not None:
                print(
                    json.dumps(
                        {
                            "status": "exists",
                            "user_id": existing["id"],
                            "username": existing["username"],
                        },
                        ensure_ascii=False,
                    )
                )
                return 0
            password, written_to = _read_or_generate_password(args)
            created = await repo.create_user(
                username=args.username,
                display_name=args.display_name,
                password_hash=hash_clinical_password(password),
                role=args.role,
                linked_api_key_id=args.linked_api_key_id,
                must_change_password=not args.no_force_change,
                email=args.email,
                country=args.country,
                specialty=args.specialty,
                license_number=args.license_number,
                audit_status=args.audit_status,
                plan_tier=args.plan_tier,
                komodo_username=args.komodo_username,
                komodo_phone=args.komodo_phone,
            )
            print(
                json.dumps(
                    {
                        "status": "created",
                        "user": created,
                        "password_written_to": written_to,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "list":
            rows = await repo.list_users()
            print(json.dumps({"count": len(rows), "users": rows}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "reset-password":
            user = await repo.get_user_by_username(args.username)
            if user is None:
                raise SystemExit("Usuario no encontrado.")
            password, written_to = _read_or_generate_password(args)
            await repo.update_password(
                int(user["id"]),
                hash_clinical_password(password),
                must_change_password=not args.no_force_change,
            )
            print(
                json.dumps(
                    {
                        "status": "password_reset",
                        "username": user["username"],
                        "password_written_to": written_to,
                    },
                    ensure_ascii=False,
                )
            )
            return 0

        if args.command == "set-active":
            user = await repo.get_user_by_username(args.username)
            if user is None:
                raise SystemExit("Usuario no encontrado.")
            active = args.active == "true"
            await repo.set_user_active(int(user["id"]), active)
            print(
                json.dumps(
                    {"status": "updated", "username": user["username"], "is_active": active},
                    ensure_ascii=False,
                )
            )
            return 0

        return 2
    finally:
        await db.dispose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gestión de usuarios clínicos CardioAsist v2 (sin auto-registro público)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create", help="Crea una cuenta clínica.")
    p_create.add_argument("--username", required=True)
    p_create.add_argument("--display-name", required=True)
    p_create.add_argument(
        "--role",
        choices=["surgeon", "researcher", "admin", "superadmin"],
        default="surgeon",
    )
    p_create.add_argument("--email", default=None)
    p_create.add_argument("--country", default="VE")
    p_create.add_argument("--specialty", default="Cirugía Cardiovascular")
    p_create.add_argument("--license-number", default=None)
    p_create.add_argument(
        "--audit-status",
        choices=["pending_audit", "approved", "resident_verified", "suspended"],
        default="approved",
    )
    p_create.add_argument(
        "--plan-tier",
        choices=["founder_courtesy", "trial", "resident", "early_adopter", "pro"],
        default="founder_courtesy",
    )
    p_create.add_argument("--komodo-username", default=None)
    p_create.add_argument("--komodo-phone", default=None)
    p_create.add_argument("--linked-api-key-id", type=int, default=None)
    p_create.add_argument("--password-file", default=None)
    p_create.add_argument("--generate-password-to", default=None)
    p_create.add_argument("--no-force-change", action="store_true")

    sub.add_parser("list", help="Lista cuentas clínicas (sin hashes).")

    p_reset = sub.add_parser("reset-password", help="Resetea contraseña clínica.")
    p_reset.add_argument("--username", required=True)
    p_reset.add_argument("--password-file", default=None)
    p_reset.add_argument("--generate-password-to", default=None)
    p_reset.add_argument("--no-force-change", action="store_true")

    p_act = sub.add_parser("set-active", help="Activa o desactiva cuenta clínica.")
    p_act.add_argument("--username", required=True)
    p_act.add_argument("--active", choices=["true", "false"], required=True)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
