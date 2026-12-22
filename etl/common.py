"""Utilidades compartidas para los scripts ETL (SHA-256, streaming CSV/XLSX/ZIP y SQL)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import unicodedata
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg


def compute_sha256(file_path: Path) -> str:
    """Calcula el digest SHA-256 en hexadecimal de un archivo en bloques de 1 MiB."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_code_compact(code: str) -> str:
    """Normaliza un código clínico en mayúsculas sin espacios ni puntos."""
    return re.sub(r"[\s.]+", "", code.strip().upper())


def normalize_header(header: str) -> str:
    """Normaliza un nombre de columna para búsqueda tolerante a mayúsculas y tildes."""
    cleaned = unicodedata.normalize("NFKD", header.strip().lstrip("\ufeff"))
    cleaned = "".join(ch for ch in cleaned if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned.lower()).strip("_")
    return cleaned


def detect_encoding_and_delimiter_from_bytes(
    raw_sample: bytes,
    delimiter: str = "auto",
) -> tuple[str, str]:
    """Detecta encoding (UTF-8-SIG, UTF-8, CP1252) y delimitador (',', ';', '\\t')."""
    encoding = "utf-8-sig"
    for candidate in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            decoded = raw_sample.decode(candidate)
            encoding = candidate
            break
        except UnicodeDecodeError:
            continue
    else:
        decoded = raw_sample.decode("latin-1", errors="replace")
        encoding = "latin-1"

    if delimiter != "auto":
        return encoding, ("\t" if delimiter == "\\t" else delimiter)

    first_lines = "\n".join(decoded.splitlines()[:10])
    counts = {sep: first_lines.count(sep) for sep in (";", "\t", ",")}
    detected = max(counts, key=counts.get)
    if counts[detected] == 0:
        return encoding, ","
    return encoding, detected


def detect_encoding_and_delimiter(file_path: Path, delimiter: str = "auto") -> tuple[str, str]:
    """Detecta encoding y delimitador desde la cabecera de un archivo local."""
    return detect_encoding_and_delimiter_from_bytes(file_path.read_bytes()[:16384], delimiter)


def _normalize_row(raw_row: dict[Any, Any]) -> dict[str, str]:
    normalized_row: dict[str, str] = {}
    for key, value in raw_row.items():
        if key is None:
            continue
        normalized_key = normalize_header(str(key))
        if isinstance(value, list):
            normalized_row[normalized_key] = ",".join(str(v) for v in value).strip()
        else:
            normalized_row[normalized_key] = (str(value) if value is not None else "").strip()
    return normalized_row


@contextmanager
def open_csv_stream(
    file_path: Path,
    delimiter: str = "auto",
) -> Iterator[tuple[str, str, Iterator[dict[str, str]]]]:
    """Abre un CSV/TSV en streaming línea a línea para mantener uso de RAM mínimo."""
    encoding, sep = detect_encoding_and_delimiter(file_path, delimiter)
    with file_path.open("r", encoding=encoding, newline="") as fh:
        reader = csv.DictReader(fh, delimiter=sep)
        if not reader.fieldnames:
            raise ValueError(f"El archivo '{file_path.name}' no contiene encabezados CSV válidos.")

        def _row_generator() -> Iterator[dict[str, str]]:
            for raw_row in reader:
                normalized_row = _normalize_row(raw_row)
                if any(normalized_row.values()):
                    yield normalized_row

        yield encoding, sep, _row_generator()


@contextmanager
def open_xlsx_stream(
    file_path: Path,
    sheet_name: str | None = None,
) -> Iterator[tuple[str, str, Iterator[dict[str, str]]]]:
    """Abre un archivo Excel .xlsx en streaming (read_only=True) con openpyxl."""
    import openpyxl

    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    try:
        selected_sheet: str | None = None
        if sheet_name and sheet_name in wb.sheetnames:
            selected_sheet = sheet_name
        else:
            for candidate in wb.sheetnames:
                if "completa" in candidate.lower():
                    selected_sheet = candidate
                    break
            if selected_sheet is None:
                selected_sheet = wb.sheetnames[0]

        ws = wb[selected_sheet]
        row_iter = ws.iter_rows(values_only=True)

        headers: list[str] = []
        for raw_values in row_iter:
            if not raw_values:
                continue
            non_empty = [str(v).strip() for v in raw_values if v is not None and str(v).strip()]
            if len(non_empty) >= 2:
                norm_cells = [normalize_header(str(v)) if v is not None else "" for v in raw_values]
                if any(c in {"codigo", "code", "loinc_num", "descripcion"} for c in norm_cells):
                    headers = norm_cells
                    break

        if not headers:
            raise ValueError(
                f"No se encontró una fila de encabezados válida en '{selected_sheet}'."
            )

        def _row_generator() -> Iterator[dict[str, str]]:
            for raw_values in row_iter:
                if not raw_values:
                    continue
                row_dict: dict[str, str] = {}
                has_value = False
                for idx, header in enumerate(headers):
                    if not header or idx >= len(raw_values):
                        continue
                    cell = raw_values[idx]
                    val = "" if cell is None else str(cell).strip()
                    if val:
                        has_value = True
                    row_dict[header] = val
                if has_value:
                    yield row_dict

        yield f"xlsx:{selected_sheet}", "xlsx", _row_generator()
    finally:
        wb.close()


