"""Pruebas de regresión de las consultas en dos fases de los repositorios de búsqueda."""

from __future__ import annotations

from typing import Any

from app.repositories.cie10_repo import Cie10Repository
from app.repositories.loinc_repo import LoincRepository


class _FakeMappings:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _FakeMappings:
        return _FakeMappings(self._rows)


class _FakeSession:
    def __init__(self, scripted: list[list[dict[str, Any]]]) -> None:
        self._scripted = list(scripted)
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        self.calls.append((sql, params))
        if sql.strip().upper().startswith("SET LOCAL"):
            return _FakeResult([])
        if not self._scripted:
            raise AssertionError("Ejecución SQL inesperada")
        return _FakeResult(self._scripted.pop(0))

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc_info: Any) -> bool:
        return False


class _FakeSessionFactory:
    def __init__(self, scripted: list[list[dict[str, Any]]]) -> None:
        self.session = _FakeSession(scripted)

    def __call__(self) -> _FakeSession:
        return self.session


async def test_loinc_search_phase1_uses_code_and_fts_without_fallback() -> None:
    factory = _FakeSessionFactory(
        [
            [
                {"loinc_num": "1508-1", "score": 0.2851},
                {"loinc_num": "6755-3", "score": 0.2844},
            ]
        ]
    )
    repo = LoincRepository(factory)  # type: ignore[arg-type]

    rows = await repo.search("glucosa", region="es", limit=2)

    assert [r["loinc_num"] for r in rows] == ["1508-1", "6755-3"]
    assert len(factory.session.calls) == 1
    sql, params = factory.session.calls[0]
    assert "l.loinc_num >=" in sql
    assert "l.search_tsv @@ p.q_ts" in sql
    assert "UNION ALL" in sql
    assert "public.es_unaccent" in sql
    assert "similarity(l.search_text_norm, p.q_norm) >=" not in sql
    assert "upper(l." not in sql
    assert params is not None
    assert params["raw_query"] == "glucosa"
    assert params["code_query"] == "GLUCOSA"
    assert params["region"] == "es"


async def test_loinc_search_fallback_trigram_deduplicates_and_sets_threshold() -> None:
    factory = _FakeSessionFactory(
        [
            [{"loinc_num": "A-1", "score": 0.5}],
            [
                {"loinc_num": "A-1", "score": 0.5},
                {"loinc_num": "C-3", "score": 0.9},
                {"loinc_num": "B-2", "score": 0.9},
                {"loinc_num": "D-4", "score": 0.1},
            ],
        ]
    )
    repo = LoincRepository(factory)  # type: ignore[arg-type]

    rows = await repo.search("hemoglobna a1c", region="ar", limit=3)

    assert [r["loinc_num"] for r in rows] == ["B-2", "C-3", "A-1"]
    assert len(factory.session.calls) == 4
    assert "similarity_threshold" in factory.session.calls[1][0]
    assert "0.15" in factory.session.calls[1][0]
    assert "word_similarity_threshold" in factory.session.calls[2][0]
    assert "0.45" in factory.session.calls[2][0]
    fallback_sql, fallback_params = factory.session.calls[3]
    assert "l.search_text_norm % p.q_norm" in fallback_sql
    assert "p.q_norm <% l.search_text_norm" in fallback_sql
    assert fallback_params is not None
    assert fallback_params["fetch_limit"] == 4
    assert fallback_params["region"] == "ar"


async def test_cie10_search_phase1_splits_code_and_fts_branches() -> None:
    factory = _FakeSessionFactory(
        [
            [
                {"code": "I1A", "billable": False, "score": 0.7964},
                {"code": "I10", "billable": True, "score": 0.7086},
            ]
        ]
    )
    repo = Cie10Repository(factory)  # type: ignore[arg-type]

    rows = await repo.search(
        "hipertensión",
        code_type="diagnostico",
        billable_only=False,
        limit=2,
    )

    assert [r["code"] for r in rows] == ["I1A", "I10"]
    assert len(factory.session.calls) == 1
    sql, params = factory.session.calls[0]
    assert "c.code_compact >=" in sql
    assert "c.search_tsv @@ p.q_ts" in sql
    assert "UNION ALL" in sql
    assert "public.es_unaccent" in sql
    assert "similarity(c.search_text_norm, p.q_norm) >=" not in sql
    assert "upper(c." not in sql
    assert params is not None
    assert params["raw_query"] == "hipertensión"
    assert params["compact_query"] == "HIPERTENSIÓN"
    assert params["billable_only"] is False


async def test_cie10_search_fallback_trigram_orders_by_billable_and_sets_threshold() -> None:
    factory = _FakeSessionFactory(
        [
            [{"code": "A00", "billable": True, "score": 0.2}],
            [
                {"code": "A00", "billable": True, "score": 0.2},
                {"code": "B01", "billable": False, "score": 0.8},
                {"code": "B02", "billable": True, "score": 0.8},
                {"code": "C03", "billable": True, "score": 0.1},
            ],
        ]
    )
    repo = Cie10Repository(factory)  # type: ignore[arg-type]

    rows = await repo.search(
        "hipertensoin",
        code_type="diagnostico",
        billable_only=True,
        limit=3,
    )

    assert [r["code"] for r in rows] == ["B02", "B01", "A00"]
    assert len(factory.session.calls) == 4
    assert "similarity_threshold" in factory.session.calls[1][0]
    assert "0.15" in factory.session.calls[1][0]
    assert "word_similarity_threshold" in factory.session.calls[2][0]
    assert "0.45" in factory.session.calls[2][0]
    fallback_sql, fallback_params = factory.session.calls[3]
    assert "c.search_text_norm % p.q_norm" in fallback_sql
    assert "p.q_norm <% c.search_text_norm" in fallback_sql
    assert fallback_params is not None
    assert fallback_params["fetch_limit"] == 4
    assert fallback_params["billable_only"] is True
    assert fallback_params["code_type"] == "diagnostico"
