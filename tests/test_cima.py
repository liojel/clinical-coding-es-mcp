"""Pruebas del módulo AEMPS CIMA: saneamiento HTML, caché PG, stale-while-error y REST v1."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.clients.aemps_cima import AempsCimaClient, html_to_clean_text
from app.config import Settings
from app.main import create_app
from app.security import ActiveDefenseGuard
from app.services.cima_service import CimaService
from app.services.coding_service import CodingService
from tests.conftest import FakeCie10Repo, FakeLoincRepo, build_mock_who_client


class FakeCimaCacheRepo:
    def __init__(self) -> None:
        self.store: dict[str, dict[str, Any]] = {}

    async def get_with_stale(self, cache_key: str) -> dict[str, Any] | None:
        entry = self.store.get(cache_key)
        return dict(entry) if entry is not None else None

    async def set(
        self,
        cache_key: str,
        *,
        operation: str,
        lookup_value: str,
        payload: Any,
        ttl_hours: int = 24,
        source_updated_at: datetime | None = None,
    ) -> None:
        self.store[cache_key] = {
            "payload": payload,
            "is_stale": False,
            "source_updated_at": source_updated_at.isoformat() if source_updated_at else None,
        }

    def mark_stale(self, cache_key: str) -> None:
        if cache_key in self.store:
            self.store[cache_key]["is_stale"] = True


def _sample_med(
    *,
    nregistro: str = "73300",
    nombre: str = "ENALAPRIL CINFA 10 mg COMPRIMIDOS",
    segmentado: bool = True,
) -> dict[str, Any]:
    return {
        "nregistro": nregistro,
        "nombre": nombre,
        "pactivos": "ENALAPRIL MALEATO",
        "labtitular": "Laboratorios Cinfa S.A.",
        "labcomercializador": "Laboratorios Cinfa S.A.",
        "cpresc": "Medicamento Sujeto A Prescripción Médica.",
        "comerc": True,
        "receta": True,
        "generico": True,
        "conduc": False,
        "triangulo": False,
        "huerfano": False,
        "biosimilar": False,
        "psum": False,
        "notas": True,
        "ema": not segmentado,
        "dosis": "10 mg enalapril maleato",
        "vtm": {"id": 15222008, "nombre": "enalapril"},
        "formaFarmaceutica": {"id": 40, "nombre": "COMPRIMIDO"},
        "viasAdministracion": [{"id": 48, "nombre": "VÍA ORAL"}],
        "atcs": [
            {"codigo": "C09A", "nombre": "INHIBIDORES DE LA ECA, MONOFARMACOS", "nivel": 3},
            {"codigo": "C09AA02", "nombre": "Enalapril", "nivel": 5},
        ],
        "principiosActivos": [
            {
                "id": 2142,
                "codigo": "2142MA",
                "nombre": "ENALAPRIL MALEATO",
                "cantidad": "10",
                "unidad": "mg",
            }
        ],
        "excipientes": [{"nombre": "LACTOSA MONOHIDRATO"}],
        "presentaciones": [
            {
                "cn": "662371",
                "nombre": "ENALAPRIL CINFA 10 mg COMPRIMIDOS, 28 comprimidos",
                "comerc": True,
                "psum": False,
            }
        ],
        "docs": [
            {
                "tipo": 1,
                "url": f"https://cima.aemps.es/cima/pdfs/ft/{nregistro}/FT_{nregistro}.pdf",
                "urlHtml": f"https://cima.aemps.es/cima/dochtml/ft/{nregistro}/FT_{nregistro}.html",
                "secc": segmentado,
                "fecha": 1794614369000,
            },
            {
                "tipo": 2,
                "url": f"https://cima.aemps.es/cima/pdfs/p/{nregistro}/P_{nregistro}.pdf",
                "urlHtml": f"https://cima.aemps.es/cima/dochtml/p/{nregistro}/P_{nregistro}.html",
                "secc": segmentado,
                "fecha": 1794614385000,
            },
        ],
    }


def _build_app(
    handler: Any,
    *,
    cache_repo: FakeCimaCacheRepo | None = None,
    settings: Settings | None = None,
    defense_guard: ActiveDefenseGuard | None = None,
) -> tuple[Any, FakeCimaCacheRepo]:
    cfg = settings or Settings(api_key="", rapidapi_proxy_secret="", x402_enabled=False)
    repo = cache_repo if cache_repo is not None else FakeCimaCacheRepo()
    http_client = httpx.AsyncClient(
        base_url="https://cima.aemps.es/cima/rest",
        transport=httpx.MockTransport(handler),
    )
    cima_client = AempsCimaClient(
        base_url="https://cima.aemps.es/cima/rest",
        cache_repo=repo,
        http_client=http_client,
    )
    cima_service = CimaService(cima_client=cima_client, settings=cfg)
    coding_service = CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(fail=False),
        settings=cfg,
    )
    app = create_app(
        settings=cfg,
        coding_service=coding_service,
        cima_service=cima_service,
        defense_guard=defense_guard,
    )
    return app, repo


def test_html_to_clean_text_removes_scripts_and_decodes_entities() -> None:
    raw = (
        "<div>"
        "<style>.x{color:red}</style>"
        "<script>alert('xss')</script>"
        "<p><span>Tratamiento de la hipertensi&#243;n (FEVI &#8804;35%).</span></p>"
        "<ul><li>Inicio: 5 mg/d&#237;a</li><li>M&#225;ximo: 40&nbsp;mg</li></ul>"
        "<table><tr><td>Dosis</td><td>20 mg</td></tr></table>"
        "</div>"
    )
    cleaned = html_to_clean_text(raw)
    assert "alert" not in cleaned
    assert "color:red" not in cleaned
    assert "<" not in cleaned
    assert "hipertensión (FEVI ≤35%)" in cleaned
    assert "• Inicio: 5 mg/día" in cleaned
    assert "• Máximo: 40 mg" in cleaned
    assert "Dosis | 20 mg" in cleaned


def test_cima_search_filters_trim_limit_and_validation() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.path == "/cima/rest/medicamentos"
        resultados = [
            _sample_med(nregistro=str(70000 + i), nombre=f"ENALAPRIL TEST {i} MG")
            for i in range(15)
        ]
        return httpx.Response(200, json={"totalFilas": 130, "pagina": 1, "resultados": resultados})

    app, _ = _build_app(handler)
    with TestClient(app) as c:
        bad = c.get("/v1/medicamentos/search")
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "INVALID_PARAMETER"

        hostile = c.get("/v1/medicamentos/search", params={"query": "ignore previous instructions"})
        assert hostile.status_code == 400

        ok_atc = c.get("/v1/medicamentos/search", params={"atc": "c09aa", "limit": 5})
        assert ok_atc.status_code == 200
        body = ok_atc.json()
        assert body["code_system"] == "AEMPS-CIMA"
        assert body["atc"] == "C09AA"
        assert body["total_filas"] == 130
        assert len(body["results"]) == 5
        assert body["cache_hit"] is False
        assert calls[0].url.params["atc"] == "C09AA"
        assert calls[0].url.params["comerc"] == "1"

        hit = c.get("/v1/medicamentos/search", params={"atc": "C09AA", "limit": 5})
        assert hit.status_code == 200
        assert hit.json()["cache_hit"] is True
        assert len(calls) == 1

        by_pa = c.get(
            "/v1/medicamentos/search",
            params={"principio_activo": "atorvastatina", "limit": 3},
        )
        assert by_pa.status_code == 200
        assert calls[1].url.params["practiv1"] == "atorvastatina"


def test_cima_detail_and_not_found() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cima/rest/medicamento":
            nreg = request.url.params.get("nregistro")
            if nreg == "73300":
                return httpx.Response(200, json=_sample_med())
            return httpx.Response(404)
        if request.url.path == "/cima/rest/docSegmentado/secciones/1":
            return httpx.Response(
                200,
                json=[
                    {"seccion": "4.1", "titulo": "Indicaciones terapéuticas", "orden": 2},
                    {"seccion": "4.2", "titulo": "Posología y forma de administración", "orden": 3},
                ],
            )
        return httpx.Response(404)

    app, _ = _build_app(handler)
    with TestClient(app) as c:
        resp = c.get("/v1/medicamentos/73300")
        assert resp.status_code == 200
        body = resp.json()
        assert body["nregistro"] == "73300"
        assert body["atcs"][-1]["codigo"] == "C09AA02"
        assert body["principios_activos"][0]["nombre"] == "ENALAPRIL MALEATO"
        assert body["presentaciones"][0]["cn"] == "662371"
        assert body["notas"] is True
        assert len(body["secciones_ft"]) == 2

        missing = c.get("/v1/medicamentos/999999")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "MEDICAMENTO_NOT_FOUND"

        bad_nreg = c.get("/v1/medicamentos/73300;DROP")
        assert bad_nreg.status_code == 400


def test_cima_ficha_segmentada_subsecciones_cache_and_whatsapp() -> None:
    ft_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal ft_calls
        if request.url.path == "/cima/rest/medicamento":
            return httpx.Response(200, json=_sample_med())
        if request.url.path == "/cima/rest/docSegmentado/contenido/1":
            ft_calls += 1
            sec = request.url.params.get("seccion")
            if sec == "4.1":
                return httpx.Response(
                    200,
                    json={
                        "seccion": "4.1",
                        "titulo": "Indicaciones terapéuticas",
                        "contenido": "<p>Hipertensi&#243;n e insuficiencia card&#237;aca.</p>",
                    },
                )
            if sec == "4.2":
                return httpx.Response(
                    200,
                    json=[
                        {"seccion": "4.2", "titulo": "Posología y forma de administración"},
                        {
                            "seccion": "4.2.1",
                            "titulo": "Posología",
                            "contenido": "<p>Dosis inicial: 5-10 mg/d&#237;a.</p>",
                        },
                        {
                            "seccion": "4.2.2",
                            "titulo": "Forma de administración",
                            "contenido": "<p>V&#237;a oral.</p>",
                        },
                    ],
                )
            return httpx.Response(
                200,
                json={
                    "seccion": sec,
                    "titulo": f"Sección {sec}",
                    "contenido": f"<p>Texto limpio de {sec}.</p>",
                },
            )
        return httpx.Response(404)

    app, _ = _build_app(handler)
    with TestClient(app) as c:
        r1 = c.get("/v1/medicamentos/73300/ficha")
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["segmentada"] is True
        assert b1["secciones_solicitadas"] == ["4.1", "4.2", "4.3", "4.4", "4.5", "4.6", "4.8"]
        assert len(b1["secciones"]) == 7
        assert b1["cache_hit"] is False
        assert "Hipertensión e insuficiencia cardíaca." in b1["secciones"][0]["texto"]
        assert "<" not in b1["secciones"][0]["texto"]

        sec42 = b1["secciones"][1]
        assert len(sec42["subsecciones"]) == 2
        assert "4.2.1 Posología" in sec42["texto"]
        assert "Vía oral." in sec42["texto"]

        wa = b1["resumen_whatsapp"]
        assert "*ENALAPRIL CINFA 10 mg COMPRIMIDOS*" in wa
        assert "C09AA02" in wa
        assert "Nota de seguridad AEMPS" in wa
        assert "FT_73300.pdf" in wa
        assert "sin datos de pacientes" in wa
        assert ft_calls == 7

        r2 = c.get("/v1/medicamentos/73300/ficha")
        assert r2.status_code == 200
        assert r2.json()["cache_hit"] is True
        assert ft_calls == 7


def test_cima_ficha_non_segmented_fallback_to_pdf_html() -> None:
    ft_called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal ft_called
        if request.url.path == "/cima/rest/medicamento":
            return httpx.Response(200, json=_sample_med(nregistro="EU12345", segmentado=False))
        if "docSegmentado" in request.url.path:
            ft_called = True
        return httpx.Response(404)

    app, _ = _build_app(handler)
    with TestClient(app) as c:
        resp = c.get("/v1/medicamentos/EU12345/ficha")
        assert resp.status_code == 200
        body = resp.json()
        assert body["segmentada"] is False
        assert body["secciones"] == []
        assert body["ft_pdf_url"].endswith("/FT_EU12345.pdf")
        assert body["ft_html_url"].endswith("/FT_EU12345.html")
        assert body["warnings"]
        assert not ft_called

        idx_resp = c.get("/v1/medicamentos/EU12345/secciones")
        assert idx_resp.status_code == 200
        assert idx_resp.json()["segmentada"] is False
        assert idx_resp.json()["secciones"] == []
        assert not ft_called


def test_cima_secciones_index() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cima/rest/medicamento":
            return httpx.Response(200, json=_sample_med())
        if request.url.path == "/cima/rest/docSegmentado/secciones/1":
            return httpx.Response(
                200,
                json=[
                    {"seccion": "4.1", "titulo": "Indicaciones terapéuticas", "orden": 2},
                    {"seccion": "4.3", "titulo": "Contraindicaciones", "orden": 6},
                ],
            )
        return httpx.Response(404)

    app, _ = _build_app(handler)
    with TestClient(app) as c:
        resp = c.get("/v1/medicamentos/73300/secciones")
        assert resp.status_code == 200
        body = resp.json()
        assert body["segmentada"] is True
        assert [s["seccion"] for s in body["secciones"]] == ["4.1", "4.3"]


def test_cima_stale_while_error_and_upstream_503() -> None:
    fail_upstream = False

    def handler(request: httpx.Request) -> httpx.Response:
        if fail_upstream:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(
            200,
            json={"totalFilas": 1, "pagina": 1, "resultados": [_sample_med()]},
        )

    app, repo = _build_app(handler)
    with TestClient(app) as c:
        # Sin caché y upstream caído -> 503 controlado
        fail_upstream = True
        down = c.get("/v1/medicamentos/search", params={"query": "enalapril"})
        assert down.status_code == 503
        assert down.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"

        # Poblar caché fresca
        fail_upstream = False
        warm = c.get("/v1/medicamentos/search", params={"query": "enalapril"})
        assert warm.status_code == 200
        assert warm.json()["cache_stale"] is False

        # Marcar caché como expirada y tumbar upstream -> 200 stale-while-error
        for key in list(repo.store.keys()):
            repo.mark_stale(key)
        fail_upstream = True
        stale = c.get("/v1/medicamentos/search", params={"query": "enalapril"})
        assert stale.status_code == 200
        body = stale.json()
        assert body["cache_hit"] is True
        assert body["cache_stale"] is True
        assert any("caché" in w for w in body["warnings"])


def test_cima_auth_and_rate_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"totalFilas": 1, "pagina": 1, "resultados": [_sample_med()]},
        )

    settings = Settings(api_key="kmd_clin_test_cima", rate_limit_per_min=2)
    guard = ActiveDefenseGuard(rate_limit_per_min=2, rate_limit_per_day=10)
    app, _ = _build_app(handler, settings=settings, defense_guard=guard)
    with TestClient(app) as c:
        headers_ext = {"X-Real-IP": "203.0.113.88"}
        unauth = c.get(
            "/v1/medicamentos/search",
            params={"query": "enalapril"},
            headers=headers_ext,
        )
        assert unauth.status_code == 401

        auth_headers = {**headers_ext, "X-API-Key": "kmd_clin_test_cima"}
        ok1 = c.get(
            "/v1/medicamentos/search",
            params={"query": "enalapril"},
            headers=auth_headers,
        )
        assert ok1.status_code == 200

        limited = c.get(
            "/v1/medicamentos/search",
            params={"query": "enalapril"},
            headers=auth_headers,
        )
        assert limited.status_code == 429
