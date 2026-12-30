"use strict";

(() => {
  const state = {
    days: 7,
    pendingRevoke: null,
    lastIssuedKey: "",
    lastInviteUrl: "",
    resetToken: "",
  };

  const $ = (id) => document.getElementById(id);

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function fmtInt(n) {
    return Number(n || 0).toLocaleString("es-ES");
  }

  function fmtPct(rate) {
    return `${(Number(rate || 0) * 100).toFixed(1)}%`;
  }

  function fmtMs(ms) {
    return `${Number(ms || 0).toFixed(1)} ms`;
  }

  function fmtUsd(v) {
    return `$${Number(v || 0).toFixed(2)}`;
  }

  function fmtBytes(bytes) {
    const b = Number(bytes || 0);
    if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(2)} MB`;
    if (b >= 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${b} B`;
  }

  function fmtDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso).slice(0, 16);
    return d.toLocaleString("es-ES", {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function fmtShortDate(iso) {
    if (!iso) return "—";
    return String(iso).slice(0, 10);
  }

  function showError(targetId, message) {
    const box = $(targetId);
    if (!message) {
      box.textContent = "";
      box.hidden = true;
      return;
    }
    box.textContent = message;
    box.hidden = false;
  }

  function setLoggedIn(isLoggedIn, expiresAt, username) {
    $("login-view").hidden = isLoggedIn;
    $("dashboard-view").hidden = !isLoggedIn;
    $("open-pwd-modal-btn").hidden = !(isLoggedIn && username);
    if (isLoggedIn) {
      const who = username ? `${username} · ` : "";
      $("session-badge").textContent = expiresAt
        ? `${who}Sesión activa · expira ${fmtDate(expiresAt)}`
        : `${who}Sesión activa`;
    }
  }

  function showOpsAuthForm(formId) {
    $("ops-tab-user").classList.toggle("active", formId !== "login-form");
    $("ops-tab-key").classList.toggle("active", formId === "login-form");
    ["pwd-login-form", "login-form", "ops-forgot-form", "ops-reset-form"].forEach((id) => {
      $(id).hidden = id !== formId;
    });
    showError("login-error", "");
  }

  async function apiJson(url, options = {}) {
    const opts = {
      credentials: "same-origin",
      ...options,
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
    };
    const resp = await fetch(url, opts);
    let data = {};
    try {
      data = await resp.json();
    } catch (_err) {
      data = {};
    }
    if (!resp.ok) {
      const errObj = data && data.error ? data.error : {};
      const err = new Error(errObj.message || `Error HTTP ${resp.status}`);
      err.status = resp.status;
      err.code = errObj.code || "HTTP_ERROR";
      err.retryAfter = errObj.details ? errObj.details.retry_after_seconds : null;
      throw err;
    }
    return data;
  }

  function buildQuotaNode(used, quota) {
    const wrap = el("div", "quota-cell");
    const u = Number(used || 0);
    const q = Number(quota || 0);
    const pct = q > 0 ? Math.min(100, (u / q) * 100) : 0;
    wrap.appendChild(el("span", "mono", `${fmtInt(u)} / ${fmtInt(q)}`));
    const track = el("div", "bar-track");
    const fill = el(
      "div",
      pct >= 100 ? "bar-fill fill-danger" : pct >= 80 ? "bar-fill fill-warn" : "bar-fill",
    );
    fill.style.width = `${pct.toFixed(1)}%`;
    track.appendChild(fill);
    wrap.appendChild(track);
    return wrap;
  }

  function renderSummary(data) {
    const totals = data.totals || {};
    $("window-label").textContent =
      data.window_days === 1 ? "Hoy" : `Últimos ${data.window_days} días`;
    $("kpi-requests").textContent = fmtInt(totals.requests);
    $("kpi-hits-sub").textContent = `${fmtInt(totals.cache_hits)} cache hits`;
    $("kpi-hit-rate").textContent = fmtPct(totals.cache_hit_rate);
    $("kpi-latency").textContent = fmtMs(totals.avg_latency_ms);
    $("kpi-402").textContent = fmtInt(totals.payment_challenges_402);
    $("kpi-4xx").textContent = fmtInt(totals.errors_4xx);
    const c405Tot = Number(totals.method_not_allowed_405 || 0);
    $("kpi-4xx-sub").textContent = `Auth / cuota / val. · ${fmtInt(c405Tot)} 405`;
    $("kpi-5xx").textContent = fmtInt(totals.errors_5xx);

    // Barras por día
    const barsEl = $("daily-bars");
    clear(barsEl);
    const days = data.by_day || [];
    if (!days.length) {
      barsEl.appendChild(el("p", "muted", "Sin tráfico registrado en esta ventana."));
    } else {
      const maxReq = Math.max(1, ...days.map((d) => Number(d.requests || 0)));
      for (const d of days) {
        const row = el("div", "bar-row");
        row.appendChild(el("span", "mono", d.date));
        const track = el("div", "bar-track");
        const fill = el("div", "bar-fill");
        fill.style.width = `${Math.max(2, (Number(d.requests || 0) / maxReq) * 100).toFixed(1)}%`;
        track.appendChild(fill);
        row.appendChild(track);
        const errCount = Number(d.errors_4xx || 0) + Number(d.errors_5xx || 0);
        const c402 = Number(d.payment_challenges_402 || 0);
        const c405 = Number(d.method_not_allowed_405 || 0);
        row.appendChild(
          el("span", "bar-meta", `${fmtInt(d.requests)} req · ${errCount} err${c402 ? ` · ${fmtInt(c402)} 402` : ""}${c405 ? ` · ${fmtInt(c405)} 405` : ""}`),
        );
        barsEl.appendChild(row);
      }
    }

    // Canales
    const chEl = $("channel-cards");
    clear(chEl);
    const channels = data.by_channel || [];
    if (!channels.length) {
      chEl.appendChild(el("p", "muted", "Sin datos por canal todavía."));
    } else {
      for (const ch of channels) {
        const card = el("article", "channel-card");
        card.appendChild(el("span", "channel-name", ch.channel || "public"));
        card.appendChild(el("strong", "", `${fmtInt(ch.requests)} req`));
        const c402 = Number(ch.payment_challenges_402 || 0);
        const c405 = Number(ch.method_not_allowed_405 || 0);
        card.appendChild(
          el(
            "span",
            "muted",
            `Hit ${fmtPct(ch.cache_hit_rate)} · ${fmtMs(ch.avg_latency_ms)} · ${fmtInt(ch.errors_4xx)}/${fmtInt(ch.errors_5xx)}${c402 ? ` · ${fmtInt(c402)} 402` : ""}${c405 ? ` · ${fmtInt(c405)} 405` : ""}`,
          ),
        );
        chEl.appendChild(card);
      }
    }

    // Clientes
    const clBody = $("clients-tbody");
    clear(clBody);
    const clients = data.by_client || [];
    if (!clients.length) {
      const tr = el("tr");
      const td = el("td", "empty-cell", "Sin actividad de clientes en esta ventana.");
      td.colSpan = 8;
      tr.appendChild(td);
      clBody.appendChild(tr);
    } else {
      for (const c of clients) {
        const tr = el("tr");
        const tdName = el("td");
        tdName.appendChild(el("strong", "", c.client_label || c.actor_type));
        if (c.key_prefix) {
          tdName.appendChild(el("span", "cell-sub mono", `${c.key_prefix}***`));
        }
        tr.appendChild(tdName);
        tr.appendChild(el("td", "mono", c.client_channel || c.actor_type));
        tr.appendChild(el("td", "", c.plan || "—"));
        tr.appendChild(el("td", "mono", fmtInt(c.requests)));
        const tdQuota = el("td");
        if (c.monthly_quota) {
          tdQuota.appendChild(buildQuotaNode(c.requests_used, c.monthly_quota));
        } else {
          tdQuota.textContent = "—";
        }
        tr.appendChild(tdQuota);
        const rate = c.requests ? Number(c.cache_hits || 0) / Number(c.requests) : 0;
        tr.appendChild(el("td", "mono", fmtPct(rate)));
        const c405 = Number(c.method_not_allowed_405 || 0);
        tr.appendChild(el("td", "mono", `${fmtInt(c.payment_challenges_402)} · ${fmtInt(c.errors_4xx)}/${fmtInt(c.errors_5xx)}${c405 ? ` (${fmtInt(c405)} 405)` : ""}`));
        tr.appendChild(el("td", "mono", fmtMs(c.avg_latency_ms)));
        clBody.appendChild(tr);
      }
    }

    // Endpoints
    const epBody = $("endpoints-tbody");
    clear(epBody);
    const endpoints = data.by_endpoint || [];
    if (!endpoints.length) {
      const tr = el("tr");
      const td = el("td", "empty-cell", "Sin tráfico por endpoint en esta ventana.");
      td.colSpan = 8;
      tr.appendChild(td);
      epBody.appendChild(tr);
    } else {
      for (const ep of endpoints) {
        const tr = el("tr");
        tr.appendChild(el("td", "mono", ep.endpoint));
        tr.appendChild(el("td", "mono", fmtInt(ep.requests)));
        tr.appendChild(el("td", "mono", fmtInt(ep.cache_hits)));
        tr.appendChild(el("td", "mono", fmtMs(ep.avg_latency_ms)));
        tr.appendChild(el("td", "mono", fmtInt(ep.payment_challenges_402)));
        tr.appendChild(el("td", "mono", fmtInt(ep.method_not_allowed_405)));
        tr.appendChild(el("td", "mono", fmtInt(ep.errors_4xx)));
        tr.appendChild(el("td", "mono", fmtInt(ep.errors_5xx)));
        epBody.appendChild(tr);
      }
    }
  }

  function renderOrders(data) {
    const totals = data.totals || {};
    $("orders-window").textContent = `Últimos ${data.window_days || 30} días`;
    $("orders-total-usd").textContent = fmtUsd(totals.total_amount_usd);
    $("orders-count").textContent = fmtInt(totals.order_count);

    const netEl = $("orders-networks");
    clear(netEl);
    for (const net of data.by_network || []) {
      netEl.appendChild(
        el(
          "span",
          "chip",
          `${net.network}: ${fmtInt(net.order_count)} (${fmtUsd(net.total_amount_usd)})`,
        ),
      );
    }

    const tbody = $("orders-tbody");
    clear(tbody);
    const orders = data.recent_orders || [];
    if (!orders.length) {
      const tr = el("tr");
      const td = el("td", "empty-cell", "Sin órdenes de pago en este periodo.");
      td.colSpan = 5;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    for (const o of orders) {
      const tr = el("tr");
      tr.appendChild(el("td", "mono", fmtShortDate(o.created_at)));
      tr.appendChild(el("td", "mono", o.network));
      tr.appendChild(el("td", "", o.plan));
      tr.appendChild(el("td", "mono", fmtUsd(o.amount_usd)));
      const tdKey = el("td", "mono", o.key_prefix ? `${o.key_prefix}***` : "—");
      if (o.client_label) tdKey.appendChild(el("span", "cell-sub", o.client_label));
      tr.appendChild(tdKey);
      tbody.appendChild(tr);
    }
  }

  function renderCaches(data) {
    const wrap = $("cache-cards");
    clear(wrap);
    for (const [label, info] of [
      ["AEMPS CIMA", data.cima_cache],
      ["WHO CIE-11", data.icd11_cache],
    ]) {
      const card = el("article", "cache-card");
      const head = el("div", "cache-head");
      head.appendChild(el("strong", "", label));
      head.appendChild(el("span", "mono muted", info && info.table ? info.table : "—"));
      card.appendChild(head);

      if (!info || !info.available) {
        card.appendChild(el("p", "muted", "No disponible en este entorno."));
        wrap.appendChild(card);
        continue;
      }

      const row = el("div", "cache-stats-row");
      const addMetric = (k, v) => {
        const box = el("div");
        box.appendChild(el("span", "muted", k));
        box.appendChild(el("strong", "", v));
        row.appendChild(box);
      };
      addMetric("Total", fmtInt(info.total_rows));
      addMetric("Vigentes", fmtInt(info.valid_rows));
      addMetric("Expiradas", fmtInt(info.expired_rows));
      addMetric("Tamaño", fmtBytes(info.table_bytes));
      card.appendChild(row);

      const ops = el("div", "chip-row");
      for (const op of info.by_operation || []) {
        ops.appendChild(
          el("span", "chip mono", `${op.operation}: ${fmtInt(op.valid_rows)}/${fmtInt(op.total_rows)}`),
        );
      }
      if ((info.by_operation || []).length) card.appendChild(ops);
      wrap.appendChild(card);
    }
  }

  function renderKeys(data) {
    const badges = $("keys-summary-badges");
    clear(badges);
    const counts = data.status_counts || {};
    for (const k of ["active", "quota_exceeded", "expired", "revoked"]) {
      badges.appendChild(el("span", `badge badge-${k}`, `${k}: ${fmtInt(counts[k])}`));
    }

    const tbody = $("keys-tbody");
    clear(tbody);
    const keys = data.keys || [];
    if (!keys.length) {
      const tr = el("tr");
      const td = el("td", "empty-cell", "No hay llaves que coincidan con el filtro.");
      td.colSpan = 7;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    for (const k of keys) {
      const tr = el("tr");
      const tdName = el("td");
      tdName.appendChild(el("strong", "", k.client_label || "Sin etiqueta"));
      tdName.appendChild(el("span", "cell-sub mono", `${k.key_prefix}*** (#${k.api_key_id})`));
      tr.appendChild(tdName);

      const tdCh = el("td");
      tdCh.appendChild(el("span", "mono", k.client_channel || "—"));
      tdCh.appendChild(el("span", "cell-sub", k.plan || "custom"));
      tr.appendChild(tdCh);

      const tdSt = el("td");
      const st = k.status || (k.is_active ? "active" : "revoked");
      tdSt.appendChild(el("span", `badge badge-${st}`, st));
      tr.appendChild(tdSt);

      const tdQuota = el("td");
      tdQuota.appendChild(buildQuotaNode(k.requests_used, k.monthly_quota));
      tr.appendChild(tdQuota);

      tr.appendChild(el("td", "mono", fmtShortDate(k.expires_at)));
      tr.appendChild(el("td", "mono", k.last_used_at ? fmtDate(k.last_used_at) : "Nunca"));

      const tdAct = el("td");
      if (k.is_active) {
        const btn = el("button", "btn btn-danger-ghost btn-sm", "Revocar");
        btn.type = "button";
        btn.addEventListener("click", () => openRevokeModal(k));
        tdAct.appendChild(btn);
      } else {
        tdAct.appendChild(el("span", "muted", "Inactiva"));
      }
      tr.appendChild(tdAct);
      tbody.appendChild(tr);
    }
  }

  async function loadKeys() {
    const params = new URLSearchParams();
    const ch = $("filter-channel").value;
    const st = $("filter-status").value;
    if (ch) params.set("channel", ch);
    if (st) params.set("status", st);
    const qs = params.toString();
    const data = await apiJson(`/v1/admin/keys${qs ? `?${qs}` : ""}`);
    renderKeys(data);
  }

  async function loadClinicalUsers() {
    const p = new URLSearchParams();
    const au = $("filter-clin-audit").value;
    const pl = $("filter-clin-plan").value;
    if (au) p.set("audit_status", au);
    if (pl) p.set("plan_tier", pl);
    const qs = p.toString();
    const [uData, sData] = await Promise.all([
      apiJson(`/v1/admin/clinical/users${qs ? `?${qs}` : ""}`),
      apiJson("/v1/admin/clinical/subscriptions?days=30&limit=30"),
    ]);
    renderClinicalUsers(uData);
    renderClinicalSubs(sData);
  }

  function renderClinicalUsers(data) {
    const sum = data.summary || {};
    const badges = $("clin-summary-badges");
    clear(badges);
    badges.appendChild(el("span", "chip", `Total: ${fmtInt(sum.total_users)}`));
    badges.appendChild(el("span", "chip", `Pendientes: ${fmtInt(sum.pending_audit)}`));
    badges.appendChild(
      el("span", "chip", `EA: ${fmtInt(sum.early_adopter_used)}/${fmtInt(sum.early_adopter_max || 50)}`),
    );

    const tb = $("clin-users-tbody");
    clear(tb);
    const users = data.users || [];
    if (!users.length) {
      const tr = el("tr");
      const td = el("td", "empty-cell", "Sin usuarios clínicos.");
      td.colSpan = 6;
      tr.appendChild(td);
      tb.appendChild(tr);
      return;
    }
    for (const u of users) {
      const tr = el("tr");
      const tdN = el("td");
      tdN.appendChild(el("strong", "", u.display_name || u.username));
      tdN.appendChild(el("span", "cell-sub mono", `${u.username}${u.email ? ` · ${u.email}` : ""}`));
      tr.appendChild(tdN);
      tr.appendChild(el("td", "mono", `${u.country || "—"} · ${u.license_number || "exento"}`));
      tr.appendChild(el("td", "mono", `${u.plan_tier} (${fmtInt(u.case_count)} casos)`));
      tr.appendChild(el("td", "mono", u.audit_status));
      tr.appendChild(
        el(
          "td",
          "mono",
          u.plan_tier === "founder_courtesy"
            ? "vitalicio"
            : fmtShortDate(u.subscription_expires_at || u.trial_ends_at),
        ),
      );
      const tdA = el("td");
      const wrap = el("div", "clin-acts");
      const mkBtn = (label, fn, cls = "btn-mini") => {
        const b = el("button", cls, label);
        b.type = "button";
        b.addEventListener("click", fn);
        return b;
      };
      wrap.appendChild(mkBtn("Aprobar", () => patchClinUser(u.id, { audit_status: "approved" })));
      wrap.appendChild(mkBtn("Res.", () => patchClinUser(u.id, { audit_status: "resident_verified" })));
      wrap.appendChild(mkBtn("Cortesía", () => patchClinUser(u.id, { plan_tier: "founder_courtesy" })));
      wrap.appendChild(
        mkBtn(
          u.audit_status === "suspended" ? "Activar" : "Susp.",
          () =>
            patchClinUser(u.id, {
              audit_status: u.audit_status === "suspended" ? "approved" : "suspended",
            }),
          "btn-mini btn-mini-warn",
        ),
      );
      wrap.appendChild(mkBtn("Reset", () => issueClinReset(u.id)));
      tdA.appendChild(wrap);
      tr.appendChild(tdA);
      tb.appendChild(tr);
    }
  }

  function renderClinicalSubs(data) {
    const tb = $("clin-subs-tbody");
    clear(tb);
    const list = data.recent_subscriptions || [];
    if (!list.length) {
      const tr = el("tr");
      const td = el("td", "empty-cell", "Sin suscripciones clínicas aún.");
      td.colSpan = 6;
      tr.appendChild(td);
      tb.appendChild(tr);
      return;
    }
    for (const s of list) {
      const tr = el("tr");
      tr.appendChild(el("td", "mono", fmtShortDate(s.created_at)));
      tr.appendChild(el("td", "mono", s.username));
      tr.appendChild(el("td", "mono", `${s.plan_tier}/${s.billing_cycle}`));
      tr.appendChild(el("td", "mono", s.payment_method));
      tr.appendChild(el("td", "mono", `${fmtUsd(s.amount_usd)} ${s.currency}`));
      tr.appendChild(el("td", "mono", String(s.payment_reference || "").slice(0, 18)));
      tb.appendChild(tr);
    }
  }

  async function patchClinUser(uid, body) {
    showError("clin-feedback", "");
    try {
      await apiJson(`/v1/admin/clinical/users/${encodeURIComponent(uid)}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      await loadClinicalUsers();
    } catch (err) {
      showError("clin-feedback", err.message || "Error actualizando usuario.");
    }
  }

  async function issueClinReset(uid) {
    showError("clin-feedback", "");
    try {
      const res = await apiJson(`/v1/admin/clinical/users/${encodeURIComponent(uid)}/reset-link`, {
        method: "POST",
      });
      state.lastIssuedKey = res.reset_url || "";
      state.lastInviteUrl = "";
      $("new-key-title").textContent = "Enlace de restablecimiento";
      $("new-key-meta").textContent = `${res.username} · vence ${fmtDate(res.expires_at)}`;
      $("new-key-value").textContent = state.lastIssuedKey;
      $("copy-invite-btn").hidden = true;
      $("copy-feedback").hidden = true;
      $("new-key-modal").hidden = false;
    } catch (err) {
      showError("clin-feedback", err.message || "Error generando enlace.");
    }
  }

  async function loadAll() {
    showError("global-status", "");
    const btn = $("refresh-btn");
    btn.disabled = true;
    try {
      const [summary, keysData, orders, caches] = await Promise.all([
        apiJson(`/v1/admin/usage/summary?days=${encodeURIComponent(state.days)}`),
        apiJson(buildKeysUrl()),
        apiJson("/v1/admin/orders?days=30&limit=50"),
        apiJson("/v1/admin/cache/stats"),
      ]);
      renderSummary(summary);
      renderKeys(keysData);
      renderOrders(orders);
      renderCaches(caches);
      await loadClinicalUsers().catch(() => {});
    } catch (err) {
      if (err.status === 401) {
        setLoggedIn(false);
        showError("login-error", "Tu sesión expiró. Ingresa nuevamente.");
      } else {
        showError("global-status", err.message || "Error al cargar métricas.");
      }
    } finally {
      btn.disabled = false;
    }
  }

  function buildKeysUrl() {
    const params = new URLSearchParams();
    const ch = $("filter-channel").value;
    const st = $("filter-status").value;
    if (ch) params.set("channel", ch);
    if (st) params.set("status", st);
    const qs = params.toString();
    return `/v1/admin/keys${qs ? `?${qs}` : ""}`;
  }

  function openNewKeyModal(created) {
    state.lastIssuedKey = created.api_key || "";
    const isCardio = created.client_channel === "cardioasist_colleague";
    state.lastInviteUrl = isCardio
      ? `${window.location.origin}/cardioasist/#invite=${encodeURIComponent(state.lastIssuedKey)}`
      : "";
    $("new-key-meta").textContent =
      `${created.client_label} · ${created.client_channel} · ${fmtInt(created.monthly_quota)} req/mes · vence ${fmtShortDate(created.expires_at)}`;
    $("new-key-value").textContent = state.lastIssuedKey;
    $("copy-invite-btn").hidden = !isCardio;
    $("copy-feedback").hidden = true;
    $("new-key-modal").hidden = false;
  }

  function closeNewKeyModal() {
    state.lastIssuedKey = "";
    state.lastInviteUrl = "";
    $("new-key-value").textContent = "";
    $("new-key-modal").hidden = true;
  }

  async function copyText(text, okMsg) {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      $("copy-feedback").textContent = okMsg;
      $("copy-feedback").hidden = false;
    } catch (_err) {
      $("copy-feedback").textContent = "Copia manualmente desde el recuadro.";
      $("copy-feedback").hidden = false;
    }
  }

  function openRevokeModal(keyItem) {
    state.pendingRevoke = keyItem;
    $("revoke-target-info").textContent =
      `#${keyItem.api_key_id} · ${keyItem.client_label || "Sin etiqueta"} · ${keyItem.key_prefix}***`;
    $("revoke-modal").hidden = false;
  }

  function closeRevokeModal() {
    state.pendingRevoke = null;
    $("revoke-modal").hidden = true;
  }

  async function handleLogin(evt) {
    evt.preventDefault();
    showError("login-error", "");
    const input = $("master-key-input");
    const raw = input.value.trim();
    if (!raw) return;
    const btn = $("login-btn");
    btn.disabled = true;
    try {
      const res = await apiJson("/v1/admin/session", {
        method: "POST",
        body: JSON.stringify({ api_key: raw }),
      });
      input.value = "";
      setLoggedIn(true, res.expires_at);
      await loadAll();
    } catch (err) {
      input.value = "";
      if (err.status === 429 && err.retryAfter) {
        const mins = Math.max(1, Math.ceil(Number(err.retryAfter) / 60));
        showError("login-error", `${err.message} Reintenta en ~${mins} min.`);
      } else {
        showError("login-error", err.message || "No se pudo iniciar sesión.");
      }
    } finally {
      btn.disabled = false;
    }
  }

  async function handleLogout() {
    try {
      await apiJson("/v1/admin/logout", { method: "POST" });
    } catch (_err) {
      // Ignorar errores de red al salir
    }
    setLoggedIn(false);
  }

  async function handleCreateKey(evt) {
    evt.preventDefault();
    showError("keys-feedback", "");
    const btn = $("create-key-btn");
    btn.disabled = true;
    try {
      const payload = {
        client_label: $("key-label").value.trim(),
        client_channel: $("key-channel").value,
        plan: $("key-plan").value,
        monthly_quota: Number($("key-quota").value),
        duration_days: Number($("key-days").value),
        scopes: ["clinical", "cima"],
      };
      const created = await apiJson("/v1/admin/keys", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      $("create-key-form").reset();
      $("key-quota").value = "3000";
      $("key-days").value = "120";
      openNewKeyModal(created);
      await loadKeys();
    } catch (err) {
      if (err.status === 401) {
        setLoggedIn(false);
        showError("login-error", "Tu sesión expiró. Ingresa nuevamente.");
      } else {
        showError("keys-feedback", err.message || "No se pudo emitir la llave.");
      }
    } finally {
      btn.disabled = false;
    }
  }

  async function handleConfirmRevoke() {
    if (!state.pendingRevoke) return;
    const targetId = state.pendingRevoke.api_key_id;
    const btn = $("confirm-revoke-btn");
    btn.disabled = true;
    showError("keys-feedback", "");
    try {
      await apiJson(`/v1/admin/keys/${encodeURIComponent(targetId)}/revoke`, {
        method: "POST",
      });
      closeRevokeModal();
      await loadKeys();
    } catch (err) {
      closeRevokeModal();
      if (err.status === 401) {
        setLoggedIn(false);
        showError("login-error", "Tu sesión expiró. Ingresa nuevamente.");
      } else {
        showError("keys-feedback", err.message || "No se pudo revocar la llave.");
      }
    } finally {
      btn.disabled = false;
    }
  }

  async function handlePasswordLogin(evt) {
    evt.preventDefault();
    showError("login-error", "");
    const u = $("ops-user-input").value.trim();
    const p = $("ops-pass-input").value;
    if (!u || !p) return;
    $("pwd-login-btn").disabled = true;
    try {
      const res = await apiJson("/v1/admin/login", {
        method: "POST",
        body: JSON.stringify({ username: u, password: p }),
      });
      $("ops-pass-input").value = "";
      setLoggedIn(true, res.expires_at, res.username);
      await loadAll();
    } catch (err) {
      $("ops-pass-input").value = "";
      showError("login-error", err.message || "Credenciales inválidas.");
    } finally {
      $("pwd-login-btn").disabled = false;
    }
  }

  async function handleOpsForgot(evt) {
    evt.preventDefault();
    showError("login-error", "");
    $("ops-forgot-btn").disabled = true;
    try {
      const res = await apiJson("/v1/admin/forgot-password", {
        method: "POST",
        body: JSON.stringify({ identifier: $("ops-forgot-ident").value.trim() }),
      });
      showError("login-error", res.message || "Revisa tu correo.");
    } catch (err) {
      showError("login-error", err.message || "No se pudo solicitar el enlace.");
    } finally {
      $("ops-forgot-btn").disabled = false;
    }
  }

  async function handleOpsReset(evt) {
    evt.preventDefault();
    showError("login-error", "");
    $("ops-reset-btn").disabled = true;
    try {
      const res = await apiJson("/v1/admin/reset-password", {
        method: "POST",
        body: JSON.stringify({
          token: state.resetToken,
          new_password: $("ops-reset-pwd").value,
        }),
      });
      $("ops-reset-pwd").value = "";
      state.resetToken = "";
      showOpsAuthForm("pwd-login-form");
      showError("login-error", res.message || "Contraseña actualizada.");
    } catch (err) {
      showError("login-error", err.message || "Enlace inválido o expirado.");
    } finally {
      $("ops-reset-btn").disabled = false;
    }
  }

  async function handleOpsChangePwd(evt) {
    evt.preventDefault();
    showError("ops-pwd-feedback", "");
    $("ops-save-pwd-btn").disabled = true;
    try {
      await apiJson("/v1/admin/change-password", {
        method: "POST",
        body: JSON.stringify({
          current_password: $("ops-cur-pwd").value,
          new_password: $("ops-new-pwd").value,
        }),
      });
      $("ops-cur-pwd").value = "";
      $("ops-new-pwd").value = "";
      $("pwd-modal").hidden = true;
    } catch (err) {
      showError("ops-pwd-feedback", err.message || "Error cambiando clave.");
    } finally {
      $("ops-save-pwd-btn").disabled = false;
    }
  }

  function bindEvents() {
    $("ops-tab-user").addEventListener("click", () => showOpsAuthForm("pwd-login-form"));
    $("ops-tab-key").addEventListener("click", () => showOpsAuthForm("login-form"));
    $("ops-open-forgot").addEventListener("click", () => showOpsAuthForm("ops-forgot-form"));
    $("ops-forgot-back").addEventListener("click", () => showOpsAuthForm("pwd-login-form"));
    $("ops-reset-back").addEventListener("click", () => showOpsAuthForm("pwd-login-form"));
    $("pwd-login-form").addEventListener("submit", handlePasswordLogin);
    $("ops-forgot-form").addEventListener("submit", handleOpsForgot);
    $("ops-reset-form").addEventListener("submit", handleOpsReset);
    $("open-pwd-modal-btn").addEventListener("click", () => {
      showError("ops-pwd-feedback", "");
      $("pwd-modal").hidden = false;
    });
    $("close-pwd-modal-btn").addEventListener("click", () => { $("pwd-modal").hidden = true; });
    $("ops-change-pwd-form").addEventListener("submit", handleOpsChangePwd);
    $("login-form").addEventListener("submit", handleLogin);
    $("logout-btn").addEventListener("click", handleLogout);
    $("refresh-btn").addEventListener("click", loadAll);
    $("create-key-form").addEventListener("submit", handleCreateKey);

    document.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.days = Number(btn.dataset.days || 7);
        loadAll();
      });
    });

    $("filter-channel").addEventListener("change", () => loadKeys().catch(() => {}));
    $("filter-status").addEventListener("change", () => loadKeys().catch(() => {}));
    $("filter-clin-audit").addEventListener("change", () => loadClinicalUsers().catch(() => {}));
    $("filter-clin-plan").addEventListener("change", () => loadClinicalUsers().catch(() => {}));

    $("copy-key-btn").addEventListener("click", () =>
      copyText(state.lastIssuedKey, "Llave copiada al portapapeles."),
    );
    $("copy-invite-btn").addEventListener("click", () =>
      copyText(state.lastInviteUrl, "Enlace de invitación CardioAsist copiado."),
    );
    $("close-new-key-btn").addEventListener("click", closeNewKeyModal);

    $("confirm-revoke-btn").addEventListener("click", handleConfirmRevoke);
    $("cancel-revoke-btn").addEventListener("click", closeRevokeModal);
  }

  async function init() {
    bindEvents();
    const m = (window.location.hash || "").match(/reset=([^&]+)/);
    if (m && m[1]) {
      state.resetToken = decodeURIComponent(m[1]);
      history.replaceState(null, "", window.location.pathname + window.location.search);
      setLoggedIn(false);
      showOpsAuthForm("ops-reset-form");
      return;
    }
    try {
      const ses = await apiJson("/v1/admin/bootstrap");
      if (ses.authenticated) {
        setLoggedIn(true, ses.expires_at, ses.username);
        await loadAll();
      } else {
        setLoggedIn(false);
      }
    } catch (_err) {
      setLoggedIn(false);
    }
  }

  init();
})();
