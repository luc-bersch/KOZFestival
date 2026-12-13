// C12: foto's en filmpjes van de opbouw uploaden. Per bestand: de server
// geeft een ondertekend formulier, de browser stuurt het bestand rechtstreeks
// naar de opslag, daarna meldt de browser het af met een klein voorbeeld.
//
// Foto's worden eerst op de telefoon opnieuw opgeslagen (hoogstens 4096 px):
// dan gaan de locatie en andere EXIF-gegevens er niet mee naar de crew. Lukt
// dat niet (heic buiten Safari), dan gaat het origineel.
(() => {
  document.querySelectorAll("img[data-photo-fallback]").forEach(img => {
    img.addEventListener("error", () => img.classList.add("photo-missing"), { once: true });
  });

  const form = document.querySelector("[data-photo-upload]");
  if (!form) return;
  const input = form.querySelector("input[type=file]");
  const list = form.querySelector("[data-upload-list]");
  const feedback = form.querySelector(".inline-feedback");
  const button = form.querySelector("button[type=submit]");
  const csrf = form.querySelector("input[name=csrfmiddlewaretoken]").value;
  const byExtension = { heic: "image/heic", heif: "image/heif", mov: "video/quicktime", mp4: "video/mp4", jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp", webm: "video/webm" };
  const STALL_MS = 60000;
  const STEP_MS = 5000;
  // 4096 px vraagt 64 MB per canvas; iOS levert dan soms een zwart vlak.
  const EDGE = 3072;
  const LIMITS = { video: 300 * 1024 * 1024 };
  let busy = false;
  let lock = null;
  let pending = [];

  const typeOf = file => file.type || byExtension[(file.name.split(".").pop() || "").toLowerCase()] || "";
  // Een stap die niet binnen de tijd klaar is, levert niets op in plaats van
  // de upload eeuwig te laten wachten (iOS en grote filmpjes).
  const inTime = (promise, ms = STEP_MS) => Promise.race([promise, new Promise(resolve => setTimeout(() => resolve(null), ms))]);
  const toBlob = (canvas, quality) => new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", quality));

  function draw(source, width, height, edge) {
    const scale = Math.min(1, edge / Math.max(width, height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    const context = canvas.getContext("2d");
    if (!context) throw new Error("canvas");
    context.drawImage(source, 0, 0, canvas.width, canvas.height);
    return canvas;
  }

  // Canvas naar JPEG en het geheugen meteen weer vrij.
  async function encode(source, width, height, edge, quality) {
    const canvas = draw(source, width, height, edge);
    try { return await inTime(toBlob(canvas, quality)); } finally { canvas.width = 0; canvas.height = 0; }
  }

  function bitmapOf(file) {
    const work = createImageBitmap(file, { imageOrientation: "from-image" }).catch(() => null);
    return inTime(work).then(bitmap => {
      // Te laat klaar: dan toch opruimen.
      if (!bitmap) work.then(late => late && late.close());
      return bitmap;
    });
  }

  async function videoFrame(file) {
    const url = URL.createObjectURL(file);
    try {
      const video = document.createElement("video");
      video.muted = true;
      video.playsInline = true;
      video.preload = "auto";
      video.src = url;
      video.load();
      const ready = await inTime(new Promise((resolve, reject) => {
        video.addEventListener("loadedmetadata", () => resolve(true), { once: true });
        video.addEventListener("error", reject, { once: true });
      }).catch(() => null));
      if (!ready) return null;
      const seeked = new Promise(resolve => video.addEventListener("seeked", () => resolve(true), { once: true }));
      video.currentTime = Math.min(1, (video.duration || 2) / 2) || 0.1;
      if (!(await inTime(seeked))) return null;
      return await encode(video, video.videoWidth, video.videoHeight, 480, 0.8);
    } catch (_) {
      return null;
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  // Geeft { file, type, thumbnail } terug: de foto zonder EXIF en een voorbeeld.
  async function prepare(original) {
    const type = typeOf(original);
    if (type.startsWith("video/")) {
      return { file: original, type, thumbnail: await inTime(videoFrame(original), STEP_MS * 2) };
    }
    const bitmap = await bitmapOf(original);
    if (!bitmap) return { file: original, type, thumbnail: null };
    let thumbnail = null;
    try {
      thumbnail = await encode(bitmap, bitmap.width, bitmap.height, 480, 0.8);
      const clean = await encode(bitmap, bitmap.width, bitmap.height, EDGE, 0.9);
      // Een (bijna) leeg resultaat is een mislukte tekening: dan het origineel.
      if (!clean || clean.size < 2048) return { file: original, type, thumbnail };
      const name = original.name.replace(/\.[^.]+$/, "") + ".jpg";
      return { file: new File([clean], name, { type: "image/jpeg" }), type: "image/jpeg", thumbnail };
    } catch (_) {
      return { file: original, type, thumbnail };
    } finally {
      bitmap.close();
    }
  }

  function row(file) {
    const item = document.createElement("li");
    item.className = "dense";
    const main = document.createElement("div");
    main.className = "item-main";
    const title = document.createElement("span");
    title.className = "item-title";
    title.textContent = file.name;
    const status = document.createElement("span");
    status.className = "item-sub";
    status.textContent = "Wacht…";
    main.append(title, status);
    item.append(main);
    list.append(item);
    return status;
  }

  function sendToStore(url, fields, file, status) {
    return new Promise((resolve, reject) => {
      const data = new FormData();
      Object.entries(fields).forEach(([name, value]) => data.append(name, value));
      data.append("file", file);
      const request = new XMLHttpRequest();
      let stall = null;
      // Afbreken na een minuut zonder voortgang, maar niet terwijl de app op
      // de achtergrond staat; na de laatste byte krijgt de opslag twee minuten.
      const watch = (ms = STALL_MS) => {
        clearTimeout(stall);
        stall = setTimeout(() => (document.hidden ? watch(ms) : request.abort()), ms);
      };
      request.open("POST", url);
      request.upload.addEventListener("progress", event => {
        watch();
        if (event.lengthComputable) status.textContent = `Uploaden… ${Math.round((event.loaded / event.total) * 100)}%`;
      });
      request.upload.addEventListener("load", () => watch(STALL_MS * 2));
      request.addEventListener("load", () => {
        clearTimeout(stall);
        request.status >= 200 && request.status < 300 ? resolve() : reject(new Error("opslag"));
      });
      request.addEventListener("error", () => { clearTimeout(stall); reject(new Error("verbinding")); });
      request.addEventListener("abort", () => { clearTimeout(stall); reject(new Error("verbinding")); });
      watch();
      request.send(data);
    });
  }

  // Fouten van de server dragen hun eigen Nederlandse tekst; al het andere
  // (geen netwerk, verlopen sessie) krijgt een vaste tekst.
  class Refused extends Error {}

  async function post(url, data) {
    data.append("csrfmiddlewaretoken", csrf);
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 30000);
    let response;
    try {
      response = await fetch(url, { method: "POST", body: data, credentials: "same-origin", headers: { "X-CSRFToken": csrf }, signal: abort.signal });
    } catch (_) {
      throw new Error("verbinding");
    } finally {
      clearTimeout(timer);
    }
    if (response.redirected || response.status === 403) throw new Error("sessie");
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Refused(body.error || "Er ging iets mis.");
    return body;
  }

  async function finish(url, thumbnail) {
    for (let attempt = 1; ; attempt += 1) {
      const done = new FormData();
      if (thumbnail) done.append("thumbnail", thumbnail, "voorbeeld.jpg");
      try {
        return await post(url, done);
      } catch (error) {
        if (attempt >= 3) throw error;
        await new Promise(resolve => setTimeout(resolve, 2000 * attempt));
      }
    }
  }

  async function upload(original, day, status) {
    const declared = typeOf(original);
    if (declared.startsWith("video/") && original.size > LIMITS.video) {
      throw new Refused("Dit filmpje is te groot (hoogstens 300 MB).");
    }
    status.textContent = "Klaarmaken…";
    const prepared = await prepare(original);
    const { type, thumbnail } = prepared;
    // Het bestandsdeel krijgt hetzelfde type als opgegeven (iOS laat het soms leeg).
    const file = prepared.file.type === type ? prepared.file : new File([prepared.file], prepared.file.name, { type });
    const start = new FormData();
    start.append("type", type);
    start.append("size", String(file.size));
    start.append("name", original.name.slice(0, 160));
    start.append("build_day", day);
    const ticket = await post(form.dataset.startUrl, start);
    status.textContent = "Uploaden…";
    await sendToStore(ticket.url, ticket.fields, file, status);
    await finish(form.dataset.doneUrl.replace(/\/0\/klaar\/$/, `/${ticket.id}/klaar/`), thumbnail);
    status.textContent = "Klaar";
  }

  const messages = {
    verbinding: "De verbinding viel weg. Probeer het opnieuw.",
    opslag: "Uploaden lukte niet. Probeer het opnieuw.",
    sessie: "Je bent uitgelogd. Log opnieuw in en probeer het nog eens.",
  };
  const explain = error => (error instanceof Refused ? error.message : messages[error.message] || messages.opslag);

  input.addEventListener("change", () => { pending = []; });

  // Het scherm aan houden; iOS laat het slot los op de achtergrond, dus
  // daarna opnieuw vragen.
  async function keepAwake() {
    try { lock = await navigator.wakeLock?.request("screen"); } catch (_) { lock = null; }
  }
  document.addEventListener("visibilitychange", () => {
    if (busy && !document.hidden) keepAwake();
  });

  window.addEventListener("beforeunload", event => {
    if (busy) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    // Na een gedeeltelijke mislukking alleen de rest; werkt ook waar de
    // keuze in het veld niet aan te passen is.
    const files = pending.length ? pending : Array.from(input.files || []);
    if (!files.length || busy) return;
    const day = form.querySelector("select[name=build_day]").value;
    list.hidden = false;
    list.textContent = "";
    busy = true;
    button.disabled = true;
    feedback.classList.remove("error");
    feedback.textContent = "Laat dit scherm open tot alles klaar is.";
    await keepAwake();
    const failedFiles = [];
    for (const file of files) {
      const status = row(file);
      try {
        await upload(file, day, status);
      } catch (error) {
        failedFiles.push(file);
        status.textContent = explain(error);
        status.classList.add("error");
      }
    }
    try { await lock?.release(); } catch (_) { /* al los */ }
    lock = null;
    pending = failedFiles;
    busy = false;
    button.disabled = false;
    // Wat gelukt is, gaat uit de keuze: opnieuw proberen stuurt alleen de rest.
    try {
      const remaining = new DataTransfer();
      failedFiles.forEach(file => remaining.items.add(file));
      input.files = remaining.files;
    } catch (_) { /* oudere browser: de keuze blijft staan */ }
    if (failedFiles.length) {
      feedback.textContent = failedFiles.length === files.length
        ? "Uploaden lukte niet. Probeer het opnieuw."
        : `${files.length - failedFiles.length} van ${files.length} gelukt. Druk op Uploaden voor de rest, of laad de pagina opnieuw om te zien wat erop staat.`;
      feedback.classList.add("error");
    } else {
      feedback.textContent = "Alles staat erop.";
      window.location.reload();
      return;
    }
  });
})();
