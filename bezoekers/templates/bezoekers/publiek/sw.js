// Service worker van de KOZ-bezoekersapp. Door bezoekers/views_public.py
// gemaakt; de versie verandert met de bestanden, en dan ruimt hij oude op.
// Alleen GET op het eigen adres; de tellingen (POST) gaan er altijd langs.
"use strict";
const VERSION = "koz-{{ version }}";
const ASSETS = {{ assets|safe }};
const CONTENT = "/api/inhoud.json";
const ICON = "{{ icon }}";
// Gedeeld met push.js: dagen, favorieten en wat al getoond is.
const STATE_CACHE = "koz-state";
const STATE_URL = "/__koz_state";
// Kaart, foto's en de stem van de robot: een eigen cache die een nieuwe versie
// van de app overleeft, anders was na elke uitrol de kaart offline weg.
const MEDIA_CACHE = "koz-media";
const isMedia = path => path.startsWith("/media/") || path.startsWith("/static/bezoekers/stem/");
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
      .then(keys => Promise.all(keys.filter(key => key !== VERSION && key !== STATE_CACHE && key !== MEDIA_CACHE).map(key => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

/** Na een nieuw pakket: foto's die er niet meer in staan gaan weg, en is de
 *  app dicht, dan gaat alles weg. */
async function tidy(response) {
  try {
    const data = await response.clone().json();
    const cache = await caches.open(MEDIA_CACHE);
    if (data.open === false) {
      await (await caches.open(VERSION)).delete(CONTENT);
      for (const request of await cache.keys()) {
        if (new URL(request.url).pathname.startsWith("/media/")) await cache.delete(request);
      }
      return;
    }
    // Alles wat het pakket noemt blijft: kaart, foto's van acts, logo's van
    // partners en de foto na afloop.
    const wanted = new Set();
    const collect = value => {
      if (typeof value === "string") {
        if (value.startsWith("/media/")) wanted.add(value);
      } else if (Array.isArray(value)) {
        value.forEach(collect);
      } else if (value && typeof value === "object") {
        Object.values(value).forEach(collect);
      }
    };
    collect(data);
    for (const request of await cache.keys()) {
      const path = new URL(request.url).pathname;
      if (path.startsWith("/media/") && !wanted.has(path)) await cache.delete(request);
    }
  } catch (error) {
    /* geen geldig pakket: niets opruimen */
  }
}

/** Het netwerk was te laat en de app kreeg het bewaarde pakket. Is het nieuwe
 *  anders (een noodmelding, een wijziging), dan hoort de app dat meteen en
 *  wacht zij niet tot de volgende ronde. */
async function announce(served, fresh) {
  try {
    if ((await served.text()) === (await fresh.clone().text())) return;
    const windows = await self.clients.matchAll({ type: "window" });
    windows.forEach(client => client.postMessage({ type: "koz-inhoud" }));
  } catch (error) {
    /* de app haalt het bij de volgende ronde zelf op */
  }
}

async function networkFirst(event, key, keep) {
  const cache = await caches.open(VERSION);
  let served = null;
  const network = fetch(event.request).then(async response => {
    if (response.ok && keep(response)) {
      await cache.put(key, response.clone());
      if (key === CONTENT) {
        await tidy(response);
        if (served) await announce(served, response);
      }
    }
    return response;
  });
  event.waitUntil(network.catch(() => null));
  const cached = await cache.match(key);
  if (!cached) return network;
  const slow = new Promise(resolve => setTimeout(() => {
    if (key === CONTENT) served = cached.clone();
    resolve(cached);
  }, PATIENCE));
  return Promise.race([network.catch(() => cached), slow]);
}

async function cacheFirst(request, name = VERSION) {
  const cache = await caches.open(name);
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
    if (hashed) event.respondWith(cacheFirst(request, isMedia(url.pathname) ? MEDIA_CACHE : VERSION));
    else event.respondWith(networkFirst(event, request, () => true));
  }
});


// --- Pushmeldingen (bezoekers/push.py) -------------------------------------------
// De push zelf is leeg. Haal op wat er is en laat zien wat bij deze telefoon hoort.

async function readState() {
  try {
    const hit = await (await caches.open(STATE_CACHE)).match(STATE_URL);
    return hit ? await hit.json() : {};
  } catch (error) {
    return {};
  }
}

async function writeState(state) {
  const cache = await caches.open(STATE_CACHE);
  await cache.put(STATE_URL, new Response(JSON.stringify(state), { headers: { "Content-Type": "application/json" } }));
}

async function showNews() {
  const state = await readState();
  const days = state.days || [];
  const acts = state.acts || [];
  const shown = state.shown || [];
  const reminded = state.reminded || [];
  const items = [];
  try {
    const feed = await (await fetch("/api/meldingen.json", { cache: "no-store" })).json();
    for (const message of feed.messages || []) {
      if (shown.includes(message.id)) continue;
      if (message.day && days.length && !days.includes(message.day)) continue;
      shown.push(message.id);
      const url = Number.isInteger(message.feedback) ? "/#/feedback/" + message.feedback : message.survey === true ? "/#/bedankt" : "/#/nu";
      items.push({ tag: "m" + message.id, title: message.title, body: message.body, url });
    }
    for (const act of feed.soon || []) {
      if (!acts.includes(act.id) || reminded.includes(act.id)) continue;
      reminded.push(act.id);
      items.push({ tag: "a" + act.id, title: act.name + " begint zo", body: "Om " + act.start_label + ". Tik voor de plek op de kaart.", url: "/#/act/" + act.id });
    }
  } catch (error) {
    /* geen netwerk: hieronder een algemene melding */
  }
  // Een push moet altijd iets laten zien (userVisibleOnly).
  if (!items.length) items.push({ tag: "koz", title: "KOZ Festival", body: "Er is nieuws in de app.", url: "/" });
  await writeState({ ...state, shown: shown.slice(-100), reminded: reminded.slice(-200) });
  await Promise.all(items.map(item => self.registration.showNotification(item.title, {
    body: item.body, tag: item.tag, icon: ICON, badge: ICON, data: { url: item.url },
  })));
}

self.addEventListener("push", event => event.waitUntil(showNews()));

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const url = new URL((event.notification.data && event.notification.data.url) || "/", self.location.origin);
  if (url.origin !== self.location.origin) return;
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of windows) {
      if (new URL(client.url).origin === self.location.origin) {
        await client.focus();
        try {
          return await client.navigate(url.href);
        } catch (error) {
          // Een venster dat deze worker (nog) niet bedient: een nieuw venster.
          return self.clients.openWindow(url.href);
        }
      }
    }
    return self.clients.openWindow(url.href);
  })());
});
