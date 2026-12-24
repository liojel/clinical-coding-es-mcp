# API REST + Servidor MCP de Codificación Clínica en Español (MVP 1)

Servicio determinista y ligero de referencia clínica oficial en español para desarrolladores y agentes de IA. Unifica en un único backend (**FastAPI + MCP Streamable HTTP**):

- **CIE-10-ES Diagnósticos y Procedimientos** (Ministerio de Sanidad de España — eCIEmaps, 6.ª edición, Enero 2026).
- **CIE-11 en español** (**WHO ICD-API v2**, release `2026-01`, modo remoto OAuth2 con caché persistente en PostgreSQL o modo local en nodo dedicado).
- **LOINC 2.83 en español** con variantes regionales oficiales: España (`esES12`), Argentina (`esAR7`) y México (`esMX28`).
- **Medicamentos AEMPS CIMA (España):** búsqueda oficial por nombre, principio activo o código ATC y extracción limpia de Fichas Técnicas segmentadas con caché persistente y respaldo *stale-while-error*.

> **Importante:** Este servicio **solo entrega catálogos públicos de referencia**. No almacena expedientes clínicos ni datos personales de pacientes (PII) y no constituye consejo ni diagnóstico médico.

---

## Arquitectura de producción — Opción B (`Komodo-Hosting-V2`)

Optimizada para el VPS actual de **`2 vCPU / 2 GB RAM`** (`613 MiB` RAM disponible medida antes del despliegue):

- **Un único contenedor nuevo (`clinical-api-mcp`)**: `mem_limit: 256m`, `cpus: 0.5`, **sin puertos expuestos al host**.
- **Reverse Proxy existente:** **Traefik v2.11** sobre la red externa `komodo-hosting_komodo-network` exponiendo **`https://salud.komodohosting.cloud`** (`certresolver=myresolver`).
- **Base de datos compartida (`komodo-db`, `postgres:16-alpine`):** BD y usuario dedicados (`clinical_coding` / `clinical_user`) utilizando **`unaccent 1.1` + `pg_trgm 1.6`** (sin requerir `pgvector`).
- **CIE-11 OMS (sin contenedor pesado local):** `WHO_ICD11_MODE=remote` (OAuth2 `client_credentials`) con caché persistente en `public.icd11_cache` (TTL configurable `WHO_ICD11_CACHE_TTL_HOURS=168`).
- **Escalado futuro (`docker-compose.standalone.yml` + `db/init_pgvector_optional.sql`):** listo para migrar a nodo dedicado de 4+ GB RAM con `whoicd/icd-api` local y `pgvector` (`vector(384)`, compatible con `fastembed` ONNX).

### Endurecimiento Komodo Active Defense integrado
- **`MCP_ALLOWED_HOSTS`:** protección DNS rebinding en `FastMCP` (`salud.komodohosting.cloud,127.0.0.1:*,localhost:*`).
- **Anti-spoofing Cloudflare (22 CIDRs):** solo acepta `CF-Connecting-IP` si el salto TCP real proviene de Cloudflare.
- **Whitelist interna:** protege loopback, RFC1918/ULA/link-local y nodos confiables configurados vía `TRUSTED_WHITELIST_IPS`.
- **Honey-Tokens + Auto-Ban + Telegram:** rutas trampa (`/.env`, `/.env_backup`, `/admin/backup.sql`, `/dump.sql`, `/api/internal/debug-keys`, `/shell.php`, etc.) disparan auto-ban en memoria (`24h`) y alerta forense no bloqueante a Telegram (`timeout 2s`, cooldown 15 min).
- **Rate-limiting acotado (`RATE_LIMIT_PER_MIN`, `RATE_LIMIT_PER_DAY`)** y **Output Guard** recursivo anti-exfiltración de secretos/DSNs/rutas internas.

---

## Estructura de carpetas

