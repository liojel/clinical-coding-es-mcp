"""Endpoints públicos de autoservicio sin PayPal (/pricing y /v1/billing/*)."""

from __future__ import annotations

import html
from typing import Any

from fastapi import APIRouter, Header, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.config import Settings
from app.exceptions import UnauthorizedError
from app.security import is_authorized_request
from app.services.crypto_billing import (
    BILLING_PLANS,
    hash_api_key,
    verify_usdt_and_issue_key,
)
from app.services.x402_service import get_x402_prices_usd

router = APIRouter(tags=["Facturación sin PayPal"])


class VerifyUsdtRequest(BaseModel):
    """Solicitud de verificación on-chain USDT BEP-20 para emitir API Key."""

    plan: str = Field(..., min_length=2, max_length=20, description="Plan: pro, ultra o mega.")
    tx_hash: str = Field(
        ...,
        min_length=66,
        max_length=66,
        description="Hash hexadecimal de la transacción en BNB Smart Chain (0x...).",
    )
    email: str | None = Field(default=None, max_length=160, description="Correo opcional.")


def _extract_bearer_or_key(x_api_key: str | None, authorization: str | None) -> str:
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    if authorization:
        parts = authorization.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
    return ""


@router.get("/v1/billing/plans")
async def get_billing_plans(request: Request) -> dict[str, Any]:
    """Devuelve los planes mensuales USDT BEP-20, estado DePay y tarifas x402 USDC."""
    cfg: Settings = request.app.state.settings
    return {
        "plans": list(BILLING_PLANS.values()),
        "usdt_bsc": {
            "enabled": bool(cfg.pay_usdt_bsc_wallet.strip()),
            "network": "BNB Smart Chain (BEP-20)",
            "chain_id": 56,
            "wallet": cfg.pay_usdt_bsc_wallet.strip(),
            "token_contract": cfg.pay_usdt_bsc_contract.strip(),
            "token_symbol": "USDT",
        },
        "depay": {
            "enabled": bool(cfg.depay_integration_id.strip()),
            "integration_id": cfg.depay_integration_id.strip(),
        },
        "x402": {
            "enabled": bool(cfg.x402_enabled and cfg.x402_pay_to_wallet.strip()),
            "version": 2,
            "network": cfg.x402_network,
            "asset": cfg.x402_usdc_asset,
            "pay_to": cfg.x402_pay_to_wallet.strip(),
            "facilitator_url": cfg.x402_facilitator_url.strip(),
            "prices_usd": get_x402_prices_usd(),
        },
        "notice": cfg.notice,
    }


@router.post("/v1/billing/verify-usdt", status_code=201)
async def verify_usdt_payment(payload: VerifyUsdtRequest, request: Request) -> dict[str, Any]:
    """Verifica un pago USDT (BSC BEP-20) on-chain y emite una API Key al instante."""
    cfg: Settings = request.app.state.settings
    billing_repo = getattr(request.app.state, "billing_repo", None)
    http_client = getattr(request.app.state, "billing_http_client", None)
    return await verify_usdt_and_issue_key(
        plan_key=payload.plan,
        tx_hash=payload.tx_hash,
        payer_email=payload.email,
        billing_repo=billing_repo,
        settings=cfg,
        http_client=http_client,
    )


