(() => {
  "use strict";

  const STORAGE_FAVS = "cardioasist_favs_v1";
  const STORAGE_RECENT = "cardioasist_recent_v1";
  const STORAGE_IOS_HINT = "cardioasist_ios_hint_dismissed_v1";
  const MAX_RECENT = 20;

  const $ = (id) => document.getElementById(id);

  const state = {
    currentDrug: null,
    activeAtc: "",
    session: null,
    deferredPrompt: null,
  };

  function isStandaloneMode() {
    return (
      (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) ||
      window.navigator.standalone === true
    );
  }

  function isIosSafari() {
    const ua = window.navigator.userAgent || "";
    const isIos = /iPhone|iPad|iPod/i.test(ua);
    const isSafari = /Safari/i.test(ua) && !/CriOS|FxiOS|EdgiOS/i.test(ua);
    return isIos && isSafari;
  }

  function getInstallGuideMessage() {
    if (isIosSafari()) {
      return "En iPhone/iPad: pulsa Compartir → Añadir a pantalla de inicio.";
    }
    return "En Chrome Android: pulsa menú (⋮) → Añadir a pantalla de inicio → Instalar.";
  }

  function syncInstallUi() {
    const btn = $("install-btn");
    const guide = $("install-guide");
    const guideText = $("install-guide-text");
    if (isStandaloneMode()) {
      btn.hidden = true;
      guide.hidden = true;
      return;
    }
    // Siempre visible en navegador web hasta instalar (usa prompt nativo o guía de 2 pasos)
    btn.hidden = false;
    let dismissed = false;
    try {
      dismissed = localStorage.getItem(STORAGE_IOS_HINT) === "1";
    } catch {
      dismissed = false;
    }
    if (isIosSafari() && !dismissed && !state.deferredPrompt) {
      guideText.textContent = getInstallGuideMessage();
      guide.hidden = false;
    }
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function showToast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.hidden = false;
    window.clearTimeout(showToast._timer);
    showToast._timer = window.setTimeout(() => {
      t.hidden = true;
    }, 2200);
  }

  function loadJson(key) {
    try {
      const parsed = JSON.parse(localStorage.getItem(key) || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  function saveJson(key, list) {
    try {
      localStorage.setItem(key, JSON.stringify(list));
    } catch {
      /* almacenamiento lleno o restringido */
    }
  }

  function isFav(kind, id) {
    return loadJson(STORAGE_FAVS).some((it) => it.kind === kind && it.id === id);
  }

  function toggleFav(item) {
    const favs = loadJson(STORAGE_FAVS);
    const idx = favs.findIndex((it) => it.kind === item.kind && it.id === item.id);
    if (idx >= 0) {
      favs.splice(idx, 1);
      saveJson(STORAGE_FAVS, favs);
      showToast("Eliminado de favoritos");
    } else {
      favs.unshift(item);
      saveJson(STORAGE_FAVS, favs.slice(0, 40));
      showToast("Guardado en favoritos");
    }
    renderFavs();
  }

  function addRecent(item) {
    const recent = loadJson(STORAGE_RECENT).filter(
      (it) => !(it.kind === item.kind && it.id === item.id)
    );
    recent.unshift(item);
    saveJson(STORAGE_RECENT, recent.slice(0, MAX_RECENT));
  }

  function setSessionMeta(info) {
    state.session = info;
    if (info.mode === "clinical") {
      $("session-meta").textContent = `${info.display_name || info.username} · Registro CV`;
      return;
    }
    const label = info.client_label || info.key_prefix || "Colega";
    const rem = info.requests_remaining;
    $("session-meta").textContent = `${label} · ${rem} req disp.`;
  }

  function applyRoleUi(isClinical) {
    // Las 5 pestañas (incluyendo Registro y Stats v2) permanecen SIEMPRE visibles
    $("bottom-nav").classList.add("nav-5");
    const strip = $("pii-strip");
    if (strip) {
      strip.textContent = isClinical
        ? "Modo Registro Clínico · PHI cifrada AES-256-GCM en servidor · Exportación anonimizada"
        : "CardioAsist v2 · Referencia CIMA/CIE/LOINC + acceso Registro CV cifrado (AES-256-GCM)";
    }
    if (window.CardioAsistClinical && window.CardioAsistClinical.syncClinicalGateUi) {
      window.CardioAsistClinical.syncClinicalGateUi();
    }
  }

  function setAuthMode(mode) {
    const isClin = mode === "clinical";
    $("mode-clinical-btn").classList.toggle("active", isClin);
    $("mode-colleague-btn").classList.toggle("active", !isClin);
    $("clinical-login-form").hidden = !isClin;
    $("login-form").hidden = isClin;
    ["clinical-register-form", "clinical-forgot-form", "clinical-reset-form"].forEach((id) => {
      const node = $(id);
      if (node) node.hidden = true;
    });
    $("login-error").hidden = true;
  }

  function showClinicalSubform(formId) {
    setAuthMode("clinical");
    $("clinical-login-form").hidden = formId !== "clinical-login-form";
    ["clinical-register-form", "clinical-forgot-form", "clinical-reset-form"].forEach((id) => {
      const node = $(id);
      if (node) node.hidden = id !== formId;
    });
    $("login-error").hidden = true;
  }

  function showAuth(message) {
    $("app-shell").hidden = true;
    $("auth-screen").hidden = false;
    const err = $("login-error");
    if (message) {
      err.textContent = message;
      err.hidden = false;
    } else {
      err.hidden = true;
    }
  }

  function showApp(info) {
    const isClinical = info.mode === "clinical";
    applyRoleUi(isClinical);
    setSessionMeta(info);
    $("auth-screen").hidden = true;
    $("app-shell").hidden = false;
    renderFavs();
    if (isClinical && window.CardioAsistClinical) {
      window.CardioAsistClinical.onEnter(info);
      switchTab("registry");
    } else {
      switchTab("drugs");
    }
  }

  window.CardioAsistApp = {
    onClinicalLogout(msg) {
      applyRoleUi(false);
      if (msg) showToast(msg);
      if (!state.session || state.session.mode === "clinical") showAuth(msg || "");
    },
    onClinicalActivated(user) {
      const merged = { ...user, mode: "clinical" };
      applyRoleUi(true);
      setSessionMeta(merged);
      if (window.CardioAsistClinical) window.CardioAsistClinical.onEnter(merged);
    },
    openAuthSubform(formId) {
      showAuth("");
      showClinicalSubform(formId);
    },
  };

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, {
      credentials: "same-origin",
      headers: { Accept: "application/json", ...(options.headers || {}) },
      ...options,
    });
    if (resp.status === 401 && !url.includes("/v1/cardioasist/session")) {
      showAuth("Tu sesión expiró o la llave fue revocada. Ingresa nuevamente.");
      throw new Error("UNAUTHORIZED");
    }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const msg = (data && data.error && data.error.message) || `Error HTTP ${resp.status}`;
      throw new Error(msg);
    }
    return data;
  }

  async function exchangeKey(rawKey) {
    const data = await apiFetch("/v1/cardioasist/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_key: rawKey.trim() }),
    });
    $("api-key-input").value = "";
    showApp(data);
    showToast("Sesión activada");
  }

  async function bootstrapAuth() {
    const hash = window.location.hash || "";
    const resetMatch = hash.match(/reset=([^&]+)/);
    if (resetMatch && resetMatch[1]) {
      const rtok = decodeURIComponent(resetMatch[1]);
      history.replaceState(null, "", window.location.pathname + window.location.search);
      if (window.CardioAsistClinical && window.CardioAsistClinical.setResetToken) {
        window.CardioAsistClinical.setResetToken(rtok);
      }
      showAuth("");
      showClinicalSubform("clinical-reset-form");
      return;
    }

    const ssoMatch = hash.match(/sso=([^&]+)/);
    if (ssoMatch && ssoMatch[1] && window.CardioAsistClinical && window.CardioAsistClinical.ssoLogin) {
      const stok = decodeURIComponent(ssoMatch[1]);
      history.replaceState(null, "", window.location.pathname + window.location.search);
      try {
        const user = await window.CardioAsistClinical.ssoLogin(stok);
        showApp({ ...user, mode: "clinical" });
        return;
      } catch (err) {
        showAuth(err.message);
        return;
      }
    }

    const inviteMatch = hash.match(/invite=([^&]+)/);
    if (inviteMatch && inviteMatch[1]) {
      const token = decodeURIComponent(inviteMatch[1]);
      // Limpiar inmediatamente el fragmento para no exponerlo en historial
      history.replaceState(null, "", window.location.pathname + window.location.search);
      try {
        await exchangeKey(token);
        return;
      } catch (err) {
        showAuth(err.message);
        return;
      }
    }

    try {
      const r = await fetch("/v1/cardioasist/bootstrap", { credentials: "same-origin" });
      if (r.ok) {
        const b = await r.json();
        if (b.authenticated && b.mode === "clinical" && b.clinical) {
          if (window.CardioAsistClinical && window.CardioAsistClinical.hydrateUser) {
            window.CardioAsistClinical.hydrateUser(b.clinical);
          }
          showApp({ ...b.clinical, mode: "clinical" });
          return;
        }
        if (b.authenticated && b.mode === "colleague" && b.colleague) {
          showApp(b.colleague);
          return;
        }
      }
    } catch { /* noop */ }
    showAuth("");
  }

  function switchTab(tab) {
    ["registry", "stats", "drugs", "codes", "favs"].forEach((name) => {
      const view = $(`view-${name}`);
      if (view) view.hidden = name !== tab;
    });
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tab);
    });
    if (tab === "favs") renderFavs();
    if (tab === "registry" && window.CardioAsistClinical) window.CardioAsistClinical.loadCases();
    if (tab === "stats" && window.CardioAsistClinical) window.CardioAsistClinical.loadStats();
  }

  function buildBadges(med) {
    const row = el("div", "badge-row");
    if (med.psum) row.appendChild(el("span", "badge danger", "Desabastecimiento"));
    if (med.notas) row.appendChild(el("span", "badge warn", "Nota seguridad"));
    if (med.triangulo) row.appendChild(el("span", "badge warn", "Seguimiento adicional"));
    if (med.conduc) row.appendChild(el("span", "badge warn", "Conducción"));
    if (med.receta) row.appendChild(el("span", "badge", "Receta"));
    if (med.ft_segmentada || med.segmentada) row.appendChild(el("span", "badge ok", "FT segmentada"));
    return row;
  }

  async function shareWhatsApp(text) {
    if (navigator.share) {
      try {
        await navigator.share({ title: "Ficha CardioAsist", text });
        return;
      } catch (err) {
        if (err && err.name === "AbortError") return;
      }
    }
    const url = `https://wa.me/?text=${encodeURIComponent(text)}`;
    window.open(url, "_blank", "noopener,noreferrer");
  }

  function appendSafePdfLink(container, url, label) {
    if (!url || !/^https:\/\/cima\.aemps\.es\//i.test(url)) return;
    const a = el("a", "btn-secondary", label);
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    container.appendChild(a);
  }

  function renderDrugDetail(ficha) {
    state.currentDrug = ficha;
    const panel = $("drug-detail");
    panel.replaceChildren();
    panel.hidden = false;

    const head = el("div", "detail-head");
    const titleWrap = el("div");
    titleWrap.appendChild(el("h2", "", ficha.nombre));
    const subParts = [ficha.dosis, ficha.nregistro ? `Reg. ${ficha.nregistro}` : ""].filter(Boolean);
    titleWrap.appendChild(el("p", "muted small", subParts.join(" · ")));
    head.appendChild(titleWrap);

    const closeBtn = el("button", "btn-ghost tiny", "Cerrar");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => {
      panel.hidden = true;
    });
    head.appendChild(closeBtn);
    panel.appendChild(head);

    const alertas = ficha.alertas || {};
    panel.appendChild(
      buildBadges({
        psum: alertas.psum,
        notas: alertas.notas,
        triangulo: alertas.triangulo,
        conduc: alertas.conduc,
        receta: alertas.receta,
        segmentada: ficha.segmentada,
      })
    );

    if (Array.isArray(ficha.atcs) && ficha.atcs.length) {
      const topAtc = ficha.atcs[ficha.atcs.length - 1];
      panel.appendChild(el("div", "muted tiny", `ATC: ${topAtc.codigo} — ${topAtc.nombre}`));
    }

    const actions = el("div", "action-row");
    const waBtn = el("button", "btn-wa", "Compartir por WhatsApp");
    waBtn.type = "button";
    waBtn.addEventListener("click", () => shareWhatsApp(ficha.resumen_whatsapp || ficha.nombre));
    actions.appendChild(waBtn);

    const favItem = { kind: "drug", id: ficha.nregistro, title: ficha.nombre, sub: ficha.dosis || "" };
    const favBtn = el("button", "btn-secondary", isFav("drug", ficha.nregistro) ? "Quitar fav." : "Guardar fav.");
    favBtn.type = "button";
    favBtn.addEventListener("click", () => {
      toggleFav(favItem);
      favBtn.textContent = isFav("drug", ficha.nregistro) ? "Quitar fav." : "Guardar fav.";
    });
    actions.appendChild(favBtn);

    appendSafePdfLink(actions, ficha.ft_pdf_url, "FT PDF oficial");
    if (!ficha.segmentada) {
      appendSafePdfLink(actions, ficha.ft_html_url, "FT HTML oficial");
    }
    panel.appendChild(actions);

    if (!ficha.segmentada) {
      panel.appendChild(
        el(
          "p",
          "item-sub",
          "Este medicamento no dispone de Ficha Técnica segmentada en CIMA. Usa los enlaces oficiales arriba."
        )
      );
    } else {
      const acc = el("div", "accordion");
      (ficha.secciones || []).forEach((sec, idx) => {
        if (!sec.disponible || !sec.texto) return;
        const det = el("details", "ft-sec");
        if (idx === 0) det.open = true;
        det.appendChild(el("summary", "", `${sec.seccion} ${sec.titulo}`));
        det.appendChild(el("div", "ft-text", sec.texto));
        acc.appendChild(det);
      });
      panel.appendChild(acc);

      const extraRow = el("div", "action-row");
      const extraBtn = el("button", "btn-secondary", "Cargar 4.9, 5.1, 5.2 y 6.1");
      extraBtn.type = "button";
      extraBtn.addEventListener("click", async () => {
        extraBtn.disabled = true;
        extraBtn.textContent = "Cargando...";
        try {
          const extra = await apiFetch(
            `/v1/medicamentos/${encodeURIComponent(ficha.nregistro)}/ficha?secciones=4.9,5.1,5.2,6.1`
          );
          (extra.secciones || []).forEach((sec) => {
            if (!sec.disponible || !sec.texto) return;
            const det = el("details", "ft-sec");
            det.open = true;
            det.appendChild(el("summary", "", `${sec.seccion} ${sec.titulo}`));
            det.appendChild(el("div", "ft-text", sec.texto));
            acc.appendChild(det);
          });
          extraBtn.remove();
        } catch (err) {
          extraBtn.disabled = false;
          extraBtn.textContent = "Reintentar secciones extra";
          showToast(err.message);
        }
      });
      extraRow.appendChild(extraBtn);
      panel.appendChild(extraRow);
    }

    addRecent(favItem);
    panel.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function openDrug(nregistro) {
    $("drug-status").textContent = "Cargando ficha técnica...";
    try {
      const ficha = await apiFetch(`/v1/medicamentos/${encodeURIComponent(nregistro)}/ficha`);
      $("drug-status").textContent = ficha.cache_hit ? "Respuesta desde caché local." : "Ficha actualizada.";
      renderDrugDetail(ficha);
    } catch (err) {
      $("drug-status").textContent = err.message;
    }
  }

  async function searchDrugs({ query = "", atc = "" }) {
    const params = new URLSearchParams({ limit: "12" });
    if (query) params.set("query", query);
    if (atc) params.set("atc", atc);
    $("drug-detail").hidden = true;
    $("drug-status").textContent = "Buscando en AEMPS CIMA...";
    $("drug-results").replaceChildren();
    try {
      const data = await apiFetch(`/v1/medicamentos/search?${params.toString()}`);
      const results = data.results || [];
      $("drug-status").textContent =
        `${data.total_filas || results.length} encontrados` +
        (data.cache_hit ? " · caché" : "") +
        (data.cache_stale ? " (respaldo offline)" : "");
      if (!results.length) {
        $("drug-results").appendChild(el("div", "item-card muted", "Sin resultados para esta búsqueda."));
        return;
      }
      results.forEach((med) => {
        const card = el("article", "item-card");
        card.appendChild(el("div", "item-title", med.nombre));
        const sub = [med.dosis, med.vtm_nombre, med.lab_titular].filter(Boolean).join(" · ");
        card.appendChild(el("div", "item-sub", sub));
        card.appendChild(buildBadges(med));
        const row = el("div", "action-row");
        const openBtn = el("button", "btn-primary", "Ver ficha");
        openBtn.type = "button";
        openBtn.addEventListener("click", () => openDrug(med.nregistro));
        row.appendChild(openBtn);
        card.appendChild(row);
        $("drug-results").appendChild(card);
      });
    } catch (err) {
      $("drug-status").textContent = err.message;
    }
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      showToast("Copiado al portapapeles");
    } catch {
      showToast("No se pudo copiar");
    }
  }

  async function searchCodes() {
    const sys = $("code-system").value;
    const query = $("code-query").value.trim();
    if (!query) {
      $("code-status").textContent = "Escribe un término o código.";
      return;
    }
    $("code-status").textContent = `Consultando ${sys}...`;
    $("code-results").replaceChildren();

    let url = "";
    if (sys === "CIE10-DX" || sys === "CIE10-PCS") {
      const t = sys === "CIE10-DX" ? "diagnostico" : "procedimiento";
      url = `/v1/cie10/search?query=${encodeURIComponent(query)}&type=${t}&limit=12`;
    } else if (sys === "CIE11") {
      url = `/v1/cie11/search?query=${encodeURIComponent(query)}&limit=12`;
    } else {
      const reg = $("loinc-region").value;
      url = `/v1/loinc/search?query=${encodeURIComponent(query)}&region=${reg}&limit=12`;
    }

    try {
      const data = await apiFetch(url);
      const items = data.results || [];
      $("code-status").textContent = `${items.length} resultados (${sys})`;
      if (!items.length) {
        $("code-results").appendChild(el("div", "item-card muted", "Sin coincidencias."));
        return;
      }
      items.forEach((it) => {
        const code = it.code || it.loinc_num || "";
        const title = it.title || it.long_common_name || "";
        const card = el("article", "item-card");
        card.appendChild(el("div", "item-title", `${code} — ${title}`));
        const meta = [];
        if (it.billable === true) meta.push("Facturable");
        if (it.chapter) meta.push(`Cap. ${it.chapter}`);
        if (it.region) meta.push(`LOINC ${it.region.toUpperCase()}`);
        if (meta.length) card.appendChild(el("div", "item-sub", meta.join(" · ")));

        const row = el("div", "action-row");
        const copyBtn = el("button", "btn-primary", "Copiar código");
        copyBtn.type = "button";
        copyBtn.addEventListener("click", () => copyText(`${code} - ${title}`));
        row.appendChild(copyBtn);

        const favItem = { kind: "code", id: `${sys}:${code}`, title: `${code} — ${title}`, sub: sys };
        const favBtn = el("button", "btn-secondary", isFav("code", favItem.id) ? "Quitar fav." : "Guardar");
        favBtn.type = "button";
        favBtn.addEventListener("click", () => {
          toggleFav(favItem);
          favBtn.textContent = isFav("code", favItem.id) ? "Quitar fav." : "Guardar";
        });
        row.appendChild(favBtn);
        card.appendChild(row);
        $("code-results").appendChild(card);
        addRecent(favItem);
      });
    } catch (err) {
      $("code-status").textContent = err.message;
    }
  }

  function renderLocalList(containerId, items, emptyText) {
    const box = $(containerId);
    box.replaceChildren();
    if (!items.length) {
      box.appendChild(el("div", "item-card muted", emptyText));
      return;
    }
    items.forEach((it) => {
      const card = el("article", "item-card");
      card.appendChild(el("div", "item-title", it.title));
      if (it.sub) card.appendChild(el("div", "item-sub", it.sub));
      const row = el("div", "action-row");
      if (it.kind === "drug") {
        const openBtn = el("button", "btn-primary", "Abrir ficha");
        openBtn.type = "button";
        openBtn.addEventListener("click", () => {
          switchTab("drugs");
          openDrug(it.id);
        });
        row.appendChild(openBtn);
      } else {
        const copyBtn = el("button", "btn-primary", "Copiar");
        copyBtn.type = "button";
        copyBtn.addEventListener("click", () => copyText(it.title));
        row.appendChild(copyBtn);
      }
      card.appendChild(row);
      box.appendChild(card);
    });
  }

  function renderFavs() {
    renderLocalList("fav-list", loadJson(STORAGE_FAVS), "Sin favoritos guardados aún.");
    renderLocalList("recent-list", loadJson(STORAGE_RECENT), "Sin consultas recientes.");
  }

  // Bindings
  $("mode-clinical-btn").addEventListener("click", () => showClinicalSubform("clinical-login-form"));
  $("mode-colleague-btn").addEventListener("click", () => setAuthMode("colleague"));
  $("open-register-btn").addEventListener("click", () => showClinicalSubform("clinical-register-form"));
  $("open-forgot-btn").addEventListener("click", () => showClinicalSubform("clinical-forgot-form"));
  $("reg-back-btn").addEventListener("click", () => showClinicalSubform("clinical-login-form"));
  $("forgot-back-btn").addEventListener("click", () => showClinicalSubform("clinical-login-form"));
  $("reset-back-btn").addEventListener("click", () => showClinicalSubform("clinical-login-form"));

  $("clinical-login-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const u = $("clin-username").value.trim();
    const p = $("clin-password").value;
    if (!u || !p || !window.CardioAsistClinical) return;
    $("clin-login-btn").disabled = true;
    try {
      const user = await window.CardioAsistClinical.login(u, p);
      $("clin-password").value = "";
      showApp({ ...user, mode: "clinical" });
      showToast("Sesión clínica activada");
    } catch (err) {
      showAuth(err.message);
    } finally {
      $("clin-login-btn").disabled = false;
    }
  });

  $("login-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const key = $("api-key-input").value.trim();
    if (!key) return;
    $("login-btn").disabled = true;
    try {
      await exchangeKey(key);
    } catch (err) {
      showAuth(err.message);
    } finally {
      $("login-btn").disabled = false;
    }
  });

  $("logout-btn").addEventListener("click", async () => {
    try {
      if (window.CardioAsistClinical && window.CardioAsistClinical.isActive()) {
        await window.CardioAsistClinical.logout();
      }
      await fetch("/v1/cardioasist/logout", { method: "POST", credentials: "same-origin" });
    } catch {
      /* noop */
    }
    if (navigator.serviceWorker && navigator.serviceWorker.controller) {
      navigator.serviceWorker.controller.postMessage({ type: "CLEAR_API_CACHE" });
    }
    showAuth("");
  });

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("drug-search-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const q = $("drug-query").value.trim();
    if (!q && !state.activeAtc) {
      $("drug-status").textContent = "Escribe un medicamento o elige un chip ATC.";
      return;
    }
    searchDrugs({ query: q, atc: state.activeAtc });
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const code = chip.dataset.atc || "";
      state.activeAtc = state.activeAtc === code ? "" : code;
      document.querySelectorAll(".chip").forEach((c) => {
        c.classList.toggle("active", c.dataset.atc === state.activeAtc);
      });
      if (state.activeAtc) {
        $("drug-query").value = "";
        searchDrugs({ atc: state.activeAtc });
      }
    });
  });

  $("code-system").addEventListener("change", () => {
    $("loinc-region").hidden = $("code-system").value !== "LOINC";
  });

  $("code-search-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    searchCodes();
  });

  $("clear-favs-btn").addEventListener("click", () => {
    saveJson(STORAGE_FAVS, []);
    renderFavs();
    showToast("Favoritos vaciados");
  });

  $("clear-recent-btn").addEventListener("click", () => {
    saveJson(STORAGE_RECENT, []);
    renderFavs();
    showToast("Recientes limpiados");
  });

  if ("serviceWorker" in navigator) {
    const hadController = Boolean(navigator.serviceWorker.controller);
    let swReloaded = false;
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      if (!hadController || swReloaded) return;
      swReloaded = true;
      window.location.reload();
    });
    window.addEventListener("load", () => {
      navigator.serviceWorker
        .register("/cardioasist/sw.js", { scope: "/cardioasist/", updateViaCache: "none" })
        .then((reg) => {
          reg.update().catch(() => {});
          document.addEventListener("visibilitychange", () => {
            if (document.visibilityState === "visible") reg.update().catch(() => {});
          });
        })
        .catch(() => {});
    });
  }

  window.addEventListener("beforeinstallprompt", (ev) => {
    ev.preventDefault();
    state.deferredPrompt = ev;
    $("install-guide").hidden = true;
    syncInstallUi();
  });

  window.addEventListener("appinstalled", () => {
    state.deferredPrompt = null;
    $("install-guide").hidden = true;
    syncInstallUi();
    showToast("CardioAsist instalada");
  });

  $("install-btn").addEventListener("click", async () => {
    if (!state.deferredPrompt) {
      $("install-guide-text").textContent = getInstallGuideMessage();
      $("install-guide").hidden = false;
      return;
    }
    const promptEvent = state.deferredPrompt;
    state.deferredPrompt = null;
    try {
      await promptEvent.prompt();
      const choice = await promptEvent.userChoice;
      if (choice && choice.outcome === "accepted") {
        showToast("Instalando CardioAsist...");
      }
    } catch {
      /* usuario canceló */
    }
    syncInstallUi();
  });

  $("install-guide-close").addEventListener("click", () => {
    $("install-guide").hidden = true;
    try {
      localStorage.setItem(STORAGE_IOS_HINT, "1");
    } catch {
      /* noop */
    }
  });

  syncInstallUi();
  bootstrapAuth();
})();
