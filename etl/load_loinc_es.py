"""Script ETL en streaming para variantes lingüísticas LOINC (CSV o directo desde Loinc_2.83.zip).

Ejemplo de uso:
    python -m etl.load_loinc_es --file data/raw/loinc/Loinc_2.83.zip --region es --dry-run
    python -m etl.load_loinc_es --file data/raw/loinc/esMX28LinguisticVariant.csv --region mx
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
    open_tabular_stream,
    pick_column,
    resolve_database_url,
    upsert_catalog_metadata,
)

logger = logging.getLogger("etl.loinc_es")

DEFAULT_VERSION = "2.83"
DEFAULT_SOURCE = "Regenstrief Institute — LOINC Linguistic Variant"

DEFAULT_VARIANTS = {
    "es": "esES12",
    "ar": "esAR7",
    "mx": "esMX28",
}

ZIP_MEMBER_REGEX = {
    "es": r"esES\d+LinguisticVariant\.csv$",
    "ar": r"esAR\d+LinguisticVariant\.csv$",
    "mx": r"esMX\d+LinguisticVariant\.csv$",
}

LOINC_NUM_ALIASES = ("loinc_num", "loinc", "codigo_loinc", "code")
LONG_NAME_ALIASES = ("long_common_name", "nombre_largo", "descripcion")
DISPLAY_NAME_ALIASES = ("linguisticvariantdisplayname", "display_name")
CONSUMER_NAME_ALIASES = ("consumername", "consumer_name")
SHORT_NAME_ALIASES = ("shortname", "short_name", "nombre_corto")
COMPONENT_ALIASES = ("component", "componente")
PROPERTY_ALIASES = ("property", "propiedad")
TIME_ASPECT_ALIASES = ("time_aspct", "time_aspect", "tiempo")
SYSTEM_ALIASES = ("system", "sistema", "especimen")
SCALE_ALIASES = ("scale_typ", "scale_type", "escala")
METHOD_ALIASES = ("method_typ", "method_type", "metodo")
CLASS_ALIASES = ("class", "loinc_class", "clase")
RELATED_ALIASES = ("relatednames2", "related_names", "sinonimos")
STATUS_ALIASES = ("status", "estado")


LOINC_PROPERTY_LABELS = {
    "prthr": "Presencia o umbral",
    "afr": "Fracción arbitraria",
    "threshnnum": "Número umbral",
    "nfr.df": "Fracción numérica (libre de fármaco)",
    "mfr.df": "Fracción de masa (libre de fármaco)",
    "cfr.df": "Fracción catalítica (libre de fármaco)",
    "vfr.df": "Fracción de volumen (libre de fármaco)",
    "sfr.df": "Fracción de sustancia (libre de fármaco)",
    "lscnc": "Concentración logarítmica de sustancia",
    "lacnc": "Concentración arbitraria logarítmica",
    "mom": "Múltiplos de la mediana",
    "entsub": "Sustancia por entidad",
    "entsrto": "Relación de sustancia por entidad",
    "tq2": "Tiempo cuadrático",
    "pn": "Nombre de persona",
    "csub": "Sustancia catalítica",
    "mcncdiff": "Diferencia de concentración de masa",
    "mcpctdiff": "Diferencia porcentual de concentración de masa",
    "relmrat": "Relación de tasa de masa",
    "relsrat": "Relación de tasa de sustancia",
    "engcnt": "Contenido energético",
    "areafr": "Fracción de área",
    "pr": "Presencia",
    "colorrto": "Relación de color",
    "anatatomia": "Anatomía",
    "vcf": "Formato VCF",
    "mcnc": "Concentración de masa",
    "scnc": "Concentración de sustancia",
    "acnc": "Concentración arbitraria",
    "ncnc": "Concentración numérica",
    "ccnc": "Concentración catalítica",
    "mfr": "Fracción de masa",
    "nfr": "Fracción numérica",
    "sfr": "Fracción de sustancia",
    "vfr": "Fracción de volumen",
    "mrat": "Tasa de masa",
    "srat": "Tasa de sustancia",
    "imp": "Impresión/interpretación",
    "find": "Hallazgo",
    "id": "Identificador",
    "num": "Número",
    "ratio": "Relación",
    "titr": "Título",
    "susc": "Susceptibilidad",
}


def _humanize_loinc_property(prop: str | None) -> str:
    """Convierte siglas técnicas LOINC a español legible y evita puntos tipo URL."""
    cleaned = (prop or "").strip()
    if not cleaned or cleaned in {"-", "*"}:
        return ""
    mapped = LOINC_PROPERTY_LABELS.get(cleaned.lower())
    if mapped:
        return mapped
    if "." in cleaned:
        return re.sub(r"\s*\.\s*", " · ", cleaned).strip(" ·")
    return cleaned


def _synthesize_loinc_name(
    component: str | None,
    prop: str | None,
    system_specimen: str | None,
    method_type: str | None,
) -> str:
    """Construye un nombre clínico legible cuando LONG_COMMON_NAME viene vacío (esES12/esAR7)."""
    base = (component or "").strip()
    if not base:
        return ""
    clean_prop = _humanize_loinc_property(prop)
    clean_sys = (system_specimen or "").strip()
    clean_method = (method_type or "").strip()

    parts = [base]
    if clean_prop:
        parts.append(f"[{clean_prop}]")
    if clean_sys and clean_sys.lower() not in {"-", "xxx", "*"}:
        parts.append(f"en {clean_sys}")
    if clean_method and clean_method not in {"-", "*"}:
        parts.append(f"({clean_method})")
    return " ".join(parts)


def infer_variant_from_filename(file_path: Path | str, region: str) -> str:
    """Detecta etiquetas como esES12, esAR7 o esMX28 desde el nombre del archivo oficial."""
    name = file_path.name if isinstance(file_path, Path) else str(file_path)
    match = re.search(r"(es(?:ES|AR|MX)\d+)", name, flags=re.IGNORECASE)
    if match:
        return match.group(1)
    return DEFAULT_VARIANTS[region]


def _row_to_loinc_record(
    row: dict[str, str],
    *,
    region: str,
    variant: str,
    version: str,
    source: str,
) -> dict[str, Any] | None:
    loinc_num = pick_column(row, LOINC_NUM_ALIASES).upper()
    if not loinc_num:
        return None

    component = pick_column(row, COMPONENT_ALIASES) or None
    raw_long = pick_column(row, LONG_NAME_ALIASES)
    display_name = pick_column(row, DISPLAY_NAME_ALIASES)
    consumer_name = pick_column(row, CONSUMER_NAME_ALIASES)
    short_name = pick_column(row, SHORT_NAME_ALIASES) or None
    prop = pick_column(row, PROPERTY_ALIASES) or None
    time_aspect = pick_column(row, TIME_ASPECT_ALIASES) or None
    system_specimen = pick_column(row, SYSTEM_ALIASES) or None
    scale_type = pick_column(row, SCALE_ALIASES) or None
    method_type = pick_column(row, METHOD_ALIASES) or None
    loinc_class = pick_column(row, CLASS_ALIASES) or None
    related_names = pick_column(row, RELATED_ALIASES) or None
    status = pick_column(row, STATUS_ALIASES) or "ACTIVE"

    synthesized = _synthesize_loinc_name(component, prop, system_specimen, method_type)
    long_common_name = (
        raw_long or display_name or consumer_name or synthesized or short_name or (component or "")
    )
    if not long_common_name:
        return None

    search_parts = [
        loinc_num,
        long_common_name,
        display_name,
        consumer_name,
        short_name or "",
        component or "",
        system_specimen or "",
        related_names or "",
    ]
    search_text = " ".join(part for part in search_parts if part)

    return {
        "loinc_num": loinc_num,
        "region": region,
        "linguistic_variant": variant,
        "long_common_name": long_common_name,
        "short_name": short_name,
        "component": component,
        "property": prop,
        "time_aspect": time_aspect,
        "system_specimen": system_specimen,
        "scale_type": scale_type,
        "method_type": method_type,
        "loinc_class": loinc_class,
        "related_names": related_names,
        "status": status,
        "version": version,
        "source": f"{source} ({variant})",
        "search_text": search_text,
    }


def iter_loinc_rows(
    file_path: Path,
    *,
    region: str,
    variant: str | None = None,
    version: str = DEFAULT_VERSION,
    source: str = DEFAULT_SOURCE,
    delimiter: str = "auto",
    stats_out: dict[str, Any] | None = None,
) -> Iterator[dict[str, Any]]:
    """Genera registros LOINC en streaming (CSV suelto o directo desde Loinc_2.83.zip)."""
    norm_region = region.strip().lower()
    if norm_region not in {"es", "ar", "mx"}:
        raise ValueError("La región LOINC debe ser 'es', 'ar' o 'mx'.")
    if not file_path.exists():
        raise FileNotFoundError(f"No existe el archivo fuente: {file_path}")

    sha256 = compute_sha256(file_path)
    parsed = 0
    skipped = 0

    with open_tabular_stream(
        file_path,
        delimiter=delimiter,
        zip_member_regex=ZIP_MEMBER_REGEX[norm_region],
    ) as (source_name, encoding, sep, row_iter):
        resolved_variant = variant or infer_variant_from_filename(source_name, norm_region)
        for raw_row in row_iter:
            record = _row_to_loinc_record(
                raw_row,
                region=norm_region,
                variant=resolved_variant,
                version=version,
                source=source,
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
                    "region": norm_region,
                    "linguistic_variant": resolved_variant,
                    "parsed_records": parsed,
                    "skipped_rows": skipped,
                }
            )


def parse_loinc_rows(
    file_path: Path,
    *,
    region: str,
    variant: str | None = None,
    version: str = DEFAULT_VERSION,
    source: str = DEFAULT_SOURCE,
    delimiter: str = "auto",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parsea un CSV o ZIP LOINC a lista (uso recomendado en tests y muestras pequeñas)."""
    stats: dict[str, Any] = {}
    records = list(
        iter_loinc_rows(
            file_path,
            region=region,
            variant=variant,
            version=version,
            source=source,
            delimiter=delimiter,
            stats_out=stats,
        )
    )
    return records, stats


