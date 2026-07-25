(() => {
  const root = document.body;
  const kioskId = root.dataset.kioskId;
  const storageKey = `feestbouwers-kiosk-${kioskId}`;
  const enrollmentNode = document.getElementById("enrollment-credential");
  if (enrollmentNode) {
    localStorage.setItem(storageKey, JSON.parse(enrollmentNode.textContent));
    history.replaceState({}, "", `/kiosk/${kioskId}/`);
  }
  const credential = localStorage.getItem(storageKey);
  const image = document.querySelector(".qr-stage img");
  const stage = document.querySelector(".qr-stage");
  const unavailable = document.querySelector(".qr-unavailable");
  const countdown = document.querySelector("[data-countdown]");
  const progress = document.querySelector(".qr-progress span");
  const errorNode = document.querySelector(".kiosk-error");
  let payload = null;
  let lastWindow = null;
  let refreshing = false;
  // De deadline wordt uit de resterende tijd van de server plus de lokale klok
  // afgeleid. Een tablet met een afwijkende klok zou bij een absolute
  // vervaltijd elke code direct als verlopen zien en in een verversstorm
  // belanden die de snelheidsbegrenzing van de server raakt.
  let deadline = 0;
  let windowMs = 20000;
  let nextRefreshAllowedAt = 0;
  const MIN_REFRESH_INTERVAL_MS = 1000;
  // Onder deze resterende tijd wordt alvast een volgende code opgehaald.
  const PREFETCH_MARGIN_MS = 4000;

  function makeUnavailable(message) {
    payload = null;
    deadline = 0;
    image.removeAttribute("src");
    image.hidden = true;
    unavailable.hidden = false;
    stage.classList.add("is-unavailable");
    countdown.textContent = "—";
    progress.style.transform = "scaleX(0)";
    errorNode.textContent = message || "";
  }

  function showImage() {
    image.hidden = false;
    unavailable.hidden = true;
    stage.classList.remove("is-unavailable");
  }

  image.addEventListener("load", showImage);
  image.addEventListener("error", () => {
    makeUnavailable("De actuele code kon niet worden geladen. We proberen het opnieuw.");
  });

  async function refresh() {
    if (refreshing) return;
    if (!credential) {
      makeUnavailable("Dit QR-scherm is niet gekoppeld. Open de eenmalige koppellink.");
      return;
    }
    if (!navigator.onLine) {
      makeUnavailable("Geen netwerkverbinding. Zodra het netwerk terug is verschijnt automatisch een nieuwe code.");
      return;
    }
    if (Date.now() < nextRefreshAllowedAt) return;
    refreshing = true;
    nextRefreshAllowedAt = Date.now() + MIN_REFRESH_INTERVAL_MS;
    try {
      const response = await fetch(`/api/kiosk/${kioskId}/qr/`, {
        headers: {Authorization: `Bearer ${credential}`},
        cache: "no-store"
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "QR-scherm niet beschikbaar.");
      if (data.window !== lastWindow) {
        image.hidden = true;
        unavailable.hidden = false;
        stage.classList.add("is-unavailable");
        image.src = data.image_url;
        lastWindow = data.window;
      }
      payload = data;
      windowMs = Math.max(1000, Number(data.window_seconds || 20) * 1000);
      const ttlMs = Number.isFinite(Number(data.ttl))
        ? Math.max(0, Number(data.ttl) * 1000)
        : windowMs;
      deadline = Date.now() + ttlMs;
      errorNode.textContent = "";
    } catch (error) {
      makeUnavailable(error.message);
    } finally {
      refreshing = false;
    }
  }
  function tick() {
    if (!payload) return;
    const left = Math.max(0, deadline - Date.now());
    countdown.textContent = Math.ceil(left / 1000);
    progress.style.transform = `scaleX(${Math.min(1, left / windowMs)})`;
    // Vroeg genoeg verversen dat er nooit een code in beeld staat die verlopen
    // is voordat een telefoon hem heeft kunnen scherpstellen. De begrenzing in
    // refresh() houdt dit op maximaal één verzoek per seconde.
    if (left <= PREFETCH_MARGIN_MS) {
      refresh();
    }
  }
  window.addEventListener("offline", () => makeUnavailable(
    "Geen netwerkverbinding. Zodra het netwerk terug is verschijnt automatisch een nieuwe code."
  ));
  window.addEventListener("online", refresh);
  window.addEventListener("pageshow", refresh);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  });
  refresh();
  setInterval(tick, 100);
  setInterval(refresh, 3000);
})();
