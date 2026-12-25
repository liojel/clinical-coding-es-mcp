(() => {
"use strict";
if (window.__caAssistFab) return;
window.__caAssistFab = true;
const ASSIST_BASE = "/cardioasist/assist/";
const ASSIST_VER = "14";
const CONFIG_URL = "/v1/cardioasist/assist/config";
const WA_URL = "https://wa.me/584124987913";
const WA_PHONE = "+58 412 498 7913";
const SVG_NS = "http://www.w3.org/2000/svg";
let loading = null;
let config = null;
let configPromise = null;
let popover = null;
let fabBtn = null;
let popoverOpen = false;
let hiddenFocus = false;
let hiddenKeyboard = false;
let hiddenModal = false;

const ITEM_META = {
assistant: { title: "Asistente IA", subtitle: "Guía de uso y codificación 24/7", accent: "violet", icon: "assistant", rank: 0 },
demo: { title: "Probar Modo QA / Demo", subtitle: "Entorno de prueba sin PHI", accent: "cyan", icon: "demo", rank: 1 },
pricing: { title: "Planes y Activación", subtitle: "Suscripción y API", accent: "cyan", icon: "pricing", rank: 1 },
guide: { title: "Guía Rápida & FAQ", accent: "neutral", icon: "guide", rank: 2 },
report: { title: "Reportar incidencia / Sugerencia", accent: "emerald", icon: "report", rank: 3 },
whatsapp: { title: "WhatsApp Soporte", subtitle: WA_PHONE, accent: "whatsapp", icon: "whatsapp", rank: 4 },
};

const ICON_PATHS = {
assistant: [
["rect", { x: "4", y: "8", width: "16", height: "11", rx: "3" }],
["path", { d: "M12 4v4" }],
["circle", { cx: "9", cy: "13", r: "1" }],
["circle", { cx: "15", cy: "13", r: "1" }],
["path", { d: "M9 16h6" }],
],
demo: [
["path", { d: "M9 3h6" }],
["path", { d: "M10 3v6.5L5.5 17a3 3 0 0 0 2.6 4.5h7.8A3 3 0 0 0 18.5 17L14 9.5V3" }],
["path", { d: "M7.5 15h9" }],
],
pricing: [
["rect", { x: "3", y: "5", width: "18", height: "14", rx: "3" }],
["path", { d: "M3 10h18" }],
["path", { d: "M7 15h4" }],
],
guide: [
["circle", { cx: "12", cy: "12", r: "9" }],
["path", { d: "M9.6 9.2a2.5 2.5 0 1 1 3.7 2.1c-.8.5-1.3 1-1.3 2" }],
["circle", { cx: "12", cy: "17", r: "0.6" }],
],
report: [
["path", { d: "M21 12a8.5 8.5 0 0 1-12.3 7.6L4 21l1.4-4.6A8.5 8.5 0 1 1 21 12Z" }],
["path", { d: "M12 8v4" }],
["circle", { cx: "12", cy: "15.5", r: "0.6" }],
],
whatsapp: [
["path", { d: "M20.5 11.8a8.5 8.5 0 0 1-12.4 7.5L3.5 20.5l1.2-4.5A8.5 8.5 0 1 1 20.5 11.8Z" }],
["path", { d: "M9.2 8.6c.2-.4.5-.4.8-.4h.5c.2 0 .4.1.5.5l.6 1.5c.1.3 0 .5-.2.7l-.5.5c.7 1.2 1.6 2 2.8 2.6l.5-.6c.2-.2.4-.3.7-.2l1.5.6c.4.1.5.3.5.5v.5c0 .3 0 .6-.4.8-.5.3-1.2.4-2 .3-2.8-.4-5.2-2.8-5.7-5.6-.1-.7 0-1.3.2-1.7Z" }],
],
};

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
pwa_version: "cardioasist-shell-v14",
};
}

function loadConfig() {
if (config) return Promise.resolve(config);
if (configPromise) return configPromise;
configPromise = fetch(CONFIG_URL, {
credentials: "same-origin",
headers: { Accept: "application/json" },
}).then((r) => (r.ok ? r.json() : fallbackConfig())).catch(() => fallbackConfig()).then((data) => {
config = data || fallbackConfig();
return config;
});
return configPromise;
}