@router.get("/v1/billing/me")
async def get_my_plan(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """Devuelve el consumo y vigencia de la API Key enviada."""
    cfg: Settings = request.app.state.settings
    if is_authorized_request(
        expected_api_key=cfg.api_key,
        expected_rapidapi_secret=cfg.rapidapi_proxy_secret,
        x_api_key=x_api_key,
        authorization=authorization,
        x_rapidapi_proxy_secret=None,
    ) and (cfg.api_key.strip()):
        return {
            "plan": "master",
            "unlimited": True,
            "is_active": True,
            "notice": cfg.notice,
        }

    token = _extract_bearer_or_key(x_api_key, authorization)
    billing_repo = getattr(request.app.state, "billing_repo", None)
    if not token or billing_repo is None:
        raise UnauthorizedError("Se requiere una API Key válida en X-API-Key o Bearer.")

    status = await billing_repo.get_api_key_status(hash_api_key(token))
    if status is None:
        raise UnauthorizedError("API Key no encontrada o inválida.")
    return {**status, "notice": cfg.notice}


@router.get("/pricing", response_class=HTMLResponse)
async def pricing_page(request: Request) -> HTMLResponse:
    """Página minimalista de autoservicio 100% sin PayPal (USDT BEP-20 + DePay + x402)."""
    cfg: Settings = request.app.state.settings
    wallet = html.escape(cfg.pay_usdt_bsc_wallet.strip() or "No configurada aún")
    x402_wallet = html.escape(cfg.x402_pay_to_wallet.strip() or "No configurada")
    depay_id = html.escape(cfg.depay_integration_id.strip())
    depay_head = (
        '<script defer async src="https://integrate.depay.com/widgets/v13.js"></script>'
        if depay_id
        else ""
    )
    depay_block = (
        f"""
        <div class="depay-wrap">
          <button type="button" class="btn-secondary" onclick="openDePay()">
            Pagar con DePay Web3 (USDT / BNB / SOL)
          </button>
          <span class="muted">Luego pega el hash de transacción abajo para activar tu llave.</span>
        </div>
        <script>
          function openDePay() {{
            if (!window.DePayWidgets) {{
              alert("Cargando widget Web3, intenta en un segundo.");
              return;
            }}
            DePayWidgets.Payment({{ integration: "{depay_id}" }});
          }}
        </script>
        """
        if depay_id
        else ""
    )

    x402_status = "Activo" if (cfg.x402_enabled and cfg.x402_pay_to_wallet.strip()) else "Inactivo"
    x402_rows = "".join(
        f"<tr><td><code>{html.escape(route)}</code></td><td>${price:.3f} USDC</td></tr>"
        for route, price in get_x402_prices_usd().items()
    )

    page = f"""<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Planes API + MCP Clínica en Español (Sin PayPal)</title>
  {depay_head}
  <style>
    :root {{
      --bg:#0b1220; --card:#121b2f; --border:#24324d;
      --text:#e6edf7; --muted:#97a6c2; --accent:#2dd4bf; --accent2:#38bdf8;
    }}
    * {{ box-sizing:border-box; }}
    body {{
      margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
      background:radial-gradient(circle at top,#13223b 0%,var(--bg) 55%);
      color:var(--text); line-height:1.5;
    }}
    .wrap {{ max-width:980px; margin:0 auto; padding:32px 18px 56px; }}
    h1 {{ margin:0 0 8px; font-size:clamp(1.6rem,3vw,2.2rem); }}
    h2 {{ margin:28px 0 12px; font-size:1.25rem; color:var(--accent); }}
    .sub {{ color:var(--muted); margin:0 0 24px; }}
    .grid {{
      display:grid; grid-template-columns:repeat(auto-fit,minmax(230px,1fr)); gap:14px;
    }}
    .card {{
      background:var(--card); border:1px solid var(--border);
      border-radius:14px; padding:18px;
    }}
    .price {{ font-size:2rem; font-weight:700; color:var(--accent); margin:6px 0; }}
    .muted {{ color:var(--muted); font-size:0.9rem; }}
    code {{
      background:#09101d; border:1px solid var(--border);
      border-radius:6px; padding:2px 6px; font-size:0.86rem; word-break:break-all;
    }}
    .wallet-box {{
      display:flex; gap:10px; align-items:center; flex-wrap:wrap;
      margin:10px 0 16px;
    }}
    button, .btn-secondary {{
      cursor:pointer; border:0; border-radius:8px; padding:10px 14px;
      font-weight:600; font-size:0.92rem;
    }}
    .btn-primary {{ background:var(--accent); color:#042f2e; }}
    .btn-secondary {{
      background:#1e2c49; color:var(--text); border:1px solid var(--border);
    }}
    form {{ display:grid; gap:10px; max-width:620px; }}
    select, input {{
      width:100%; padding:10px 12px; border-radius:8px;
      border:1px solid var(--border); background:#09101d; color:var(--text);
      font-size:0.95rem;
    }}
    #result {{
      margin-top:14px; padding:12px; border-radius:10px;
      background:#09101d; border:1px solid var(--border); display:none;
    }}
    table {{ width:100%; border-collapse:collapse; margin-top:8px; }}
    th, td {{
      text-align:left; padding:8px 10px; border-bottom:1px solid var(--border);
      font-size:0.92rem;
    }}
    .depay-wrap {{ display:flex; gap:12px; align-items:center; flex-wrap:wrap; margin:12px 0; }}
    footer {{
      margin-top:36px; padding-top:16px; border-top:1px solid var(--border);
      color:var(--muted); font-size:0.84rem;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Codificación Clínica en Español — API + MCP</h1>
    <p class="sub">
      370,040 códigos oficiales (CIE-10-ES 6ª ed. 2026, LOINC 2.83 ES/AR/MX) + CIE-11 OMS (2026-01).
      Cero PII de pacientes. <strong>100% sin PayPal</strong>: activación automática en USDT o x402.
    </p>

    <div class="grid">
      <div class="card">
        <div><strong>Pro</strong></div>
        <div class="price">$15 <span class="muted">USDT / 30 días</span></div>
        <div class="muted">5,000 consultas mensuales · REST + MCP</div>
      </div>
      <div class="card">
        <div><strong>Ultra</strong></div>
        <div class="price">$49 <span class="muted">USDT / 30 días</span></div>
        <div class="muted">25,000 consultas mensuales · REST + MCP</div>
      </div>
      <div class="card">
        <div><strong>Mega</strong></div>
        <div class="price">$149 <span class="muted">USDT / 30 días</span></div>
        <div class="muted">100,000 consultas mensuales · REST + MCP</div>
      </div>
    </div>

    <div class="card" style="margin-top:18px">
      <h2>1. Paga en USDT (BNB Smart Chain · BEP-20) y activa tu llave al instante</h2>
      <div class="muted">Envía exactamente $15, $49 o $149 USDT (BEP-20) a la wallet oficial:</div>
      <div class="wallet-box">
        <code id="bsc-wallet">{wallet}</code>
        <button type="button" class="btn-secondary" onclick="copyText('bsc-wallet')">Copiar</button>
      </div>
      {depay_block}
      <form id="verify-form">
        <label>Plan adquirido
          <select id="plan" name="plan">
            <option value="pro">Pro — $15 USDT (5,000 req / 30 días)</option>
            <option value="ultra">Ultra — $49 USDT (25,000 req / 30 días)</option>
            <option value="mega">Mega — $149 USDT (100,000 req / 30 días)</option>
          </select>
        </label>
        <label>Hash de transacción (BSC <code>0x...</code>)
          <input id="tx_hash" name="tx_hash" placeholder="0x..." required />
        </label>
        <label>Correo (opcional)
          <input id="email" name="email" type="email" placeholder="tu@correo.com" />
        </label>
        <div>
          <button type="submit" class="btn-primary">Verificar pago y emitir API Key</button>
        </div>
      </form>
      <div id="result"></div>
    </div>

    <div class="card" style="margin-top:18px">
      <h2>2. Micropagos nativos x402 para agentes de IA (USDC en Base)</h2>
      <p class="muted">
        Estado: <strong>{x402_status}</strong> · Red: <code>{html.escape(cfg.x402_network)}</code>
        · Destino: <code>{x402_wallet}</code><br />
        Llama a cualquier endpoint REST o <code>/mcp/</code> sin API Key y recibirás
        <code>HTTP 402 Payment Required</code> con cabecera <code>PAYMENT-REQUIRED</code> (v2).
      </p>
      <table>
        <thead><tr><th>Endpoint</th><th>Precio por llamada</th></tr></thead>
        <tbody>{x402_rows}</tbody>
      </table>
    </div>

    <footer>
      Fuentes oficiales sin alterar: CIE-10-ES 6ª ed. (Ministerio de Sanidad de España / eCIEmaps),
      CIE-11 MMS 2026-01 (OMS, CC BY-ND 3.0 IGO) y LOINC 2.83
      (© Regenstrief Institute, Inc.: esES12, esAR7, esMX28).
      Datos de referencia únicamente; no constituyen diagnóstico ni consejo médico.
    </footer>
  </div>

  <script>
    function copyText(id) {{
      const el = document.getElementById(id);
      if (el) navigator.clipboard.writeText(el.innerText.trim());
    }}
    document.getElementById('verify-form').addEventListener('submit', async (ev) => {{
      ev.preventDefault();
      const box = document.getElementById('result');
      box.style.display = 'block';
      box.innerHTML = 'Verificando transacción en BNB Smart Chain...';
      try {{
        const res = await fetch('/v1/billing/verify-usdt', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{
            plan: document.getElementById('plan').value,
            tx_hash: document.getElementById('tx_hash').value.trim(),
            email: document.getElementById('email').value.trim() || null
          }})
        }});
        const data = await res.json();
        if (!res.ok) {{
          box.innerHTML = '<strong>Error:</strong> ' + (data?.error?.message || res.status);
          return;
        }}
        box.innerHTML =
          '<strong>¡API Key emitida! Guárdala ahora (solo se muestra una vez):</strong><br/>' +
          '<code id="issued-key">' + data.api_key + '</code> ' +
          '<button type="button" class="btn-secondary" onclick="copyText(\\'issued-key\\')">' +
          'Copiar Key</button><br/>' +
          '<span class="muted">Plan: ' + data.plan.toUpperCase() +
          ' · Cuota: ' + data.monthly_quota +
          ' · Expira: ' + data.expires_at + '</span>';
      }} catch (err) {{
        box.innerHTML = '<strong>Error de red:</strong> ' + err.message;
      }}
    }});
  </script>
  <script src="/cardioasist/assist/fab.js?v=13" defer></script>
</body>
</html>"""
    return HTMLResponse(content=page)
