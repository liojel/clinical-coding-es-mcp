"""Pruebas unitarias de los parsers ETL en streaming y verificación SHA-256."""

from __future__ import annotations

from pathlib import Path

from etl.common import compute_sha256, detect_encoding_and_delimiter
from etl.load_cie10_es import load_cie10_file, parse_cie10_rows
from etl.load_loinc_es import infer_variant_from_filename, load_loinc_file, parse_loinc_rows

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "data" / "samples"


def test_parse_cie10_dx_sample_preserves_flags_and_excludes() -> None:
    dx_path = SAMPLES_DIR / "cie10_dx_sample.csv"
    records, stats = parse_cie10_rows(dx_path, code_type="diagnostico")

    assert stats["parsed_records"] == 6
    assert stats["skipped_rows"] == 0
    assert len(stats["sha256"]) == 64
    assert stats["sha256"] == compute_sha256(dx_path)

    by_code = {r["code"]: r for r in records}
    assert by_code["E11"]["billable"] is False
    assert by_code["E11.9"]["billable"] is True
    assert by_code["E11.9"]["code_compact"] == "E119"
    assert by_code["E11.9"]["excludes1"] == ["E10.9", "P70.2"]
    assert by_code["S52.50"]["requires_seventh_char"] is True
    assert "A" in by_code["S52.50"]["seventh_char_notes"]
    assert by_code["S52.501A"]["billable"] is True


def test_parse_cie10_pcs_sample_detects_semicolon_delimiter() -> None:
    pcs_path = SAMPLES_DIR / "cie10_pcs_sample.csv"
    _, delimiter = detect_encoding_and_delimiter(pcs_path)
    assert delimiter == ";"

    records, stats = parse_cie10_rows(pcs_path, code_type="procedimiento")
    assert stats["parsed_records"] == 3
    assert records[0]["code"] == "0DTJ4ZZ"
    assert records[0]["code_type"] == "procedimiento"


def test_parse_loinc_sample_and_variant_detection() -> None:
    loinc_path = SAMPLES_DIR / "loinc_es_sample.csv"
    assert infer_variant_from_filename(Path("esES12LinguisticVariant.csv"), "es") == "esES12"
    assert infer_variant_from_filename(Path("esAR7LinguisticVariant.csv"), "ar") == "esAR7"
    assert infer_variant_from_filename(Path("esMX28LinguisticVariant.csv"), "mx") == "esMX28"

    records, stats = parse_loinc_rows(loinc_path, region="mx")
    assert stats["parsed_records"] == 4
    assert stats["linguistic_variant"] == "esMX28"
    assert records[0]["loinc_num"] == "2345-7"
    assert "Glucosa" in records[0]["long_common_name"]


def test_etl_streaming_dry_run_batches() -> None:
    dx_stats = load_cie10_file(
        SAMPLES_DIR / "cie10_dx_sample.csv",
        code_type="diagnostico",
        batch_size=2,
        dry_run=True,
    )
    assert dx_stats["dry_run"] is True
    assert dx_stats["parsed_records"] == 6
    assert dx_stats["batch_size"] == 2
    assert dx_stats["batches"] == 3

    loinc_stats = load_loinc_file(
        SAMPLES_DIR / "loinc_es_sample.csv",
        region="es",
        batch_size=3,
        dry_run=True,
    )
    assert loinc_stats["dry_run"] is True
    assert loinc_stats["parsed_records"] == 4
    assert loinc_stats["batches"] == 2


def test_loinc_zip_streaming_reads_variant_member(tmp_path: Path) -> None:
    import zipfile

    zip_path = tmp_path / "Loinc_2.83.zip"
    sample_csv = (SAMPLES_DIR / "loinc_es_sample.csv").read_text(encoding="utf-8")
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("AccessoryFiles/LinguisticVariants/esAR7LinguisticVariant.csv", sample_csv)

    records, stats = parse_loinc_rows(zip_path, region="ar")
    assert stats["parsed_records"] == 4
    assert stats["linguistic_variant"] == "esAR7"
    assert stats["file"].endswith("esAR7LinguisticVariant.csv")
    assert records[0]["region"] == "ar"


def test_loinc_synthesizes_name_when_long_common_name_empty(tmp_path: Path) -> None:
    csv_path = tmp_path / "esES12LinguisticVariant.csv"
    csv_path.write_text(
        "LOINC_NUM,COMPONENT,PROPERTY,TIME_ASPCT,SYSTEM,SCALE_TYP,METHOD_TYP,CLASS,SHORTNAME,"
        "LONG_COMMON_NAME,RELATEDNAMES2,LinguisticVariantDisplayName,ConsumerName\n"
        "106555-6,Virus Herpes simplex 1 ADN,PrThr,Punto temporal,Faringe,Ord,"
        "Sonda con amplificación dirigida,Microbiología,,,,,\n"
        "4548-4,Hemoglobina A1c/Hemoglobina total,MFr.DF,Punto temporal,Sangre,Qn,,"
        "Química,,,,,\n"
        "99901-1,Prueba demo,AFr,Punto temporal,Suero,Qn,,Química,,,,,\n"
        "99902-9,Prueba umbral,ThreshNnum,Punto temporal,Orina,Qn,,Química,,,,,\n"
        "99903-7,Prueba alcance,alcance.modificador.elemento,Punto temporal,XXX,Nom,,Panel,,,,,\n",
        encoding="utf-8",
    )
    records, stats = parse_loinc_rows(csv_path, region="es")
    assert stats["parsed_records"] == 5
    assert stats["skipped_rows"] == 0
    by_code = {r["loinc_num"]: r["long_common_name"] for r in records}
    assert (
        by_code["106555-6"]
        == "Virus Herpes simplex 1 ADN [Presencia o umbral] en Faringe "
        "(Sonda con amplificación dirigida)"
    )
    assert (
        by_code["4548-4"]
        == "Hemoglobina A1c/Hemoglobina total [Fracción de masa (libre de fármaco)] en Sangre"
    )
    assert "MFr.DF" not in by_code["4548-4"]
    assert "[Fracción arbitraria]" in by_code["99901-1"]
    assert "[Número umbral]" in by_code["99902-9"]
    assert "." not in by_code["99903-7"]
    assert "alcance · modificador · elemento" in by_code["99903-7"]
