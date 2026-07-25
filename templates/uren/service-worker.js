const CACHE = "platform-shell-v12";
const SHELL = [
  "/static/uren/app.css",
  "/static/uren/app.js",
  "/static/uren/qr-camera.js",
  "/static/uren/qr-scanner.umd.min.js",
  "/static/uren/qr-scanner-worker.min.js",
  "/static/uren/icon.svg",
  "/static/uren/icon-192.png",
  "/static/uren/icon-512.png",
  "/static/uren/icon-maskable-512.png",
  "/static/uren/apple-touch-icon.png",
  "/manifest.webmanifest"
];
self.addEventListener("install", event => event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL))));
self.addEventListener("activate", event => event.waitUntil(
  caches.keys().then(keys => Promise.all(keys.filter(key => key !== CACHE).map(key => caches.delete(key))))
));
self.addEventListener("fetch", event => {
  if (event.request.method !== "GET") return;
  event.respondWith(fetch(event.request).catch(() => caches.match(event.request)));
});
