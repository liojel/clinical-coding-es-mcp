"""Gestión del motor asíncrono SQLAlchemy (PostgreSQL + psycopg)."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def normalize_async_database_url(database_url: str) -> str:
    """Asegura el uso del driver psycopg3 compatible con SQLAlchemy asyncio."""
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    if database_url.startswith("postgres://"):
        return database_url.replace("postgres://", "postgresql+psycopg://", 1)
    return database_url


class DatabaseManager:
    """Encapsula ciclo de vida del engine y fábrica de sesiones asíncronas."""

    def __init__(self, database_url: str) -> None:
        self.database_url = normalize_async_database_url(database_url)
        self.engine: AsyncEngine = create_async_engine(
            self.database_url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=10,
        )
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
            class_=AsyncSession,
        )

    async def check_health(self) -> bool:
        """Comprueba conectividad básica contra PostgreSQL."""
        try:
            async with self.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    async def dispose(self) -> None:
        """Cierra el pool de conexiones al apagar el servicio."""
        await self.engine.dispose()
