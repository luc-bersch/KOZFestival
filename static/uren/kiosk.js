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
  // Gemeten rondreistijd naar de server (glijdend gemiddelde). Op trage wifi
  // stond tot een kwart van de tijd een code in beeld die al verlopen was
  // vóórdat een scan de server kon halen (W-FB-06). De code verdwijnt daarom
  // zodra de resterende tijd onder de rondreistijd zakt, en een volgende
  // wordt eerder opgevraagd. Het venster van de server blijft 20 s.
  let rttMs = 0;
  const MIN_SCAN_MARGIN_MS = 500;
  const MAX_SCAN_MARGIN_MS = 6000;
  let expiring = false;

  function scanMargin() {
    return Math.min(MAX_SCAN_MARGIN_MS, Math.max(MIN_SCAN_MARGIN_MS, rttMs));
  }

  function hideExpiring() {
    if (expiring) return;
    expiring = true;
    image.hidden = true;
    unavailable.hidden = false;
    stage.classList.add("is-unavailable");
  }

  function makeUnavailable(message) {
    payload = null;
    deadline = 0;
    lastWindow = null;
    image.removeAttribute("src");
    image.hidden = true;
    unavailable.hidden = false;
    stage.classList.add("is-unavailable");
    countdown.textContent = "—";
    progress.style.transform = "scaleX(0)";
    errorNode.textContent = message || "";
  }

  function showImage() {
    expiring = false;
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
    const startedAt = performance.now();
    try {
      const response = await fetch(`/api/kiosk/${kioskId}/qr/`, {
        headers: {Authorization: `Bearer ${credential}`},
        cache: "no-store",
        signal: AbortSignal.timeout(8000)
      });
      const data = await response.json();
      const measured = performance.now() - startedAt;
      rttMs = rttMs ? rttMs * 0.7 + measured * 0.3 : measured;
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
      // De resterende tijd gold toen de server antwoordde: een halve
      // rondreis geleden.
      deadline = Date.now() + ttlMs - measured / 2;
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
    // Een scan die nu vertrekt, haalt de deadline niet meer: niet tonen.
    if (left <= scanMargin()) hideExpiring();
    // Vroeg genoeg verversen dat er nooit een code in beeld staat die verlopen
    // is voordat een telefoon hem heeft kunnen scherpstellen. De begrenzing in
    // refresh() houdt dit op maximaal één verzoek per seconde.
    if (left <= Math.max(PREFETCH_MARGIN_MS, 2 * rttMs)) {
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

  // --- Pasjes lezen ---------------------------------------------------------
  //
  // Web NFC bestaat alleen in Chrome op Android. Waar het ontbreekt blijft de
  // QR-code gewoon werken; het paneel zegt dan dat dit scherm geen pasjes leest
  // in plaats van stil te blijven.
  //
  // Scannen vraagt een gebruikersgebaar, vandaar de startknop. Die druk je bij
  // het opstellen van het leesstation één keer in; daarna loopt het scannen
  // door zolang de pagina open staat.
  const badgeTapUrl = root.dataset.badgeTapUrl;
  if (badgeTapUrl && credential) {
    const badgeLocationUrl = root.dataset.badgeLocationUrl;
    const panel = document.querySelector("[data-badge-panel]");
    const title = document.querySelector("[data-badge-title]");
    const detail = document.querySelector("[data-badge-detail]");
    const creditList = document.querySelector("[data-badge-credits]");
    const choices = document.querySelector("[data-badge-choices]");
    const choiceButtons = document.querySelector("[data-badge-choice-buttons]");
    const startButton = document.querySelector("[data-badge-start]");
    const hint = document.querySelector("[data-badge-hint]");
    const state = document.querySelector("[data-badge-state]");
    // Acht seconden: lang genoeg om te lezen, kort genoeg om niet te blijven
    // hangen op een scherm waar de volgende persoon al voor staat.
    const CLEAR_AFTER_MS = 8000;
    let clearTimer = null;
    let busy = false;
    let generation = 0;

    function hidePanel() {
      window.clearTimeout(clearTimer);
      panel.hidden = true;
      title.textContent = "";
      detail.textContent = "";
      choices.hidden = true;
      creditList.hidden = true;
      creditList.textContent = "";
      choiceButtons.textContent = "";
    }

    function invalidatePresentation() {
      // Even an unreadable card or a scan while HTTP is busy can belong to a
      // different person. Invalidate callbacks and pending responses *before*
      // parsing the new card or deciding whether another request may be sent.
      generation += 1;
      hidePanel();
      return generation;
    }

    function showPanel(headline, description, {sticky = false} = {}) {
      window.clearTimeout(clearTimer);
      title.textContent = headline;
      detail.textContent = description || "";
      panel.hidden = false;
      if (!sticky) clearTimer = window.setTimeout(hidePanel, CLEAR_AFTER_MS);
    }

    function showResult(payload) {
      const heen = payload.action === "in";
      showPanel(
        `${heen ? "Ingeklokt" : "Uitgeklokt"}, ${payload.name}`,
        heen
          ? `${payload.location} · ${payload.time}`
          : `${payload.duration} · deze periode ${payload.period_total}`
      );
      if (!heen && Array.isArray(payload.credits) && payload.credits.length) {
        payload.credits.forEach(credit => {
          const row = document.createElement("li");
          row.textContent = `${credit.name}: ${credit.balance}`;
          creditList.append(row);
        });
        creditList.hidden = false;
      }
    }

    function askLocation(payload, owner) {
      showPanel(`Hallo ${payload.name}`, "", {sticky: true});
      choices.hidden = false;
      payload.locations.forEach(plek => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "button tonal large";
        button.textContent = plek.name;
        button.addEventListener("click", () => {
          if (owner !== generation || busy) return;
          choices.hidden = true;
          send(badgeLocationUrl, {proof: payload.proof, location: plek.id}, owner);
        });
        choiceButtons.append(button);
      });
      // Blijft de keuze uit, dan verdwijnt het paneel alsnog: de volgende
      // persoon hoort niet tegen andermans naam aan te kijken.
      clearTimer = window.setTimeout(invalidatePresentation, CLEAR_AFTER_MS * 3);
    }

    async function send(url, body, owner) {
      if (owner !== generation) return;
      if (busy) {
        // Niet stilzwijgend laten vallen: bij een rij aan de ingang tikt de
        // volgende persoon vaak al terwijl de vorige nog wordt verwerkt, en
        // die hoort niet voor een dood scherm te staan.
        showPanel("Even wachten", "Het vorige verzoek wordt nog verwerkt. Deze nieuwe scan is niet verstuurd; bied het pasje opnieuw aan zodra de lezer klaar is.");
        return;
      }
      const current = generation;
      hidePanel();
      busy = true;
      try {
        const response = await fetch(url, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${credential}`,
          },
          body: JSON.stringify(body),
          signal: AbortSignal.timeout(8000),
        });
        const payload = await response.json();
        if (current !== generation) return;
        if (!payload.ok) {
          showPanel("Dat lukte niet", payload.error || "Probeer het opnieuw.");
        } else if (payload.needs_location) {
          askLocation(payload, current);
        } else {
          showResult(payload);
        }
      } catch (_) {
        if (current === generation) showPanel("Geen verbinding", "De uitkomst is onzeker. Controleer je klokstatus voordat je opnieuw klokt.");
      } finally {
        busy = false;
        state.textContent = "Pasjeslezer actief.";
      }
    }

    function readParameters(record) {
      // De SUN-URL staat als NDEF-record op de kaart. De chip vult uid, teller
      // en handtekening zelf in bij elke tap.
      if (record.recordType !== "url" && record.recordType !== "absolute-url") {
        return null;
      }
      try {
        const url = new URL(new TextDecoder().decode(record.data));
        const uid = url.searchParams.get("uid");
        const ctr = url.searchParams.get("ctr");
        const cmac = url.searchParams.get("cmac");
        return uid && ctr && cmac ? {uid, ctr, cmac} : null;
      } catch (_) {
        return null;
      }
    }

    if (!("NDEFReader" in window)) {
      startButton.hidden = true;
      state.textContent = "Pasjeslezer niet beschikbaar op dit toestel (alleen Chrome op Android).";
      // Een melding voor wie het scherm instelt, niet voor het publiek.
      window.setTimeout(() => { state.closest(".badge-status")?.setAttribute("hidden", ""); }, 15000);
    } else {
      startButton.addEventListener("click", async () => {
        startButton.disabled = true;
        try {
          const reader = new NDEFReader();
          await reader.scan();
          startButton.hidden = true;
          state.textContent = "Pasjeslezer actief.";
          if (hint) hint.hidden = false;
          reader.addEventListener("readingerror", () => {
            invalidatePresentation();
            showPanel("Kaart niet gelezen", "Houd het pasje even stil tegen het scherm.");
          });
          reader.addEventListener("reading", event => {
            const owner = invalidatePresentation();
            try {
              for (const record of event.message?.records || []) {
                const parameters = readParameters(record);
                if (parameters) {
                  send(badgeTapUrl, parameters, owner);
                  return;
                }
              }
            } catch (_) { /* An invalid NFC record is an unreadable presentation. */ }
            showPanel("Onbekende kaart", "Dit is geen pasje van dit evenement.");
          });
        } catch (_) {
          invalidatePresentation();
          state.textContent = "Geen toegang tot NFC. Sta het toe in de browser.";
        } finally {
          startButton.disabled = false;
        }
      });
    }
  }

})();
