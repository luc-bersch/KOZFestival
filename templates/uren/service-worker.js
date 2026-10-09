// Deze service worker wordt als Django-template gerenderd. De schil-URL's komen
// daardoor uit dezelfde staticfiles-manifest als de pagina's zelf, inclusief de
// inhoudshash. Een hardgecodeerde lijst zou de onhashte namen cachen, die geen
// enkele pagina opvraagt, waardoor de cache nooit wordt geraakt.
// De drie waarden hieronder zijn door de view met json.dumps geserialiseerd en
// bevatten uitsluitend server-bepaalde staticfiles-paden. HTML-escaping zou hun
// aanhalingstekens stukmaken, vandaar |safe.
const CACHE = {{ shell_version|safe }};
const SHELL = {{ shell_urls|safe }};
const STATIC_PREFIX = {{ static_prefix|safe }};

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE)
      .then(cache => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(key => key !== CACHE).map(key => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

const OFFLINE_URL = "/offline/";

// Alleen inhoudsgehashte statische bestanden worden uit de cache bediend. HTML
// en API-antwoorden bevatten persoonsgegevens en sessieafhankelijke inhoud en
// gaan daarom altijd rechtstreeks naar het netwerk. Mislukt een paginaverzoek
// (geen verbinding), dan volgt de vaste offlinepagina zonder persoonsgegevens
// in plaats van een kale browserfout (UI-FB-15).
self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET") return;
  let url;
  try {
    url = new URL(request.url);
  } catch (_) {
    return;
  }
  if (url.origin !== self.location.origin) return;
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(() =>
        caches.match(OFFLINE_URL).then(page => page || Response.error())
      )
    );
    return;
  }
  const cacheable = url.pathname.startsWith(STATIC_PREFIX)
    || url.pathname === "/manifest.webmanifest";
  if (!cacheable) return;

  event.respondWith(
    caches.match(request).then(cached => {
      if (cached) return cached;
      return fetch(request).then(response => {
        if (response.ok && response.type === "basic") {
          const copy = response.clone();
          caches.open(CACHE).then(cache => cache.put(request, copy)).catch(() => {});
        }
        return response;
      });
    })
  );
});

// Web push. De berichten die de server stuurt bevatten bewust geen inhoud: zij
// wekken alleen deze worker, die de tekst daarna zelf ophaalt via een gewoon
// ingelogd verzoek. Zo passeert er geen persoonsgegeven de pushdienst.
self.addEventListener("push", event => {
  event.waitUntil(
    fetch("/api/meldingen/", {credentials: "include", cache: "no-store"})
      .then(response => (response.ok ? response.json() : null))
      .then(data => {
        if (!data || !data.notifications || !data.notifications.length) return;
        const [first] = data.notifications;
        const more = data.notifications.length - 1;
        return self.registration.showNotification(first.title, {
          body: more > 0 ? `${first.body} (+${more} meer)` : first.body,
          icon: "/static/uren/icon-192.png",
          badge: "/static/uren/icon-192.png",
          tag: "feestbouwers-melding",
          renotify: true,
          data: {url: first.url},
        });
      })
      .catch(() => {})
  );
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(
    self.clients.matchAll({type: "window", includeUncontrolled: true}).then(clients => {
      for (const client of clients) {
        if (client.url.includes(target) && "focus" in client) return client.focus();
      }
      return self.clients.openWindow(target);
    })
  );
});