def _record_to_params(item: dict[str, Any]) -> tuple[Any, ...]:
    return (
        item["loinc_num"],
        item["region"],
        item["linguistic_variant"],
        item["long_common_name"],
        item["short_name"],
        item["component"],
        item["property"],
        item["time_aspect"],
        item["system_specimen"],
        item["scale_type"],
        item["method_type"],
        item["loinc_class"],
        item["related_names"],
        item["status"],
        item["version"],
        item["source"],
        item["search_text"],
    )


def load_loinc_file(
    file_path: Path,
    *,
    region: str,
    variant: str | None = None,
    version: str = DEFAULT_VERSION,
    source: str = DEFAULT_SOURCE,
    delimiter: str = "auto",
    batch_size: int = 500,
    dry_run: bool = False,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Carga una variante regional de LOINC en streaming por lotes con SQL 100% parametrizado."""
    if batch_size < 1:
        raise ValueError("El tamaño de lote (--batch-size) debe ser >= 1.")

    stats: dict[str, Any] = {}
    row_stream = iter_loinc_rows(
        file_path,
        region=region,
        variant=variant,
        version=version,
        source=source,
        delimiter=delimiter,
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

    norm_region = region.strip().lower()
    db_url = resolve_database_url(database_url)
    catalog_key = f"LOINC-{norm_region}"
    upsert_sql = """
        INSERT INTO public.loinc_terms (
            loinc_num, region, linguistic_variant, long_common_name, short_name,
            component, property, time_aspect, system_specimen, scale_type,
            method_type, loinc_class, related_names, status, version, source,
            search_text, updated_at
        )
        VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s, %s,
            %s, now()
        )
        ON CONFLICT (loinc_num, region) DO UPDATE SET
            linguistic_variant = EXCLUDED.linguistic_variant,
            long_common_name = EXCLUDED.long_common_name,
            short_name = EXCLUDED.short_name,
            component = EXCLUDED.component,
            property = EXCLUDED.property,
            time_aspect = EXCLUDED.time_aspect,
            system_specimen = EXCLUDED.system_specimen,
            scale_type = EXCLUDED.scale_type,
            method_type = EXCLUDED.method_type,
            loinc_class = EXCLUDED.loinc_class,
            related_names = EXCLUDED.related_names,
            status = EXCLUDED.status,
            version = EXCLUDED.version,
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
            version=version,
            source=f"{source} ({stats['linguistic_variant']})",
            source_file=stats["file"],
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
        description="Ingesta ETL en streaming de LOINC (CSV suelto o Loinc_2.83.zip)."
    )
    parser.add_argument(
        "--file",
        type=Path,
        required=True,
        help="Ruta al archivo CSV de variante o al paquete Loinc_2.83.zip.",
    )
    parser.add_argument(
        "--region",
        choices=("es", "ar", "mx"),
        required=True,
        help="Variante regional de español.",
    )
    parser.add_argument("--variant", default=None, help="Etiqueta (p. ej. esES12, esAR7, esMX28).")
    parser.add_argument("--version", default=DEFAULT_VERSION, help="Versión oficial de LOINC.")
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
    stats = load_loinc_file(
        args.file,
        region=args.region,
        variant=args.variant,
        version=args.version,
        source=args.source,
        delimiter=args.delimiter,
        batch_size=args.batch_size,
        dry_run=args.dry_run,
        database_url=args.database_url,
    )
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
