"""Entrypoint MCP stdio (`python -u -m app.mcp_server`) para proxies y directorios (Glama)."""

from __future__ import annotations

import logging
import sys

from mcp.server.fastmcp import FastMCP

from app.clients.aemps_cima import AempsCimaClient
from app.clients.who_icd11 import WhoIcd11Client
from app.config import Settings, get_settings
from app.db import DatabaseManager
from app.mcp_server.server import build_mcp_server
from app.repositories.cie10_repo import Cie10Repository
from app.repositories.cima_cache_repo import CimaCacheRepository
from app.repositories.icd11_cache_repo import Icd11CacheRepository
from app.repositories.loinc_repo import LoincRepository
from app.services.cima_service import CimaService
from app.services.coding_service import CodingService


def build_stdio_server(settings: Settings | None = None) -> FastMCP:
    """Construye el servidor FastMCP con inicialización perezosa de BD/WHO/CIMA."""
    cfg = settings or get_settings()
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
    )

    db_manager = DatabaseManager(cfg.database_url)
    cache_repo = Icd11CacheRepository(db_manager.session_factory)
    who_client = WhoIcd11Client(
        base_url=cfg.who_icd11_base_url,
        release=cfg.who_icd11_release,
        mode=cfg.who_icd11_mode,
        token_url=cfg.who_icd11_token_url,
        client_id=cfg.who_icd11_client_id,
        client_secret=cfg.who_icd11_client_secret,
        timeout_seconds=cfg.who_icd11_timeout_seconds,
        source=cfg.who_icd11_source,
        cache_repo=cache_repo,
        cache_ttl_hours=cfg.who_icd11_cache_ttl_hours,
    )
    coding_service = CodingService(
        cie10_repo=Cie10Repository(db_manager.session_factory),
        loinc_repo=LoincRepository(db_manager.session_factory),
        who_client=who_client,
        settings=cfg,
    )
    cima_cache_repo = CimaCacheRepository(db_manager.session_factory)
    cima_client = AempsCimaClient(
        base_url=cfg.cima_base_url,
        timeout_seconds=cfg.cima_timeout_seconds,
        cache_repo=cima_cache_repo,
        ttl_search_hours=cfg.cima_cache_ttl_search_hours,
        ttl_detail_hours=cfg.cima_cache_ttl_detail_hours,
        ttl_ft_hours=cfg.cima_cache_ttl_ft_hours,
    )
    cima_service = CimaService(cima_client=cima_client, settings=cfg)
    return build_mcp_server(coding_service, cfg, cima_service=cima_service)


def main() -> None:
    """Arranca el servidor MCP sobre transporte stdio (logs únicamente en stderr)."""
    build_stdio_server().run(transport="stdio")


if __name__ == "__main__":
    main()
