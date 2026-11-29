// Service worker van de KOZ-bezoekersapp. Door bezoekers/views_public.py
// gemaakt; de versie verandert met de bestanden, en dan ruimt hij oude op.
// Alleen GET op het eigen adres; de tellingen (POST) gaan er altijd langs.
"use strict";
const VERSION = "koz-{{ version }}";
const ASSETS = {{ assets|safe }};
const CONTENT = "/api/inhoud.json";
// Op een vol festivalnetwerk hangt een verzoek soms lang. Na deze tijd toont de
// app wat zij al heeft; het netwerkantwoord wordt daarna alsnog bewaard.
const PATIENCE = 3500;

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(VERSION).then(cache => cache.addAll(ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(key => key !== VERSION).map(key => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

/** Na een nieuw pakket: foto's die er niet meer in staan gaan weg, en is de
 *  app dicht, dan gaat alles weg. */
async function tidy(response) {
  try {
    const data = await response.clone().json();
    const cache = await caches.open(VERSION);
    if (data.open === false) {
      for (const request of await cache.keys()) {
        const path = new URL(request.url).pathname;
        if (path === CONTENT || path.startsWith("/media/")) await cache.delete(request);
      }
      return;
    }
    const wanted = new Set([data.map && data.map.image, ...(data.acts || []).map(act => act.image)].filter(Boolean));
    for (const request of await cache.keys()) {
      const path = new URL(request.url).pathname;
      if (path.startsWith("/media/") && !wanted.has(path)) await cache.delete(request);
    }
  } catch (error) {
    /* geen geldig pakket: niets opruimen */
  }
}

async function networkFirst(event, key, keep) {
  const cache = await caches.open(VERSION);
  const network = fetch(event.request).then(async response => {
    if (response.ok && keep(response)) {
      await cache.put(key, response.clone());
      if (key === CONTENT) await tidy(response);
    }
    return response;
  });
  event.waitUntil(network.catch(() => null));
  const cached = await cache.match(key);
  if (!cached) return network;
  const slow = new Promise(resolve => setTimeout(() => resolve(cached), PATIENCE));
  return Promise.race([network.catch(() => cached), slow]);
}

async function cacheFirst(request) {
  const cache = await caches.open(VERSION);
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok) cache.put(request, response.clone());
  return response;
}

const isHtml = response => (response.headers.get("Content-Type") || "").startsWith("text/html");

self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.mode === "navigate") {
    // Alleen de app zelf wordt bewaard, als "/". Een foto of het pakket in een
    // los tabblad mag de app niet vervangen.
    if (url.pathname === "/") event.respondWith(networkFirst(event, "/", isHtml));
  } else if (url.pathname === CONTENT) {
    event.respondWith(networkFirst(event, CONTENT, () => true));
  } else if (url.pathname.startsWith("/static/") || url.pathname.startsWith("/media/")) {
    // Met een hash in de naam (productie, en alle afbeeldingen) verandert een
    // bestand nooit; zonder hash (lokaal ontwikkelen) eerst het netwerk.
    const hashed = /[.-][0-9a-f]{12,16}\.[a-z0-9]+$/.test(url.pathname);
    event.respondWith(hashed ? cacheFirst(request) : networkFirst(event, request, () => true));
  }
});