@contextmanager
def open_zip_csv_stream(
    zip_path: Path,
    member_regex: str,
    delimiter: str = "auto",
) -> Iterator[tuple[str, str, str, Iterator[dict[str, str]]]]:
    """Abre un CSV contenido dentro de un ZIP en streaming sin extraerlo completo a disco."""
    pattern = re.compile(member_regex, flags=re.IGNORECASE)
    with zipfile.ZipFile(zip_path, "r") as zf:
        matched_member: str | None = None
        for info in zf.infolist():
            if not info.is_dir() and pattern.search(info.filename):
                matched_member = info.filename
                break
        if matched_member is None:
            raise FileNotFoundError(
                f"No se encontró ningún archivo que coincida con '{member_regex}' "
                f"en '{zip_path.name}'."
            )

        with zf.open(matched_member, "r") as raw_stream:
            sample = raw_stream.read(16384)
        encoding, sep = detect_encoding_and_delimiter_from_bytes(sample, delimiter)

        with zf.open(matched_member, "r") as raw_stream:
            text_stream = io.TextIOWrapper(raw_stream, encoding=encoding, newline="")
            reader = csv.DictReader(text_stream, delimiter=sep)
            if not reader.fieldnames:
                raise ValueError(
                    f"El archivo interno '{matched_member}' no contiene encabezados CSV válidos."
                )

            def _row_generator() -> Iterator[dict[str, str]]:
                for raw_row in reader:
                    normalized_row = _normalize_row(raw_row)
                    if any(normalized_row.values()):
                        yield normalized_row

            yield matched_member, encoding, sep, _row_generator()


@contextmanager
def open_tabular_stream(
    file_path: Path,
    *,
    delimiter: str = "auto",
    sheet_name: str | None = None,
    zip_member_regex: str | None = None,
) -> Iterator[tuple[str, str, str, Iterator[dict[str, str]]]]:
    """Despachador unificado de streaming para CSV/TSV, XLSX y CSV dentro de ZIP."""
    suffix = file_path.suffix.lower()
    if suffix == ".xlsx":
        with open_xlsx_stream(file_path, sheet_name=sheet_name) as (enc, sep, it):
            yield file_path.name, enc, sep, it
    elif suffix == ".zip":
        if not zip_member_regex:
            raise ValueError("Para archivos .zip debes indicar zip_member_regex.")
        with open_zip_csv_stream(file_path, zip_member_regex, delimiter=delimiter) as (
            member,
            enc,
            sep,
            it,
        ):
            yield member, enc, sep, it
    else:
        with open_csv_stream(file_path, delimiter=delimiter) as (enc, sep, it):
            yield file_path.name, enc, sep, it


def iter_csv_dicts(
    file_path: Path,
    delimiter: str = "auto",
) -> tuple[str, str, list[dict[str, str]]]:
    """Wrapper para archivos pequeños/tests; para archivos grandes usa open_csv_stream."""
    with open_csv_stream(file_path, delimiter=delimiter) as (encoding, sep, row_iter):
        return encoding, sep, list(row_iter)


def pick_column(row: dict[str, str], aliases: tuple[str, ...]) -> str:
    """Devuelve el primer valor no vacío que coincida con alguno de los alias de columna."""
    for alias in aliases:
        norm = normalize_header(alias)
        value = row.get(norm)
        if value:
            return value.strip()
    return ""


def parse_bool(value: str, default: bool = True) -> bool:
    """Interpreta banderas booleanas habituales en español e inglés."""
    if not value:
        return default
    norm = normalize_header(value)
    if norm in {"1", "true", "si", "s", "yes", "y", "final", "facturable", "billable", "x"}:
        return True
    if norm in {"0", "false", "no", "n", "cabecera", "header", "categoria"}:
        return False
    return default


def parse_pipe_list(value: str) -> list[str]:
    """Convierte cadenas separadas por '|' o ';' en una lista limpia sin duplicados."""
    if not value:
        return []
    parts = re.split(r"\s*[|;]\s*", value.strip())
    result: list[str] = []
    seen: set[str] = set()
    for part in parts:
        cleaned = part.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def parse_json_object(value: str) -> dict[str, Any]:
    """Parsea un objeto JSON o envuelve texto libre en {'detalle': texto}."""
    if not value:
        return {}
    stripped = value.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {"detalle": stripped}


def normalize_psycopg_url(database_url: str) -> str:
    """Convierte una URL SQLAlchemy postgresql+psycopg:// a formato psycopg nativo."""
    if database_url.startswith("postgresql+psycopg://"):
        return database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    if database_url.startswith("postgresql+psycopg2://"):
        return database_url.replace("postgresql+psycopg2://", "postgresql://", 1)
    return database_url


def resolve_database_url(explicit_url: str | None) -> str:
    """Obtiene la URL de conexión desde argumento CLI o variable de entorno DATABASE_URL."""
    url = explicit_url or os.getenv("DATABASE_URL", "")
    if not url:
        raise ValueError(
            "Debes proporcionar --database-url o definir la variable de entorno DATABASE_URL."
        )
    return normalize_psycopg_url(url)


def get_sync_connection(database_url: str) -> psycopg.Connection[Any]:
    """Abre una conexión síncrona de psycopg con parámetros seguros."""
    return psycopg.connect(normalize_psycopg_url(database_url))


def upsert_catalog_metadata(
    conn: psycopg.Connection[Any],
    *,
    catalog_key: str,
    version: str,
    source: str,
    source_file: str,
    sha256: str,
    record_count: int,
) -> None:
    """Registra o actualiza los metadatos y suma SHA-256 de un catálogo cargado."""
    sql = """
        INSERT INTO public.catalog_metadata (
            catalog_key, version, source, source_file, sha256, record_count, loaded_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, now())
        ON CONFLICT (catalog_key) DO UPDATE SET
            version = EXCLUDED.version,
            source = EXCLUDED.source,
            source_file = EXCLUDED.source_file,
            sha256 = EXCLUDED.sha256,
            record_count = EXCLUDED.record_count,
            loaded_at = now()
    """
    with conn.cursor() as cur:
        cur.execute(sql, (catalog_key, version, source, source_file, sha256, record_count))