function loadCss(href) {
if (document.querySelector('link[data-ca-assist-css="' + href + '"]')) return;
const link = document.createElement("link");
link.rel = "stylesheet";
link.href = href;
link.setAttribute("data-ca-assist-css", href);
document.head.appendChild(link);
}
function loadScript(src) {
return new Promise((resolve, reject) => {
const s = document.createElement("script");
s.src = src;
s.async = true;
s.onload = () => resolve();
s.onerror = () => reject(new Error("script_load_error"));
document.head.appendChild(s);
});
}
function ensureWidget() {
if (window.CardioAsistAssistWidget) return Promise.resolve();
if (loading) return loading;
loading = Promise.all([
loadCss(ASSIST_BASE + "widget.css?v=" + ASSIST_VER),
loadScript(ASSIST_BASE + "widget.js?v=" + ASSIST_VER),
]).then(() => {
if (!window.CardioAsistAssistWidget) throw new Error("widget_unavailable");
}).catch((err) => {
loading = null;
throw err;
});
return loading;
}
function openWidget(view) {
ensureWidget().then(() => {
if (window.CardioAsistAssistWidget) window.CardioAsistAssistWidget.open(view);
}).catch(() => {});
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
const base = (cfg.whatsapp && cfg.whatsapp.url) || WA_URL;
return base + "?text=" + encodeURIComponent(meta);
}

function makeIcon(kind) {
const svg = document.createElementNS(SVG_NS, "svg");
svg.setAttribute("viewBox", "0 0 24 24");
svg.setAttribute("fill", "none");
svg.setAttribute("stroke", "currentColor");
svg.setAttribute("stroke-width", "1.8");
svg.setAttribute("stroke-linecap", "round");
svg.setAttribute("stroke-linejoin", "round");
svg.setAttribute("aria-hidden", "true");
(ICON_PATHS[kind] || ICON_PATHS.assistant).forEach(([tag, attrs]) => {
const node = document.createElementNS(SVG_NS, tag);
Object.keys(attrs).forEach((key) => node.setAttribute(key, attrs[key]));
svg.appendChild(node);
});
return svg;
}

function rankOf(item) {
const meta = ITEM_META[item.id];
return meta ? meta.rank : 5;
}

function buildItem(item, cfg) {
const meta = ITEM_META[item.id] || {};
const accent = meta.accent || "neutral";
const iconKind = meta.icon || "assistant";
const isLink = item.action === "link";
let node;
if (isLink) {
node = el("a", "ca-pop-item ca-pop-" + accent);
node.href = item.url || "/pricing";
node.addEventListener("click", closePopover);
} else {
node = el("button", "ca-pop-item ca-pop-" + accent);
node.type = "button";
node.addEventListener("click", () => handleItem(item));
}
node.setAttribute("role", "menuitem");
const icoWrap = el("span", "ca-pop-ico");
icoWrap.appendChild(makeIcon(iconKind));
const txt = el("span", "ca-pop-txt");
txt.appendChild(el("strong", "ca-pop-title", meta.title || item.label));
const subtitle = item.id === "whatsapp"
? ((cfg.whatsapp && cfg.whatsapp.display) || meta.subtitle || WA_PHONE)
: (item.subtitle || meta.subtitle || "");
if (subtitle) txt.appendChild(el("span", "ca-pop-sub", subtitle));
node.append(icoWrap, txt);
return node;
}

function renderPopover() {
if (!popover) return;
const cfg = config || fallbackConfig();
const items = (cfg.menu || []).slice().sort((a, b) => rankOf(a) - rankOf(b));
popover.replaceChildren();
items.forEach((item) => popover.appendChild(buildItem(item, cfg)));
}

function handleItem(item) {
if (item.action === "chat") {
closePopover();
openWidget("chat");
return;
}
if (item.action === "guide") {
closePopover();
openWidget("guide");
return;
}
if (item.action === "demo") {
closePopover();
openWidget("demo");
return;
}
if (item.action === "report") {
const url = reportUrl();
closePopover();
openExternal(url);
return;
}
if (item.action === "whatsapp") {
const url = item.url || (config && config.whatsapp && config.whatsapp.url) || WA_URL;
closePopover();
openExternal(url);
}
}

function closePopover() {
if (!popover || !popoverOpen) return;
popoverOpen = false;
popover.classList.remove("ca-fab-popover-open");
popover.setAttribute("aria-hidden", "true");
if (fabBtn) {
fabBtn.classList.remove("ca-fab-active");
fabBtn.textContent = "IA";
fabBtn.setAttribute("aria-expanded", "false");
fabBtn.setAttribute("aria-label", "Abrir asistente de CardioAsist");
}
}

