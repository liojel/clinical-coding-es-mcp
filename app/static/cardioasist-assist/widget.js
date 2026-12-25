(() => {
"use strict";
if (window.CardioAsistAssistWidget) return;

const PHI_DEFAULT = "No ingreses nombres, cédulas ni datos identificables de pacientes.";
const DISCLAIMER_DEFAULT = "Apoyo operativo y de codificación; no sustituye el criterio médico.";
const WA_URL = "https://wa.me/584124987913";
const WA_PHONE = "+58 412 498 7913";

let overlay = null;
let modal = null;
let bodyEl = null;
let phiEl = null;
let footEl = null;
let config = null;
let configPromise = null;
let busy = false;
let lastFocus = null;
let modalOpen = false;

function el(tag, cls, text) {
const n = document.createElement(tag);
if (cls) n.className = cls;
if (text !== undefined && text !== null) n.textContent = String(text);
return n;
}

function fallbackConfig() {
return {
context: "public",
is_demo: false,
role: null,
show_pricing: true,
menu: [
{ id: "assistant", label: "Asistente IA", action: "chat" },
{ id: "demo", label: "Probar Modo QA / Demo", action: "demo" },
{ id: "guide", label: "Guía Rápida & FAQ", action: "guide" },
{ id: "whatsapp", label: "WhatsApp Soporte", action: "whatsapp", url: WA_URL },
],
whatsapp: { display: WA_PHONE, url: WA_URL },
disclaimer: DISCLAIMER_DEFAULT,
phi_notice: PHI_DEFAULT,
pwa_version: "cardioasist-shell-v13",
};
}

function loadConfig() {
if (config) return Promise.resolve(config);
if (configPromise) return configPromise;
configPromise = fetch("/v1/cardioasist/assist/config", {
credentials: "same-origin",
headers: { Accept: "application/json" },
}).then((r) => (r.ok ? r.json() : fallbackConfig())).catch(() => fallbackConfig()).then((data) => {
config = data || fallbackConfig();
return config;
});
return configPromise;
}

function buildModal() {
if (overlay) return;
overlay = el("div", "ca-assist-overlay ca-assist-hidden");
overlay.id = "ca-assist-overlay";
modal = el("div", "ca-assist-modal");
modal.setAttribute("role", "dialog");
modal.setAttribute("aria-modal", "true");
modal.setAttribute("aria-labelledby", "ca-assist-title");

const head = el("div", "ca-assist-head");
const title = el("h2", "ca-assist-title", "Asistente IA CardioAsist");
title.id = "ca-assist-title";
const closeBtn = el("button", "ca-assist-close", "×");
closeBtn.type = "button";
closeBtn.setAttribute("aria-label", "Cerrar asistente");
closeBtn.addEventListener("click", close);
head.append(title, closeBtn);

phiEl = el("div", "ca-assist-phi", PHI_DEFAULT);
bodyEl = el("div", "ca-assist-body");
const foot = el("div", "ca-assist-foot");
footEl = el("div", "", DISCLAIMER_DEFAULT);
foot.appendChild(footEl);

modal.append(head, phiEl, bodyEl, foot);
overlay.appendChild(modal);
overlay.addEventListener("click", (ev) => {
if (ev.target === overlay) close();
});
document.body.appendChild(overlay);
}

function close() {
if (!overlay) return;
overlay.classList.add("ca-assist-hidden");
modalOpen = false;
document.dispatchEvent(new CustomEvent("ca-assist-close"));
if (lastFocus && lastFocus.focus) lastFocus.focus();
}

function open() {
lastFocus = document.activeElement;
buildModal();
const btn = lastFocus && lastFocus.focus ? lastFocus : null;
if (btn) btn.blur();
overlay.classList.remove("ca-assist-hidden");
modalOpen = true;
document.dispatchEvent(new CustomEvent("ca-assist-open"));
const closeBtn = overlay.querySelector(".ca-assist-close");
if (closeBtn) closeBtn.focus();
showMenu();
}

function openExternal(url) {
window.open(url, "_blank", "noopener,noreferrer");
}

function activeViewLabel() {
const views = document.querySelectorAll(".view");
for (const v of views) {
if (!v.hidden) return v.id || "vista";
}
const activeNav = document.querySelector(".nav-btn.active");
if (activeNav && activeNav.dataset && activeNav.dataset.tab) return activeNav.dataset.tab;
return location.pathname || "/";
}

function reportUrl() {
const cfg = config || fallbackConfig();
const meta = [
"Hola, reporto una incidencia o sugerencia en CardioAsist.",
"Versión PWA: " + (cfg.pwa_version || "desconocida"),
"Vista activa: " + activeViewLabel(),
"Rol: " + (cfg.role || "publico"),
"Modo demo: " + (cfg.is_demo ? "si" : "no"),
"Descripción: ",
].join("\n");
return WA_URL + "?text=" + encodeURIComponent(meta);
}

function showMenu() {
const cfg = config || fallbackConfig();
phiEl.textContent = cfg.phi_notice || PHI_DEFAULT;
footEl.textContent = cfg.disclaimer || DISCLAIMER_DEFAULT;
bodyEl.replaceChildren();
const menu = el("div", "ca-assist-menu");
(cfg.menu || []).forEach((item) => {
const isLink = item.action === "link";
let node;
if (isLink) {
node = el("a", "ca-assist-item", item.label);
node.href = item.url || "/pricing";
} else {
node = el("button", "ca-assist-item", item.label);
node.type = "button";
node.addEventListener("click", () => handleAction(item));
}
menu.appendChild(node);
});
bodyEl.appendChild(menu);
}

function openWhatsApp(url) {
openExternal(url || (config && config.whatsapp && config.whatsapp.url) || WA_URL);
}

function handleAction(item) {
if (item.action === "chat") {
showChat();
return;
}
if (item.action === "guide") {
showGuide();
return;
}
if (item.action === "demo") {
showDemo();
return;
}
if (item.action === "report") {
openWhatsApp(reportUrl());
return;
}
if (item.action === "whatsapp") {
openWhatsApp(item.url);
}
}

function addBackButton(container) {
const back = el("button", "ca-assist-back", "‹ Volver al menú");
back.type = "button";
back.addEventListener("click", showMenu);
container.appendChild(back);
}

function guideItems() {
const cfg = config || fallbackConfig();
if (cfg.context === "clinical") {
return [
["Flujo Médico (CM-) vs Quirúrgico (CV-)", "Elige el tipo de manejo antes de crear el caso. Médico genera CM- con evaluación y plan; Quirúrgico genera CV- con Pre-op, Intra-op y Post-op. El caso médico puede convertirse a quirúrgico si hay indicación."],
["Pre-operatorio", "Completa diagnóstico principal (CIE-10 o CIE-11), comorbilidades, FEVI/NYHA y datos específicos de rama cardíaca o vascular. En fase Pre-op el procedimiento CIE-10-PCS puede completarse luego."],
["Seguimientos", "Registra hitos 30d / 6m / 1a en casos CV- y 1m / 3m / 6m / 1a en casos CM-, con estado vital, NYHA y adherencia cuando aplique."],
["Exportación", "En Stats descarga .xlsx anonimizado, CSV + diccionario (.zip) y respaldo .csv/.json. Nunca incluyen nombre, historia, hospital ni notas."],
["Modo QA / Demo", "Cuentas con is_demo usan casos aislados QA-CM / QA-CV, sin PHI real y con facturación bloqueada. No se mezclan con contadores clínicos."],
];
}
return [
["¿Qué es CardioAsist?", "PWA clínica con registro quirúrgico cifrado AES-256-GCM y referencia oficial AEMPS CIMA, CIE-10/CIE-11 y LOINC."],
["Planes y activación", "Consulta /pricing: activación automática sin PayPal con USDT BEP-20 o micropagos x402; llaves emitidas una sola vez."],
["API y MCP", "API REST en /v1 y servidor MCP en /mcp/ (7 herramientas de codificación y fármacos). Documentación en /docs."],
["Modo QA / Demo", "Sandbox sin PHI real con cuentas is_demo y prefijos QA-CM/QA-CV. Solicita acceso por WhatsApp de soporte."],
["Soporte", "WhatsApp " + ((cfg.whatsapp && cfg.whatsapp.display) || WA_PHONE) + " para dudas de acceso, planes o incidencias."],
];
}

function showGuide() {
const cfg = config || fallbackConfig();
phiEl.textContent = cfg.phi_notice || PHI_DEFAULT;
bodyEl.replaceChildren();
addBackButton(bodyEl);
const box = el("div", "ca-assist-info");
guideItems().forEach(([q, a]) => {
const d = el("details", "ca-assist-faq");
const s = el("summary", "", q);
const p = el("p", "", a);
d.append(s, p);
box.appendChild(d);
});
bodyEl.appendChild(box);
}

function showDemo() {
const cfg = config || fallbackConfig();
phiEl.textContent = cfg.phi_notice || PHI_DEFAULT;
bodyEl.replaceChildren();
addBackButton(bodyEl);
const box = el("div", "ca-assist-info");
box.appendChild(el("p", "", "El Modo QA / Demo permite probar CardioAsist con datos de prueba sin PHI real."));
box.appendChild(el("p", "", "Las cuentas demo (is_demo) trabajan en un sandbox aislado: sus casos usan prefijos QA-CM / QA-CV, no contaminan estadísticas clínicas y tienen la facturación deshabilitada."));
box.appendChild(el("p", "", "Para solicitar una cuenta demo o una sesión guiada, escribe al soporte por WhatsApp."));
const cta = el("a", "ca-assist-cta", "Solicitar demo por WhatsApp");
cta.href = WA_URL + "?text=" + encodeURIComponent("Hola, quiero probar el Modo QA / Demo de CardioAsist sin PHI real.");
cta.target = "_blank";
cta.rel = "noopener noreferrer";
box.appendChild(cta);
bodyEl.appendChild(box);
}

function addMessage(kind, text) {
const row = el("div", "ca-assist-msg ca-assist-msg-" + kind, text);
const list = bodyEl.querySelector(".ca-assist-messages");
if (list) {
list.appendChild(row);
list.scrollTop = list.scrollHeight;
}
return row;
}

function showChat() {
const cfg = config || fallbackConfig();
phiEl.textContent = cfg.phi_notice || PHI_DEFAULT;
bodyEl.replaceChildren();
addBackButton(bodyEl);
const list = el("div", "ca-assist-messages");
list.setAttribute("aria-live", "polite");
bodyEl.appendChild(list);

const greeting = cfg.context === "clinical"
? "Hola. Soy tu guía de CardioAsist para uso de la app y conceptos de codificación (CIE-10, CIE-11, LOINC, CIMA). No escribas datos de pacientes."
: "Hola. Soy el asistente de CardioAsist. Puedo orientarte sobre la app, planes, API/MCP y modo QA / Demo. No escribas datos de pacientes.";
addMessage("bot", greeting);

const form = el("form", "ca-assist-form");
const input = el("input", "ca-assist-input");
input.type = "text";
input.maxLength = 800;
input.autocomplete = "off";
input.placeholder = "Consulta sin datos de pacientes";
input.setAttribute("aria-label", "Mensaje para el asistente");
const sendBtn = el("button", "ca-assist-send", "Enviar");
sendBtn.type = "submit";
form.append(input, sendBtn);
bodyEl.appendChild(form);

async function send() {
if (busy) return;
const text = input.value.trim();
if (!text) return;
busy = true;
sendBtn.disabled = true;
input.disabled = true;
addMessage("user", text);
const pending = addMessage("bot", "Consultando guía...");
input.value = "";
try {
const resp = await fetch("/v1/cardioasist/assist/chat", {
method: "POST",
credentials: "same-origin",
headers: { "Content-Type": "application/json", Accept: "application/json" },
body: JSON.stringify({ message: text }),
});
const data = await resp.json().catch(() => ({}));
if (!resp.ok) {
const err = new Error((data && data.error && data.error.message) || ("Error HTTP " + resp.status));
throw err;
}
pending.textContent = (data && data.reply) || "Sin respuesta del asistente.";
if (data && data.disclaimer) footEl.textContent = data.disclaimer;
} catch (err) {
pending.className = "ca-assist-msg ca-assist-msg-err";
pending.textContent = (err && err.message) || "No se pudo consultar al asistente.";
} finally {
busy = false;
sendBtn.disabled = false;
input.disabled = false;
input.focus();
}
}

form.addEventListener("submit", (ev) => {
ev.preventDefault();
send();
});
input.addEventListener("keydown", (ev) => {
if (ev.isComposing || ev.keyCode === 229) return;
if (ev.key === "Enter") {
ev.preventDefault();
send();
}
});
input.focus();
}

document.addEventListener("keydown", (ev) => {
if (ev.key === "Escape" && modalOpen) close();
});

window.CardioAsistAssistWidget = {
open() {
buildModal();
open();
loadConfig().then(() => {
if (modalOpen) showMenu();
});
},
close,
};
})();
