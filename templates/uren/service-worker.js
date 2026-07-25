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

// Alleen inhoudsgehashte statische bestanden worden uit de cache bediend. HTML
// en API-antwoorden bevatten persoonsgegevens en sessieafhankelijke inhoud en
// gaan daarom altijd rechtstreeks naar het netwerk.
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
