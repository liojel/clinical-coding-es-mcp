"""Excepciones de dominio para respuestas de error deterministas."""

from __future__ import annotations


class AppError(Exception):
    """Error controlado con código de máquina, mensaje en español y estado HTTP."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class InvalidCodeSystemError(AppError):
    """Sistema de codificación clínica no soportado."""

    def __init__(self, system: str) -> None:
        super().__init__(
            code="INVALID_CODE_SYSTEM",
            message=(
                f"Sistema de codificación no soportado: '{system}'. "
                "Valores permitidos: CIE10-DX, CIE10-PCS, CIE11, LOINC."
            ),
            status_code=400,
            details={"supported_systems": ["CIE10-DX", "CIE10-PCS", "CIE11", "LOINC"]},
        )


class InvalidParameterError(AppError):
    """Parámetro inválido o fuera de rango."""

    def __init__(self, message: str, details: dict | None = None) -> None:
        super().__init__(
            code="INVALID_PARAMETER",
            message=message,
            status_code=400,
            details=details,
        )


class UnauthorizedError(AppError):
    """Credenciales de API ausentes o inválidas."""

    def __init__(self, message: str = "Credenciales de acceso inválidas o ausentes.") -> None:
        super().__init__(code="UNAUTHORIZED", message=message, status_code=401)


class AccessDeniedError(AppError):
    """Acceso bloqueado por Defensa Activa perimetral."""

    def __init__(self, message: str = "Acceso denegado.") -> None:
        super().__init__(code="ACCESS_DENIED", message=message, status_code=403)


class RateLimitedError(AppError):
    """Límite de peticiones excedido."""

    def __init__(self, message: str = "Límite de peticiones excedido. Intenta más tarde.") -> None:
        super().__init__(code="RATE_LIMITED", message=message, status_code=429)


class UpstreamUnavailableError(AppError):
    """Servicio externo o instancia WHO ICD-11 no disponible."""

    def __init__(self, service: str, message: str) -> None:
        super().__init__(
            code="UPSTREAM_UNAVAILABLE",
            message=message,
            status_code=503,
            details={"service": service},
        )


class DatabaseUnavailableError(AppError):
    """Base de datos PostgreSQL no disponible."""

    def __init__(
        self,
        message: str = "Base de datos de referencia temporalmente no disponible.",
    ) -> None:
        super().__init__(
            code="DATABASE_UNAVAILABLE",
            message=message,
            status_code=503,
            details={"service": "postgres"},
        )
