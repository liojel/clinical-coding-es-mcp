# Ficha Pública para Directorios MCP (Smithery / Glama)

## Título
**Codificación Clínica en Español MCP (CIE-10-ES, CIE-11, LOINC)**

## Resumen corto (ES)
Servidor MCP determinista en español con **370,040 códigos oficiales** (CIE-10-ES 6.ª ed. 2026, LOINC 2.83 `es/ar/mx`) + **CIE-11 OMS (2026-01)** en vivo. Diseñado para evitar alucinaciones de LLMs en diagnósticos, procedimientos y pruebas de laboratorio. Cero PII de pacientes.

## Short summary (EN)
Deterministic Spanish clinical coding MCP server with **370,040 official codes** (CIE-10-ES 6th ed. 2026, LOINC 2.83 `es/ar/mx`) + live **WHO ICD-11 (2026-01)**. Built to prevent LLM hallucinations in diagnoses, procedures, and lab codes. Zero patient PII.

## Endpoint remoto (Streamable HTTP)
- **URL:** `https://salud.komodohosting.cloud/mcp/`
- **Autenticación:** Cabecera `Authorization: Bearer <API_KEY>` o `X-API-Key: <API_KEY>`.
- **Protocolo:** MCP Streamable HTTP (`stateless_http=True`, `json_response=True`).

## Configuración de clientes

### Claude Desktop / Cursor / Windsurf
```json
{
  "mcpServers": {
    "clinical-coding-es": {
      "url": "https://salud.komodohosting.cloud/mcp/",
      "headers": {
        "Authorization": "Bearer kmd_clin_TU_LLAVE_AQUI"
      }
    }
  }
}
```

### Claude Code
```bash
claude mcp add --transport http clinical-coding-es https://salud.komodohosting.cloud/mcp/ \
  --header "Authorization: Bearer kmd_clin_TU_LLAVE_AQUI"
```

### Codex CLI
```bash
codex mcp add clinical-coding-es --url https://salud.komodohosting.cloud/mcp/
```

## Herramientas disponibles (5)

| Herramienta | Parámetros principales | Uso típico |
| :--- | :--- | :--- |
| `validate_code` | `code`, `system` (`CIE10-DX`, `CIE10-PCS`, `CIE11`, `LOINC`) | Verifica existencia exacta, si es facturable/final, jerarquía y notas oficiales. |
| `search_cie10` | `query`, `type` (`diagnostico`/`procedimiento`), `billable_only`, `limit` | Búsqueda sin tildes y tolerante a errores sobre 181,396 códigos CIE-10-ES 2026. |
| `search_cie11` | `query`, `limit` | Búsqueda normalizada en español contra WHO ICD-API v2 (`2026-01`). |
| `search_loinc_es` | `query`, `region` (`es`/`ar`/`mx`), `limit` | Pruebas de laboratorio en la variante regional oficial seleccionada (`esES12`, `esAR7`, `esMX28`). |
| `map_clinical_text` | `text`, `limit` | Mapea texto clínico libre en español a candidatos CIE-10-ES y CIE-11 con puntaje. |

## Atribuciones y aviso legal
- **CIE-11 (OMS):** Organización Mundial de la Salud — ICD-API v2 (`CC BY-ND 3.0 IGO`).
- **CIE-10-ES:** Ministerio de Sanidad de España (eCIEmaps, 6.ª edición, Enero 2026).
- **LOINC:** © Regenstrief Institute, Inc. (v2.83: `esES12`, `esAR7`, `esMX28`).
- Todas las respuestas incluyen metadatos deterministas (`code_system`, `version`, `source`, `retrieved_at`, `notice`) indicando que son datos oficiales de referencia y **no constituyen diagnóstico ni consejo médico**.
