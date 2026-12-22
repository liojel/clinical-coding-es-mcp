"""Esquemas Pydantic v2 del contrato determinista (REST y MCP)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.config import DEFAULT_NOTICE

CodeSystem = Literal["CIE10-DX", "CIE10-PCS", "CIE11", "LOINC"]
Cie10Type = Literal["diagnostico", "procedimiento"]
LoincRegion = Literal["es", "ar", "mx"]


def utc_now_iso() -> str:
    """Marca temporal ISO-8601 en UTC."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class ClinicalResponseBase(BaseModel):
    """Metadatos deterministas obligatorios en toda respuesta clínica."""

    code_system: str = Field(..., description="Identificador del sistema de codificación.")
    version: str = Field(..., description="Versión o edición oficial del catálogo.")
    source: str = Field(..., description="Fuente oficial y atribución.")
    retrieved_at: str = Field(default_factory=utc_now_iso, description="Fecha/hora UTC ISO-8601.")
    notice: str = Field(default=DEFAULT_NOTICE, description="Aviso legal de referencia clínica.")


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorDetail
    retrieved_at: str = Field(default_factory=utc_now_iso)
    notice: str = Field(default=DEFAULT_NOTICE)


class ValidateCodeResponse(ClinicalResponseBase):
    """Respuesta de validate_code(code, system)."""

    code: str
    normalized_code: str
    is_valid: bool
    billable: bool | None = None
    title: str | None = None
    parent_code: str | None = None
    hierarchy: list[str] = Field(default_factory=list)
    requires_seventh_char: bool | None = None
    notes: dict[str, Any] = Field(default_factory=dict)


class Cie10Item(BaseModel):
    code: str
    code_type: Cie10Type
    title: str
    billable: bool
    parent_code: str | None = None
    chapter: str | None = None
    section: str | None = None
    requires_seventh_char: bool = False
    excludes1: list[str] = Field(default_factory=list)
    score: float = Field(..., ge=0.0, le=1.0)
    source: str


class Cie10SearchResponse(ClinicalResponseBase):
    """Respuesta de search_cie10."""

    query: str
    type: Cie10Type
    billable_only: bool
    total: int
    results: list[Cie10Item]


class Cie11Item(BaseModel):
    code: str
    title: str
    uri: str | None = None
    chapter: str | None = None
    is_leaf: bool | None = None
    score: float = Field(..., ge=0.0, le=1.0)
    source: str


class Cie11SearchResponse(ClinicalResponseBase):
    """Respuesta de search_cie11."""

    query: str
    total: int
    results: list[Cie11Item]


class LoincItem(BaseModel):
    loinc_num: str
    region: LoincRegion
    linguistic_variant: str
    long_common_name: str
    short_name: str | None = None
    component: str | None = None
    property: str | None = None
    time_aspect: str | None = None
    system_specimen: str | None = None
    scale_type: str | None = None
    method_type: str | None = None
    loinc_class: str | None = None
    status: str | None = None
    score: float = Field(..., ge=0.0, le=1.0)
    source: str


class LoincSearchResponse(ClinicalResponseBase):
    """Respuesta de search_loinc_es."""

    query: str
    region: LoincRegion
    total: int
    results: list[LoincItem]


class ClinicalMappingCandidate(BaseModel):
    code_system: str
    code: str
    title: str
    billable: bool | None = None
    score: float = Field(..., ge=0.0, le=1.0)
    source: str


class MapClinicalTextRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"text": "diabetes mellitus tipo 2", "limit": 5},
                {"text": "insuficiencia venosa cronica", "limit": 5},
            ]
        }
    )

    text: str = Field(
        ...,
        min_length=2,
        max_length=500,
        description="Descripción clínica en español.",
    )
    limit: int = Field(default=5, ge=1, le=20, description="Máximo de candidatos por sistema.")


class MapClinicalTextResponse(ClinicalResponseBase):
    """Respuesta de map_clinical_text."""

    text: str
    cie10_candidates: list[ClinicalMappingCandidate] = Field(default_factory=list)
    cie11_candidates: list[ClinicalMappingCandidate] = Field(default_factory=list)
    candidates: list[ClinicalMappingCandidate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
