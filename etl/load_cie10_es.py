"""Script ETL en streaming para tablas oficiales CIE-10-ES (CSV/TSV o Excel .xlsx eCIE-Maps).

Ejemplo de uso:
    python -m etl.load_cie10_es --file data/raw/cie10_es/dx_2026.xlsx --type diagnostico --dry-run
    python -m etl.load_cie10_es --file data/raw/cie10_es/pcs_2026.xlsx --type procedimiento
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from etl.common import (
    compute_sha256,
    get_sync_connection,
    normalize_code_compact,
    open_tabular_stream,
    parse_bool,
    parse_json_object,
    parse_pipe_list,
    pick_column,
    resolve_database_url,
    upsert_catalog_metadata,
)

logger = logging.getLogger("etl.cie10_es")

DEFAULT_EDITION = "CIE-10-ES 6ª edición (Enero 2026)"
DEFAULT_SOURCE = "Ministerio de Sanidad de España (eCIEmaps)"

CODE_ALIASES = ("codigo", "code", "cod", "codigo_cie10", "cie10", "icd10_code")
TITLE_ALIASES = ("descripcion", "description", "titulo", "title", "literal", "descriptor")
PARENT_ALIASES = ("padre", "parent", "parent_code", "codigo_padre", "categoria_padre")
CHAPTER_ALIASES = ("capitulo", "chapter", "cap")
SECTION_ALIASES = ("seccion", "section", "grupo")
BILLABLE_ALIASES = ("nodo_final", "final", "billable", "facturable", "es_final", "valido", "leaf")
SEVENTH_FLAG_ALIASES = (
    "requiere_7_caracter",
    "requires_seventh_char",
    "septimo_caracter",
    "seventh_char",
    "ext_7",
)
SEVENTH_NOTES_ALIASES = ("notas_7_caracter", "seventh_char_notes", "reglas_7_caracter")
EXCLUDES1_ALIASES = ("excluye1", "excluye_1", "excludes1", "excludes_1")
EXCLUDES2_ALIASES = ("excluye2", "excluye_2", "excludes2", "excludes_2")
INCLUDES_ALIASES = ("incluye", "includes", "includes_notes", "notas_incluye")

MARKER_COLUMNS = (
    "manifestacion",
    "perinatal",
    "pediatrico",
    "obstetrico",
    "adulto",
    "mujer",
    "hombre",
    "poa_exento",
    "dp_no_principal",
    "vcdp",
)

_SECTION_RANGE_RE = re.compile(r"^[A-Z0-9]{3}-[A-Z0-9]{3}$")


def infer_parent_code(code: str, code_type: str) -> str | None:
    """Infiere un código padre probable cuando la tabla fuente no lo incluye."""
    cleaned = code.strip().upper()
    if cleaned.startswith("CAP.") or _SECTION_RANGE_RE.match(cleaned):
        return None
    if code_type == "procedimiento":
        compact = normalize_code_compact(cleaned)
        return compact[:-1] if len(compact) > 3 else None

    if "." in cleaned:
        prefix, suffix = cleaned.split(".", 1)
        if len(suffix) > 1:
            return f"{prefix}.{suffix[:-1]}"
        return prefix
    if len(cleaned) > 3:
        return cleaned[:-1]
    return None


def _extract_markers(row: dict[str, str]) -> dict[str, Any]:
    markers: dict[str, Any] = {}
    for col in MARKER_COLUMNS:
        raw = row.get(col, "").strip()
        if raw:
            markers[col] = parse_bool(raw, default=True) if raw in {"0", "1"} else raw
    return markers


def _row_to_cie10_record(
    row: dict[str, str],
    *,
    code_type: str,
    edition: str,
    source: str,
    current_chapter: str | None = None,
    current_section: str | None = None,
) -> dict[str, Any] | None:
    code = pick_column(row, CODE_ALIASES).upper()
    title = pick_column(row, TITLE_ALIASES)
    if not code or not title:
        return None

    code_compact = normalize_code_compact(code)
    parent_code = pick_column(row, PARENT_ALIASES).upper() or infer_parent_code(code, code_type)
    chapter = pick_column(row, CHAPTER_ALIASES) or current_chapter
    section = pick_column(row, SECTION_ALIASES) or current_section
    billable = parse_bool(pick_column(row, BILLABLE_ALIASES), default=True)
    seventh_notes = parse_json_object(pick_column(row, SEVENTH_NOTES_ALIASES))
    requires_seventh_char = parse_bool(
        pick_column(row, SEVENTH_FLAG_ALIASES),
        default=bool(seventh_notes),
    )
    excludes1 = parse_pipe_list(pick_column(row, EXCLUDES1_ALIASES))
    excludes2 = parse_pipe_list(pick_column(row, EXCLUDES2_ALIASES))
    includes_notes = parse_pipe_list(pick_column(row, INCLUDES_ALIASES))
    extra_notes = _extract_markers(row)

    search_parts = [code, code_compact, title, *includes_notes]
    search_text = " ".join(part for part in search_parts if part)

    return {
        "code": code,
        "code_compact": code_compact,
        "code_type": code_type,
        "title": title,
        "parent_code": parent_code,
        "chapter": chapter,
        "section": section,
        "billable": billable,
        "requires_seventh_char": requires_seventh_char,
        "seventh_char_notes": seventh_notes,
        "excludes1": excludes1,
        "excludes2": excludes2,
        "includes_notes": includes_notes,
        "extra_notes": extra_notes,
        "edition": edition,
        "source": source,
        "search_text": search_text,
    }


def iter_cie10_rows(
    file_path: Path,
    *,
    code_type: str,
    edition: str = DEFAULT_EDITION,
    source: str = DEFAULT_SOURCE,
    delimiter: str = "auto",
    sheet_name: str | None = None,
    stats_out: dict[str, Any] | None = None,
) -> Iterator[dict[str, Any]]:
    """Genera registros CIE-10-ES en streaming (CSV/TSV o Excel .xlsx)."""
    if code_type not in {"diagnostico", "procedimiento"}:
        raise ValueError("El tipo debe ser 'diagnostico' o 'procedimiento'.")
    if not file_path.exists():
        raise FileNotFoundError(f"No existe el archivo fuente: {file_path}")

    sha256 = compute_sha256(file_path)
    parsed = 0
    skipped = 0
    current_chapter: str | None = None
    current_section: str | None = None

    with open_tabular_stream(
        file_path,
        delimiter=delimiter,
        sheet_name=sheet_name,
    ) as (source_name, encoding, sep, row_iter):
        for raw_row in row_iter:
            raw_code = pick_column(raw_row, CODE_ALIASES).upper()
            raw_title = pick_column(raw_row, TITLE_ALIASES)
            if raw_code.startswith("CAP.") and raw_title:
                current_chapter = f"{raw_code} {raw_title}"
                current_section = None
            elif _SECTION_RANGE_RE.match(raw_code) and raw_title:
                current_section = f"{raw_code} {raw_title}"

            record = _row_to_cie10_record(
                raw_row,
                code_type=code_type,
                edition=edition,
                source=source,
                current_chapter=current_chapter,
                current_section=current_section,
            )
            if record is None:
                skipped += 1
                continue
            parsed += 1
            yield record

        if stats_out is not None:
            stats_out.update(
                {
                    "file": source_name,
                    "sha256": sha256,
                    "encoding": encoding,
                    "delimiter": "\\t" if sep == "\t" else sep,
                    "parsed_records": parsed,
                    "skipped_rows": skipped,
                    "code_type": code_type,
                }
            )


def parse_cie10_rows(
    file_path: Path,
    *,
    code_type: str,
    edition: str = DEFAULT_EDITION,
    source: str = DEFAULT_SOURCE,
    delimiter: str = "auto",
    sheet_name: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parsea un archivo CIE-10-ES a lista (uso recomendado en tests y muestras pequeñas)."""
    stats: dict[str, Any] = {}
    records = list(
        iter_cie10_rows(
            file_path,
            code_type=code_type,
            edition=edition,
            source=source,
            delimiter=delimiter,
            sheet_name=sheet_name,
            stats_out=stats,
        )
    )
    return records, stats


