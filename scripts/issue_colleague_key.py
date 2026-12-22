"""CLI administrativa para emitir, listar y revocar llaves nominativas CardioAsist."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.db import DatabaseManager  # noqa: E402
from app.repositories.billing_repo import BillingRepository  # noqa: E402
from app.services.crypto_billing import generate_api_key  # noqa: E402


async def _run(args: argparse.Namespace) -> int:
    cfg = get_settings()
    db = DatabaseManager(cfg.database_url)
    repo = BillingRepository(db.session_factory)
    try:
        if args.command == "issue":
            raw_key, key_prefix, key_hash = generate_api_key()
            created = await repo.create_colleague_api_key(
                key_prefix=key_prefix,
                key_hash=key_hash,
                client_label=args.label,
                monthly_quota=args.quota,
                duration_days=args.days,
                client_channel=args.channel,
            )
            print(
                json.dumps(
                    {
                        **created,
                        "api_key": raw_key,
                        "warning": "Guarda esta llave ahora: solo se muestra una vez.",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "list":
            rows = await repo.list_api_keys(channel=args.channel or None)
            print(json.dumps({"count": len(rows), "keys": rows}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "revoke":
            count = await repo.revoke_api_key(
                key_prefix=args.prefix,
                api_key_id=args.id,
            )
            print(json.dumps({"revoked": count}, ensure_ascii=False))
            return 0 if count > 0 else 1

        return 2
    finally:
        await db.dispose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gestión de llaves nominativas CardioAsist (public.api_keys)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_issue = sub.add_parser("issue", help="Emite una nueva llave nominativa 'custom'.")
    p_issue.add_argument("--label", required=True, help="Nombre/etiqueta del colega.")
    p_issue.add_argument("--quota", type=int, default=3000, help="Cuota mensual (def. 3000).")
    p_issue.add_argument("--days", type=int, default=120, help="Vigencia en días (def. 120).")
    p_issue.add_argument(
        "--channel",
        default="cardioasist_colleague",
        help="Canal operativo (def. cardioasist_colleague).",
    )

    p_list = sub.add_parser("list", help="Lista llaves registradas (sin secretos).")
    p_list.add_argument("--channel", default="", help="Filtrar por client_channel.")

    p_revoke = sub.add_parser("revoke", help="Revoca inmediatamente una llave.")
    p_revoke.add_argument("--prefix", default=None, help="Prefijo seguro (ej. kmd_clin_abcd...).")
    p_revoke.add_argument("--id", type=int, default=None, help="ID numérico en api_keys.")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
