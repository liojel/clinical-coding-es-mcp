(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function toast(msg) {
    const t = $("toast");
    if (!t) return;
    t.textContent = msg;
    t.hidden = false;
    window.clearTimeout(toast._t);
    toast._t = window.setTimeout(() => { t.hidden = true; }, 2200);
  }

  const clinState = {
    active: false,
    user: null,
    editingCode: null,
  };

  function numOrNull(id) {
    const v = $(id).value.trim();
    return v === "" ? null : Number(v);
  }

  function intOrNull(id) {
    const v = $(id).value.trim();
    return v === "" ? null : parseInt(v, 10);
  }

  function strOrNull(id) {
    const v = $(id).value.trim();
    return v === "" ? null : v;
  }

  function calcBmi() {
    const w = parseFloat($("f-weight").value);
    const h = parseFloat($("f-height").value);
    if (w > 0 && h > 0) {
      const m = h / 100;
      $("f-bmi").value = (w / (m * m)).toFixed(1);
    } else {
      $("f-bmi").value = "";
    }
  }

  function syncBranchFields() {
    const isVasc = $("f-branch").value === "vascular";
    $("cardiac-preop-box").hidden = isVasc;
    $("vascular-preop-box").hidden = !isVasc;
    document.querySelectorAll(".cardiac-intra").forEach((n) => {
      n.hidden = isVasc;
    });
  }

  function switchCtab(num) {
    document.querySelectorAll(".tab-pill").forEach((b) => {
      b.classList.toggle("active", b.dataset.ctab === String(num));
    });
    document.querySelectorAll(".ctab-pane").forEach((p) => {
      p.hidden = p.dataset.ctabPane !== String(num);
    });
  }

  function addProtoRow(key = "", val = "") {
    const row = el("div", "proto-row");
    const kIn = el("input");
    kIn.type = "text";
    kIn.placeholder = "clave_variable";
    kIn.value = key;
    const vIn = el("input");
    vIn.type = "text";
    vIn.placeholder = "valor";
    vIn.value = val;
    const rm = el("button", "btn-ghost tiny", "×");
    rm.type = "button";
    rm.addEventListener("click", () => row.remove());
    row.append(kIn, vIn, rm);
    $("proto-rows").appendChild(row);
  }

  function collectProto() {
    const out = {};
    $("proto-rows").querySelectorAll(".proto-row").forEach((r) => {
      const inputs = r.querySelectorAll("input");
      const k = inputs[0].value.trim();
      const v = inputs[1].value.trim();
      if (k) out[k] = v;
    });
    return out;
  }

  function parseDevices() {
    const lines = $("f-devices").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    return lines.map((line) => {
      const p = line.split("|").map((s) => s.trim());
      return { type: p[0] || "", brand: p[1] || "", size: p[2] || "", lot: p[3] || "" };
    });
  }

  function formatDevices(list) {
    if (!Array.isArray(list) || !list.length) return "";
    return list.map((d) => [d.type, d.brand, d.size, d.lot].filter(Boolean).join(" | ")).join("\n");
  }

  async function clinFetch(url, options = {}) {
    const resp = await fetch(url, {
      credentials: "same-origin",
      headers: { Accept: "application/json", ...(options.headers || {}) },
      ...options,
    });
    if (resp.status === 401 && !url.includes("/clinical/login")) {
      clinState.active = false;
      clinState.user = null;
      if (window.CardioAsistApp) window.CardioAsistApp.onClinicalLogout("Sesión clínica expirada.");
      throw new Error("UNAUTHORIZED");
    }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error((data && data.error && data.error.message) || `Error HTTP ${resp.status}`);
    }
    return data;
  }

  async function searchCie(query, codeType, targetId, codeId, labelId) {
    const box = $(targetId);
    box.replaceChildren();
    if (!query.trim()) return;
    try {
      const q = encodeURIComponent(query.trim());
      const data = await clinFetch(
        `/v1/cardioasist/cie10/search?query=${q}&code_type=${codeType}&limit=6`
      );
      const items = data.results || [];
      if (!items.length) {
        box.appendChild(el("div", "muted tiny", "Sin resultados."));
        return;
      }
      items.forEach((it) => {
        const b = el("button", "suggest-item", `${it.code} — ${it.title}`);
        b.type = "button";
        b.addEventListener("click", () => {
          $(codeId).value = it.code;
          $(labelId).value = it.title;
          box.replaceChildren();
        });
        box.appendChild(b);
      });
    } catch (err) {
      if (err.message !== "UNAUTHORIZED") box.appendChild(el("div", "error-text", err.message));
    }
  }

  function resetEditor() {
    clinState.editingCode = null;
    $("case-form").reset();
    $("f-bmi").value = "";
    $("f-surg-date").value = new Date().toISOString().slice(0, 10);
    $("fu-date").value = new Date().toISOString().slice(0, 10);
    $("dx-suggestions").replaceChildren();
    $("pcs-suggestions").replaceChildren();
    $("proto-rows").replaceChildren();
    $("followup-list").replaceChildren();
    $("editor-title").textContent = "Nuevo caso quirúrgico";
    $("editor-subtitle").textContent = "Código CV-YYYY-NNNN generado al guardar";
    $("delete-case-btn").hidden = true;
    $("followup-box").hidden = true;
    syncBranchFields();
    switchCtab(1);
  }

  function populateEditor(c, followups) {
    clinState.editingCode = c.case_code;
    $("editor-title").textContent = `Caso ${c.case_code}`;
    $("editor-subtitle").textContent = `${c.branch === "vascular" ? "Vascular" : "Cardíaca"} · ${c.surgery_date}`;
    $("f-full-name").value = c.full_name || "";
    $("f-mrn").value = c.medical_record || "";
    $("f-hospital").value = c.hospital || "";
    $("f-age").value = c.age_years ?? "";
    $("f-sex").value = c.sex || "M";
    $("f-weight").value = c.weight_kg ?? "";
    $("f-height").value = c.height_cm ?? "";
    $("f-bmi").value = c.bmi ?? "";
    $("f-status").value = c.record_status || "draft";

    $("f-branch").value = c.branch || "cardiac";
    $("f-priority").value = c.priority || "electiva";
    $("f-dx-code").value = c.primary_dx_code || "";
    $("f-dx-label").value = c.primary_dx_label || "";
    $("f-lvef").value = c.lvef_pct ?? "";
    $("f-nyha").value = c.nyha_class ?? "";
    $("f-creat").value = c.preop_creatinine_mg_dl ?? "";
    $("f-smoking").value = c.comorb_smoking || "nunca";
    $("c-hta").checked = Boolean(c.comorb_hta);
    $("c-dm").checked = Boolean(c.comorb_dm);
    $("c-dmi").checked = Boolean(c.comorb_dm_insulin);
    $("c-dys").checked = Boolean(c.comorb_dyslipidemia);
    $("c-ckd").checked = Boolean(c.comorb_ckd);
    $("c-copd").checked = Boolean(c.comorb_copd);
    $("c-afib").checked = Boolean(c.comorb_afib);
    $("c-stroke").checked = Boolean(c.comorb_prior_stroke);
    $("c-prior-cv").checked = Boolean(c.comorb_prior_cv_surgery);
    $("f-euroscore").value = c.euroscore2_pct ?? "";
    $("f-ccs").value = c.ccs_angina_class ?? "";
    $("c-critical").checked = Boolean(c.preop_critical_state);
    $("f-vasc-terr").value = c.vascular_territory || "";
    $("f-rutherford").value = c.rutherford_grade ?? "";
    $("f-fontaine").value = c.fontaine_stage || "";
    $("f-abi").value = c.preop_abi ?? "";

    $("f-surg-date").value = c.surgery_date || "";
    $("f-approach").value = c.approach || "esternotomia";
    $("f-proc-code").value = c.primary_proc_code || "";
    $("f-proc-label").value = c.primary_proc_label || "";
    $("f-dur").value = c.surgery_duration_min ?? "";
    $("f-ebl").value = c.estimated_blood_loss_ml ?? "";
    $("f-cpb").value = c.cpb_time_min ?? "";
    $("f-clamp").value = c.cross_clamp_time_min ?? "";
    $("f-rbc").value = c.rbc_units ?? 0;
    $("f-ffp").value = c.ffp_units ?? 0;
    $("f-plt").value = c.platelet_units ?? 0;
    $("f-devices").value = formatDevices(c.devices_json);

    $("f-icu").value = c.icu_days ?? "";
    $("f-los").value = c.hospital_los_days ?? "";
    $("f-vent").value = c.ventilation_hours ?? "";
    $("f-discharge").value = c.discharge_status || "";
    $("f-mort30").value = c.mortality_30d === null || c.mortality_30d === undefined ? "" : String(Boolean(c.mortality_30d));
    $("cp-bleed").checked = Boolean(c.comp_bleeding_reop);
    $("cp-afib").checked = Boolean(c.comp_postop_afib);
    $("cp-aki").checked = Boolean(c.comp_aki);
    $("cp-inf").checked = Boolean(c.comp_infection_mediast);
    $("cp-stroke").checked = Boolean(c.comp_stroke_tia);
    $("cp-graft").checked = Boolean(c.comp_graft_thrombosis);
    $("cp-amp").checked = Boolean(c.comp_major_amputation);
    $("f-notes").value = c.evolution_notes || "";

    $("proto-rows").replaceChildren();
    const extra = c.extra_protocol_data || {};
    Object.keys(extra).forEach((k) => addProtoRow(k, extra[k]));

    renderFollowups(followups || []);
    $("delete-case-btn").hidden = false;
    $("followup-box").hidden = false;
    syncBranchFields();
    switchCtab(1);
  }

  function renderFollowups(list) {
    const box = $("followup-list");
    box.replaceChildren();
    if (!list.length) {
      box.appendChild(el("div", "muted tiny", "Sin controles registrados aún."));
      return;
    }
    list.forEach((f) => {
      const card = el("div", "item-card");
      card.appendChild(el("div", "item-title", `${f.milestone.toUpperCase()} · ${f.followup_date} · ${f.vital_status}`));
      if (f.graft_patency) card.appendChild(el("div", "muted tiny", `Permeabilidad: ${f.graft_patency}`));
      if (f.notes) card.appendChild(el("div", "small", f.notes));
      box.appendChild(card);
    });
  }

  function collectCasePayload() {
    const mortRaw = $("f-mort30").value;
    return {
      record_status: $("f-status").value,
      full_name: $("f-full-name").value.trim(),
      medical_record: $("f-mrn").value.trim(),
      hospital: strOrNull("f-hospital"),
      age_years: intOrNull("f-age") ?? 0,
      sex: $("f-sex").value,
      weight_kg: numOrNull("f-weight"),
      height_cm: numOrNull("f-height"),
      branch: $("f-branch").value,
      priority: $("f-priority").value,
      primary_dx_code: $("f-dx-code").value.trim(),
      primary_dx_label: $("f-dx-label").value.trim(),
      comorb_hta: $("c-hta").checked,
      comorb_dm: $("c-dm").checked,
      comorb_dm_insulin: $("c-dmi").checked,
      comorb_dyslipidemia: $("c-dys").checked,
      comorb_smoking: $("f-smoking").value,
      comorb_ckd: $("c-ckd").checked,
      preop_creatinine_mg_dl: numOrNull("f-creat"),
      comorb_copd: $("c-copd").checked,
      comorb_afib: $("c-afib").checked,
      comorb_prior_stroke: $("c-stroke").checked,
      comorb_prior_cv_surgery: $("c-prior-cv").checked,
      lvef_pct: intOrNull("f-lvef"),
      nyha_class: intOrNull("f-nyha"),
      euroscore2_pct: numOrNull("f-euroscore"),
      ccs_angina_class: intOrNull("f-ccs"),
      preop_critical_state: $("c-critical").checked,
      vascular_territory: strOrNull("f-vasc-terr"),
      rutherford_grade: intOrNull("f-rutherford"),
      fontaine_stage: strOrNull("f-fontaine"),
      preop_abi: numOrNull("f-abi"),
      surgery_date: $("f-surg-date").value,
      primary_proc_code: $("f-proc-code").value.trim(),
      primary_proc_label: $("f-proc-label").value.trim(),
      approach: $("f-approach").value,
      surgery_duration_min: intOrNull("f-dur"),
      cpb_time_min: intOrNull("f-cpb"),
      cross_clamp_time_min: intOrNull("f-clamp"),
      devices_json: parseDevices(),
      estimated_blood_loss_ml: intOrNull("f-ebl"),
      rbc_units: intOrNull("f-rbc") ?? 0,
      ffp_units: intOrNull("f-ffp") ?? 0,
      platelet_units: intOrNull("f-plt") ?? 0,
      icu_days: numOrNull("f-icu"),
      hospital_los_days: numOrNull("f-los"),
      ventilation_hours: numOrNull("f-vent"),
      comp_bleeding_reop: $("cp-bleed").checked,
      comp_postop_afib: $("cp-afib").checked,
      comp_aki: $("cp-aki").checked,
      comp_infection_mediast: $("cp-inf").checked,
      comp_stroke_tia: $("cp-stroke").checked,
      comp_graft_thrombosis: $("cp-graft").checked,
      comp_major_amputation: $("cp-amp").checked,
      discharge_status: strOrNull("f-discharge"),
      mortality_30d: mortRaw === "" ? null : mortRaw === "true",
      evolution_notes: strOrNull("f-notes"),
      extra_protocol_data: collectProto(),
    };
  }

  function syncClinicalGateUi() {
    const active = Boolean(clinState.active);
    const gate = $("clinical-gate-card");
    const statsGate = $("stats-gate-card");
    const statsContent = $("stats-content");
    if (gate) gate.hidden = active;
    if (statsGate) statsGate.hidden = active;
    if (statsContent) statsContent.hidden = !active;
    if (!active) {
      $("must-change-pwd-banner").hidden = true;
      $("pwd-panel").hidden = true;
      $("registry-list-pane").hidden = true;
      $("case-editor-pane").hidden = true;
    } else if ($("case-editor-pane").hidden) {
      $("registry-list-pane").hidden = false;
    }
  }

  async function loadCases() {
    syncClinicalGateUi();
    if (!clinState.active) return;
    $("cases-status").textContent = "Cargando casos...";
    const params = new URLSearchParams();
    const q = $("case-search").value.trim();
    const br = $("case-filter-branch").value;
    if (q) params.set("q", q);
    if (br) params.set("branch", br);
    try {
      const data = await clinFetch(`/v1/cardioasist/cases?${params.toString()}`);
      const list = $("cases-list");
      list.replaceChildren();
      const items = data.cases || [];
      $("cases-status").textContent = `${items.length} caso(s) encontrado(s).`;
      items.forEach((c) => {
        const card = el("div", "item-card");
        card.appendChild(el("div", "item-title", `${c.case_code} · ${c.full_name || ""}`));
        card.appendChild(el("div", "item-sub", `${c.primary_dx_code} — ${c.primary_dx_label} · ${c.surgery_date}`));
        const brg = el("div", "badge-row");
        brg.appendChild(el("span", "badge ok", c.branch === "vascular" ? "Vascular" : "Cardíaca"));
        brg.appendChild(el("span", "badge", c.priority));
        brg.appendChild(el("span", "badge", `HC: ${c.medical_record || "—"}`));
        card.appendChild(brg);
        const btn = el("button", "btn-secondary tiny", "Abrir ficha");
        btn.type = "button";
        btn.addEventListener("click", () => openCase(c.case_code));
        card.appendChild(btn);
        list.appendChild(card);
      });
    } catch (err) {
      if (err.message !== "UNAUTHORIZED") $("cases-status").textContent = err.message;
    }
  }

  async function openCase(caseCode) {
    try {
      const data = await clinFetch(`/v1/cardioasist/cases/${encodeURIComponent(caseCode)}`);
      populateEditor(data.case, data.followups);
      $("registry-list-pane").hidden = true;
      $("case-editor-pane").hidden = false;
    } catch (err) {
      if (err.message !== "UNAUTHORIZED") toast(err.message);
    }
  }

  async function loadStats() {
    syncClinicalGateUi();
    if (!clinState.active) return;
    const params = new URLSearchParams();
    if ($("stats-branch").value) params.set("branch", $("stats-branch").value);
    if ($("stats-from").value) params.set("date_from", $("stats-from").value);
    if ($("stats-to").value) params.set("date_to", $("stats-to").value);
    try {
      const s = await clinFetch(`/v1/cardioasist/stats?${params.toString()}`);
      const kpis = $("stats-kpis");
      kpis.replaceChildren();
      const cards = [
        ["Casos totales", s.total_cases],
        ["Cardíaca / Vascular", `${s.by_branch.cardiac} / ${s.by_branch.vascular}`],
        ["Mortalidad 30d obs.", s.mortality.observed_30d_pct !== null ? `${s.mortality.observed_30d_pct}%` : "—"],
        ["EuroSCORE II / O:E", `${s.mortality.expected_euroscore2_avg_pct ?? "—"}% / ${s.mortality.oe_ratio ?? "—"}`],
      ];
      cards.forEach(([lbl, val]) => {
        const card = el("div", "kpi-card");
        card.append(el("div", "kpi-val", val), el("div", "kpi-lbl", lbl));
        kpis.appendChild(card);
      });

      const compBox = $("stats-complications");
      compBox.replaceChildren(el("div", "cond-title", "Tasas de complicaciones (%)"));
      const compLabels = {
        bleeding_reop: "Sangrado / reop",
        postop_afib: "FA post-op",
        aki: "IRA",
        infection_mediast: "Infección / mediast.",
        stroke_tia: "ACV / AIT",
        graft_thrombosis: "Trombosis injerto",
        major_amputation: "Amputación mayor",
      };
      Object.entries(s.complication_rates_pct || {}).forEach(([k, pct]) => {
        const r = el("div", "bar-row");
        const h = el("div", "bar-head");
        h.append(el("span", "", compLabels[k] || k), el("span", "", `${pct}%`));
        const tr = el("div", "bar-track");
        const fl = el("div", "bar-fill");
        fl.style.width = `${Math.min(100, Number(pct) || 0)}%`;
        tr.appendChild(fl);
        r.append(h, tr);
        compBox.appendChild(r);
      });

      const durBox = $("stats-durations");
      durBox.replaceChildren(el("div", "cond-title", "Tiempos y estancias (media / mediana)"));
      const durLabels = {
        surgery_duration_min: "Duración cirugía (min)",
        cpb_time_min: "CEC / bomba (min)",
        cross_clamp_time_min: "Pinzamiento Ao (min)",
        icu_days: "UCI (días)",
        hospital_los_days: "Estancia total (días)",
        ventilation_hours: "Ventilación (h)",
      };
      Object.entries(s.durations || {}).forEach(([k, v]) => {
        const row = el("div", "bar-head small");
        row.append(el("span", "muted", durLabels[k] || k), el("span", "", `${v.mean ?? "—"} / ${v.median ?? "—"}`));
        durBox.appendChild(row);
      });
    } catch (err) {
      if (err.message !== "UNAUTHORIZED") toast(err.message);
    }
  }

  function triggerExport(fmt) {
    const params = new URLSearchParams({ format: fmt });
    if ($("stats-branch").value) params.set("branch", $("stats-branch").value);
    if ($("stats-from").value) params.set("date_from", $("stats-from").value);
    if ($("stats-to").value) params.set("date_to", $("stats-to").value);
    window.location.assign(`/v1/cardioasist/export?${params.toString()}`);
  }

  // API pública para app.js
  window.CardioAsistClinical = {
    async checkSession() {
      try {
        const data = await fetch("/v1/cardioasist/clinical/me", { credentials: "same-origin" });
        if (!data.ok) return null;
        const user = await data.json();
        clinState.active = true;
        clinState.user = user;
        return user;
      } catch {
        return null;
      }
    },
    async login(username, password) {
      const user = await clinFetch("/v1/cardioasist/clinical/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      clinState.active = true;
      clinState.user = user;
      return user;
    },
    async logout() {
      clinState.active = false;
      clinState.user = null;
      clinState.editingCode = null;
      resetEditor();
      $("cases-list").replaceChildren();
      try {
        await fetch("/v1/cardioasist/clinical/logout", { method: "POST", credentials: "same-origin" });
      } catch {
        /* noop */
      }
    },
    isActive: () => clinState.active,
    syncClinicalGateUi,
    onEnter(user) {
      clinState.active = true;
      clinState.user = user;
      syncClinicalGateUi();
      $("must-change-pwd-banner").hidden = !user.must_change_password;
      $("registry-list-pane").hidden = false;
      $("case-editor-pane").hidden = true;
      loadCases();
    },
    loadCases,
    loadStats,
  };

  // Bindings gate clínico (visible desde sesión v1 sin cerrar sesión de referencia)
  const gateForm = $("clinical-gate-form");
  if (gateForm) {
    gateForm.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const err = $("gate-login-error");
      const btn = $("gate-login-btn");
      err.hidden = true;
      btn.disabled = true;
      try {
        const user = await window.CardioAsistClinical.login(
          $("gate-username").value.trim(),
          $("gate-password").value
        );
        $("gate-password").value = "";
        syncClinicalGateUi();
        if (window.CardioAsistApp && window.CardioAsistApp.onClinicalActivated) {
          window.CardioAsistApp.onClinicalActivated(user);
        }
        toast("Registro CV activado");
        loadCases();
      } catch (e) {
        err.textContent = e.message || "Credenciales inválidas.";
        err.hidden = false;
      } finally {
        btn.disabled = false;
      }
    });
  }
  const statsGoBtn = $("stats-go-login-btn");
  if (statsGoBtn) {
    statsGoBtn.addEventListener("click", () => {
      const regBtn = document.querySelector('.nav-btn[data-tab="registry"]');
      if (regBtn) regBtn.click();
    });
  }

  // Bindings UI clínica
  $("f-weight").addEventListener("input", calcBmi);
  $("f-height").addEventListener("input", calcBmi);
  $("f-branch").addEventListener("change", syncBranchFields);
  document.querySelectorAll(".tab-pill").forEach((b) => {
    b.addEventListener("click", () => switchCtab(b.dataset.ctab));
  });
  $("new-case-btn").addEventListener("click", () => {
    resetEditor();
    $("registry-list-pane").hidden = true;
    $("case-editor-pane").hidden = false;
  });
  $("close-editor-btn").addEventListener("click", () => {
    $("case-editor-pane").hidden = true;
    $("registry-list-pane").hidden = false;
  });
  $("add-proto-btn").addEventListener("click", () => addProtoRow());
  $("case-filter-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    loadCases();
  });
  $("dx-search-btn").addEventListener("click", () =>
    searchCie($("dx-search").value, "diagnostico", "dx-suggestions", "f-dx-code", "f-dx-label")
  );
  $("pcs-search-btn").addEventListener("click", () =>
    searchCie($("pcs-search").value, "procedimiento", "pcs-suggestions", "f-proc-code", "f-proc-label")
  );
  $("case-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    $("save-case-btn").disabled = true;
    try {
      const payload = collectCasePayload();
      const url = clinState.editingCode
        ? `/v1/cardioasist/cases/${encodeURIComponent(clinState.editingCode)}`
        : "/v1/cardioasist/cases";
      const method = clinState.editingCode ? "PUT" : "POST";
      const data = await clinFetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast(`Guardado ${data.case.case_code}`);
      populateEditor(data.case, []);
      loadCases();
    } catch (err) {
      if (err.message !== "UNAUTHORIZED") toast(err.message);
    } finally {
      $("save-case-btn").disabled = false;
    }
  });
  $("delete-case-btn").addEventListener("click", async () => {
    if (!clinState.editingCode) return;
    try {
      await clinFetch(`/v1/cardioasist/cases/${encodeURIComponent(clinState.editingCode)}`, {
        method: "DELETE",
      });
      toast("Caso eliminado");
      $("case-editor-pane").hidden = true;
      $("registry-list-pane").hidden = false;
      loadCases();
    } catch (err) {
      if (err.message !== "UNAUTHORIZED") toast(err.message);
    }
  });
  $("followup-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (!clinState.editingCode) return;
    try {
      await clinFetch(`/v1/cardioasist/cases/${encodeURIComponent(clinState.editingCode)}/followups`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          milestone: $("fu-ms").value,
          followup_date: $("fu-date").value,
          vital_status: $("fu-vital").value,
          graft_patency: strOrNull("fu-patency"),
          notes: strOrNull("fu-notes"),
        }),
      });
      toast("Seguimiento guardado");
      $("fu-notes").value = "";
      openCase(clinState.editingCode);
    } catch (err) {
      if (err.message !== "UNAUTHORIZED") toast(err.message);
    }
  });
  $("open-pwd-btn").addEventListener("click", () => { $("pwd-panel").hidden = false; });
  $("close-pwd-btn").addEventListener("click", () => { $("pwd-panel").hidden = true; });
  $("change-pwd-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      await clinFetch("/v1/cardioasist/clinical/change-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          current_password: $("pwd-current").value,
          new_password: $("pwd-new").value,
        }),
      });
      $("pwd-current").value = "";
      $("pwd-new").value = "";
      $("pwd-panel").hidden = true;
      $("must-change-pwd-banner").hidden = true;
      toast("Contraseña actualizada");
    } catch (err) {
      if (err.message !== "UNAUTHORIZED") toast(err.message);
    }
  });
  $("refresh-stats-btn").addEventListener("click", loadStats);
  $("stats-branch").addEventListener("change", loadStats);
  $("export-xlsx-btn").addEventListener("click", () => triggerExport("xlsx"));
  $("export-zip-btn").addEventListener("click", () => triggerExport("zip"));
  $("export-csv-btn").addEventListener("click", () => triggerExport("csv"));
})();
