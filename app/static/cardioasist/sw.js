"use strict";

const SHELL_CACHE = "cardioasist-shell-v1";
const API_CACHE = "cardioasist-api-v1";
const MAX_API_ENTRIES = 30;

const SHELL_ASSETS = [
  "/cardioasist/",
  "/cardioasist/styles.css",
  "/cardioasist/app.js",
  "/cardioasist/manifest.webmanifest",
  "/cardioasist/icon.svg",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((k) => k !== SHELL_CACHE && k !== API_CACHE)
            .map((k) => caches.delete(k))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "CLEAR_API_CACHE") {
    event.waitUntil(caches.delete(API_CACHE));
  }
});

async function trimCache(cacheName, maxItems) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  if (keys.length > maxItems) {
    const excess = keys.slice(0, keys.length - maxItems);
    await Promise.all(excess.map((req) => cache.delete(req)));
  }
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith("/v1/medicamentos/")) {
    event.respondWith(
      fetch(req)
        .then(async (resp) => {
          if (resp.ok) {
            const clone = resp.clone();
            const cache = await caches.open(API_CACHE);
            await cache.put(req, clone);
            trimCache(API_CACHE, MAX_API_ENTRIES);
          }
          return resp;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  if (url.pathname.startsWith("/cardioasist/")) {
    event.respondWith(
      caches.match(req).then((cached) => cached || fetch(req))
    );
  }
});