```text
clinical-coding-es-mcp/
├── app/
│   ├── api/v1.py                  # Router REST /v1 y auth opcional (API Key / RapidAPI)
│   ├── clients/who_icd11.py       # Cliente WHO ICD-API v2 (remote OAuth2+caché o local)
│   ├── mcp_server/server.py       # FastMCP (Streamable HTTP) con MCP_ALLOWED_HOSTS
│   ├── repositories/
│   │   ├── cie10_repo.py          # SQL 100% parametrizado de CIE-10-ES
│   │   ├── loinc_repo.py          # SQL 100% parametrizado de LOINC ES/AR/MX
│   │   └── icd11_cache_repo.py    # Caché persistente de respuestas WHO ICD-API
│   ├── services/coding_service.py # Lógica de los 5 contratos MVP 1 + Input/Output Guard
│   ├── config.py                  # pydantic-settings desde .env
│   ├── db.py                      # Engine asíncrono SQLAlchemy + psycopg3
│   ├── exceptions.py              # Errores deterministas con códigos de máquina
│   ├── main.py                    # App FastAPI + Active Defense + montaje /mcp
│   ├── schemas.py                 # Pydantic v2 con metadatos obligatorios
│   └── security.py                # Anti-spoof CF, whitelist, Honey-Tokens, Output Guard
├── data/
│   ├── raw/{cie10_es,loinc}/      # Archivos oficiales (no versionados en git)
│   └── samples/                   # Muestras sintéticas mínimas para tests y --dry-run
├── db/
│   ├── init.sql                   # Esquema Opción B (unaccent + pg_trgm + icd11_cache)
│   └── init_pgvector_optional.sql # Migración aditiva para nodo dedicado con pgvector
├── etl/
│   ├── common.py                  # SHA-256, streaming CSV y helpers psycopg
│   ├── load_cie10_es.py           # ETL streaming CIE-10-ES (--batch-size 500)
│   └── load_loinc_es.py           # ETL streaming LOINC ES/AR/MX (--batch-size 500)
├── tests/                         # REST v1, MCP, Active Defense y ETL streaming
├── .env.example
├── .gitignore
├── Dockerfile
├── docker-compose.yml             # Producción Opción B (Komodo-Hosting-V2)
├── docker-compose.standalone.yml  # Referencia futura (VPS dedicado + pgvector + who-icd11)
├── pyproject.toml
└── README.md
```

---

## Despliegue en `Komodo-Hosting-V2` (Opción B)

1. Crear BD y usuario dedicados en `komodo-db` y aplicar `db/init.sql`:
   ```bash
   docker exec -i komodo-db psql -U "$POSTGRES_USER" -c "CREATE USER clinical_user WITH PASSWORD '<clave_segura>';"
   docker exec -i komodo-db psql -U "$POSTGRES_USER" -c "CREATE DATABASE clinical_coding OWNER clinical_user;"
   docker exec -i komodo-db psql -U "$POSTGRES_USER" -d clinical_coding < db/init.sql
   ```
2. Copiar `.env.example` a `.env`, definir `DATABASE_URL`, credenciales OAuth2 `WHO_ICD11_CLIENT_ID` / `WHO_ICD11_CLIENT_SECRET`, `TELEGRAM_BOT_TOKEN` / `ADMIN_CHAT_ID` y opcionalmente `API_KEY` / `RAPIDAPI_PROXY_SECRET`.
3. Levantar únicamente el servicio `api-mcp` (con `mem_limit: 256m`):
   ```bash
   docker compose up -d --build
   ```
4. Comprobar salud vía Traefik:
   ```bash
   curl https://salud.komodohosting.cloud/health
   ```

---

## Ingesta de datos oficiales en streaming (ETL)

Los scripts procesan los archivos línea a línea (`open_tabular_stream`: soporta **CSV/TSV**, **Excel `.xlsx` oficial de eCIE-Maps 2026** y **directo desde `Loinc_2.83.zip`** sin extraer a disco) y confirman por lotes (`--batch-size 500` por defecto) para evitar picos de memoria en el VPS de 2 GB.

```bash
# Validación previa sin BD
python -m etl.load_cie10_es --file data/raw/cie10_es/Diagnosticos_Tabla_Referencia_CIE10ES_2026.xlsx --type diagnostico --batch-size 500 --dry-run
python -m etl.load_cie10_es --file data/raw/cie10_es/Procedimientos_Tabla_Referencia_CIE10ES_2026.xlsx --type procedimiento --batch-size 500 --dry-run
python -m etl.load_loinc_es --file data/raw/loinc/Loinc_2.83.zip --region es --batch-size 500 --dry-run

# Carga real dentro del contenedor (data/raw montado en solo lectura)
docker compose exec -T api-mcp python -m etl.load_cie10_es --file /srv/app/data/raw/cie10_es/Diagnosticos_Tabla_Referencia_CIE10ES_2026.xlsx --type diagnostico --batch-size 500
docker compose exec -T api-mcp python -m etl.load_cie10_es --file /srv/app/data/raw/cie10_es/Procedimientos_Tabla_Referencia_CIE10ES_2026.xlsx --type procedimiento --batch-size 500
docker compose exec -T api-mcp python -m etl.load_loinc_es --file /srv/app/data/raw/loinc/Loinc_2.83.zip --region es --batch-size 500
docker compose exec -T api-mcp python -m etl.load_loinc_es --file /srv/app/data/raw/loinc/Loinc_2.83.zip --region ar --batch-size 500
docker compose exec -T api-mcp python -m etl.load_loinc_es --file /srv/app/data/raw/loinc/Loinc_2.83.zip --region mx --batch-size 500
```

