"""Fixtures y dobles en memoria para probar REST v1, MCP, caché WHO ICD-11 y seguridad."""

from __future__ import annotations

import json
import unicodedata
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.clients.aemps_cima import AempsCimaClient
from app.clients.who_icd11 import WhoIcd11Client
from app.config import Settings
from app.main import create_app
from app.repositories.cie10_repo import normalize_code_compact
from app.services.cima_service import CimaService
from app.services.coding_service import CodingService

# Aislar suite pytest del respaldo .env local (si existe) para pruebas deterministas
Settings.model_config["env_file"] = None


def _strip_accents(value: str) -> str:
    norm = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()


class FakeIcd11CacheRepo:
    def __init__(self) -> None:
        self.store: dict[str, Any] = {}

    async def get(self, cache_key: str) -> Any | None:
        return self.store.get(cache_key)

    async def set(
        self,
        cache_key: str,
        *,
        operation: str,
        release: str,
        lookup_value: str,
        payload: Any,
        ttl_hours: int = 168,
    ) -> None:
        self.store[cache_key] = payload


class FakeCie10Repo:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = [
            {
                "code": "E11",
                "code_compact": "E11",
                "code_type": "diagnostico",
                "title": "Diabetes mellitus tipo 2",
                "parent_code": None,
                "chapter": "E00-E89",
                "section": "Diabetes mellitus (E08-E13)",
                "billable": False,
                "requires_seventh_char": False,
                "seventh_char_notes": {},
                "excludes1": ["E10", "O24.4"],
                "excludes2": [],
                "includes_notes": [],
                "edition": "CIE-10-ES 5ª edición",
                "source": "Ministerio de Sanidad de España (eCIEmaps)",
            },
            {
                "code": "E11.9",
                "code_compact": "E119",
                "code_type": "diagnostico",
                "title": "Diabetes mellitus tipo 2 sin complicaciones",
                "parent_code": "E11",
                "chapter": "E00-E89",
                "section": "Diabetes mellitus (E08-E13)",
                "billable": True,
                "requires_seventh_char": False,
                "seventh_char_notes": {},
                "excludes1": ["E10.9", "P70.2"],
                "excludes2": ["E11.0-E11.8"],
                "includes_notes": ["Diabetes mellitus no insulinodependiente sin complicaciones"],
                "edition": "CIE-10-ES 5ª edición",
                "source": "Ministerio de Sanidad de España (eCIEmaps)",
            },
            {
                "code": "J18.9",
                "code_compact": "J189",
                "code_type": "diagnostico",
                "title": "Neumonía, organismo no especificado",
                "parent_code": "J18",
                "chapter": "J00-J99",
                "section": "Gripe y neumonía (J09-J18)",
                "billable": True,
                "requires_seventh_char": False,
                "seventh_char_notes": {},
                "excludes1": ["J12.-", "J13"],
                "excludes2": [],
                "includes_notes": ["Neumonía no especificada"],
                "edition": "CIE-10-ES 5ª edición",
                "source": "Ministerio de Sanidad de España (eCIEmaps)",
            },
            {
                "code": "0DTJ4ZZ",
                "code_compact": "0DTJ4ZZ",
                "code_type": "procedimiento",
                "title": "Resección de apéndice, abordaje endoscópico percutáneo",
                "parent_code": "0DTJ",
                "chapter": "0",
                "section": "Sistema Gastrointestinal",
                "billable": True,
                "requires_seventh_char": False,
                "seventh_char_notes": {},
                "excludes1": [],
                "excludes2": [],
                "includes_notes": [],
                "edition": "CIE-10-ES 5ª edición",
                "source": "Ministerio de Sanidad de España (eCIEmaps)",
            },
        ]

    async def get_catalog_info(self, catalog_key: str) -> dict[str, Any] | None:
        return {
            "catalog_key": catalog_key,
            "version": "CIE-10-ES 5ª edición",
            "source": "Ministerio de Sanidad de España (eCIEmaps)",
        }

    async def get_by_code(self, code: str, code_type: str) -> dict[str, Any] | None:
        compact = normalize_code_compact(code)
        for rec in self.records:
            if rec["code_type"] == code_type and rec["code_compact"] == compact:
                return rec
        return None

    async def get_hierarchy(self, code: str, code_type: str, max_depth: int = 8) -> list[str]:
        chain: list[str] = []
        current = await self.get_by_code(code, code_type)
        depth = 0
        while current and depth <= max_depth:
            chain.append(current["code"])
            parent = current.get("parent_code")
            current = await self.get_by_code(parent, code_type) if parent else None
            depth += 1
        return list(reversed(chain))

    async def search(
        self,
        query: str,
        *,
        code_type: str,
        billable_only: bool = False,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        q_norm = _strip_accents(query.strip())
        q_compact = normalize_code_compact(query)
        q_tokens = [tok for tok in q_norm.split() if tok]
        results: list[dict[str, Any]] = []
        for rec in self.records:
            if rec["code_type"] != code_type:
                continue
            if billable_only and not rec["billable"]:
                continue
            haystack = _strip_accents(
                " ".join([rec["code"], rec["title"], *rec.get("includes_notes", [])])
            )
            if rec["code_compact"] == q_compact:
                score = 1.0
            elif q_compact and rec["code_compact"].startswith(q_compact):
                score = 0.92
            else:
                hits = sum(1 for tok in q_tokens if tok in haystack)
                if hits == 0:
                    continue
                score = round(min(0.95, hits / max(len(q_tokens), 1)), 4)
            results.append({**rec, "score": score})
        results.sort(key=lambda r: (r["score"], r["billable"], r["code"]), reverse=True)
        return results[:limit]


class FakeLoincRepo:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = [
            {
                "loinc_num": "2345-7",
                "region": "es",
                "linguistic_variant": "esES12",
                "long_common_name": "Glucosa [Masa/Volumen] en suero o plasma",
                "short_name": "Glucosa SuerPl-mCnc",
                "component": "Glucosa",
                "property": "MCnc",
                "time_aspect": "Pt",
                "system_specimen": "Suero/Plasma",
                "scale_type": "Qn",
                "method_type": None,
                "loinc_class": "CHEM",
                "related_names": "Glucemia; Azúcar",
                "status": "ACTIVE",
                "version": "2.78",
                "source": "Regenstrief Institute — LOINC Linguistic Variant (esES12)",
            },
            {
                "loinc_num": "2345-7",
                "region": "ar",
                "linguistic_variant": "esAR7",
                "long_common_name": "Glucemia [Masa/Volumen] en suero o plasma",
                "short_name": "Glucemia SuerPl-mCnc",
                "component": "Glucosa",
                "property": "MCnc",
                "time_aspect": "Pt",
                "system_specimen": "Suero/Plasma",
                "scale_type": "Qn",
                "method_type": None,
                "loinc_class": "CHEM",
                "related_names": "Glucosa; Azúcar en sangre",
                "status": "ACTIVE",
                "version": "2.78",
                "source": "Regenstrief Institute — LOINC Linguistic Variant (esAR7)",
            },
            {
                "loinc_num": "2345-7",
                "region": "mx",
                "linguistic_variant": "esMX28",
                "long_common_name": "Glucosa [Masa/Volumen] en suero o plasma (MX)",
                "short_name": "Glucosa SuerPl MX",
                "component": "Glucosa",
                "property": "MCnc",
                "time_aspect": "Pt",
                "system_specimen": "Suero/Plasma",
                "scale_type": "Qn",
                "method_type": None,
                "loinc_class": "CHEM",
                "related_names": "Glucemia; Química sanguínea",
                "status": "ACTIVE",
                "version": "2.78",
                "source": "Regenstrief Institute — LOINC Linguistic Variant (esMX28)",
            },
        ]

    async def get_catalog_info(self, catalog_key: str) -> dict[str, Any] | None:
        return {
            "catalog_key": catalog_key,
            "version": "2.78",
            "source": f"Regenstrief Institute — LOINC ({catalog_key})",
        }

    async def get_by_code(
        self,
        loinc_num: str,
        *,
        region: str | None = None,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        norm = loinc_num.strip().upper()
        matches = [r for r in self.records if r["loinc_num"] == norm]
        if not matches:
            return None, []
        regions = [r["region"] for r in matches]
        if region:
            for r in matches:
                if r["region"] == region:
                    return r, regions
        return matches[0], regions

    async def search(
        self,
        query: str,
        *,
        region: str = "es",
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        q_norm = _strip_accents(query.strip())
        results: list[dict[str, Any]] = []
        for rec in self.records:
            if rec["region"] != region:
                continue
            haystack = _strip_accents(
                " ".join(
                    [
                        rec["loinc_num"],
                        rec["long_common_name"],
                        rec.get("short_name") or "",
                        rec.get("related_names") or "",
                    ]
                )
            )
            if q_norm in haystack:
                score = 1.0 if q_norm == rec["loinc_num"].lower() else 0.88
                results.append({**rec, "score": score})
        return results[:limit]


def build_mock_who_client(
    *,
    fail: bool = False,
    mode: str = "local",
    client_id: str = "",
    client_secret: str = "",
    cache_repo: FakeIcd11CacheRepo | None = None,
    call_counter: dict[str, int] | None = None,
) -> WhoIcd11Client:
    """Crea un WhoIcd11Client real respaldado por httpx.MockTransport (local o remote OAuth2)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if call_counter is not None:
            call_counter["total"] = call_counter.get("total", 0) + 1
        if fail:
            raise httpx.ConnectError("who-icd11 unreachable", request=request)

        path = request.url.path
        if path.endswith("/connect/token"):
            if call_counter is not None:
                call_counter["token"] = call_counter.get("token", 0) + 1
            return httpx.Response(
                200,
                json={"access_token": "tok-demo-oms", "expires_in": 3600},
            )

        assert request.headers.get("API-Version") == "v2"
        assert request.headers.get("Accept-Language") == "es"
        if mode == "remote":
            assert request.headers.get("Authorization") == "Bearer tok-demo-oms"

        if path.endswith("/mms/search"):
            q = request.url.params.get("q", "").lower()
            if "diabetes" in q:
                return httpx.Response(
                    200,
                    json={
                        "destinationEntities": [
                            {
                                "id": "http://id.who.int/icd/release/11/2026-01/mms/119724091",
                                "theCode": "5A11",
                                "title": "<em class='found'>Diabetes</em> mellitus tipo 2",
                                "chapter": "05",
                                "isLeaf": True,
                                "score": 0.91,
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"destinationEntities": []})

        if "/mms/codeinfo/5A11" in path:
            return httpx.Response(
                200,
                json={
                    "code": "5A11",
                    "stemId": "https://id.who.int/icd/release/11/2026-01/mms/119724091",
                    "linearizationUri": "http://id.who.int/icd/release/11/2026-01/mms",
                    "simplifiedCode": "5A11",
                },
            )

        if path.endswith("/mms/119724091"):
            return httpx.Response(
                200,
                json={
                    "title": {"@language": "es", "@value": "Diabetes mellitus tipo 2"},
                    "parent": ["http://id.who.int/icd/release/11/2026-01/mms/1651053999"],
                },
            )

        if "/mms/codeinfo/" in path:
            return httpx.Response(404, json={"error": "not found"})

        return httpx.Response(404, content=json.dumps({"error": "unknown"}))

    base_url = "https://id.who.int" if mode == "remote" else "http://who-icd11"
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(base_url=base_url, transport=transport)
    return WhoIcd11Client(
        base_url=base_url,
        release="2026-01",
        mode=mode,  # type: ignore[arg-type]
        client_id=client_id,
        client_secret=client_secret,
        cache_repo=cache_repo,
        http_client=http_client,
    )


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        api_key="",
        rapidapi_proxy_secret="",
        who_icd11_mode="remote",
        who_icd11_base_url="https://id.who.int",
        who_icd11_release="2026-01",
        mcp_allowed_hosts="salud.komodohosting.cloud,127.0.0.1:*,localhost:*",
    )


@pytest.fixture
def coding_service(test_settings: Settings) -> CodingService:
    return CodingService(
        cie10_repo=FakeCie10Repo(),
        loinc_repo=FakeLoincRepo(),
        who_client=build_mock_who_client(
            fail=False,
            mode="remote",
            client_id="demo-id",
            client_secret="demo-secret",
            cache_repo=FakeIcd11CacheRepo(),
        ),
        settings=test_settings,
    )


def build_mock_cima_service(settings: Settings) -> CimaService:
    """Crea un CimaService determinista respaldado por httpx.MockTransport (sin red real)."""
    sample_med: dict[str, Any] = {
        "nregistro": "73300",
        "nombre": "ENALAPRIL CINFA 10 mg COMPRIMIDOS",
        "pactivos": "ENALAPRIL MALEATO",
        "labtitular": "Laboratorios Cinfa S.A.",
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
        "ema": False,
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
        "docs": [
            {
                "tipo": 1,
                "url": "https://cima.aemps.es/cima/pdfs/ft/73300/FT_73300.pdf",
                "urlHtml": "https://cima.aemps.es/cima/dochtml/ft/73300/FT_73300.html",
                "secc": True,
                "fecha": 1794614369000,
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/medicamentos"):
            return httpx.Response(
                200,
                json={"totalFilas": 1, "pagina": 1, "resultados": [sample_med]},
            )
        if path.endswith("/medicamento"):
            if request.url.params.get("nregistro") == "73300":
                return httpx.Response(200, json=sample_med)
            return httpx.Response(404)
        if path.endswith("/docSegmentado/contenido/1"):
            sec = request.url.params.get("seccion", "4.1")
            return httpx.Response(
                200,
                json={
                    "seccion": sec,
                    "titulo": f"Sección clínica {sec}",
                    "contenido": f"<p>Contenido oficial limpio de secci&#243;n {sec}.</p>",
                },
            )
        return httpx.Response(404)

    http_client = httpx.AsyncClient(
        base_url="https://cima.aemps.es/cima/rest",
        transport=httpx.MockTransport(handler),
    )
    cima_client = AempsCimaClient(
        base_url="https://cima.aemps.es/cima/rest",
        cache_repo=None,
        http_client=http_client,
    )
    return CimaService(cima_client=cima_client, settings=settings)


@pytest.fixture
def cima_service(test_settings: Settings) -> CimaService:
    return build_mock_cima_service(test_settings)


@pytest.fixture
def client(
    test_settings: Settings,
    coding_service: CodingService,
    cima_service: CimaService,
):
    app = create_app(
        settings=test_settings,
        coding_service=coding_service,
        cima_service=cima_service,
    )
    with TestClient(app) as test_client:
        yield test_client
