# Guía rápida de alta en RapidAPI (`salud.komodohosting.cloud`)

## 1. Importar el esquema OpenAPI
1. Entra a **RapidAPI Studio** → **Add New API**.
2. Selecciona **Import OpenAPI / Swagger** y sube `deploy/rapidapi/openapi.json` (también disponible en vivo en `https://salud.komodohosting.cloud/openapi.json`).
3. Verifica en **Hub Listing / General**:
   - **Nombre sugerido:** `Codificación Clínica en Español (CIE-10-ES, CIE-11, LOINC)`
   - **Categoría:** `Medical` / `Health and Fitness` / `Data`
   - **Base URL:** `https://salud.komodohosting.cloud`
4. En **Gateway → Security**, activa **Proxy Secret** y copia el valor exacto de **`X-RapidAPI-Proxy-Secret`**.

## 2. Cargar `RAPIDAPI_PROXY_SECRET` en producción (sin exponerlo en logs ni git)
En el VPS (`ssh komodo`), ejecuta este comando sustituyendo `<TU_SECRETO_RAPIDAPI>`:

```bash
python3 - <<'PY'
import os, pathlib
p = pathlib.Path("/root/clinical-coding-es-mcp/.env")
secret = "<TU_SECRETO_RAPIDAPI>"
lines = p.read_text(encoding="utf-8").splitlines()
out, found = [], False
for line in lines:
    if line.startswith("RAPIDAPI_PROXY_SECRET="):
        out.append(f"RAPIDAPI_PROXY_SECRET={secret}")
        found = True
    else:
        out.append(line)
if not found:
    out.append(f"RAPIDAPI_PROXY_SECRET={secret}")
p.write_text("\n".join(out) + "\n", encoding="utf-8")
os.chmod(p, 0o600)
print("OK chmod 600")
PY
cd /root/clinical-coding-es-mcp && docker compose up -d
```

> **Nota de seguridad:** No publiques `RAPIDAPI_PROXY_SECRET` en repositorios ni chats. `clinical-api-mcp` ya valida automáticamente tanto `X-RapidAPI-Proxy-Secret` (tráfico desde RapidAPI) como `X-API-Key` / `Authorization: Bearer` (tráfico directo y MCP) usando `hmac.compare_digest`.

## 3. Verificación rápida post-alta
```bash
# Sin llave ni RapidAPI secret -> 401
curl -i "https://salud.komodohosting.cloud/v1/validate?code=E11.9&system=CIE10-DX"

# Con X-RapidAPI-Proxy-Secret válido -> 200
curl -H "X-RapidAPI-Proxy-Secret: <TU_SECRETO_RAPIDAPI>" \
  "https://salud.komodohosting.cloud/v1/validate?code=4548-4&system=LOINC"
```

## 4. Planes sugeridos (autoservicio en USD)
| Plan | Precio/mes | Cuota incluida | Excedente |
| :--- | ---: | ---: | ---: |
| **Basic (Free)** | $0 | 100 req/mes | Hard limit |
| **Pro** | $15 | 5,000 req/mes | $0.004 / req |
| **Ultra** | $49 | 25,000 req/mes | $0.0025 / req |
| **Mega** | $149 | 100,000 req/mes | $0.0018 / req |

> **Atribución obligatoria en la ficha de RapidAPI:**
> *Datos oficiales de referencia: CIE-10-ES 6ª ed. (Ministerio de Sanidad de España / eCIEmaps), CIE-11 MMS 2026-01 (OMS, CC BY-ND 3.0 IGO) y LOINC 2.83 (Regenstrief Institute: esES12, esAR7, esMX28). No constituyen diagnóstico ni consejo médico.*
