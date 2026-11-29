// Service worker van de KOZ-bezoekersapp. Door bezoekers/views_public.py
// gemaakt; de versie verandert met de bestanden, en dan ruimt hij oude op.
// Alleen GET op het eigen adres; de tellingen (POST) gaan er altijd langs.
"use strict";
const VERSION = "koz-{{ version }}";
const ASSETS = {{ assets|safe }};
const CONTENT = "/api/inhoud.json";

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

async function networkFirst(request, fallbackUrl) {
  const cache = await caches.open(VERSION);
  try {
    const response = await fetch(request);
    if (response.ok) cache.put(fallbackUrl || request, response.clone());
    return response;
  } catch (error) {
    const cached = await cache.match(fallbackUrl || request);
    if (cached) return cached;
    throw error;
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(VERSION);
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok) cache.put(request, response.clone());
  return response;
}

self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.mode === "navigate") {
    event.respondWith(networkFirst(request, "/"));
  } else if (url.pathname === CONTENT) {
    event.respondWith(networkFirst(request, CONTENT));
  } else if (url.pathname.startsWith("/static/") || url.pathname.startsWith("/media/")) {
    // Met een hash in de naam (productie, en alle afbeeldingen) verandert een
    // bestand nooit; zonder hash (lokaal ontwikkelen) eerst het netwerk.
    const hashed = /[.-][0-9a-f]{12,16}\.[a-z0-9]+$/.test(url.pathname);
    event.respondWith(hashed ? cacheFirst(request) : networkFirst(request));
  }
});
