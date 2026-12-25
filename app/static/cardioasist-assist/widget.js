(() => {
"use strict";
if (window.CardioAsistAssistWidget) return;

const DISCLAIMER_DEFAULT = "Apoyo operativo y de codificación; no sustituye el criterio médico.";
const PLACEHOLDER = "Pregunta sobre CardioAsist, CIE-10/11, LOINC o medicamentos...";
const WA_URL = "https://wa.me/584124987913";
const WA_PHONE = "+58 412 498 7913";

let overlay = null;
let modal = null;
let titleEl = null;
let bodyEl = null;
let footWrap = null;
let footEl = null;
let config = null;
let configPromise = null;
let busy = false;
let opening = false;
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
pwa_version: "cardioasist-shell-v14",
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
titleEl = el("h2", "ca-assist-title", "Asistente IA CardioAsist");
titleEl.id = "ca-assist-title";
const closeBtn = el("button", "ca-assist-close", "×");
closeBtn.type = "button";
closeBtn.setAttribute("aria-label", "Cerrar asistente");
closeBtn.addEventListener("click", close);
head.append(titleEl, closeBtn);

bodyEl = el("div", "ca-assist-body");
footWrap = el("div", "ca-assist-foot");
footEl = el("div", "", DISCLAIMER_DEFAULT);
footWrap.appendChild(footEl);

modal.append(head, bodyEl, footWrap);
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

function openAt(viewName) {
buildModal();
lastFocus = document.activeElement;
if (overlay) overlay.classList.remove("ca-assist-hidden");
modalOpen = true;
document.dispatchEvent(new CustomEvent("ca-assist-open"));
const view = viewName || "chat";
const cfg = config || fallbackConfig();
if (footEl) footEl.textContent = cfg.disclaimer || DISCLAIMER_DEFAULT;
if (footWrap) footWrap.hidden = view !== "chat";
if (view === "guide") {
if (titleEl) titleEl.textContent = "Guía Rápida & FAQ";
showGuide();
} else if (view === "demo") {
if (titleEl) titleEl.textContent = "Modo QA / Demo";
showDemo();
} else {
if (titleEl) titleEl.textContent = "Asistente IA CardioAsist";
showChat();
}
if (view !== "chat") {
const closeBtn = overlay ? overlay.querySelector(".ca-assist-close") : null;
if (closeBtn) closeBtn.focus();
}
}

function openWithConfig(viewName) {
const view = viewName || "chat";
if (config) {
openAt(view);
return;
}
if (opening) return;
opening = true;
loadConfig().then(() => {
opening = false;
openAt(view);
}).catch(() => {
opening = false;
openAt(view);
});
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
bodyEl.replaceChildren();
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
bodyEl.replaceChildren();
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
bodyEl.replaceChildren();
const list = el("div", "ca-assist-messages");
list.setAttribute("aria-live", "polite");
bodyEl.appendChild(list);

const greeting = cfg.context === "clinical"
? "Hola. Soy tu guía de CardioAsist para uso de la app y conceptos de codificación (CIE-10, CIE-11, LOINC, CIMA)."
: "Hola. Soy el asistente de CardioAsist. Puedo orientarte sobre la app, planes, API/MCP y modo QA / Demo.";
addMessage("bot", greeting);

const form = el("form", "ca-assist-form");
const input = el("input", "ca-assist-input");
input.type = "text";
input.maxLength = 800;
input.autocomplete = "off";
input.placeholder = PLACEHOLDER;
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
if (data && data.disclaimer && footEl) footEl.textContent = data.disclaimer;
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
open(view) {
openWithConfig(view);
},
close,
};
})();
