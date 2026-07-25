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

  function makeUnavailable(message) {
    payload = null;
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
    refreshing = true;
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
      errorNode.textContent = "";
    } catch (error) {
      makeUnavailable(error.message);
    } finally {
      refreshing = false;
    }
  }
  function tick() {
    if (payload) {
      const left = Math.max(0, payload.expires * 1000 - Date.now());
      countdown.textContent = Math.ceil(left / 1000);
      progress.style.transform = `scaleX(${Math.min(1, left / 20000)})`;
      if (left <= 0) {
        makeUnavailable("De vorige code is verlopen. Een nieuwe code wordt opgehaald.");
        refresh();
      }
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