---

## Contrato API REST + Servidor MCP (`v0.3.0`, 7 herramientas MCP)

Todas las respuestas incluyen: `code_system`, `version`, `source`, `retrieved_at` (UTC ISO-8601) y `notice`.

- `GET /v1/validate?code=E11.9&system=CIE10-DX` (`CIE10-DX`, `CIE10-PCS`, `CIE11`, `LOINC`) → tool MCP `validate_code`
- `GET /v1/cie10/search?query=neumonia&type=diagnostico&billable_only=true&limit=10` → `search_cie10`
- `GET /v1/cie11/search?query=diabetes&limit=10` → `search_cie11`
- `GET /v1/loinc/search?query=glucemia&region=ar&limit=10` (`es`, `ar`, `mx`) → `search_loinc_es`
- `POST /v1/map` (`{"text": "diabetes mellitus tipo 2", "limit": 5}`) → `map_clinical_text`
- `GET /v1/medicamentos/search?query=enalapril&limit=10` (filtros: `query`, `principio_activo`, `atc`, `comercializado`, `page`, `limit`) → `search_medicamentos_cima`
- `GET /v1/medicamentos/{nregistro}`, `GET /v1/medicamentos/{nregistro}/secciones` y `GET /v1/medicamentos/{nregistro}/ficha?secciones=4.1,4.2` → `get_ficha_tecnica_cima`

### Conexión MCP (Streamable HTTP)

El endpoint acepta `Authorization: Bearer <API_KEY>` o `X-API-Key: <API_KEY>`:

```json
{
  "mcpServers": {
    "clinical-coding-es": {
      "url": "https://salud.komodohosting.cloud/mcp/",
      "headers": {
        "Authorization": "Bearer <API_KEY>"
      }
    }
  }
}
```

---

## Empaquetado comercial y directorios

- **Autoservicio 100% sin PayPal (`/pricing`):** planes mensuales (`Pro $15`, `Ultra $49`, `Mega $149`) en **USDT (BSC BEP-20)** con verificación on-chain automática y emisión instantánea de `X-API-Key` (`POST /v1/billing/verify-usdt`), botón opcional **DePay Web3** y soporte de micropagos nativos **`x402` v2 (USDC en red Base `eip155:8453`, `$0.005–$0.008`/llamada)**.
- **RapidAPI:** esquema exportado y guía en `deploy/rapidapi/` (`openapi.json` y `RAPIDAPI_SETUP.md`).
- **Apify Store (Standby MCP + Pay-Per-Event):** Actor proxy ligero en `deploy/apify/`.
- **Directorios MCP:** manifiestos `smithery.yaml`, `glama.json` y ficha de publicación en `deploy/mcp-directories/LISTING_SMITHERY_GLAMA.md`.

---

## Pruebas locales y calidad

```bash
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m ruff check app etl tests
```

---

## Licencia del código

El código fuente de este repositorio se distribuye bajo la licencia **MIT** (consulta el archivo [LICENSE](LICENSE)).

> Esta licencia aplica **únicamente al código fuente del software** y no altera ni sustituye las licencias, atribuciones ni términos de uso de los catálogos clínicos oficiales detallados a continuación.

---

## Atribuciones y licencias de fuentes oficiales

- **CIE-11 (OMS):** Datos servidos sin alterar desde WHO ICD-API v2 (`CC BY-ND 3.0 IGO`).
- **CIE-10-ES (Diagnósticos y Procedimientos):** Ministerio de Sanidad de España (eCIEmaps).
- **LOINC:** © Regenstrief Institute, Inc. Variantes lingüísticas oficiales `esES12`, `esAR7` y `esMX28`.
- **AEMPS CIMA:** Agencia Española de Medicamentos y Productos Sanitarios (API REST pública oficial de medicamentos y Fichas Técnicas).
