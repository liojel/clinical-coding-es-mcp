(() => {
"use strict";
if (window.CardioAsistProtocols) return;

const SLOT_ID = "dx-protocol-slot";
const MATCH_URL = "/v1/cardioasist/protocols/match";
const cache = new Map();

let activeProtocol = null;
let catalogList = [];
let catalogVersion = "";
let draftState = { params: {}, eco_findings: [], severity: "" };
let reqSeq = 0;

function el(tag, cls, text) {
const n = document.createElement(tag);
if (cls) n.className = cls;
if (text !== undefined && text !== null) n.textContent = String(text);
return n;
}

function slot() {
return document.getElementById(SLOT_ID);
}

function clearDraft() {
draftState = { params: {}, eco_findings: [], severity: "" };
}

function loadSaved(savedState, protocolId) {
clearDraft();
if (!savedState || typeof savedState !== "object") return;
if (savedState.protocol_id && protocolId && savedState.protocol_id !== protocolId) return;
if (savedState.params && typeof savedState.params === "object") {
Object.keys(savedState.params).forEach((k) => {
const v = savedState.params[k];
if (Array.isArray(v)) draftState.params[k] = v.slice();
else if (v !== undefined && v !== null && v !== "") draftState.params[k] = v;
});
}
if (Array.isArray(savedState.eco_findings)) {
draftState.eco_findings = savedState.eco_findings.slice();
}
if (typeof savedState.severity === "string") {
draftState.severity = savedState.severity;
}
}

function buildManualSelect(selectedId, onChange) {
const sel = el("select");
sel.id = "proto-manual-select";
sel.setAttribute("aria-label", "Seleccionar ficha clínica por patología");
const empty = el("option", "", "— Abrir ficha piloto por patología —");
empty.value = "";
sel.appendChild(empty);
const bySys = new Map();
catalogList.forEach((it) => {
const sys = it.system || "Otros";
if (!bySys.has(sys)) bySys.set(sys, []);
bySys.get(sys).push(it);
});
bySys.forEach((items, sys) => {
const grp = el("optgroup");
grp.label = sys;
items.forEach((it) => {
const opt = el("option", "", it.title);
opt.value = it.id;
if (it.id === selectedId) opt.selected = true;
grp.appendChild(opt);
});
sel.appendChild(grp);
});
sel.addEventListener("change", () => onChange(sel.value));
return sel;
}

function renderEmptyPicker() {
const root = slot();
if (!root) return;
root.replaceChildren();
if (!catalogList.length) {
root.hidden = true;
return;
}
root.hidden = false;
const wrap = el("div", "proto-empty");
wrap.appendChild(el("span", "", "Ficha estructurada (4 bloques):"));
wrap.appendChild(buildManualSelect("", (pid) => {
if (pid) matchAndRender({ protocolId: pid });
}));
root.appendChild(wrap);
}

function renderBlock1(proto) {
const b = proto.block_1_parameters || {};
const sec = el("section", "proto-block");
sec.setAttribute("data-proto-block", "1");
sec.appendChild(el("h4", "proto-block-title", b.title || "1. Parámetros estructurados de la patología"));
if (b.description) sec.appendChild(el("p", "proto-desc", b.description));
const grid = el("div", "proto-fields");
(b.fields || []).forEach((f) => {
const wrap = el("div", f.type === "multiselect" ? "proto-field full" : "proto-field");
const lbl = el("label", "", f.label + (f.unit ? ` (${f.unit})` : ""));
if (f.type === "select") {
const sel = el("select");
sel.setAttribute("data-proto-key", f.key);
const blank = el("option", "", "—");
blank.value = "";
sel.appendChild(blank);
(f.options || []).forEach((o) => {
const opt = el("option", "", o.label);
opt.value = o.value;
sel.appendChild(opt);
});
sel.value = draftState.params[f.key] !== undefined ? String(draftState.params[f.key]) : "";
sel.addEventListener("change", () => {
if (sel.value) draftState.params[f.key] = sel.value;
else delete draftState.params[f.key];
});
lbl.htmlFor = `pp-${proto.id}-${f.key}`;
sel.id = lbl.htmlFor;
wrap.append(lbl, sel);
} else if (f.type === "number") {
const inp = el("input");
inp.type = "number";
inp.id = `pp-${proto.id}-${f.key}`;
lbl.htmlFor = inp.id;
if (f.min !== undefined) inp.min = String(f.min);
if (f.max !== undefined) inp.max = String(f.max);
if (f.step !== undefined) inp.step = String(f.step);
inp.value = draftState.params[f.key] !== undefined ? String(draftState.params[f.key]) : "";
inp.addEventListener("input", () => {
const raw = inp.value.trim();
if (raw === "") delete draftState.params[f.key];
else {
const num = Number(raw);
if (Number.isFinite(num)) draftState.params[f.key] = num;
}
});
wrap.append(lbl, inp);
} else if (f.type === "multiselect") {
const list = el("div", "proto-checks");
const picked = new Set(Array.isArray(draftState.params[f.key]) ? draftState.params[f.key] : []);
(f.options || []).forEach((o) => {
const cLbl = el("label", "proto-chk");
const cb = el("input");
cb.type = "checkbox";
cb.checked = picked.has(o.value);
cb.addEventListener("change", () => {
if (cb.checked) picked.add(o.value);
else picked.delete(o.value);
if (picked.size) draftState.params[f.key] = Array.from(picked);
else delete draftState.params[f.key];
});
cLbl.append(cb, el("span", "", o.label));
list.appendChild(cLbl);
});
wrap.append(lbl, list);
}
grid.appendChild(wrap);
});
sec.appendChild(grid);
return sec;
}

function renderBlock2(proto) {
const b = proto.block_2_ultrasound || {};
const sec = el("section", "proto-block");
sec.setAttribute("data-proto-block", "2");
sec.appendChild(el("h4", "proto-block-title", b.title || "2. Hallazgos ecográficos a buscar y clasificación de severidad"));
const list = el("div", "proto-checks");
const checked = new Set(draftState.eco_findings || []);
(b.checklist || []).forEach((item) => {
const cLbl = el("label", "proto-chk");
const cb = el("input");
cb.type = "checkbox";
cb.checked = checked.has(item.key);
cb.addEventListener("change", () => {
if (cb.checked) checked.add(item.key);
else checked.delete(item.key);
draftState.eco_findings = Array.from(checked);
});
cLbl.append(cb, el("span", "", item.label));
list.appendChild(cLbl);
});
sec.appendChild(list);
const sevWrap = el("div", "proto-field");
const sevLbl = el("label", "", b.severity_title || "Clasificación de severidad");
sevLbl.htmlFor = `pp-sev-${proto.id}`;
const sevSel = el("select");
sevSel.id = sevLbl.htmlFor;
const blank = el("option", "", "— Seleccionar severidad —");
blank.value = "";
sevSel.appendChild(blank);
const sevInfo = el("div", "proto-sev-list");
(b.severity_levels || []).forEach((lvl) => {
const opt = el("option", "", lvl.label);
opt.value = lvl.value;
sevSel.appendChild(opt);
const row = el("div", "proto-sev-item");
row.append(el("strong", "", `${lvl.label}: `), document.createTextNode(lvl.criteria || ""));
sevInfo.appendChild(row);
});
sevSel.value = draftState.severity || "";
sevSel.addEventListener("change", () => { draftState.severity = sevSel.value; });
sevWrap.append(sevLbl, sevSel);
sec.append(sevWrap, sevInfo);
return sec;
}

function renderBlock3(proto) {
const b = proto.block_3_imaging || {};
const sec = el("section", "proto-block");
sec.setAttribute("data-proto-block", "3");
sec.appendChild(el("h4", "proto-block-title", b.title || "3. Estudio de imagen sugerido de ser necesario"));
if (b.first_line) {
const fl = el("div", "proto-img-line");
fl.append(el("strong", "", "Primera línea: "), document.createTextNode(b.first_line));
sec.appendChild(fl);
}
(b.suggested_when_needed || []).forEach((it) => {
const card = el("div", "proto-img-item");
card.append(el("strong", "", it.study), el("div", "proto-prec", `Cuándo solicitar: ${it.indication}`));
sec.appendChild(card);
});
return sec;
}

function renderBlock4(proto) {
const b = proto.block_4_therapy_control || {};
const sec = el("section", "proto-block");
sec.setAttribute("data-proto-block", "4");
sec.appendChild(el("h4", "proto-block-title", b.title || "4. Pauta terapéutica y tiempo de control"));
(b.regimens || []).forEach((rg) => {
const card = el("div", "proto-reg-item");
card.append(el("strong", "", rg.stratum), el("div", "", rg.regimen));
if (rg.precautions) card.appendChild(el("div", "proto-prec", `Precauciones: ${rg.precautions}`));
sec.appendChild(card);
});
if (b.control_schedule) {
const ctrl = el("div", "proto-meta");
ctrl.append(el("strong", "", "Tiempo de control: "), document.createTextNode(b.control_schedule));
sec.appendChild(ctrl);
}
if (Array.isArray(b.sources) && b.sources.length) {
const ul = el("ul", "proto-sources");
b.sources.forEach((s) => ul.appendChild(el("li", "", s)));
sec.appendChild(ul);
}
const rev = el("div", "proto-meta", `Revisión: ${b.review_date || "2026-12"} · Catálogo: ${catalogVersion || "piloto"}`);
sec.appendChild(rev);
if (b.disclaimer) sec.appendChild(el("div", "proto-disclaimer", b.disclaimer));
return sec;
}

function renderProtocol(proto) {
const root = slot();
if (!root) return;
root.replaceChildren();
root.hidden = false;
const card = el("div", "proto-card");
card.id = "proto-active-card";
const head = el("div", "proto-head");
const main = el("div", "proto-head-main");
main.appendChild(el("h3", "proto-title", `Ficha clínica · ${proto.title}`));
const badges = el("div", "proto-badges");
badges.appendChild(el("span", "proto-badge sys", proto.system));
badges.appendChild(el("span", "proto-badge", proto.scope));
badges.appendChild(el("span", "proto-badge draft", "Piloto · validar Dra. Tania"));
main.appendChild(badges);
const controls = el("div", "proto-controls");
controls.appendChild(buildManualSelect(proto.id, (pid) => {
if (!pid) {
activeProtocol = null;
clearDraft();
renderEmptyPicker();
return;
}
matchAndRender({ protocolId: pid });
}));
const closeBtn = el("button", "btn-ghost tiny", "Quitar");
closeBtn.type = "button";
closeBtn.addEventListener("click", () => {
activeProtocol = null;
clearDraft();
renderEmptyPicker();
});
controls.appendChild(closeBtn);
head.append(main, controls);
card.append(head, renderBlock1(proto), renderBlock2(proto), renderBlock3(proto), renderBlock4(proto));
root.appendChild(card);
}

async function fetchMatch(params) {
const key = `${params.protocolId || ""}|${params.code || ""}|${params.label || ""}`;
if (cache.has(key)) return cache.get(key);
const qs = new URLSearchParams();
if (params.protocolId) qs.set("protocol_id", params.protocolId);
if (params.code) qs.set("code", params.code);
if (params.label) qs.set("label", params.label);
const resp = await fetch(`${MATCH_URL}?${qs.toString()}`, {
credentials: "same-origin",
headers: { Accept: "application/json" },
});
if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
const data = await resp.json();
cache.set(key, data);
return data;
}

async function matchAndRender(opts = {}) {
const mySeq = ++reqSeq;
const savedState = opts.savedState || null;
const code = (opts.code || "").trim();
const label = (opts.label || "").trim();
const protocolId = (opts.protocolId || (savedState && savedState.protocol_id) || "").trim();
try {
const data = await fetchMatch({ code, label, protocolId });
if (mySeq !== reqSeq) return;
if (Array.isArray(data.available)) catalogList = data.available;
if (data.catalog_version) catalogVersion = data.catalog_version;
if (data.matched && data.protocol) {
const keepDraft = activeProtocol && activeProtocol.id === data.protocol.id && !savedState;
activeProtocol = data.protocol;
if (savedState) loadSaved(savedState, data.protocol.id);
else if (!keepDraft) clearDraft();
renderProtocol(data.protocol);
} else if (!savedState && !protocolId) {
activeProtocol = null;
clearDraft();
renderEmptyPicker();
} else if (!activeProtocol) {
renderEmptyPicker();
}
} catch {
if (mySeq !== reqSeq) return;
if (!activeProtocol) renderEmptyPicker();
}
}

function collectState() {
if (!activeProtocol) return null;
return {
protocol_id: activeProtocol.id,
version: catalogVersion || "2026.12-piloto",
params: { ...draftState.params },
eco_findings: draftState.eco_findings.slice(),
severity: draftState.severity || "",
};
}

function reset() {
reqSeq += 1;
activeProtocol = null;
clearDraft();
const root = slot();
if (root) {
root.replaceChildren();
root.hidden = true;
}
}

window.CardioAsistProtocols = {
matchAndRender,
collectState,
reset,
getActiveId: () => (activeProtocol ? activeProtocol.id : null),
};
})();
