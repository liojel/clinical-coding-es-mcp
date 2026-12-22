# Despliegue en Apify Store (Standby MCP Server + Pay-Per-Event)

Este paquete (`deploy/apify/`) publica un **Proxy Standby ultra ligero** en Apify Store que cobra por evento (PPE) y reenvía cada consulta autenticada hacia `https://salud.komodohosting.cloud`, sin duplicar PostgreSQL ni los 370,040 registros dentro de Apify.

## 1. Requisitos previos
```bash
npm install -g apify-cli
apify login
```

## 2. Publicar el Actor
```bash
cd deploy/apify
apify push
```

## 3. Configurar secretos y Standby Mode en Apify Console
1. En el Actor recién creado → **Settings → Environment variables**:
   - `UPSTREAM_API_URL` = `https://salud.komodohosting.cloud`
   - `UPSTREAM_API_KEY` = *(pegar el valor de `API_KEY` de `/root/clinical-coding-es-mcp/.env` marcado como **Secret**)*
2. Activar **Standby Mode** (`usesStandbyMode: true`, `webServerMcpPath: "/mcp"`).
3. En **Monetization → Pay per event**, cargar los 5 eventos definidos en `.actor/pay_per_event.json`:
   - `validate-code`: `$0.005`
   - `search-cie10`: `$0.006`
   - `search-cie11`: `$0.008`
   - `search-loinc-es`: `$0.006`
   - `map-clinical-text`: `$0.008`

## 4. URL pública de conexión MCP en Apify
Una vez publicado:
```text
https://<tu-usuario>--clinical-coding-es-mcp.apify.actor/mcp
```
Los clientes con token de Apify (`Authorization: Bearer <APIFY_TOKEN>`) podrán usar las 5 herramientas clínicas pagando únicamente por cada llamada exitosa.
