(() => {
"use strict";
if (window.__caAssistFab) return;
window.__caAssistFab = true;
const ASSIST_BASE = "/cardioasist/assist/";
const ASSIST_VER = "13";
let loading = null;
let hiddenFocus = false;
let hiddenKeyboard = false;
let hiddenModal = false;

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
function openAssist() {
ensureWidget().then(() => {
if (window.CardioAsistAssistWidget) window.CardioAsistAssistWidget.open();
}).catch(() => {});
}

function makeFab() {
if (document.getElementById("ca-assist-fab")) return null;
const btn = document.createElement("button");
btn.id = "ca-assist-fab";
btn.type = "button";
btn.className = "ca-fab" + ((location.pathname || "").indexOf("/pricing") === 0 ? " ca-fab-public" : "");
btn.setAttribute("aria-label", "Abrir asistente de CardioAsist");
btn.textContent = "IA";
btn.addEventListener("click", openAssist);
document.body.appendChild(btn);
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
hiddenModal = true;
syncVisibility();
});
document.addEventListener("ca-assist-close", () => {
hiddenModal = false;
syncVisibility();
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