def _record_to_params(item: dict[str, Any]) -> tuple[Any, ...]:
    return (
        item["code"],
        item["code_compact"],
        item["code_type"],
        item["title"],
        item["parent_code"],
        item["chapter"],
        item["section"],
        item["billable"],
        item["requires_seventh_char"],
        json.dumps(item["seventh_char_notes"], ensure_ascii=False),
        json.dumps(item["excludes1"], ensure_ascii=False),
        json.dumps(item["excludes2"], ensure_ascii=False),
        json.dumps(item["includes_notes"], ensure_ascii=False),
        json.dumps(item["extra_notes"], ensure_ascii=False),
        item["edition"],
        item["source"],
        item["search_text"],
    )


def load_cie10_file(
    file_path: Path,
    *,
    code_type: str,
    edition: str = DEFAULT_EDITION,
    source: str = DEFAULT_SOURCE,
    delimiter: str = "auto",
    sheet_name: str | None = None,
    batch_size: int = 500,
    dry_run: bool = False,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Carga un archivo CIE-10-ES en streaming por lotes con SQL 100% parametrizado."""
    if batch_size < 1:
        raise ValueError("El tamaño de lote (--batch-size) debe ser >= 1.")

    stats: dict[str, Any] = {}
    row_stream = iter_cie10_rows(
        file_path,
        code_type=code_type,
        edition=edition,
        source=source,
        delimiter=delimiter,
        sheet_name=sheet_name,
        stats_out=stats,
    )

    if dry_run:
        batches = 0
        count_in_batch = 0
        for _ in row_stream:
            count_in_batch += 1
            if count_in_batch >= batch_size:
                batches += 1
                count_in_batch = 0
        if count_in_batch > 0:
            batches += 1
        stats["batch_size"] = batch_size
        stats["batches"] = batches
        stats["dry_run"] = True
        return stats

    db_url = resolve_database_url(database_url)
    catalog_key = "CIE10-DX" if code_type == "diagnostico" else "CIE10-PCS"
    upsert_sql = """
        INSERT INTO public.cie10_codes (
            code, code_compact, code_type, title, parent_code, chapter, section,
            billable, requires_seventh_char, seventh_char_notes, excludes1,
            excludes2, includes_notes, extra_notes, edition, source, search_text, updated_at
        )
        VALUES (
            %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s::jsonb, %s::jsonb,
            %s::jsonb, %s::jsonb, %s::jsonb, %s, %s, %s, now()
        )
        ON CONFLICT (code_type, code) DO UPDATE SET
            code_compact = EXCLUDED.code_compact,
            title = EXCLUDED.title,
            parent_code = EXCLUDED.parent_code,
            chapter = EXCLUDED.chapter,
            section = EXCLUDED.section,
            billable = EXCLUDED.billable,
            requires_seventh_char = EXCLUDED.requires_seventh_char,
            seventh_char_notes = EXCLUDED.seventh_char_notes,
            excludes1 = EXCLUDED.excludes1,
            excludes2 = EXCLUDED.excludes2,
            includes_notes = EXCLUDED.includes_notes,
            extra_notes = EXCLUDED.extra_notes,
            edition = EXCLUDED.edition,
            source = EXCLUDED.source,
            search_text = EXCLUDED.search_text,
            updated_at = now()
    """

    batches = 0
    with get_sync_connection(db_url) as conn:
        batch: list[tuple[Any, ...]] = []
        with conn.cursor() as cur:
            for item in row_stream:
                batch.append(_record_to_params(item))
                if len(batch) >= batch_size:
                    cur.executemany(upsert_sql, batch)
                    conn.commit()
                    batches += 1
                    batch.clear()
            if batch:
                cur.executemany(upsert_sql, batch)
                conn.commit()
                batches += 1
                batch.clear()

        upsert_catalog_metadata(
            conn,
            catalog_key=catalog_key,
            version=edition,
            source=source,
            source_file=file_path.name,
            sha256=stats["sha256"],
            record_count=stats["parsed_records"],
        )
        conn.commit()

    stats["batch_size"] = batch_size
    stats["batches"] = batches
    stats["dry_run"] = False
    stats["catalog_key"] = catalog_key
    return stats


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Ingesta ETL en streaming de CIE-10-ES (CSV/TSV o Excel .xlsx eCIE-Maps)."
    )
    parser.add_argument(
        "--file",
        type=Path,
        required=True,
        help="Ruta al archivo CSV/TSV o .xlsx oficial.",
    )
    parser.add_argument(
        "--type",
        dest="code_type",
        choices=("diagnostico", "procedimiento"),
        required=True,
        help="Tipo de tabla CIE-10-ES.",
    )
    parser.add_argument("--sheet", default=None, help="Nombre exacto de hoja Excel (opcional).")
    parser.add_argument("--edition", default=DEFAULT_EDITION, help="Etiqueta de edición oficial.")
    parser.add_argument("--source", default=DEFAULT_SOURCE, help="Fuente oficial para atribución.")
    parser.add_argument("--delimiter", default="auto", help="Delimitador: auto, ',', ';', o '\\t'.")
    parser.add_argument("--batch-size", type=int, default=500, help="Tamaño de lote por commit.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Valida y resume sin escribir en BD.",
    )
    parser.add_argument("--database-url", default=None, help="URL de conexión PostgreSQL.")
    return parser


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = build_parser().parse_args()
    stats = load_cie10_file(
        args.file,
        code_type=args.code_type,
        edition=args.edition,
        source=args.source,
        delimiter=args.delimiter,
        sheet_name=args.sheet,
        batch_size=args.batch_size,
        dry_run=args.dry_run,
        database_url=args.database_url,
    )
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