function togglePopover() {
if (!popover) return;
if (popoverOpen) {
closePopover();
return;
}
popoverOpen = true;
popover.classList.add("ca-fab-popover-open");
popover.setAttribute("aria-hidden", "false");
if (fabBtn) {
fabBtn.classList.add("ca-fab-active");
fabBtn.textContent = "✕";
fabBtn.setAttribute("aria-expanded", "true");
fabBtn.setAttribute("aria-label", "Cerrar menú del asistente");
}
renderPopover();
loadConfig().then(() => {
if (popoverOpen) renderPopover();
});
}

function makeFab() {
if (document.getElementById("ca-assist-fab")) return null;
const isPublic = (location.pathname || "").indexOf("/pricing") === 0;
const wrap = el("div", "ca-fab-wrap" + (isPublic ? " ca-fab-public" : ""));
wrap.id = "ca-assist-fab-wrap";
popover = el("div", "ca-fab-popover");
popover.id = "ca-assist-popover";
popover.setAttribute("role", "menu");
popover.setAttribute("aria-label", "Menú del asistente CardioAsist");
popover.setAttribute("aria-hidden", "true");
const btn = el("button", "ca-fab" + (isPublic ? " ca-fab-public" : ""));
btn.id = "ca-assist-fab";
btn.type = "button";
btn.setAttribute("aria-label", "Abrir asistente de CardioAsist");
btn.setAttribute("aria-expanded", "false");
btn.setAttribute("aria-controls", "ca-assist-popover");
btn.textContent = "IA";
btn.addEventListener("click", (ev) => {
ev.stopPropagation();
togglePopover();
});
wrap.append(popover, btn);
document.body.appendChild(wrap);
fabBtn = btn;
return btn;
}

function syncVisibility() {
const btn = document.getElementById("ca-assist-fab");
if (!btn) return;
let hidden = hiddenFocus || hiddenKeyboard || hiddenModal;
const editor = document.getElementById("case-editor-pane");
if (editor && !editor.hidden && window.innerWidth <= 700) hidden = true;
btn.classList.toggle("ca-fab-hidden", hidden);
btn.setAttribute("aria-hidden", hidden ? "true" : "false");
btn.tabIndex = hidden ? -1 : 0;
if (hidden) closePopover();
}

let baseHeight = window.innerHeight;
function onViewport() {
const vh = window.visualViewport ? window.visualViewport.height : window.innerHeight;
const keyboard = window.innerHeight - vh > 140 || (baseHeight > 0 && vh < baseHeight * 0.78);
hiddenKeyboard = keyboard;
syncVisibility();
}

function init() {
loadCss(ASSIST_BASE + "fab.css?v=" + ASSIST_VER);
if (!makeFab()) return;
document.addEventListener("focusin", (ev) => {
const t = ev.target;
hiddenFocus = Boolean(t && t.closest && t.closest("#case-form"));
syncVisibility();
});
document.addEventListener("focusout", () => {
window.setTimeout(() => {
const a = document.activeElement;
hiddenFocus = Boolean(a && a.closest && a.closest("#case-form"));
syncVisibility();
}, 80);
});
document.addEventListener("ca-assist-open", () => {
closePopover();
hiddenModal = true;
syncVisibility();
});
document.addEventListener("ca-assist-close", () => {
hiddenModal = false;
syncVisibility();
});
document.addEventListener("keydown", (ev) => {
if (ev.key === "Escape" && popoverOpen) closePopover();
});
document.addEventListener("click", (ev) => {
if (!popoverOpen) return;
const wrap = document.getElementById("ca-assist-fab-wrap");
if (wrap && !wrap.contains(ev.target)) closePopover();
});
if (window.visualViewport) window.visualViewport.addEventListener("resize", onViewport);
window.addEventListener("resize", () => {
if (window.innerWidth !== baseHeight) baseHeight = window.innerHeight;
onViewport();
});
const editor = document.getElementById("case-editor-pane");
if (editor && window.MutationObserver) {
new MutationObserver(syncVisibility).observe(editor, { attributes: true, attributeFilter: ["hidden"] });
}
syncVisibility();
}

if (document.readyState === "loading") {
document.addEventListener("DOMContentLoaded", init);
} else {
init();
}
})();
