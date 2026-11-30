/* KOZ Festival – pushmeldingen in de bezoekersapp (bezoekers/push.py).
 *
 * De telefoon meldt zich aan met zijn pushadres, de gekozen dagen en de
 * favoriete acts. Een push zelf is leeg: de service worker haalt daarna
 * /api/meldingen.json op en kiest wat hij laat zien. Daarvoor bewaart deze code
 * de dagen, favorieten en wat al getoond is in een cache die de service worker
 * ook kan lezen ("koz-state").
 */
(() => {
  "use strict";

  const KEY = document.body.dataset.pushKey || "";
  const STATE_CACHE = "koz-state";
  const STATE_URL = "/__koz_state";

  function fromB64(value) {
    const padded = value.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (value.length % 4)) % 4);
    return Uint8Array.from(atob(padded), c => c.charCodeAt(0));
  }

  async function readState() {
    try {
      const cache = await caches.open(STATE_CACHE);
      const hit = await cache.match(STATE_URL);
      return hit ? await hit.json() : {};
    } catch (error) {
      return {};
    }
  }

  async function writeState(patch) {
    const state = { ...(await readState()), ...patch };
    const cache = await caches.open(STATE_CACHE);
    await cache.put(STATE_URL, new Response(JSON.stringify(state), { headers: { "Content-Type": "application/json" } }));
    return state;
  }

  const standalone = () => window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  const ios = () => /iphone|ipad|ipod/i.test(navigator.userAgent);

  function supported() {
    return Boolean(KEY && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window);
  }

  async function subscription() {
    if (!supported()) return null;
    const registration = await navigator.serviceWorker.ready;
    return registration.pushManager.getSubscription();
  }

  async function post(url, body) {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      credentials: "omit",
    });
    if (!response.ok) throw new Error(`push ${response.status}`);
  }

  /** "aan", "uit", "geblokkeerd", "beginscherm" (iOS: eerst installeren) of "niet". */
  async function status() {
    if (!supported()) return ios() && !standalone() ? "beginscherm" : "niet";
    if (Notification.permission === "denied") return "geblokkeerd";
    return (await subscription()) ? "aan" : "uit";
  }

  async function enable(days, acts) {
    if ((await Notification.requestPermission()) !== "granted") return status();
    const registration = await navigator.serviceWorker.ready;
    const sub =
      (await registration.pushManager.getSubscription()) ||
      (await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: fromB64(KEY) }));
    await writeState({ days, acts });
    await post("/api/push", { endpoint: sub.endpoint, days, acts });
    return "aan";
  }

  async function disable() {
    const sub = await subscription();
    if (sub) {
      const endpoint = sub.endpoint;
      await sub.unsubscribe();
      await post("/api/push/stop", { endpoint }).catch(() => {});
    }
    return "uit";
  }

  let pending = null;
  /** Na een nieuwe favoriet of andere dagen: bijwerken, hooguit één keer per paar seconden. */
  function sync(days, acts) {
    writeState({ days, acts }).catch(() => {});
    clearTimeout(pending);
    pending = setTimeout(async () => {
      const sub = await subscription().catch(() => null);
      if (sub) post("/api/push", { endpoint: sub.endpoint, days, acts }).catch(() => {});
    }, 2500);
  }

  window.KOZPush = { supported, status, enable, disable, sync };
})();
