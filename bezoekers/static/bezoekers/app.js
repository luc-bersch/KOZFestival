/* KOZ Festival – bezoekersapp.
 *
 * Eén pagina, gevoed door het inhoudspakket (/api/inhoud.json). Het pakket en
 * alles wat de bezoeker zelf kiest (favorieten, naam, leeftijd) staan in
 * localStorage, zodat de app zonder netwerk werkt. Naar de server gaan alleen
 * de antwoorden van de eerste start, één keer, als tellingen (bezoekers/counts.py),
 * en het anonieme gebruik: schermen en tijd, opgeteld (bezoekers/usage.py).
 *
 * Strenge CSP: geen inline stijl of script. Alles wordt met DOM-methodes
 * gebouwd (textContent, nooit innerHTML met inhoud), stijl via classes en
 * hooguit element.style voor posities op de kaart.
 */
(() => {
  "use strict";

  const body = document.body;
  const root = document.getElementById("app");
  const PREVIEW = body.dataset.preview === "1";
  const CONTENT_URL = body.dataset.content;
  const COUNT_URL = body.dataset.count || "";
  const LOGO = body.dataset.logo || "";
  // Het echte logo, of de tekst als het (oude pagina in de cache) ontbreekt.
  const logo = (extra = "") => (LOGO ? h("img", { class: `logo-img ${extra}`, src: LOGO, alt: "KOZ Festival", width: "360", height: "285" }) : h("span", { class: `logo ${extra}` }, "KOZ", h("span", { text: "." })));
  const PREFIX = PREVIEW ? "koz-voorbeeld." : "koz.";
  const TZ = "Europe/Amsterdam";
  const SVG = "http://www.w3.org/2000/svg";

  // --- Opslag op het toestel -----------------------------------------------

  // Een waarde van het verkeerde soort (een oude versie, met de hand veranderd)
  // telt als niet bewaard: anders liep de hele app vast op bijvoorbeeld
  // new Set(5). De standaardwaarde zegt welk soort er hoort; bij null een object.
  const plainObject = value => value !== null && typeof value === "object" && !Array.isArray(value);
  function sameKind(value, fallback) {
    if (Array.isArray(fallback)) return Array.isArray(value);
    if (fallback === null || plainObject(fallback)) return plainObject(value);
    return typeof value === typeof fallback;
  }

  const store = {
    get(key, fallback) {
      try {
        const value = localStorage.getItem(PREFIX + key);
        if (value === null) return fallback;
        const parsed = JSON.parse(value);
        return sameKind(parsed, fallback) ? parsed : fallback;
      } catch (error) {
        return fallback;
      }
    },
    set(key, value) {
      try {
        localStorage.setItem(PREFIX + key, JSON.stringify(value));
      } catch (error) {
        /* vol of uitgeschakeld: de app werkt dan alleen zonder geheugen */
      }
    },
    remove(key) {
      try {
        localStorage.removeItem(PREFIX + key);
      } catch (error) {
        /* niets */
      }
    },
  };

  let data = store.get("inhoud", null);
  let favourites = new Set(store.get("favorieten", []));
  let profile = store.get("profiel", {});
  // Het kind kwijt-kaartje bestaat niet meer (december 2026): wat een telefoon
  // er nog van bewaarde, gaat weg.
  store.remove("kindkaart");
  let started = store.get("gestart", false);
  let mapState = { category: "", selected: null, picking: false };
  let ttState = { day: null, stage: "", onlyFavourites: false, view: store.get("weergave", "lijst") === "schema" ? "schema" : "lijst" };
  // Jullie ontmoetingsplek op de kaart: {x, y} in procenten, alleen op dit toestel.
  let meetingPoint = cleanPoint(store.get("plek", null));
  // Waar je fiets of auto staat: {kind, lat, lng, acc, at, note}, met de gps van
  // de telefoon (de parkeerplaatsen liggen buiten de plattegrond). Alleen op dit
  // toestel; de plek gaat pas naar Google of Apple als je op Loop erheen tikt.
  const VEHICLES = { fiets: "Je fiets", auto: "Je auto" };
  let parked = cleanParked(store.get("parkeer", null));
  let parkState = { busy: null, error: "" };
  let searchQuery = "";
  let renderedHash = null;
  // Welke veelgestelde vragen open staan, zodat opnieuw tekenen ze niet dichtklapt.
  const openQuestions = new Set();
  let installPrompt = null;
  let closed = false;
  let sending = false;

  // --- DOM-hulpjes ----------------------------------------------------------

  function h(tag, attrs, ...children) {
    const element = document.createElement(tag);
    for (const [name, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (name === "class") element.className = value;
      else if (name === "text") element.textContent = value;
      else if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
      else if (name === "dataset") Object.assign(element.dataset, value);
      else element.setAttribute(name, value === true ? "" : value);
    }
    append(element, children);
    return element;
  }

  function append(element, children) {
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      element.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return element;
  }

  const ICONS = {
    nu: ["circle:12,12,3", "M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8"],
    timetable: ["rect:3,4,18,17,2", "M3 9h18M8 2v4M16 2v4"],
    kaart: ["M9 4L3 6v14l6-2 6 2 6-2V4l-6 2-6-2zM9 4v14M15 6v14"],
    info: ["circle:12,12,9", "M12 11v6M12 7.5v.5"],
    hart: ["M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8L12 21l8.8-8.6a5.5 5.5 0 0 0 0-7.8z"],
    hulp: ["M12 5v14M5 12h14"],
    verder: ["M9 6l6 6-6 6"],
    speel: ["circle:12,12,9", "M10 8.5v7l6-3.5z"],
    terug: ["M15 6l-6 6 6 6"],
    download: ["M12 4v11M7 11l5 5 5-5M5 20h14"],
    kruis: ["M6 6l12 12M18 6L6 18"],
    plus: ["M12 5v14M5 12h14"],
    min: ["M5 12h14"],
    passend: ["M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"],
    podium: ["M9 18V6l10-2v12", "circle:6.5,18,2.5", "circle:16.5,16,2.5"],
    eten: ["M7 3v8M5 3v4a2 2 0 0 0 4 0V3M7 11v10M17 3c-2 0-3 3-3 6s1 4 3 4v8"],
    voorziening: ["circle:12,12,9", "M12 11v6M12 7.5v.5"],
    attractie: ["M12 3l2.6 5.6 6 .7-4.5 4 1.3 6-5.4-3.1-5.4 3.1 1.3-6-4.5-4 6-.7z"],
    kids: ["rect:5,8,14,11,3", "M12 8V4", "circle:9.5,13.5,1", "circle:14.5,13.5,1"],
    robot: ["rect:5,8,14,11,3", "M12 8V4", "circle:12,3,1", "circle:9.5,13.5,1", "circle:14.5,13.5,1", "M3 12v3M21 12v3"],
    overig: ["circle:12,12,4"],
    munt: ["circle:12,12,9", "M15 9.5a3.5 3.5 0 1 0 0 5M7.5 11h5M7.5 13h5"],
    toilet: ["circle:8,5,2", "circle:16,5,2", "M8 9v11M16 9v11M5 13l3-4 3 4M13 9h6l-1 6h-4z"],
    telefoon: ["M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"],
    beginscherm: ["rect:6,2,12,20,2", "M12 8v6M9 11h6"],
    zoek: ["circle:11,11,7", "M20 20l-4-4"],
    delen: ["circle:18,5,3", "circle:6,12,3", "circle:18,19,3", "M8.6 13.5l6.8 4M15.4 6.5l-6.8 4"],
    agenda: ["rect:3,5,18,16,2", "M3 10h18M8 3v4M16 3v4M12 13v5M9.5 15.5h5"],
    plek: ["M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z", "circle:12,9.5,2.5"],
    schema: ["M8 6h13M8 12h13M8 18h13", "circle:4,6,1", "circle:4,12,1", "circle:4,18,1"],
    raster: ["rect:3,3,7,9,1", "rect:14,3,7,5,1", "rect:14,11,7,10,1", "rect:3,15,7,6,1"],
    vink: ["M5 12.5l4.5 4.5L19 7.5"],
    let: ["M12 3l10 18H2z", "M12 10v4M12 17.5v.5"],
    paklijst: ["rect:4,7,16,14,2", "M9 7V5a3 3 0 0 1 6 0v2", "M9 13l2 2 4-4"],
    liedboek: ["M9 18V5l12-2v13", "circle:6,18,3", "circle:18,16,3"],
    bier: ["M6 9h9v10a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2z", "M15 12h2a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2h-2", "M6 9a3 3 0 0 1 4-3 3 3 0 0 1 5 1.5", "M9.5 13v4M12 13v4"],
    garderobe: ["M12 8a2 2 0 1 1 2-2", "M12 8v1.5L3 17h18l-9-7.5"],
    ingang: ["M14 3h5a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1h-5", "M3 12h11M10 8l4 4-4 4"],
    foto: ["rect:3,7,18,13,2", "circle:12,13.5,3.5", "M8 7l1.5-3h5L16 7"],
    rad: ["circle:12,10,7", "M12 3v14M5 10h14M7.1 5.1l9.8 9.8M16.9 5.1l-9.8 9.8", "M8 21l4-4 4 4"],
    hangmat: ["M3 9c3 6 15 6 18 0", "M3 5v15M21 5v15"],
    fiets: ["circle:6,16,4", "circle:18,16,4", "M6 16l4-8h5l3 8M9 8h3M15 8l1-3h2"],
    auto: ["M4 16v-3l2-5a2 2 0 0 1 2-1h8a2 2 0 0 1 2 1l2 5v3z", "M4 13h16", "circle:8,17,2", "circle:16,17,2"],
    trein: ["rect:6,3,12,14,3", "M6 11h12", "circle:9,14,1", "circle:15,14,1", "M8 21l2-4M16 21l-2-4"],
    route: ["M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z", "M10 9.5h4M12.5 7.5l2 2-2 2"],
    ster: ["M12 3l2.6 5.6 6 .7-4.5 4 1.3 6-5.4-3.1-5.4 3.1 1.3-6-4.5-4 6-.7z"],
  };

  /** Een icoon per soort plek, en binnen een soort op naam: een bar is geen
   *  foodtruck, de muntverkoop geen toilet. Valt terug op het icoon van de soort. */
  const NAME_ICONS = [
    [/\b(bar|tap|bier|drank|cocktail|wijn)/i, "bier"],
    [/\b(food|eten|friet|pizza|burger|snack|foodtruck)/i, "eten"],
    [/munt/i, "munt"],
    [/toilet|wc\b/i, "toilet"],
    [/garderobe|locker/i, "garderobe"],
    [/ingang|uitgang/i, "ingang"],
    [/ehbo|eerste hulp/i, "hulp"],
    [/foto/i, "foto"],
    [/reuzenrad/i, "rad"],
    [/hangmat/i, "hangmat"],
  ];

  function poiIcon(poi) {
    const match = NAME_ICONS.find(([pattern]) => pattern.test(poi.name || ""));
    return match ? match[1] : poi.category;
  }

  function icon(name, size = 22) {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", size);
    svg.setAttribute("height", size);
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "icon");
    for (const part of ICONS[name] || ICONS.overig) {
      let shape;
      if (part.startsWith("circle:")) {
        const [cx, cy, r] = part.slice(7).split(",");
        shape = document.createElementNS(SVG, "circle");
        shape.setAttribute("cx", cx);
        shape.setAttribute("cy", cy);
        shape.setAttribute("r", r);
      } else if (part.startsWith("rect:")) {
        const [x, y, w, hgt, rx] = part.slice(5).split(",");
        shape = document.createElementNS(SVG, "rect");
        Object.entries({ x, y, width: w, height: hgt, rx }).forEach(([k, v]) => shape.setAttribute(k, v));
      } else {
        shape = document.createElementNS(SVG, "path");
        shape.setAttribute("d", part);
      }
      svg.append(shape);
    }
    return svg;
  }

  // --- Tijd ------------------------------------------------------------------

  /** "2027-05-08T21:00" als Nederlandse tijd, ook op een telefoon in een andere tijdzone. */
  function amsterdam(local) {
    const guess = new Date(`${local}:00Z`);
    if (Number.isNaN(guess.getTime())) return null;
    const parts = Object.fromEntries(
      new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Amsterdam", hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" })
        .formatToParts(guess)
        .map(part => [part.type, part.value]),
    );
    const shown = Date.UTC(+parts.year, +parts.month - 1, +parts.day, +parts.hour, +parts.minute);
    return new Date(guess.getTime() - (shown - guess.getTime()));
  }

  // ?nu=2027-05-08T21:00 laat de app doen alsof het dan is: handig om het
  // festival vooraf te bekijken. Alleen voor de weergave; verder verandert er niets.
  const fakeNow = (() => {
    const value = new URLSearchParams(location.search).get("nu");
    if (!value || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return null;
    const moment = amsterdam(value);
    return moment ? moment.getTime() - Date.now() : null;
  })();
  const now = () => new Date(Date.now() + (fakeNow || 0));
  const at = iso => (iso ? new Date(iso) : null);
  const dayDate = day => new Date(`${day.date}T12:00:00Z`);
  const fmt = (options, moment) => new Intl.DateTimeFormat("nl-NL", { timeZone: TZ, ...options }).format(moment);
  const capital = text => text.charAt(0).toUpperCase() + text.slice(1);
  const shortDay = day => capital(fmt({ weekday: "short", day: "numeric" }, dayDate(day)).replace(".", ""));
  const longDay = day => capital(fmt({ weekday: "long", day: "numeric", month: "long" }, dayDate(day)));
  const clock = moment => fmt({ hour: "2-digit", minute: "2-digit" }, moment);
  const endOf = act => at(act.end) || new Date(at(act.start).getTime() + 60 * 60 * 1000);
  const hours = day => (day.opens && day.closes ? `${clock(at(day.opens))}–${clock(at(day.closes))}` : "");
  // JJJJ-MM-DD van een moment in Nederlandse tijd.
  const isoDate = moment => new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" }).format(moment);
  const sameCalendarDay = (a, b) => isoDate(a) === isoDate(b);

  // --- Inhoud ----------------------------------------------------------------

  const days = () => (data && data.days) || [];
  const acts = () => (data && data.acts) || [];
  const pois = () => (data && data.pois) || [];
  const stage = id => ((data && data.stages) || []).find(item => item.id === id) || null;
  const dayById = id => days().find(item => item.id === id) || null;
  const actsOf = dayId => acts().filter(act => act.day === dayId);
  const category = id => ((data && data.categories) || []).find(item => item.id === id);
  const info = kind => ((data && data.info) || []).filter(block => block.kind === kind);

  /** De showdag die nu loopt, of null. */
  // Zonder ingevulde tijden: van het eerste tot het laatste optreden, en
  // anders de hele dag tot 05:00 's nachts (dezelfde regel als de server).
  function opensOf(day) {
    const first = actsOf(day.id).map(act => at(act.start)).sort((a, b) => a - b)[0];
    return at(day.opens) || first || amsterdam(`${day.date}T00:00`);
  }

  function closesOf(day) {
    if (day.closes) return at(day.closes);
    const last = actsOf(day.id).map(endOf).sort((a, b) => b - a)[0];
    if (last) return last;
    const next = new Date(`${day.date}T12:00:00Z`);
    next.setUTCDate(next.getUTCDate() + 1);
    return amsterdam(`${next.toISOString().slice(0, 10)}T05:00`);
  }

  function liveDay(moment = now()) {
    return days().find(day => opensOf(day) <= moment && moment <= closesOf(day)) || null;
  }

  function nextDay(moment = now()) {
    return days().find(day => opensOf(day) > moment) || null;
  }

  /** De dag die de timetable standaard toont: vandaag, anders de eerstvolgende. */
  function defaultDay() {
    const moment = now();
    return liveDay(moment) || days().find(day => sameCalendarDay(dayDate(day), moment)) || nextDay(moment) || days()[0] || null;
  }

  function overlapsOf(act) {
    if (!favourites.has(act.id)) return [];
    const start = at(act.start);
    const end = endOf(act);
    return acts().filter(other => other.id !== act.id && favourites.has(other.id) && at(other.start) < end && endOf(other) > start);
  }

  /** Wat er tegelijk met een act speelt, op een ander podium. */
  function sameTime(act) {
    const start = at(act.start);
    const end = endOf(act);
    return acts().filter(other => other.id !== act.id && other.day === act.day && at(other.start) < end && endOf(other) > start);
  }

  /** De eerstvolgende favoriet die nog moet beginnen. */
  function nextFavourite(moment = now()) {
    return acts().find(act => favourites.has(act.id) && at(act.start) > moment) || null;
  }

  /** "over 25 min", "over 2 uur", "morgen 21:30". */
  function untilLabel(moment, from = now()) {
    const minutes = Math.round((moment - from) / 60000);
    if (minutes < 1) return "nu";
    if (minutes < 60) return `over ${minutes} min`;
    if (sameCalendarDay(moment, from) && minutes < 6 * 60) {
      const hoursLeft = Math.floor(minutes / 60);
      const rest = minutes % 60;
      return `over ${hoursLeft} uur${rest ? ` ${rest} min` : ""}`;
    }
    return `${sameCalendarDay(moment, from) ? "vandaag" : fmt({ weekday: "long" }, moment)} ${clock(moment)}`;
  }

  // --- Drukte -----------------------------------------------------------------

  const CROWD_LABELS = { rustig: "Rustig", druk: "Druk", vol: "Heel druk" };
  const CROWD_MINUTES = 45;

  /** De drukte van een plek als zij recent genoeg is, anders "". */
  function crowdOf(poi) {
    if (!poi || !CROWD_LABELS[poi.crowd] || !poi.crowd_at) return "";
    // Echte tijd, niet ?nu=: de drukte is van nu, niet van het nagespeelde moment.
    const age = (Date.now() - new Date(poi.crowd_at)) / 60000;
    return age >= -5 && age <= CROWD_MINUTES ? poi.crowd : "";
  }

  // --- Ontmoetingsplek ----------------------------------------------------------

  function cleanPoint(value) {
    if (!value || typeof value !== "object") return null;
    const x = Number(value.x);
    const y = Number(value.y);
    if (!Number.isFinite(x) || !Number.isFinite(y) || x < 0 || x > 100 || y < 0 || y > 100) return null;
    return { x: Math.round(x * 10) / 10, y: Math.round(y * 10) / 10 };
  }


  function cleanParked(value) {
    if (!value || typeof value !== "object" || !Object.hasOwn(VEHICLES, value.kind)) return null;
    // Van vóór de gps: een pin op de plattegrond (x, y). Die klopte niet, weg ermee.
    if (value.x != null && value.lat == null) return null;
    const lat = Number(value.lat);
    const lng = Number(value.lng);
    const spot = value.lat != null && value.lng != null && Number.isFinite(lat) && Number.isFinite(lng) && Math.abs(lat) <= 90 && Math.abs(lng) <= 180;
    const acc = Number(value.acc);
    const at = Number(value.at);
    const note = typeof value.note === "string" ? value.note.replace(/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g, "").slice(0, 80) : "";
    return {
      kind: value.kind,
      lat: spot ? Math.round(lat * 1e6) / 1e6 : null,
      lng: spot ? Math.round(lng * 1e6) / 1e6 : null,
      acc: spot && value.acc != null && Number.isFinite(acc) && acc >= 0 ? Math.min(Math.round(acc), 9999) : null,
      at: Number.isFinite(at) && at > 0 ? at : null,
      note,
    };
  }

  /** Looproute naar je fiets of auto in de kaarten-app van de telefoon. */
  function walkTo(spot) {
    const where = `${spot.lat},${spot.lng}`;
    return /iphone|ipad|ipod|macintosh/i.test(navigator.userAgent)
      ? `https://maps.apple.com/?daddr=${where}&dirflg=w`
      : `https://www.google.com/maps/dir/?api=1&destination=${where}&travelmode=walking`;
  }

  /** Het adres om iets uit de app te delen: dezelfde app, met het hekje erachter. */
  const shareUrl = hash => `${location.origin}${location.pathname}${hash}`;

  async function share(title, text, url, button) {
    countAction("delen");
    try {
      if (navigator.share) {
        await navigator.share({ title, text, url });
        return;
      }
      await navigator.clipboard.writeText(url);
      if (button) {
        const label = button.querySelector("span");
        if (label) {
          const before = label.textContent;
          label.textContent = "Link gekopieerd";
          setTimeout(() => { label.textContent = before; }, 2500);
        }
      }
    } catch (error) {
      /* gestopt of geen toestemming: niets aan de hand */
    }
  }

  // --- Agenda (.ics) ------------------------------------------------------------

  const icsTime = moment => moment.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
  const icsText = value => String(value || "").replace(/\\/g, "\\\\").replace(/;/g, "\\;").replace(/,/g, "\\,").replace(/\r?\n/g, "\\n");

  /** Een agendabestand met de acts; de telefoon biedt aan ze in de agenda te zetten. */
  function downloadCalendar(list, name) {
    const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//KOZ Festival//Bezoekersapp//NL", "CALSCALE:GREGORIAN", "METHOD:PUBLISH"];
    const stamp = icsTime(new Date());
    for (const act of list) {
      const place = stage(act.stage);
      lines.push(
        "BEGIN:VEVENT",
        `UID:act-${act.id}@koz-festival.nl`,
        `DTSTAMP:${stamp}`,
        `DTSTART:${icsTime(at(act.start))}`,
        `DTEND:${icsTime(endOf(act))}`,
        `SUMMARY:${icsText(act.name)}`,
        `LOCATION:${icsText([place ? place.name : null, data.edition || "KOZ Festival"].filter(Boolean).join(", "))}`,
        `URL:${shareUrl(`#/act/${act.id}`)}`,
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        `DESCRIPTION:${icsText(act.name)}`,
        "TRIGGER:-PT15M",
        "END:VALARM",
        "END:VEVENT",
      );
    }
    lines.push("END:VCALENDAR");
    // Regels van hoogstens 75 bytes (RFC 5545): langer gaat verder op een
    // nieuwe regel die met een spatie begint. Geteld in UTF-8-bytes en per
    // teken, zodat een é of emoji nooit doormidden gaat.
    const encoder = new TextEncoder();
    const folded = lines.flatMap(line => {
      const parts = [];
      let current = "";
      let bytes = 0;
      for (const char of line) {
        const size = encoder.encode(char).length;
        if (bytes + size > (parts.length ? 74 : 75)) {
          parts.push(parts.length ? ` ${current}` : current);
          current = "";
          bytes = 0;
        }
        current += char;
        bytes += size;
      }
      parts.push(parts.length ? ` ${current}` : current);
      return parts;
    });
    const blob = new Blob([`${folded.join("\r\n")}\r\n`], { type: "text/calendar;charset=utf-8" });
    const link = h("a", { href: URL.createObjectURL(blob), download: `${name}.ics` });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  }

  async function refresh() {
    try {
      const response = await fetch(CONTENT_URL, { credentials: PREVIEW ? "same-origin" : "omit", cache: "no-cache" });
      if (!response.ok) return;
      const fresh = await response.json();
      if (fresh.open === false) {
        // De app is (weer) dicht. Niet herladen: een cache die nog even een
        // oud antwoord geeft, zou dan een lus maken. Hier een eigen scherm.
        if (!PREVIEW) {
          data = null;
          closed = true;
          store.remove("inhoud");
          render();
        }
        return;
      }
      closed = false;
      if (!data || fresh.version !== data.version) {
        const first = !data;
        data = fresh;
        store.set("inhoud", data);
        // Wie aan het typen is (zoeken, je gegevens), krijgt
        // het nieuwe pakket bij de volgende stap; anders was de invoer weg.
        const typing = document.activeElement && root.contains(document.activeElement) && /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName);
        // In de speurtocht niet: daar zou de camera uitgaan of een spel opnieuw
        // beginnen. Het nieuwe pakket geldt vanaf de volgende stap.
        if (first || (!typing && !["robot", "poster"].includes(route().name))) {
          if (["kaart", "punt", "plek"].includes(route().name)) keepView = true; // de kaart houdt haar zoom
          keepScroll(render);
        }
      }
    } catch (error) {
      /* geen netwerk: de bewaarde inhoud blijft staan */
    }
  }


  // --- Anoniem gebruik (bezoekers/usage.py) -----------------------------------
  //
  // Alleen optellingen: welke schermen, hoe lang in beeld, hoeveel telefoons
  // tegelijk. De code van een sessie leeft alleen hier in het geheugen en is na
  // een half uur weg weer nieuw. Uit te zetten onder Info, Privacy.

  const USAGE_URL = "/api/gebruik";
  const USAGE_SCREENS = new Set(["nu", "timetable", "schema", "poster", "act", "kaart", "punt", "plek", "menu", "info", "mijn", "liedboek", "zoek", "gevonden", "feedback", "bedankt", "hulp", "robot"]);
  const SESSION_GAP_MS = 30 * 60000;
  const usage = { session: "", isNew: false, today: false, first: false, views: {}, actions: {}, seconds: 0, visibleSince: 0, hiddenAt: 0 };
  const measuring = () => !PREVIEW && !closed && store.get("meten", true);

  function newSession() {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    usage.session = Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
    usage.isNew = true;
    usage.visibleSince = Date.now();
    const today = new Date().toLocaleDateString("sv", { timeZone: TZ });
    if (store.get("gebruik-dag", "") !== today) {
      store.set("gebruik-dag", today);
      usage.today = true;
    }
    if (!store.get("gebruik-ooit", false)) {
      store.set("gebruik-ooit", true);
      usage.first = true;
    }
  }

  function countScreen(name) {
    const key = USAGE_SCREENS.has(name) ? name : "anders";
    usage.views[key] = Math.min((usage.views[key] || 0) + 1, 200);
  }

  function countAction(key) {
    usage.actions[key] = Math.min((usage.actions[key] || 0) + 1, 200);
  }

  function sendUsage(beacon = false) {
    if (!usage.session || !measuring()) return;
    if (document.visibilityState === "visible" && usage.visibleSince) {
      usage.seconds += (Date.now() - usage.visibleSince) / 1000;
      usage.visibleSince = Date.now();
    }
    const payload = { s: usage.session };
    if (usage.isNew) payload.n = 1;
    if (usage.today) payload.d = 1;
    if (usage.first) payload.f = 1;
    if (Object.keys(usage.views).length) payload.v = usage.views;
    if (Object.keys(usage.actions).length) payload.a = usage.actions;
    const seconds = Math.min(Math.round(usage.seconds), 900);
    if (seconds) payload.t = seconds;
    Object.assign(usage, { isNew: false, today: false, first: false, views: {}, actions: {}, seconds: 0 });
    const body = JSON.stringify(payload);
    try {
      if (beacon && navigator.sendBeacon && navigator.sendBeacon(USAGE_URL, new Blob([body], { type: "application/json" }))) return;
      fetch(USAGE_URL, { method: "POST", headers: { "Content-Type": "application/json" }, body, credentials: "omit", keepalive: true }).catch(() => {});
    } catch (error) {
      /* geen netwerk: dit stukje telt dan niet mee */
    }
  }

  function usageCard() {
    if (PREVIEW) return null;
    const on = store.get("meten", true);
    return h(
      "div",
      {},
      h("p", { class: "muted small", text: on ? "We tellen anoniem mee welke schermen gebruikt worden en hoeveel telefoons de app tegelijk open hebben. Zonder naam, zonder internetadres, zonder code van deze telefoon." : "Anoniem meetellen staat uit." }),
      h("button", { type: "button", class: "button ghost", onclick: () => { store.set("meten", !on); render(); } }, on ? "Niet meetellen" : "Toch meetellen"),
    );
  }

  // --- Favorieten --------------------------------------------------------------

  function toggleFavourite(id) {
    if (favourites.has(id)) favourites.delete(id);
    else {
      favourites.add(id);
      countAction("favoriet");
    }
    store.set("favorieten", [...favourites]);
    syncPush();
    render();
  }

  // --- Pushmeldingen (push.js) ---------------------------------------------

  const Push = () => (!PREVIEW && window.KOZPush && window.KOZPush.supported() ? window.KOZPush : null);

  function syncPush() {
    const push = Push();
    if (push) push.sync(store.get("dagen", []), [...favourites]);
  }

  let pushStatus = null;
  function pushCard() {
    if (PREVIEW || !window.KOZPush) return null;
    const card = h("section", { class: "card install" }, h("h2", { text: "Meldingen" }));
    const text = h("p", { class: "muted small" });
    const button = h("button", { type: "button", class: "button" });
    const show = state => {
      pushStatus = state;
      const lines = {
        aan: ["Meldingen staan aan: nieuws van de organisatie en een kwartier vooraf een seintje voor je favorieten.", "Meldingen uit"],
        uit: ["Krijg nieuws van de organisatie (weer, wijzigingen) en een kwartier vooraf een seintje voor je favoriete acts.", "Meldingen aan"],
        geblokkeerd: ["Meldingen zijn geblokkeerd. Sta ze toe in de instellingen van je telefoon voor deze app.", ""],
        beginscherm: ["Op een iPhone werken meldingen alleen als de app op je beginscherm staat. Zet hem daar eerst neer.", ""],
        niet: ["Deze browser kan geen meldingen ontvangen.", ""],
      }[state] || ["", ""];
      text.textContent = lines[0];
      button.textContent = lines[1];
      button.hidden = !lines[1];
    };
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const wasOn = pushStatus === "aan";
        show(wasOn ? await window.KOZPush.disable() : await window.KOZPush.enable(store.get("dagen", []), [...favourites]));
        if (!wasOn && pushStatus === "aan") countAction("meldingen");
      } catch (error) {
        text.textContent = "Dat lukte niet. Probeer het zo nog eens.";
      }
      button.disabled = false;
    });
    window.KOZPush.status().then(show).catch(() => show("niet"));
    if (pushStatus) show(pushStatus);
    return append(card, [text, button]);
  }

  function favButton(act, extra = "") {
    const on = favourites.has(act.id);
    return h(
      "button",
      {
        type: "button",
        class: `fav ${on ? "on" : ""} ${extra}`,
        "aria-pressed": on ? "true" : "false",
        "aria-label": on ? `${act.name} uit je favorieten` : `${act.name} aan je favorieten`,
        onclick: event => {
          event.stopPropagation();
          toggleFavourite(act.id);
        },
      },
      icon("hart", 20),
    );
  }

  // --- Opbouw van het scherm ------------------------------------------------

  const TABS = [
    ["nu", "Nu"],
    ["timetable", "Timetable"],
    ["kaart", "Kaart"],
    ["info", "Info"],
  ];

  function route() {
    const parts = location.hash.replace(/^#\/?/, "").split("/");
    const decode = part => {
      try {
        return part ? decodeURIComponent(part) : "";
      } catch (error) {
        return ""; /* kapot adres (%E0): zonder argument verder, niet het hele scherm leeg */
      }
    };
    return { name: parts[0] || "nu", arg: decode(parts[1]), rest: parts.slice(2).map(decode) };
  }

  function header() {
    const live = liveDay();
    const next = live || nextDay();
    const pill = next ? `${shortDay(next)} · ${next.name}` : data && data.edition ? data.edition : "";
    return h(
      "header",
      { class: "top" },
      h("a", { class: "logo-link", href: "#/nu", "aria-label": "KOZ Festival, naar Nu" }, logo()),
      pill ? h("span", { class: "pill", text: pill }) : null,
      data ? h("a", { class: "search-button", href: "#/zoek", "aria-label": "Zoeken" }, icon("zoek", 20)) : null,
      h("a", { class: "help-button", href: "#/hulp" }, icon("hulp", 18), "Hulp"),
    );
  }

  /** De speurtocht staat in het pakket en kids.js is geladen. */
  const hasHunt = () => Boolean(robot && data && data.hunt);

  const kidsDays = () => days().filter(day => /kids/i.test(day.name));

  /** Is de speurtocht voorbij? Vanaf de start van het eerste onderdeel na KOZ
   *  Kids (KOZ-Cantus, donderdagavond) hoort hij niet meer vooraan. */
  function huntOver(moment = now()) {
    const kids = kidsDays();
    if (!kids.length) return false;
    const lastKids = Math.max(...kids.map(day => opensOf(day).getTime()));
    const after = days().filter(day => !kids.includes(day) && opensOf(day).getTime() > lastKids);
    return after.length > 0 && moment >= new Date(Math.min(...after.map(day => opensOf(day).getTime())));
  }

  /** Is het vandaag de dag van KOZ Kids (en nog voor Cantus)? Zonder zo'n dag weten we het niet: dan ja. */
  function kidsDay(moment = now()) {
    const kids = kidsDays();
    return (!kids.length || kids.some(day => sameCalendarDay(dayDate(day), moment))) && !huntOver(moment);
  }

  // --- Hoe vond je het? (bezoekers/feedback.py) ---------------------------------
  //
  // Na een dag: een cijfer en twee korte teksten, anoniem naar /api/feedback.
  // Op het toestel blijft alleen welke dagen al beantwoord zijn.

  const FEEDBACK_URL = "/api/feedback";
  const FEEDBACK_DAYS = 3 * 86400000;

  function answered() {
    return new Set(store.get("feedback", []));
  }

  /** Was deze bezoeker er waarschijnlijk? Gekozen dagen of een favoriet die dag. */
  function attended(day) {
    const chosen = store.get("dagen", []);
    return !chosen.length || chosen.includes(day.id) || actsOf(day.id).some(act => favourites.has(act.id));
  }

  /** De dag om naar te vragen op Nu: net afgelopen, nog niet beantwoord. */
  function feedbackDay(moment = now()) {
    if (PREVIEW) return null;
    const done = answered();
    return days().filter(day => closesOf(day) <= moment && moment - closesOf(day) < FEEDBACK_DAYS && !done.has(day.id) && attended(day)).pop() || null;
  }

  function feedbackCard(moment) {
    const day = feedbackDay(moment);
    if (!day) return null;
    return h(
      "a",
      { class: "card next-fav feedback-card", href: `#/feedback/${day.id}` },
      h("span", { class: "next-fav-icon" }, icon("hart", 20)),
      h("span", { class: "next-fav-main" }, h("span", { class: "label", text: "Even je mening" }), h("strong", { text: `Hoe vond je ${day.name}?` }), h("span", { class: "muted small", text: "Een cijfer en wat er vet was. Anoniem." })),
      icon("verder", 18),
    );
  }

  let feedbackDraft = { day: null, score: 0, good: "", better: "", state: "" };

  function feedbackScreen(arg) {
    const day = dayById(Number(arg));
    const back = h("a", { class: "back", href: "#/nu" }, icon("terug", 18), "Nu");
    if (!day) return h("main", { class: "screen" }, back, empty("Deze dag kennen we niet", ""));
    if (feedbackDraft.day !== day.id) feedbackDraft = { day: day.id, score: 0, good: "", better: "", state: "" };
    const draft = feedbackDraft;
    if (answered().has(day.id) || draft.state === "sent") {
      return h("main", { class: "screen" }, back, title("Dankjewel!", `Je mening over ${day.name} is binnen. Daar maken we volgend jaar iets moois van.`));
    }
    const moment = now();
    if (moment < opensOf(day)) return h("main", { class: "screen" }, back, empty(`${day.name} moet nog beginnen`, "Na afloop vragen we je hoe het was."));
    const scores = h(
      "div",
      { class: "score-grid", role: "radiogroup", "aria-label": "Je cijfer" },
      [...Array(10).keys()].map(index => {
        const score = index + 1;
        return h("button", { type: "button", role: "radio", class: "score", "aria-checked": draft.score === score ? "true" : "false", onclick: () => { draft.score = score; keepScroll(render); } }, String(score));
      }),
    );
    const good = h("textarea", { id: "fb-vet", rows: "3", maxlength: "500" });
    good.value = draft.good;
    good.addEventListener("input", () => { draft.good = good.value; });
    const better = h("textarea", { id: "fb-beter", rows: "3", maxlength: "500" });
    better.value = draft.better;
    better.addEventListener("input", () => { draft.better = better.value; });
    const status = h("p", { class: "muted small", role: "status", text: draft.state === "error" ? "Versturen lukte niet. Heb je netwerk? Probeer het zo nog eens." : draft.state === "late" ? "Het formulier voor deze dag is dicht." : "" });
    return h(
      "main",
      { class: "screen" },
      back,
      title(`Hoe vond je ${day.name}?`, "Anoniem: we weten niet van wie het komt."),
      h(
        "form",
        {
          class: "card form feedback-form",
          onsubmit: async event => {
            event.preventDefault();
            if (!draft.score) {
              status.textContent = "Kies eerst een cijfer.";
              return;
            }
            const submit = event.target.querySelector("button[type=submit]");
            submit.disabled = true;
            try {
              const response = await fetch(FEEDBACK_URL, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ day: day.id, score: draft.score, good: draft.good.trim().slice(0, 500), better: draft.better.trim().slice(0, 500) }),
                credentials: "omit",
              });
              if (response.status === 204) {
                store.set("feedback", [...answered(), day.id].slice(-20));
                draft.state = "sent";
              } else {
                draft.state = response.status === 410 || response.status === 404 ? "late" : "error";
              }
            } catch (error) {
              draft.state = "error";
            }
            render();
          },
        },
        h("p", { class: "label", text: "Je cijfer" }),
        scores,
        h("label", { for: "fb-vet", text: "Wat was er vet?" }),
        good,
        h("label", { for: "fb-beter", text: "Wat kan beter?" }),
        better,
        h("p", { class: "muted small", text: "Zet er geen namen of telefoonnummers in." }),
        status,
        h("button", { type: "submit", class: "button wide" }, "Versturen"),
      ),
    );
  }

  // --- Na het festival: bedankt en de mini-enquête (bezoekers/survey.py) ---------
  //
  // Na de laatste dag: foto, tekst, knoppen (voorverkoop, vrijwilliger,
  // nieuwsbrief), aftellen naar volgend jaar, en een cijfer met een paar tikjes:
  // wat was top, wat miste je. Op het toestel blijft alleen dat je meedeed.

  const SURVEY_URL = "/api/enquete";
  const SURVEY_DAYS = 30 * 86400000;

  /** Het einde van de laatste dag, of null zonder dagen. */
  function festivalEnd() {
    const ends = days().map(day => closesOf(day).getTime());
    return ends.length ? new Date(Math.max(...ends)) : null;
  }

  const festivalOver = (moment = now()) => Boolean(festivalEnd()) && festivalEnd() <= moment;

  function surveyOpen(moment = now()) {
    const farewell = data.farewell || {};
    return Boolean(farewell.survey) && festivalOver(moment) && moment - festivalEnd() < SURVEY_DAYS && !PREVIEW;
  }

  const surveyDone = () => store.get("enquete", "") === (data.edition || "");

  let surveyDraft = { score: 0, top: new Set(), missed: new Set(), state: "" };

  function surveyCard() {
    const farewell = data.farewell || {};
    if (surveyDone() || surveyDraft.state === "sent") {
      return h("section", { class: "card survey-done" }, h("h2", {}, icon("vink", 20), "Dankjewel!"), h("p", { class: "muted", text: "Je antwoord is binnen. Daar maken we volgend jaar iets moois van." }));
    }
    const draft = surveyDraft;
    const toggles = (heading, list, picked) =>
      list.length
        ? [
            h("p", { class: "label", text: heading }),
            h(
              "div",
              { class: "chips wrap survey-chips", role: "group", "aria-label": heading },
              list.map(item =>
                h("button", { type: "button", class: "chip", "aria-pressed": picked.has(item) ? "true" : "false", onclick: () => { if (picked.has(item)) picked.delete(item); else picked.add(item); keepScroll(render); } }, item),
              ),
            ),
          ]
        : null;
    const status = h("p", { class: "muted small", role: "status", text: draft.state === "error" ? "Versturen lukte niet. Heb je netwerk? Probeer het zo nog eens." : draft.state === "late" ? "De enquête is dicht." : "" });
    return h(
      "form",
      {
        class: "card form feedback-form survey",
        id: "enquete",
        onsubmit: async event => {
          event.preventDefault();
          if (!draft.score) {
            status.textContent = "Kies eerst een cijfer.";
            return;
          }
          event.target.querySelector("button[type=submit]").disabled = true;
          try {
            const response = await fetch(SURVEY_URL, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ score: draft.score, top: [...draft.top], missed: [...draft.missed] }),
              credentials: "omit",
            });
            if (response.status === 204) {
              store.set("enquete", data.edition || "");
              draft.state = "sent";
            } else {
              draft.state = response.status === 410 || response.status === 404 ? "late" : "error";
            }
          } catch (error) {
            draft.state = "error";
          }
          keepScroll(render);
        },
      },
      h("h2", { text: `Hoe was ${data.edition || "KOZ"}?` }),
      h("p", { class: "muted small", text: "Tien seconden, anoniem." }),
      h("p", { class: "label", text: "Je cijfer voor het hele festival" }),
      h(
        "div",
        { class: "score-grid", role: "radiogroup", "aria-label": "Je cijfer" },
        [...Array(10).keys()].map(index => {
          const score = index + 1;
          return h("button", { type: "button", role: "radio", class: "score", "aria-checked": draft.score === score ? "true" : "false", onclick: () => { draft.score = score; keepScroll(render); } }, String(score));
        }),
      ),
      toggles("Wat was top?", farewell.survey.top || [], draft.top),
      toggles("Wat miste je?", farewell.survey.missed || [], draft.missed),
      status,
      h("button", { type: "submit", class: "button wide" }, "Versturen"),
    );
  }

  /** De tegel "Mede mogelijk gemaakt door": sponsoren met hun logo, de
   *  grote bovenaan; een tik opent hun website. */
  function sponsorStrip() {
    const list = (data.sponsors || []).filter(item => item.logo);
    if (!list.length) return null;
    const grid = (items, extra) =>
      items.length
        ? h(
            "ul",
            { class: `sponsor-grid${extra}` },
            items.map(item => {
              const face = item.logo ? h("img", { src: item.logo, alt: item.name, loading: "lazy" }) : h("span", { text: item.name });
              return h("li", {}, item.url ? h("a", { href: item.url, target: "_blank", rel: "noopener noreferrer", "aria-label": item.name }, face) : face);
            }),
          )
        : null;
    return h(
      "section",
      { class: "sponsors" },
      h("h2", { class: "label", text: "Mede mogelijk gemaakt door" }),
      grid(list.filter(item => item.large), " large"),
      grid(list.filter(item => !item.large), ""),
    );
  }

  const LINK_ICONS = { voorverkoop: "ster", vrijwilliger: "hart", nieuwsbrief: "info" };

  /** Het bedankscherm: op Nu na de laatste dag, en onder #/bedankt. */
  function farewellParts(moment) {
    const farewell = data.farewell || {};
    const parts = [];
    const next = farewell.next ? amsterdam(`${farewell.next}T12:00`) : null;
    parts.push(
      h(
        "section",
        { class: "hero farewell" },
        farewell.photo ? h("img", { class: "farewell-photo", src: farewell.photo, alt: "Een foto van dit jaar", loading: "lazy" }) : null,
        h("p", { class: "eyebrow", text: data.edition || "KOZ" }),
        h("p", { class: "hero-name", text: farewell.title || "Bedankt en tot volgend jaar!" }),
        farewell.body ? h("p", { text: farewell.body }) : null,
        next && next > moment
          ? [
              h("p", { class: "label farewell-next", text: `Volgende editie: ${capital(fmt({ weekday: "long", day: "numeric", month: "long", year: "numeric" }, next))}` }),
              // Ver weg alleen de dagen; binnen een maand tot op de minuut.
              next - moment < 31 * 86400000 ? countdown(next, moment) : h("p", { class: "farewell-days" }, h("strong", { text: String(Math.ceil((next - moment) / 86400000)) }), " dagen te gaan"),
            ]
          : null,
      ),
    );
    if ((farewell.links || []).length) {
      parts.push(
        h(
          "div",
          { class: "farewell-links" },
          farewell.links.map((link, index) => h("a", { class: `button ${index ? "ghost" : ""}`, href: link.url, target: "_blank", rel: "noopener noreferrer" }, icon(LINK_ICONS[link.kind] || "verder", 20), link.label)),
        ),
      );
    }
    if (surveyOpen(moment)) parts.push(surveyCard());
    parts.push(sponsorStrip());
    return parts;
  }

  function farewellScreen() {
    const back = h("a", { class: "back", href: "#/nu" }, icon("terug", 18), "Nu");
    if (!festivalOver()) return h("main", { class: "screen" }, back, empty("Het festival moet nog komen", "Na de laatste dag vragen we je hier hoe het was."));
    return h("main", { class: "screen" }, back, farewellParts(now()));
  }

  /** Net na sluiten: loop terug naar je fiets of auto. */
  function parkedCard(moment) {
    if (!parked) return null;
    const closed = days().map(closesOf).filter(end => end <= moment && moment - end < 4 * 3600000);
    if (!closed.length) return null;
    const spot = parked.lat != null;
    const link = spot
      ? { class: "card next-fav", href: walkTo(parked), target: "_blank", rel: "noopener noreferrer" }
      : { class: "card next-fav", href: "#/info" };
    return h(
      "a",
      link,
      h("span", { class: "next-fav-icon" }, icon(parked.kind, 20)),
      h(
        "span",
        { class: "next-fav-main" },
        h("span", { class: "label", text: "Op weg naar huis" }),
        h("strong", { text: spot ? `Loop naar ${VEHICLES[parked.kind].toLowerCase()}` : `${VEHICLES[parked.kind]}: ${parked.note || "plek niet bewaard"}` }),
        h("span", { class: "muted small", text: spot ? parked.note || "Tik voor de looproute." : "Tik voor de route." }),
      ),
      icon("verder", 18),
    );
  }

  /** Is het vandaag een dag met "cantus" in de naam, en zijn er liederen? */
  function cantusDay(moment = now()) {
    if (!info("liedboek").length) return false;
    // Ook na middernacht: de cantus loopt door tot sluiten.
    const live = liveDay(moment);
    if (live && /cantus/i.test(live.name)) return true;
    return days().some(day => /cantus/i.test(day.name) && sameCalendarDay(dayDate(day), moment));
  }

  // --- Liedboek (InfoBlock van de soort Liedboek) -------------------------------
  //
  // #/liedboek is de lijst met zoeken, #/liedboek/<id> één lied in grote
  // letters. Zolang een lied open staat blijft het scherm aan (Wake Lock), zodat
  // je midden in het refrein niet hoeft te ontgrendelen.

  let wakeLock = null;
  let wakeRequest = null;
  let songQuery = "";

  async function keepScreenOn(on) {
    if (!on) {
      if (wakeLock) wakeLock.release().catch(() => {});
      wakeLock = null;
      return;
    }
    // Nooit twee tegelijk aanvragen (hashchange en render komen allebei hier).
    if (wakeLock || wakeRequest || !("wakeLock" in navigator) || document.visibilityState !== "visible") return;
    try {
      wakeRequest = navigator.wakeLock.request("screen");
      const lock = await wakeRequest;
      // Intussen weg van het lied: meteen weer los.
      if (!onSong()) {
        lock.release().catch(() => {});
        return;
      }
      wakeLock = lock;
      lock.addEventListener("release", () => { if (wakeLock === lock) wakeLock = null; });
    } catch (error) {
      /* niet toegestaan of niet ondersteund */
    } finally {
      wakeRequest = null;
    }
  }
  const onSong = () => {
    const match = /^#\/?liedboek\/(\d+)/.exec(location.hash);
    return Boolean(match) && info("liedboek").some(song => song.id === Number(match[1]));
  };
  window.addEventListener("hashchange", () => keepScreenOn(onSong()));
  // Het systeem laat de vergrendeling los als je de app verlaat; terug: weer aan.
  document.addEventListener("visibilitychange", () => keepScreenOn(onSong()));

  function songbookScreen(arg) {
    const songs = info("liedboek");
    if (arg) {
      const index = songs.findIndex(song => song.id === Number(arg));
      if (index >= 0) return songScreen(songs, index);
    }
    keepScreenOn(false);
    const input = h("input", { id: "lied-zoek", type: "search", placeholder: "Titel, nummer of een stukje tekst", autocomplete: "off", value: songQuery, "aria-label": "Zoek een lied" });
    const list = h("ul", { class: "list plain card song-list" });
    const draw = () => {
      const query = fold(input.value.trim());
      songQuery = input.value;
      const found = songs.filter(song => !query || fold(`${song.title} ${song.body}`).includes(query));
      list.replaceChildren(
        ...(found.length
          ? found.map(song => h("li", {}, h("a", { href: `#/liedboek/${song.id}` }, icon("liedboek", 18), h("span", { text: song.title }))))
          : [h("li", { class: "muted", text: "Geen lied gevonden." })]),
      );
    };
    input.addEventListener("input", draw);
    draw();
    return h(
      "main",
      { class: "screen" },
      h("a", { class: "back", href: "#/info" }, icon("terug", 18), "Info"),
      title("Liedboek", songs.length ? "Zing mee met de cantus." : ""),
      songs.length ? [input, list] : empty("Nog geen liederen", "Het liedboek komt hier voor de cantus."),
    );
  }

  function songScreen(songs, index) {
    const song = songs[index];
    const size = Math.min(4, Math.max(1, Number(store.get("liedgrootte", 2)) || 2));
    const setSize = value => { store.set("liedgrootte", Math.min(4, Math.max(1, value))); keepScroll(render); };
    keepScreenOn(true);
    const neighbour = (offset, label) => {
      const other = songs[index + offset];
      return other ? h("a", { class: "button ghost", href: `#/liedboek/${other.id}`, "aria-label": `${label}: ${other.title}` }, offset < 0 ? icon("terug", 18) : null, label, offset > 0 ? icon("verder", 18) : null) : h("span");
    };
    return h(
      "main",
      { class: "screen song" },
      h("a", { class: "back", href: "#/liedboek" }, icon("terug", 18), "Liedboek"),
      h("h1", { class: "song-title", text: song.title }),
      h(
        "div",
        { class: "song-tools", role: "group", "aria-label": "Lettergrootte" },
        h("button", { type: "button", class: "button ghost", "aria-label": "Kleinere letters", disabled: size <= 1 ? true : null, onclick: () => setSize(size - 1) }, "A−"),
        h("button", { type: "button", class: "button ghost", "aria-label": "Grotere letters", disabled: size >= 4 ? true : null, onclick: () => setSize(size + 1) }, "A+"),
        "wakeLock" in navigator ? h("span", { class: "muted small", text: "Scherm blijft aan" }) : null,
      ),
      h("div", { class: `song-text size-${size}` }, ...String(song.body).split(/\n\s*\n/).map(verse => h("p", { text: verse.trim() }))),
      h("div", { class: "song-nav" }, neighbour(-1, "Vorige"), neighbour(1, "Volgende")),
    );
  }

  function tabbar(active) {
    // De Kids-tab alleen op de dag van KOZ Kids (of als je via een bord binnenkomt);
    // de rest van het festival staat de speurtocht onder Nu en Info.
    const tabs = hasHunt() && (kidsDay() || active === "robot") ? [...TABS.slice(0, 3), ["robot", "Kids"], TABS[3]] : TABS;
    return h(
      "nav",
      { class: "tabs", "aria-label": "Onderdelen" },
      tabs.map(([name, label]) =>
        h("a", { href: `#/${name}`, class: "tab", "aria-current": active === name ? "page" : null }, icon(name), h("span", { text: label })),
      ),
    );
  }

  function title(text, sub) {
    return h("div", { class: "title" }, h("h1", { text }), sub ? h("p", { class: "muted", text: sub }) : null);
  }

  function empty(heading, text) {
    return h("div", { class: "card empty" }, h("h2", { text: heading }), text ? h("p", { class: "muted", text }) : null);
  }

  /** De noodmelding van de organisatie, bovenaan elk scherm tot je hem wegtikt. */
  function alertBanner() {
    const alert = data && data.alert;
    if (!alert || store.get("melding-gezien", "") === alert.id) return null;
    return h(
      "section",
      { class: "card alert", role: "alert" },
      h("h2", {}, icon("let", 22), alert.title),
      alert.body ? h("p", { text: alert.body }) : null,
      h("button", { type: "button", class: "button ghost", onclick: () => { store.set("melding-gezien", alert.id); render(); } }, "Gelezen"),
    );
  }

  function render() {
    const { name, arg, rest } = route();
    const active = { punt: "kaart", plek: "kaart", act: "timetable", schema: "timetable", poster: "timetable", menu: "kaart", gevonden: "", hulp: "", zoek: "", mijn: "info", liedboek: "info", feedback: "nu", bedankt: "nu" }[name] ?? name;
    let screen;
    if (closed) screen = h("main", { class: "screen" }, empty("KOZ Festival", "De app is even niet beschikbaar. Kijk later nog eens."));
    else if (!data) screen = h("main", { class: "screen" }, empty("Even geduld", "De app haalt de inhoud op. Zonder netwerk lukt dat de eerste keer niet."), h("button", { type: "button", class: "button wide", onclick: () => location.reload() }, "Opnieuw proberen"));
    else if (name === "timetable") screen = timetableScreen(arg);
    else if (name === "schema") screen = scheduleScreen(arg);
    else if (name === "poster") screen = posterScreen();
    else if (name === "kaart") screen = mapScreen(arg);
    else if (name === "punt") screen = mapScreen("", Number(arg));
    else if (name === "plek") screen = mapScreen("", null, cleanPoint({ x: arg, y: rest[0] }));
    else if (name === "act") screen = actScreen(Number(arg));
    else if (name === "info") screen = infoScreen();
    else if (name === "liedboek") screen = songbookScreen(arg);
    else if (name === "feedback") screen = feedbackScreen(arg);
    else if (name === "bedankt") screen = farewellScreen();
    else if (name === "hulp") screen = helpScreen();
    else if (name === "menu") screen = menuScreen(arg);
    else if (name === "gevonden") screen = lostScreen();
    else if (name === "zoek") screen = searchScreen();
    else if (name === "mijn") screen = mineScreen();
    else if (name === "robot" && robot) screen = robot.screen();
    else screen = nowScreen();
    const banner = alertBanner();
    if (banner) screen.prepend(banner);
    // Het blokkenschema heeft een eigen scrollvlak: bij opnieuw tekenen op
    // hetzelfde scherm (de klok, een nieuw pakket) blijft het waar het was.
    const oldGrid = root.querySelector(".grid-scroll");
    const gridScroll = oldGrid && renderedHash === location.hash ? [oldGrid.scrollLeft, oldGrid.scrollTop] : null;
    // Een nieuw scherm komt rustig binnen; de klok die elke minuut opnieuw
    // tekent laat het scherm staan.
    if (renderedHash !== location.hash) screen.classList.add("enter");
    root.replaceChildren(header(), screen, tabbar(active));
    const newGrid = root.querySelector(".grid-scroll");
    if (newGrid && gridScroll) [newGrid.scrollLeft, newGrid.scrollTop] = gridScroll;
    // #/info/paklijst en #/info/vragen springen naar dat stuk, maar alleen als
    // je er net heen ging; niet bij elk vinkje of nieuw pakket.
    if (name === "info" && arg && renderedHash !== location.hash) {
      requestAnimationFrame(() => {
        const target = document.getElementById(arg);
        if (target) target.scrollIntoView({ block: "start" });
      });
    }
    renderedHash = location.hash;
    paintDots();
    if (data && !started && !PREVIEW) startDialog();
    else if (data && !started && PREVIEW && !store.get("voorbeeld-start-gezien", false)) startDialog();
  }

  // --- Nu --------------------------------------------------------------------

  // --- Kleur en foto --------------------------------------------------------
  // Elke dag heeft een eigen kleur, in de volgorde van het programma. De kleur
  // komt terug op het kaartje van de dag, in de timetable en bovenaan Nu.
  const TONES = ["roze", "mint", "geel", "lila"];

  function toneOf(day) {
    const index = day ? days().findIndex(item => item.id === day.id) : 0;
    return TONES[Math.max(0, index) % TONES.length];
  }

  // Wat bovenaan het scherm staat laadt meteen; de rest pas als het in beeld komt.
  const picture = (src, name, eager = false) => (src ? h("img", { class: name, src, alt: "", loading: eager ? "eager" : "lazy", decoding: "async" }) : null);

  /** Het grote vak bovenaan: met een foto staat de tekst er wit overheen,
   *  zonder foto is het een vlak in de kleur van de dag. */
  function hero(image, day, extra, ...children) {
    return h(
      "section",
      { class: `hero tone-${toneOf(day)}${image ? " has-photo" : ""}${extra ? ` ${extra}` : ""}` },
      picture(image, "hero-bg", true),
      image ? h("span", { class: "hero-shade" }) : null,
      children,
    );
  }

  /** De foto bovenaan zolang het festival nog moet beginnen: die van de
   *  slotdag, het grote feest. Op de eerste dag zelf en daarna is het de foto
   *  van de dag waar het om gaat. */
  function coverOf(day, moment = now()) {
    if (!day) return null;
    const all = days();
    const last = all[all.length - 1];
    const before = all.length > 1 && day.id === all[0].id && !sameCalendarDay(opensOf(day), moment);
    return (before && last.image) || day.image;
  }

  const hasPhotos = () => acts().some(act => act.image);

  /** Het fotootje voor een act in een lijst. Zolang geen enkele act een foto
   *  heeft blijft de lijst zoals hij was; anders krijgt een act zonder foto
   *  zijn beginletter, zodat de rij recht blijft. */
  function thumb(act) {
    if (!hasPhotos()) return null;
    if (act.image) return picture(act.image, "act-thumb");
    return h("span", { class: "act-thumb letter", "aria-hidden": "true", text: act.name.trim().charAt(0).toUpperCase() });
  }

  /** De knop Luisteren: alleen Spotify of YouTube (het beheer laat niets
   *  anders toe; hier nog een keer, voor het geval dat). */
  function listenButton(act) {
    let host = "";
    try {
      const url = new URL(act.listen || "");
      if (url.protocol === "https:") host = url.hostname;
    } catch (error) {
      host = "";
    }
    const spotify = ["open.spotify.com", "spotify.link"].includes(host);
    const youtube = ["youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"].includes(host);
    if (!spotify && !youtube) return null;
    return h(
      "a",
      { class: "button listen", href: act.listen, target: "_blank", rel: "noopener noreferrer", "aria-label": `${spotify ? "Luister op Spotify" : "Kijk op YouTube"} (opent in een nieuw venster)` },
      icon("speel", 20),
      h("span", { text: spotify ? "Luister op Spotify" : "Kijk op YouTube" }),
    );
  }

  function actRow(act, { showDay = false } = {}) {
    const place = stage(act.stage);
    const day = dayById(act.day);
    const overlap = overlapsOf(act);
    const moment = now();
    const playing = at(act.start) <= moment && moment < endOf(act);
    const past = endOf(act) <= moment;
    return h(
      "li",
      { class: `act-row${past ? " past" : ""}${playing ? " playing" : ""}` },
      h(
        "a",
        { class: "act-link", href: `#/act/${act.id}` },
        h("span", { class: "time" }, playing ? h("span", { class: "now-badge", text: "Nu" }) : act.start_label),
        thumb(act),
        h(
          "span",
          { class: "act-main" },
          h("strong", { text: act.name }),
          act.tribute ? h("span", { class: "tribute small", text: `Tribute: ${act.tribute}` }) : null,
          h(
            "span",
            { class: "muted small" },
            place ? h("span", { class: "dot", dataset: { color: place.color } }) : null,
            [showDay && day ? shortDay(day) : null, place ? place.name : null].filter(Boolean).join(" · ") || " ",
          ),
          overlap.length ? h("span", { class: "warn small", text: `Overlapt met ${overlap.map(item => item.name).join(", ")}` }) : null,
        ),
      ),
      favButton(act),
    );
  }

  function quickLinks() {
    const link = (href, iconName, label, extra) => h("a", { class: "quick", href }, extra || icon(iconName, 22), h("span", { text: label }));
    const hasPacking = info("paklijst").length > 0;
    return h(
      "div",
      { class: "quick-grid" },
      link("#/info", "munt", "Munten", h("strong", { class: "price", text: "€1,99" })),
      link("#/kaart/hulp", "hulp", "EHBO"),
      link("#/kaart/voorziening", "toilet", "Toilet"),
      link(stalls().length ? "#/menu" : "#/kaart/eten", "eten", "Eten"),
      link("#/schema", "hart", "Mijn schema"),
      data.map ? link(meetingPoint ? `#/plek/${meetingPoint.x}/${meetingPoint.y}` : "#/kaart", "plek", "Onze plek") : null,
      cantusDay() ? link("#/liedboek", "liedboek", "Liedboek") : hasPacking ? link("#/info/paklijst", "paklijst", "Paklijst") : link("#/info", "info", "Info"),
      // Zoeken staat ook bovenin; de speurtocht krijgt hier zijn vaste plek.
      hasHunt() && !huntOver() ? link("#/robot", "robot", "Speurtocht") : link("#/zoek", "zoek", "Zoeken"),
    );
  }

  /** Hoe ver een act is: een balk die vol loopt. */
  function progressBar(act, moment) {
    const start = at(act.start);
    const share = Math.min(100, Math.max(0, ((moment - start) / (endOf(act) - start)) * 100));
    const fill = h("span");
    fill.style.width = `${share.toFixed(1)}%`;
    const left = Math.max(0, Math.round((endOf(act) - moment) / 60000));
    return h("div", { class: "progress", role: "img", "aria-label": `Nog ${left} minuten` }, fill);
  }

  /** Nu en straks per podium, op een dag met meer dan één podium: per podium
   *  wat er nu speelt en wat erna komt. Een podium waar niets meer komt valt weg. */
  function nowAndNext(today, moment) {
    const ids = [...new Set(today.map(act => act.stage))];
    if (ids.length < 2) return null;
    const order = (data.stages || []).map(item => item.id);
    ids.sort((a, b) => (order.indexOf(a) + 1 || 999) - (order.indexOf(b) + 1 || 999));
    const rows = [];
    for (const id of ids) {
      const acts = today.filter(act => act.stage === id).sort((a, b) => at(a.start) - at(b.start));
      const playing = acts.find(act => at(act.start) <= moment && moment < endOf(act));
      const next = acts.find(act => at(act.start) > moment);
      if (!playing && !next) continue;
      const place = stage(id);
      // Bij wat straks begint ook hoe lang nog, als dat binnen twee uur is.
      const soon = act => (act && at(act.start) - moment < 2 * 3600000 ? h("span", { class: "stage-until", text: untilLabel(at(act.start), moment) }) : null);
      const line = (act, label) =>
        act
          ? h(
              "a",
              { class: "stage-line", href: `#/act/${act.id}` },
              h("span", { class: label === "Nu" ? "now-badge" : "time", text: label === "Nu" ? "Nu" : act.start_label }),
              h("span", { class: "stage-act" }, h("span", { text: act.name }), label === "Nu" ? null : soon(act)),
              favourites.has(act.id) ? icon("hart", 16) : null,
            )
          : h("span", { class: "stage-line muted small" }, label === "Nu" ? "Nu even niets" : "Daarna niets meer");
      rows.push(
        h(
          "li",
          { class: "stage-card" },
          h("p", { class: "label stage-name" }, place ? h("span", { class: "dot", dataset: { color: place.color } }) : null, place ? place.name : "Podium"),
          line(playing, "Nu"),
          line(next, "Straks"),
        ),
      );
    }
    if (!rows.length) return h("section", { class: "block" }, h("h2", { class: "label", text: "Straks" }), h("p", { class: "muted", text: "Dit was het voor vandaag." }));
    return h("section", { class: "block" }, h("h2", { class: "label", text: "Per podium" }), h("ul", { class: "list stage-now" }, rows));
  }

  /** De eerstvolgende favoriet, als kaartje op Nu. */
  function nextFavouriteCard(moment) {
    const act = nextFavourite(moment);
    if (!act) return null;
    const place = stage(act.stage);
    return h(
      "a",
      { class: "card next-fav", href: `#/act/${act.id}` },
      h("span", { class: "next-fav-icon" }, icon("hart", 20)),
      h(
        "span",
        { class: "next-fav-main" },
        h("span", { class: "label", text: "Jouw volgende favoriet" }),
        h("strong", { text: act.name }),
        h("span", { class: "muted small", text: [untilLabel(at(act.start), moment), place ? place.name : null].filter(Boolean).join(" · ") }),
      ),
      icon("verder", 18),
    );
  }

  /** Aftellen tot het festival: dagen, uren en minuten. */
  function countdown(target, moment) {
    let left = Math.max(0, Math.floor((target - moment) / 60000));
    const parts = [];
    const daysLeft = Math.floor(left / 1440);
    left -= daysLeft * 1440;
    const hoursLeft = Math.floor(left / 60);
    const minutes = left - hoursLeft * 60;
    if (daysLeft) parts.push([daysLeft, daysLeft === 1 ? "dag" : "dagen"]);
    parts.push([hoursLeft, "uur"], [minutes, "min"]);
    return h(
      "div",
      { class: "countdown", role: "timer", "aria-label": parts.map(([value, unit]) => `${value} ${unit}`).join(", ") },
      parts.map(([value, unit]) => h("span", { class: "count-box" }, h("strong", { text: String(value) }), h("span", { text: unit }))),
    );
  }

  /** De dagen als kaartjes naast elkaar: foto, kleur van de dag, datum en
   *  openingstijden. Veeg opzij voor de volgende. */
  function dayCards() {
    return h(
      "ul",
      { class: "day-cards", role: "list" },
      days().map(day => {
        return h(
          "li",
          {},
          h(
            "a",
            { class: `day-card tone-${toneOf(day)}${day.image ? " has-photo" : ""}`, href: `#/timetable/${day.id}` },
            picture(day.image, "day-card-bg"),
            day.image ? h("span", { class: "day-card-shade" }) : null,
            h("span", { class: "day-chip", text: shortDay(day) }),
            h("strong", { class: "day-card-name", text: day.name }),
            h("span", { class: "small", text: [longDay(day), hours(day)].filter(Boolean).join(" · ") }),
          ),
        );
      }),
    );
  }

  function nowScreen() {
    const moment = now();
    const live = liveDay(moment);
    const parts = [];
    // Het bedankscherm heeft de sponsoren al onderaan staan.
    let thanked = false;
    if (profile.naam) parts.push(h("p", { class: "greeting", text: `Hoi ${profile.naam}!` }));
    parts.push(feedbackCard(moment));
    parts.push(parkedCard(moment));

    if (live) {
      const today = actsOf(live.id);
      const playing = today.filter(act => at(act.start) <= moment && moment < endOf(act));
      if (playing.length) {
        playing.forEach((act, index) => {
          const place = stage(act.stage);
          const photo = index === 0 ? act.image || live.image : null;
          parts.push(
            hero(
              photo,
              live,
              index === 0 ? "" : "small",
              h("p", { class: "eyebrow" }, h("span", { class: "live-dot" }), place ? `Nu op ${place.name}` : "Nu"),
              h("a", { class: "hero-name", href: `#/act/${act.id}`, text: act.name }),
              act.tribute ? h("p", { class: "hero-sub", text: `Tribute: ${act.tribute}` }) : null,
              progressBar(act, moment),
              h("div", { class: "hero-foot" }, h("span", { text: `${act.start_label}${act.end_label ? `–${act.end_label}` : ""}` }), favButton(act, photo ? "" : "dark")),
            ),
          );
        });
      } else {
        parts.push(hero(live.image, live, "", h("p", { class: "eyebrow", text: live.name }), h("p", { class: "hero-name", text: "Het terrein is open" }), h("p", { text: live.closes ? `Tot ${clock(at(live.closes))}` : "" })));
      }
      parts.push(nextFavouriteCard(moment));
      const perStage = nowAndNext(today, moment);
      if (perStage) {
        parts.push(perStage);
      } else {
        const later = today.filter(act => at(act.start) > moment).slice(0, 4);
        parts.push(
          h(
            "section",
            { class: "block" },
            h("h2", { class: "label", text: "Straks" }),
            later.length ? h("ul", { class: "list" }, later.map(act => actRow(act))) : h("p", { class: "muted", text: "Dit was het voor vandaag." }),
          ),
        );
      }
    } else {
      const next = nextDay(moment);
      if (next) {
        const opens = opensOf(next);
        const daysLeft = Math.round((dayDate(next) - new Date(`${isoDate(moment)}T12:00:00Z`)) / 86400000);
        const when = sameCalendarDay(opens, moment)
          ? `Vandaag vanaf ${clock(opens)}`
          : daysLeft === 1
            ? `Morgen vanaf ${clock(opens)}`
            : `Nog ${daysLeft} dagen`;
        parts.push(
          hero(
            coverOf(next, moment),
            next,
            "",
            h("p", { class: "eyebrow", text: next.name }),
            // Binnen een maand telt de app af, tot op de minuut.
            h("p", { class: "hero-name", text: opens - moment < 31 * 86400000 && daysLeft > 1 ? "Het aftellen is begonnen" : when }),
            opens - moment < 31 * 86400000 ? countdown(opens, moment) : null,
            h("p", { text: `${longDay(next)}${hours(next) ? ` · ${hours(next)}` : ""}` }),
          ),
        );
        parts.push(nextFavouriteCard(moment));
        if (days().length > 1) {
          parts.push(
            h(
              "section",
              { class: "block" },
              h("h2", { class: "label", text: data.edition || "Programma" }),
              dayCards(),
            ),
          );
        }
      } else if (days().length) {
        parts.push(farewellParts(moment));
        thanked = true;
      } else {
        parts.push(empty("Het programma volgt", "Zodra de dagen en tijden bekend zijn, staan ze hier."));
      }
      const mine = acts().filter(act => favourites.has(act.id) && endOf(act) > moment).slice(0, 5);
      if (mine.length) {
        parts.push(
          h(
            "section",
            { class: "block" },
            h("div", { class: "label-row" }, h("h2", { class: "label", text: "Jouw favorieten" }), h("a", { class: "more", href: "#/schema", text: "Mijn schema" })),
            h("ul", { class: "list" }, mine.map(act => actRow(act, { showDay: true }))),
          ),
        );
      }
    }
    parts.push(quickLinks());
    if (!thanked) parts.push(sponsorStrip());
    return h("main", { class: "screen" }, parts);
  }

  // --- Timetable ---------------------------------------------------------------

  function timetableScreen(arg) {
    const all = days();
    if (!all.length) return h("main", { class: "screen" }, title("Timetable"), empty("Line-up volgt", "De acts en tijden komen hier zodra ze bekend zijn."));
    const chosen = dayById(Number(arg)) || dayById(ttState.day) || defaultDay();
    ttState.day = chosen.id;
    const list = actsOf(chosen.id).filter(act => !ttState.onlyFavourites || favourites.has(act.id));
    // Elk podium apart, niet door elkaar: vrijdag twee, zaterdag vier.
    const columns = stagesOf(chosen.id);
    if (!columns.some(column => stageKey(column.id) === ttState.stage)) ttState.stage = "";
    const pickedStages = ttState.stage ? columns.filter(column => stageKey(column.id) === ttState.stage) : columns;
    const visible = list.filter(act => pickedStages.some(column => column.id === stageOf(act)));
    const favCount = acts().filter(act => favourites.has(act.id)).length;
    const setView = view => {
      ttState.view = view;
      store.set("weergave", view);
      render();
    };
    const grid = ttState.view === "schema" && actsOf(chosen.id).length;
    return h(
      "main",
      { class: "screen" },
      h(
        "div",
        { class: "title-row" },
        title("Timetable"),
        h(
          "div",
          { class: "view-toggle", role: "group", "aria-label": "Weergave" },
          h("button", { type: "button", "aria-pressed": ttState.view === "lijst" ? "true" : "false", "aria-label": "Als lijst", onclick: () => setView("lijst") }, icon("schema", 20)),
          h("button", { type: "button", "aria-pressed": ttState.view === "schema" ? "true" : "false", "aria-label": "Als blokkenschema", onclick: () => setView("schema") }, icon("raster", 20)),
        ),
      ),
      h(
        "div",
        { class: "segmented", role: "group", "aria-label": "Dag" },
        all.map(day =>
          h("a", { href: `#/timetable/${day.id}`, class: `segment tone-${toneOf(day)}`, "aria-current": day.id === chosen.id ? "true" : null }, h("span", { class: "small", text: shortDay(day) }), h("strong", { text: day.name.replace(/^KOZ[- ]/i, "") })),
        ),
      ),
      h("p", { class: "muted small", text: [chosen.name, hours(chosen)].filter(Boolean).join(" · ") }),
      h(
        "div",
        { class: "chips wrap", role: "group", "aria-label": "Welke acts" },
        h("button", { type: "button", class: "chip", "aria-pressed": ttState.onlyFavourites ? "false" : "true", onclick: () => { ttState.onlyFavourites = false; render(); } }, "Alles"),
        h("button", { type: "button", class: "chip", "aria-pressed": ttState.onlyFavourites ? "true" : "false", onclick: () => { ttState.onlyFavourites = true; render(); } }, `Mijn favorieten${favCount ? ` (${favCount})` : ""}`),
        favCount ? h("a", { class: "chip ghost", href: "#/schema" }, icon("hart", 16), "Mijn schema") : null,
      ),
      columns.length > 1
        ? h(
            "div",
            { class: "chips scroll", role: "group", "aria-label": "Podium" },
            [{ id: "", name: "Alle podia" }, ...columns].map(column => {
              const key = column.id === "" ? "" : stageKey(column.id);
              return h(
                "button",
                { type: "button", class: "chip", "aria-pressed": ttState.stage === key ? "true" : "false", onclick: () => { ttState.stage = key; render(); } },
                column.color ? h("span", { class: "dot", dataset: { color: column.color } }) : null,
                column.name,
              );
            }),
          )
        : null,
      grid
        ? gridView(chosen, ttState.onlyFavourites, pickedStages)
        : visible.length && pickedStages.length === 1
        ? h("ul", { class: "list" }, visible.map(act => actRow(act)))
        : visible.length
        ? pickedStages.map(column => {
            const own = visible.filter(act => stageOf(act) === column.id);
            if (!own.length) return null;
            return h(
              "section",
              { class: "stage-block" },
              h("h2", { class: "stage-title" }, h("span", { class: "dot", dataset: { color: column.color } }), column.name),
              h("ul", { class: "list" }, own.map(act => actRow(act))),
            );
          })
        : ttState.onlyFavourites
          ? empty("Nog geen favorieten", "Tik op het hartje bij een act. Je favorieten blijven op je telefoon.")
          : empty("Line-up volgt", "Voor deze dag staan er nog geen acts."),
    );
  }

  function actScreen(id) {
    const act = acts().find(item => item.id === id);
    if (!act) return h("main", { class: "screen" }, empty("Niet gevonden", "Deze act staat niet (meer) in het programma."));
    const place = stage(act.stage);
    const day = dayById(act.day);
    const overlap = overlapsOf(act);
    return h(
      "main",
      { class: "screen" },
      h("a", { class: "back", href: `#/timetable/${act.day}` }, icon("terug", 18), "Timetable"),
      act.image ? h("div", { class: "act-cover" }, h("img", { class: "act-photo", src: act.image, alt: "" }), h("span", { class: "act-cover-shade" })) : null,
      h("div", { class: `act-head${act.image ? " on-cover" : ""}` }, h("div", {}, act.tribute ? h("p", { class: `tribute-chip tone-${toneOf(day)}`, text: `Tribute: ${act.tribute}` }) : null, h("h1", { text: act.name })), favButton(act)),
      h("p", { class: "muted", text: [day ? longDay(day) : null, `${act.start_label}${act.end_label ? `–${act.end_label}` : ""}`, place ? place.name : null].filter(Boolean).join(" · ") }),
      overlap.length ? h("p", { class: "card warn-card", text: `Overlapt met ${overlap.map(item => item.name).join(", ")}.` }) : null,
      act.description ? paragraphs(act.description) : null,
      listenButton(act),
      h(
        "div",
        { class: "action-row" },
        place && place.poi ? h("a", { class: "button", href: `#/punt/${place.poi}` }, icon("kaart", 20), h("span", { text: "Op de kaart" })) : null,
        h("button", { type: "button", class: "button ghost", onclick: () => downloadCalendar([act], `koz-${act.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "act"}`) }, icon("agenda", 20), h("span", { text: "In je agenda" })),
        h("button", { type: "button", class: "button ghost", onclick: event => share(act.name, `${act.name} op ${data.edition || "KOZ Festival"}: ${day ? longDay(day) : ""} ${act.start_label}${place ? `, ${place.name}` : ""}`, shareUrl(`#/act/${act.id}`), event.currentTarget) }, icon("delen", 20), h("span", { text: "Delen" })),
      ),
      relatedActs("Daarna op " + (place ? place.name : "dit podium"), place ? actsOf(act.day).filter(other => other.stage === act.stage && at(other.start) >= endOf(act)).slice(0, 2) : []),
      relatedActs("Tegelijk elders", sameTime(act).filter(other => other.stage !== act.stage)),
    );
  }

  function relatedActs(heading, list) {
    if (!list.length) return null;
    return h("section", { class: "block" }, h("h2", { class: "label", text: heading }), h("ul", { class: "list" }, list.map(other => actRow(other))));
  }

  /** De podia van een dag, in de volgorde van het beheer; acts zonder podium onder "Overig". */
  function stagesOf(dayId) {
    const stageIds = new Set(actsOf(dayId).map(act => stageOf(act)));
    const stages = ((data && data.stages) || []).filter(item => stageIds.has(item.id));
    return stageIds.has(null) ? [...stages, { id: null, name: "Overig", color: "#B9B0D6" }] : stages;
  }

  /** Het podium van een act; een podium dat niet (meer) in het pakket staat telt als geen. */
  const stageOf = act => (stage(act.stage) ? act.stage : null);
  const stageKey = id => (id === null ? "overig" : String(id));

  // --- Blokkenschema ---------------------------------------------------------------

  const PX_PER_MIN = 1.6;
  const GRID_PAD = 10; // ruimte boven en onder, zodat de eerste en laatste tijd heel blijven

  /** De dag als blokkenschema: een kolom per podium, de tijd van boven naar beneden. */
  function gridView(day, onlyFavourites, columns = stagesOf(day.id)) {
    const dayActs = actsOf(day.id).filter(act => columns.some(column => column.id === stageOf(act)));
    if (!dayActs.length) return empty("Line-up volgt", "Voor dit podium staan er nog geen acts.");
    const first = new Date(Math.min(...dayActs.map(act => at(act.start).getTime())));
    const last = new Date(Math.max(...dayActs.map(act => endOf(act).getTime())));
    // Op het hele uur beginnen en eindigen.
    // Het hele uur in Nederlandse tijd, ook op een telefoon in een andere tijdzone.
    const begin = new Date(first.getTime() - (Number(fmt({ minute: "numeric" }, first)) * 60000) - first.getSeconds() * 1000 - first.getMilliseconds());
    const end = new Date(Math.ceil(last.getTime() / 3600000) * 3600000);
    const height = ((end - begin) / 60000) * PX_PER_MIN + 2 * GRID_PAD;
    const offset = moment => GRID_PAD + ((moment - begin) / 60000) * PX_PER_MIN;

    const times = h("div", { class: "grid-times" });
    times.style.height = `${height}px`;
    for (let hour = new Date(begin); hour <= end; hour = new Date(hour.getTime() + 3600000)) {
      const label = h("span", { text: clock(hour) });
      label.style.top = `${offset(hour)}px`;
      times.append(label);
    }

    const body = h("div", { class: "grid-body" });
    body.style.height = `${height}px`;
    body.style.setProperty("--cols", String(columns.length));
    const moment = now();
    columns.forEach((column, index) => {
      const lane = h("div", { class: "grid-lane" });
      lane.style.gridColumn = String(index + 1);
      for (const act of dayActs.filter(item => stageOf(item) === column.id)) {
        const fav = favourites.has(act.id);
        const block = h(
          "a",
          {
            class: `grid-act${fav ? " is-fav" : ""}${endOf(act) <= moment ? " past" : ""}${onlyFavourites && !fav ? " faded" : ""}${overlapsOf(act).length ? " clash" : ""}`,
            href: `#/act/${act.id}`,
            dataset: { color: column.color },
          },
          h("strong", { text: act.name }),
          h("span", { text: `${act.start_label}${act.end_label ? `–${act.end_label}` : ""}` }),
        );
        block.style.top = `${offset(at(act.start))}px`;
        block.style.height = `${Math.max(28, offset(endOf(act)) - offset(at(act.start)) - 2)}px`;
        lane.append(block);
      }
      body.append(lane);
    });
    if (moment > begin && moment < end) {
      const line = h("div", { class: "grid-now", "aria-hidden": "true" });
      line.style.top = `${offset(moment)}px`;
      body.append(line);
    }

    const head = h(
      "div",
      { class: "grid-head" },
      columns.map(column => h("span", {}, h("span", { class: "dot", dataset: { color: column.color } }), column.name)),
    );
    head.style.setProperty("--cols", String(columns.length));
    const scroller = h("div", { class: "grid-scroll", tabindex: "0", "aria-label": `Blokkenschema ${day.name}` }, h("div", { class: "grid-inner" }, h("div", { class: "grid-corner" }), head, times, body));
    scroller.firstChild.style.setProperty("--cols", String(columns.length));
    return scroller;
  }

  // --- Mijn schema -----------------------------------------------------------------

  /** Je favorieten over alle dagen, of een gedeeld schema van een ander (#/schema/12.15.20). */
  function scheduleScreen(arg) {
    const shared = arg
      ? [...new Set(arg.split(/[.,]/).map(Number).filter(Number.isInteger))].map(id => acts().find(act => act.id === id)).filter(Boolean)
      : null;
    if (shared) {
      const fresh = shared.filter(act => !favourites.has(act.id));
      return h(
        "main",
        { class: "screen" },
        h("a", { class: "back", href: "#/schema" }, icon("terug", 18), "Mijn schema"),
        title("Gedeeld schema", shared.length ? `${shared.length} act${shared.length === 1 ? "" : "s"} van iemand uit je groep.` : ""),
        shared.length
          ? [
              h("ul", { class: "list" }, shared.map(act => actRow(act, { showDay: true }))),
              fresh.length
                ? h(
                    "button",
                    {
                      type: "button",
                      class: "button",
                      onclick: () => {
                        fresh.forEach(act => favourites.add(act.id));
                        store.set("favorieten", [...favourites]);
                        syncPush();
                        location.hash = "#/schema";
                      },
                    },
                    icon("hart", 20),
                    `Neem ${fresh.length === shared.length ? "alles" : `de ${fresh.length} nieuwe`} over`,
                  )
                : h("p", { class: "card muted", text: "Deze acts staan al allemaal in jouw favorieten." }),
            ]
          : empty("Niets gevonden", "Deze acts staan niet (meer) in het programma."),
      );
    }

    const moment = now();
    const mine = acts().filter(act => favourites.has(act.id));
    const upcoming = mine.filter(act => endOf(act) > moment);
    const clashes = mine.filter(act => overlapsOf(act).length).length;
    const sections = days()
      .map(day => [day, mine.filter(act => act.day === day.id)])
      .filter(([, list]) => list.length)
      .map(([day, list]) => h("section", { class: "block" }, h("h2", { class: "label", text: `${shortDay(day)} · ${day.name}` }), h("ul", { class: "list" }, list.map(act => actRow(act)))));
    return h(
      "main",
      { class: "screen" },
      h("a", { class: "back", href: "#/timetable" }, icon("terug", 18), "Timetable"),
      title("Mijn schema", mine.length ? `${mine.length} favoriet${mine.length === 1 ? "" : "en"}${clashes ? `, ${clashes} overlappen` : ""}.` : null),
      mine.length
        ? [
            h(
              "div",
              { class: "action-row" },
              h("button", { type: "button", class: "button ghost", disabled: upcoming.length ? null : true, onclick: () => downloadCalendar(upcoming, "koz-mijn-schema") }, icon("agenda", 20), h("span", { text: "In je agenda" })),
              h("button", { type: "button", class: "button ghost", onclick: event => share("Mijn KOZ-schema", `Mijn favorieten op ${data.edition || "KOZ Festival"}. Open de link om ze over te nemen.`, shareUrl(`#/schema/${mine.map(act => act.id).join(".")}`), event.currentTarget) }, icon("delen", 20), h("span", { text: "Delen met je groep" })),
            ),
            h("a", { class: "button poster-link", href: "#/poster" }, icon("ster", 20), h("span", { text: "Maak je affiche" })),
            sections,
          ]
        : empty("Nog geen favorieten", "Tik in de timetable op het hartje bij een act. Dan staat hier je eigen schema, met een waarschuwing als twee acts tegelijk zijn."),
    );
  }

  // --- Poster: mijn line-up ------------------------------------------------------
  // Van je favorieten maakt de app een affiche om te bewaren of te delen. Het
  // plaatje ontstaat op de telefoon zelf (een canvas); er gaat niets naar KOZ.

  const POSTER_W = 1080;
  const POSTER_H = 1920;
  const TONE_HEX = { roze: "#FF4F81", mint: "#2ED3B7", geel: "#FFC43D", lila: "#B79BFF" };
  const HEAD_FONT = '"Bricolage Grotesque", system-ui, sans-serif';

  const loadImage = src =>
    new Promise(resolve => {
      if (!src) return resolve(null);
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => resolve(null);
      img.src = src;
    });

  /** Tekent een foto vullend in een vak (zoals object-fit: cover). */
  function drawCover(ctx, img, x, y, w, hgt) {
    const scale = Math.max(w / img.naturalWidth, hgt / img.naturalHeight);
    const sw = w / scale;
    const sh = hgt / scale;
    // Iets boven het midden: op een bandfoto staan de gezichten meestal hoog.
    ctx.drawImage(img, (img.naturalWidth - sw) / 2, (img.naturalHeight - sh) * 0.35, sw, sh, x, y, w, hgt);
  }

  /** Verdeelt de namen van één dag over regels. Een naam blijft bij elkaar
   *  als hij op een regel past; een heel lange naam loopt per woord door op
   *  de volgende regel. Geeft regels van [{text, width, cont}] terug; ``cont``
   *  is een vervolg van dezelfde naam (een spatie ervoor, geen stip). */
  function posterLines(ctx, names, size, width) {
    ctx.font = `800 ${size}px ${HEAD_FONT}`;
    const dot = size * 0.9;
    const space = size * 0.26;
    const lines = [];
    let line = [];
    let used = 0;
    const put = (text, cont) => {
      while (ctx.measureText(text).width > width && text.length > 4) text = `${text.slice(0, -2).trimEnd()}…`;
      const w = ctx.measureText(text).width;
      const gap = line.length ? (cont ? space : dot) : 0;
      if (line.length && used + gap + w > width) {
        lines.push(line);
        line = [];
        used = 0;
      }
      used += (line.length ? gap : 0) + w;
      line.push({ text, width: w, cont: cont && line.length > 0 });
    };
    for (const name of names) {
      const text = name.toUpperCase();
      if (ctx.measureText(text).width <= width) put(text, false);
      else text.split(/\s+/).forEach((word, index) => put(word, index > 0));
    }
    if (line.length) lines.push(line);
    return lines;
  }

  async function drawPoster(canvas, mine) {
    canvas.width = POSTER_W;
    canvas.height = POSTER_H;
    const ctx = canvas.getContext("2d");
    const margin = 72;
    const inner = POSTER_W - margin * 2;
    try {
      await Promise.all([document.fonts.load(`800 80px ${HEAD_FONT}`), document.fonts.load(`600 40px ${HEAD_FONT}`)]);
    } catch (error) {
      /* zonder het eigen lettertype tekent de telefoon met zijn eigen letter */
    }
    const sections = days()
      .map(day => ({ day, names: mine.filter(act => act.day === day.id).map(act => act.name) }))
      .filter(section => section.names.length);
    const photos = (await Promise.all([...new Set(mine.map(act => act.image).filter(Boolean))].slice(0, 3).map(loadImage))).filter(Boolean);
    const logoImg = await loadImage(LOGO);

    // Achtergrond: donker met een gloed, zoals de app zelf.
    ctx.fillStyle = "#160F2E";
    ctx.fillRect(0, 0, POSTER_W, POSTER_H);
    const glow = (x, y, r, color) => {
      const g = ctx.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, color);
      g.addColorStop(1, "rgba(22,15,46,0)");
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, POSTER_W, POSTER_H);
    };
    glow(120, 700, 900, "rgba(255,79,129,0.30)");
    glow(1000, 1700, 900, "rgba(183,155,255,0.26)");

    // Bovenaan de foto's van je favorieten, met een verloop naar het donker.
    // Met veel favorieten is de foto lager: de namen hebben de ruimte nodig.
    const top = photos.length ? (mine.length > 14 ? 400 : 620) : 0;
    if (photos.length) {
      const each = POSTER_W / photos.length;
      photos.forEach((img, index) => drawCover(ctx, img, Math.round(index * each), 0, Math.ceil(each), top));
      const shade = ctx.createLinearGradient(0, 0, 0, top);
      shade.addColorStop(0, "rgba(22,15,46,0.35)");
      shade.addColorStop(0.55, "rgba(22,15,46,0.25)");
      shade.addColorStop(1, "#160F2E");
      ctx.fillStyle = shade;
      ctx.fillRect(0, 0, POSTER_W, top + 1);
    }
    if (logoImg) {
      const w = 210;
      ctx.drawImage(logoImg, margin, 64, w, (w * logoImg.naturalHeight) / logoImg.naturalWidth);
    }

    // De kop.
    let y = photos.length ? top - 40 : 330;
    ctx.textBaseline = "alphabetic";
    ctx.fillStyle = "#FFFFFF";
    ctx.font = `800 132px ${HEAD_FONT}`;
    ctx.fillText("MIJN", margin, y);
    y += 124;
    ctx.fillStyle = TONE_HEX.geel;
    ctx.fillText("LINE-UP", margin, y);
    y += 64;
    ctx.fillStyle = "rgba(255,255,255,0.78)";
    ctx.font = `600 40px ${HEAD_FONT}`;
    const owner = profile.naam ? `van ${profile.naam} · ` : "";
    ctx.fillText([...`${owner}${data.edition || "KOZ Festival"}`].slice(0, 44).join(""), margin, y);
    y += 70;

    // De dagen. De letter krimpt tot alles past.
    const footer = 150;
    const room = POSTER_H - footer - y;
    let size = 92;
    let plan;
    for (;;) {
      const label = Math.max(34, Math.round(size * 0.42));
      plan = sections.map(section => ({ ...section, label, lines: posterLines(ctx, section.names, size, inner) }));
      const height = plan.reduce((sum, section) => sum + label * 1.9 + section.lines.length * size * 1.12 + size * 0.55, 0);
      if (height <= room || size <= 26) break;
      size -= 4;
    }
    // Past het zelfs met de kleinste letter niet, dan staat er eerlijk bij
    // hoeveel acts er niet meer op konden.
    const limit = POSTER_H - footer - 50;
    let drawn = 0;
    let full = false;
    for (const section of plan) {
      const color = TONE_HEX[toneOf(section.day)];
      if (full || y + section.label * 1.9 + size * 1.12 > limit) {
        full = true;
        break;
      }
      ctx.fillStyle = color;
      ctx.font = `800 ${section.label}px ${HEAD_FONT}`;
      y += section.label * 1.3;
      ctx.fillText(`${shortDay(section.day)} · ${section.day.name}`.toUpperCase(), margin, y);
      y += section.label * 0.6;
      ctx.font = `800 ${size}px ${HEAD_FONT}`;
      for (const line of section.lines) {
        if (y + size * 1.12 > limit) {
          full = true;
          break;
        }
        y += size * 1.12;
        let x = margin;
        line.forEach((word, index) => {
          if (index && word.cont) {
            x += size * 0.26;
          } else if (index) {
            ctx.fillStyle = color;
            ctx.beginPath();
            ctx.arc(x + size * 0.45, y - size * 0.34, size * 0.11, 0, Math.PI * 2);
            ctx.fill();
            x += size * 0.9;
          }
          if (!word.cont) drawn += 1;
          ctx.fillStyle = "#FFFFFF";
          ctx.fillText(word.text, x, y);
          x += word.width;
        });
      }
      y += size * 0.55;
    }
    const total = plan.reduce((sum, section) => sum + section.names.length, 0);
    if (full && total > drawn) {
      ctx.fillStyle = "rgba(255,255,255,0.78)";
      ctx.font = `600 34px ${HEAD_FONT}`;
      ctx.fillText(`en nog ${total - drawn} in de KOZ-app`, margin, POSTER_H - footer - 6);
    }

    // Onderaan: waar je dit zelf maakt.
    ctx.fillStyle = "rgba(255,255,255,0.16)";
    ctx.fillRect(margin, POSTER_H - footer + 20, inner, 3);
    ctx.fillStyle = "#FFFFFF";
    ctx.font = `800 40px ${HEAD_FONT}`;
    ctx.fillText("koz-festival.nl", margin, POSTER_H - 84);
    ctx.fillStyle = "rgba(255,255,255,0.7)";
    ctx.font = `600 30px ${HEAD_FONT}`;
    ctx.fillText("Maak je eigen line-up in de KOZ-app", margin, POSTER_H - 40);
  }

  const posterBlob = canvas => new Promise(resolve => canvas.toBlob(resolve, "image/png"));

  function posterScreen() {
    // Alleen acts van een dag die (nog) in het programma staat.
    const shown = new Set(days().map(day => day.id));
    const mine = acts().filter(act => favourites.has(act.id) && shown.has(act.day));
    if (!mine.length) {
      return h(
        "main",
        { class: "screen" },
        h("a", { class: "back", href: "#/schema" }, icon("terug", 18), "Mijn schema"),
        title("Mijn line-up"),
        empty("Nog geen favorieten", "Tik in de timetable op het hartje bij de acts die je wilt zien. Daarna maak je hier je eigen affiche."),
        h("a", { class: "button", href: "#/timetable" }, icon("timetable", 20), "Naar de timetable"),
      );
    }
    const canvas = h("canvas", { class: "poster", role: "img", "aria-label": `Affiche met jouw line-up: ${mine.map(act => act.name).join(", ")}` });
    const fileName = "mijn-koz-line-up.png";
    const status = h("p", { class: "muted small poster-status", role: "status", text: "Je affiche wordt gemaakt…" });
    const save = h("button", { type: "button", class: "button ghost", disabled: true }, icon("download", 20), h("span", { text: "Bewaren" }));
    const send = h("button", { type: "button", class: "button", disabled: true }, icon("delen", 20), h("span", { text: "Delen" }));
    const buttons = h("div", { class: "action-row" }, send, save);
    // Het plaatje staat klaar vóór je tikt: een iPhone laat delen alleen toe
    // als het meteen op de tik volgt.
    let file = null;
    const download = () => {
      const link = h("a", { href: URL.createObjectURL(file), download: fileName });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 10000);
      status.textContent = "Bewaard als plaatje bij je downloads of foto's.";
    };
    save.onclick = () => file && download();
    send.onclick = () => {
      if (!file) return;
      if (!(navigator.canShare && navigator.canShare({ files: [file] }))) return download();
      navigator.share({ files: [file], title: "Mijn KOZ line-up" }).catch(error => {
        if (!error || error.name !== "AbortError") download();
      });
    };
    const failed = () => {
      status.textContent = "Het affiche maken lukt niet op deze telefoon.";
      canvas.remove();
      buttons.remove();
    };
    drawPoster(canvas, mine)
      .then(() => posterBlob(canvas))
      .then(blob => {
        if (!blob) return failed();
        file = new File([blob], fileName, { type: "image/png" });
        save.disabled = false;
        send.disabled = false;
        status.textContent = "Klaar. Bewaar je affiche of deel het met je groep.";
      })
      .catch(failed);
    return h(
      "main",
      { class: "screen" },
      h("a", { class: "back", href: "#/schema" }, icon("terug", 18), "Mijn schema"),
      title("Mijn line-up", `Jouw affiche met ${mine.length} favoriet${mine.length === 1 ? "" : "en"}. Andere acts erop? Tik in de timetable op het hartje.`),
      canvas,
      status,
      buttons,
    );
  }

  // --- Kaart -------------------------------------------------------------------

  function crowdTag(poi) {
    const crowd = crowdOf(poi);
    return crowd ? h("span", { class: `crowd-tag ${crowd}`, text: CROWD_LABELS[crowd] }) : null;
  }

  function setMeetingPoint(point) {
    meetingPoint = cleanPoint(point);
    if (meetingPoint) store.set("plek", meetingPoint);
    else store.remove("plek");
  }

  function setParked(value) {
    parked = cleanParked(value);
    if (parked) store.set("parkeer", parked);
    else store.remove("parkeer");
  }

  const GPS_ERRORS = {
    1: "Je gaf geen toestemming voor je locatie. Zet die aan in je instellingen, of schrijf hieronder op waar hij staat.",
    2: "Je locatie lukte niet. Probeer het buiten nog eens, of schrijf hieronder op waar hij staat.",
    3: "Je locatie duurde te lang. Probeer het nog eens, of schrijf hieronder op waar hij staat.",
  };

  function redraw() {
    keepView = true;
    render();
  }

  /** Bewaar waar je nu staat als de plek van je fiets of auto. */
  function parkHere(kind) {
    const note = parked && parked.kind === kind ? parked.note : "";
    if (!navigator.geolocation) {
      setParked({ kind, note });
      parkState = { busy: null, error: "Deze telefoon geeft geen locatie. Schrijf hieronder op waar hij staat." };
      redraw();
      return;
    }
    parkState = { busy: kind, error: "" };
    redraw();
    navigator.geolocation.getCurrentPosition(
      position => {
        setParked({ kind, lat: position.coords.latitude, lng: position.coords.longitude, acc: position.coords.accuracy, at: Date.now(), note });
        parkState = { busy: null, error: "" };
        redraw();
      },
      error => {
        setParked({ kind, note });
        parkState = { busy: null, error: GPS_ERRORS[error && error.code] || GPS_ERRORS[2] };
        redraw();
      },
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 },
    );
  }

  /** Het kaartje voor je fiets of auto: waar hij staat, of de knoppen om hem te bewaren. */
  function parkCard() {
    if (mapState.picking) return null;
    if (parkState.busy) {
      return h(
        "section",
        { class: "card meet-card", "aria-live": "polite" },
        h("span", { class: "pin-badge park" }, icon(parkState.busy, 20)),
        h("div", {}, h("strong", { text: "Even je plek zoeken…" }), h("p", { class: "muted small", text: "Blijf bij je fiets of auto staan; dit duurt een paar tellen." })),
      );
    }
    if (parked) {
      const spot = parked.lat != null;
      const when = parked.at ? fmt({ hour: "2-digit", minute: "2-digit" }, new Date(parked.at)) : null;
      const detail = spot
        ? `Bewaard${when ? ` om ${when}` : ""}${parked.acc != null ? `, tot op ${parked.acc} meter` : ""}. Alleen op deze telefoon.`
        : parkState.error || "Zonder locatie: schrijf hieronder op waar hij staat.";
      const note = h("input", { id: "park-note", type: "text", maxlength: "80", autocomplete: "off", enterkeyhint: "done", placeholder: "Bijvoorbeeld: rij C, bij de grote boom" });
      note.value = parked.note;
      note.addEventListener("change", () => setParked({ ...parked, note: note.value }));
      return h(
        "section",
        { class: "card park-card" },
        h(
          "div",
          { class: "park-head" },
          h("span", { class: "pin-badge park" }, icon(parked.kind, 20)),
          h("div", {}, h("strong", { text: spot ? `${VEHICLES[parked.kind]} staat bewaard` : `${VEHICLES[parked.kind]}: plek niet bewaard` }), h("p", { class: "muted small", role: "status", text: detail })),
          h("button", { type: "button", class: "button ghost danger", "aria-label": `${VEHICLES[parked.kind]} weghalen`, onclick: () => { setParked(null); parkState = { busy: null, error: "" }; redraw(); } }, icon("kruis", 18)),
        ),
        h("label", { for: "park-note", class: "small", text: "Notitie voor jezelf" }),
        note,
        h(
          "div",
          { class: "park-start" },
          spot ? h("a", { class: "button", href: walkTo(parked), target: "_blank", rel: "noopener noreferrer" }, icon("route", 20), "Loop erheen") : null,
          h("button", { type: "button", class: "button ghost", onclick: () => parkHere(parked.kind) }, spot ? "Opnieuw" : "Probeer locatie"),
        ),
      );
    }
    return h(
      "section",
      { class: "card park-card" },
      h("strong", { text: "Fiets of auto neergezet?" }),
      h("p", { class: "muted small", text: "Sta erbij en tik. De app bewaart de plek op deze telefoon en wijst je na afloop de weg terug." }),
      h(
        "div",
        { class: "park-start" },
        h("button", { type: "button", class: "button ghost", onclick: () => parkHere("fiets") }, icon("fiets", 20), "Mijn fiets staat hier"),
        h("button", { type: "button", class: "button ghost", onclick: () => parkHere("auto") }, icon("auto", 20), "Mijn auto staat hier"),
      ),
    );
  }

  /** Het kaartje onder de kaart voor jullie ontmoetingsplek, of een gedeelde plek. */
  function meetingCard(sharedPoint) {
    if (mapState.picking) {
      return h(
        "section",
        { class: "card meet-card picking", "aria-live": "polite" },
        h("span", { class: "pin-badge meet" }, icon("plek", 20)),
        h("div", {}, h("strong", { text: "Tik op de kaart" }), h("p", { class: "muted small", text: "Waar spreken jullie af? Tik op die plek op de kaart." })),
        h("button", { type: "button", class: "button ghost", onclick: () => { mapState.picking = false; keepView = true; render(); } }, "Stop"),
      );
    }
    const same = sharedPoint && meetingPoint && sharedPoint.x === meetingPoint.x && sharedPoint.y === meetingPoint.y;
    if (sharedPoint && !same) {
      return h(
        "section",
        { class: "card meet-card" },
        h("span", { class: "pin-badge shared" }, icon("plek", 20)),
        h("div", {}, h("strong", { text: "Gedeelde plek" }), h("p", { class: "muted small", text: "Iemand uit je groep stuurde je deze plek." })),
        h("button", { type: "button", class: "button", onclick: () => { setMeetingPoint(sharedPoint); location.hash = "#/kaart"; } }, "Bewaar"),
      );
    }
    if (meetingPoint) {
      return h(
        "section",
        { class: "card meet-card" },
        h("span", { class: "pin-badge meet" }, icon("plek", 20)),
        h("div", {}, h("strong", { text: "Onze plek" }), h("p", { class: "muted small", text: "Hier spreken jullie af. Alleen op deze telefoon, ook zonder netwerk." })),
        h(
          "div",
          { class: "meet-actions" },
          h("button", { type: "button", class: "button", "aria-label": "Onze plek delen", onclick: event => share("Onze plek op KOZ", "Hier spreken we af op KOZ Festival:", shareUrl(`#/plek/${meetingPoint.x}/${meetingPoint.y}`), event.currentTarget) }, icon("delen", 18), h("span", { text: "Delen" })),
          h("button", { type: "button", class: "button ghost", onclick: () => { mapState.picking = "meet"; keepView = true; render(); } }, "Verplaats"),
          h("button", { type: "button", class: "button ghost danger", "aria-label": "Onze plek weghalen", onclick: () => { setMeetingPoint(null); if (route().name === "plek") location.hash = "#/kaart"; else render(); } }, icon("kruis", 18)),
        ),
      );
    }
    return h(
      "button",
      { type: "button", class: "button ghost meet-start", onclick: () => { mapState.picking = "meet"; keepView = true; render(); } },
      icon("plek", 20),
      "Zet jullie ontmoetingsplek",
    );
  }

  function mapScreen(arg, poiId, sharedPoint) {
    if (!data.map) return h("main", { class: "screen" }, title("Plattegrond"), empty("Plattegrond volgt", "De kaart van het terrein komt hier."));
    if (arg !== undefined && route().name === "kaart") mapState.category = category(arg) ? arg : "";
    if (poiId) {
      mapState.selected = poiId;
      const poi = pois().find(item => item.id === poiId);
      if (poi && mapState.category && poi.category !== mapState.category) mapState.category = "";
    }
    const present = new Set(pois().map(poi => poi.category));
    const shown = pois().filter(poi => !mapState.category || poi.category === mapState.category);
    const selected = shown.find(poi => poi.id === mapState.selected) || null;
    const chips = [["", "Alles"], ...((data.categories || []).filter(item => present.has(item.id)).map(item => [item.id, item.name]))];
    const viewer = mapViewer(data.map, shown, selected, poiId, sharedPoint);
    // Het kaartje van de gekozen plek ligt óp de kaart, onderin: daaronder viel
    // het op een telefoon buiten beeld.
    if (selected && !mapState.picking) {
      viewer.append(
        h(
          "section",
          { class: "card poi-card", "aria-live": "polite" },
          h("span", { class: "pin-badge", dataset: { cat: selected.category } }, icon(poiIcon(selected), 20)),
          h(
            "div",
            { class: "poi-text" },
            h("strong", {}, selected.name, crowdTag(selected)),
            h("p", { class: "muted small", text: selected.description || (category(selected.category) || {}).name || "" }),
            menuOf(selected).length ? h("a", { class: "poi-menu", href: `#/menu/${selected.id}` }, icon("eten", 16), `Menukaart (${menuOf(selected).length})`) : null,
          ),
          h(
            "button",
            {
              type: "button",
              class: "poi-close",
              "aria-label": "Sluiten",
              onclick: () => {
                mapState.selected = null;
                keepView = true;
                if (route().name === "punt") history.replaceState(null, "", mapState.category ? `#/kaart/${mapState.category}` : "#/kaart");
                render();
              },
            },
            icon("kruis", 20),
          ),
        ),
      );
    }
    const busy = shown.filter(poi => crowdOf(poi));
    return h(
      "main",
      { class: "screen" },
      title("Plattegrond"),
      h(
        "div",
        { class: "chips scroll", role: "group", "aria-label": "Soort plek" },
        chips.map(([id, label]) => h("a", { class: "chip", href: id ? `#/kaart/${id}` : "#/kaart", "aria-current": mapState.category === id ? "true" : null, text: label })),
      ),
      viewer,
      stalls().length && (!mapState.category || mapState.category === "eten") && !mapState.picking ? h("a", { class: "button ghost", href: "#/menu" }, icon("eten", 20), "Menukaart van alle kramen") : null,
      meetingCard(sharedPoint),
      parkCard(),
      selected || mapState.picking ? null : h("p", { class: "muted small", text: "Tik op een punt voor meer informatie. Knijp of scroll om in te zoomen." }),
      busy.length
        ? h("p", { class: "muted small crowd-legend" }, "Drukte nu: ", busy.map(poi => h("span", {}, `${poi.name} `, crowdTag(poi))))
        : null,
      h(
        "details",
        { class: "card poi-list" },
        h("summary", { text: `Alle plekken als lijst (${shown.length})` }),
        h(
          "ul",
          { class: "list plain" },
          shown.map(poi => h("li", {}, h("a", { href: `#/punt/${poi.id}` }, h("span", { class: "pin-badge small", dataset: { cat: poi.category } }, icon(poiIcon(poi), 16)), h("span", { text: poi.name }), crowdTag(poi)))),
        ),
      ),
    );
  }

  function mapViewer(map, points, selected, focusId, sharedPoint) {
    const view = h("div", { class: "map-view" });
    const canvas = h("div", { class: "map-canvas" });
    canvas.style.aspectRatio = `${map.width} / ${map.height}`;
    canvas.append(h("img", { src: map.image, alt: "Plattegrond van het festivalterrein", width: map.width, height: map.height, draggable: "false" }));
    for (const poi of points) {
      const pin = h(
        "button",
        {
          type: "button",
          class: `pin ${selected && selected.id === poi.id ? "selected" : ""}`,
          dataset: { cat: poi.category, crowd: crowdOf(poi) || null },
          "aria-label": crowdOf(poi) ? `${poi.name}, ${CROWD_LABELS[crowdOf(poi)].toLowerCase()}` : poi.name,
          onclick: event => {
            if (mapState.picking) return; // de tik is voor de ontmoetingsplek (hieronder)
            event.stopPropagation();
            if (moved) return;
            mapState.selected = poi.id;
            keepView = true;
            // Kwam je via een link op één punt, dan hoort de link niet meer.
            if (route().name === "punt") history.replaceState(null, "", mapState.category ? `#/kaart/${mapState.category}` : "#/kaart");
            render();
          },
        },
        icon(poiIcon(poi), 16),
        // Podia met hun naam op de kaart: Mainstage, KOZ Harder, KOZ Groove.
        poi.category === "podium" ? h("span", { class: "pin-label", "aria-hidden": "true", text: poi.name }) : null,
      );
      pin.style.left = `${poi.x}%`;
      pin.style.top = `${poi.y}%`;
      canvas.append(pin);
    }
    // Jullie ontmoetingsplek en een plek die iemand deelde.
    for (const [point, kind, label] of [[meetingPoint, "meet", "Onze plek"], [sharedPoint, "shared", "Gedeelde plek"]]) {
      if (!point || (kind === "shared" && meetingPoint && point.x === meetingPoint.x && point.y === meetingPoint.y)) continue;
      const pin = h("span", { class: `pin own ${kind}`, role: "img", "aria-label": label }, icon("plek", 18));
      pin.style.left = `${point.x}%`;
      pin.style.top = `${point.y}%`;
      canvas.append(pin);
    }
    if (mapState.picking) view.classList.add("picking");
    canvas.addEventListener("click", event => {
      if (!mapState.picking || moved) return;
      const box = canvas.getBoundingClientRect();
      const point = { x: ((event.clientX - box.left) / box.width) * 100, y: ((event.clientY - box.top) / box.height) * 100 };
      setMeetingPoint(point);
      mapState.picking = false;
      keepView = true;
      if (route().name === "plek") history.replaceState(null, "", "#/kaart");
      render();
    });
    view.append(canvas);

    const controls = h(
      "div",
      { class: "map-controls" },
      h("button", { type: "button", "aria-label": "Inzoomen", onclick: () => zoomAt(1.5) }, icon("plus", 20)),
      h("button", { type: "button", "aria-label": "Uitzoomen", onclick: () => zoomAt(1 / 1.5) }, icon("min", 20)),
      h("button", { type: "button", "aria-label": "Hele kaart", onclick: () => { state = { scale: 1, x: 0, y: 0 }; apply(); } }, icon("passend", 20)),
    );
    const wrapper = h("div", { class: "map-wrap" }, view, controls);

    let state = mapViewer.state || { scale: 1, x: 0, y: 0 };
    let moved = false;
    let travelled = 0;
    let pinch = null;
    const pointers = new Map();

    function size() {
      return { vw: view.clientWidth, vh: view.clientHeight, cw: canvas.offsetWidth, ch: canvas.offsetHeight };
    }

    function clamp() {
      const { vw, vh, cw, ch } = size();
      state.scale = Math.min(6, Math.max(1, state.scale));
      const w = cw * state.scale;
      const hh = ch * state.scale;
      state.x = w <= vw ? (vw - w) / 2 : Math.min(0, Math.max(vw - w, state.x));
      state.y = hh <= vh ? (vh - hh) / 2 : Math.min(0, Math.max(vh - hh, state.y));
    }

    function apply() {
      clamp();
      canvas.style.transform = `translate(${state.x}px, ${state.y}px) scale(${state.scale})`;
      canvas.style.setProperty("--inv", String(1 / state.scale));
      mapViewer.state = state;
    }

    function zoomAt(factor, cx, cy) {
      const { vw, vh } = size();
      const px = cx ?? vw / 2;
      const py = cy ?? vh / 2;
      const next = Math.min(6, Math.max(1, state.scale * factor));
      const ratio = next / state.scale;
      state.x = px - (px - state.x) * ratio;
      state.y = py - (py - state.y) * ratio;
      state.scale = next;
      apply();
    }

    function focus(poi) {
      const { vw, vh, cw, ch } = size();
      state.scale = Math.max(state.scale, 2.5);
      state.x = vw / 2 - (poi.x / 100) * cw * state.scale;
      state.y = vh / 2 - (poi.y / 100) * ch * state.scale;
      apply();
    }

    const local = event => {
      const box = view.getBoundingClientRect();
      return { x: event.clientX - box.left, y: event.clientY - box.top };
    };

    view.addEventListener("pointerdown", event => {
      pointers.set(event.pointerId, local(event));
      if (pointers.size === 1) {
        moved = false;
        travelled = 0;
      }
      pinch = null;
    });
    view.addEventListener("pointermove", event => {
      if (!pointers.has(event.pointerId)) return;
      const previous = pointers.get(event.pointerId);
      const point = local(event);
      pointers.set(event.pointerId, point);
      if (pointers.size === 1) {
        const dx = point.x - previous.x;
        const dy = point.y - previous.y;
        travelled += Math.abs(dx) + Math.abs(dy);
        // Een tik op een punt beweegt altijd een paar pixels; pas daarna is het slepen.
        if (travelled > 6 && !moved) {
          moved = true;
          view.setPointerCapture(event.pointerId);
        }
        if (moved) {
          state.x += dx;
          state.y += dy;
          apply();
        }
      } else if (pointers.size === 2) {
        moved = true;
        const [a, b] = [...pointers.values()];
        const distance = Math.hypot(a.x - b.x, a.y - b.y);
        if (pinch) zoomAt(distance / pinch, (a.x + b.x) / 2, (a.y + b.y) / 2);
        pinch = distance;
      }
    });
    const release = event => {
      pointers.delete(event.pointerId);
      pinch = null;
      if (pointers.size === 0) setTimeout(() => { moved = false; }, 0);
    };
    view.addEventListener("pointerup", release);
    view.addEventListener("pointercancel", release);
    view.addEventListener("wheel", event => {
      event.preventDefault();
      const point = local(event);
      zoomAt(event.deltaY < 0 ? 1.2 : 1 / 1.2, point.x, point.y);
    }, { passive: false });

    requestAnimationFrame(() => {
      if (!keepView && !focusId) state = { scale: 1, x: 0, y: 0 };
      apply();
      const target = focusId && points.find(poi => poi.id === focusId);
      if (target) focus(target);
      keepView = false;
    });
    return wrapper;
  }
  let keepView = false;

  // --- Info, hulp en mijn gegevens -------------------------------------------

  function paragraphs(text) {
    const box = h("div", { class: "prose" });
    for (const chunk of String(text).split(/\n\s*\n/)) {
      const lines = chunk.split("\n").map(line => line.trim()).filter(Boolean);
      if (!lines.length) continue;
      if (lines.every(line => line.startsWith("- "))) {
        box.append(h("ul", {}, lines.map(line => h("li", { text: line.slice(2) }))));
      } else {
        box.append(h("p", { text: lines.join("\n") }));
      }
    }
    return box;
  }

  const isTravel = block => block.kind === "info" && /bereikba/i.test(block.title);

  function blocks(kind) {
    return info(kind).map(block => h("section", { class: "card info-block", id: isTravel(block) ? "bereikbaarheid" : null }, h("h2", { text: block.title }), paragraphs(block.body), isTravel(block) ? [routeButtons(), parkCard()] : null));
  }

  /** Route naar het terrein (de kaartenapp van de telefoon) en het OV via 9292. */
  function routeButtons() {
    if (!data.route) return null;
    const apple = /iphone|ipad|ipod|macintosh/i.test(navigator.userAgent);
    const destination = encodeURIComponent(data.route);
    const maps = apple ? `https://maps.apple.com/?daddr=${destination}` : `https://www.google.com/maps/dir/?api=1&destination=${destination}`;
    return h(
      "div",
      { class: "route-buttons" },
      h("a", { class: "button", href: maps, target: "_blank", rel: "noopener noreferrer" }, icon("route", 20), "Route"),
      h("a", { class: "button ghost", href: "https://9292.nl/", target: "_blank", rel: "noopener noreferrer" }, icon("trein", 20), "OV-reisplanner (9292)"),
    );
  }

  function installCard() {
    const standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
    if (standalone || PREVIEW) return null;
    const ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
    return h(
      "section",
      { class: "card install" },
      h("h2", {}, icon("beginscherm", 20), "Zet de app op je beginscherm"),
      installPrompt
        ? h("button", { type: "button", class: "button", onclick: async () => { installPrompt.prompt(); installPrompt = null; render(); } }, "Op beginscherm zetten")
        : h("p", { class: "muted small", text: ios ? "Tik in Safari op Delen en kies Zet op beginscherm. Dan werkt de app ook zonder netwerk." : "Kies in het menu van je browser Installeren of Toevoegen aan startscherm." }),
    );
  }

  /** Veelgestelde vragen: de kop is de vraag, open te tikken. */
  function faqSection() {
    const items = info("vraag");
    if (!items.length) return null;
    return h(
      "section",
      { class: "card faq", id: "vragen" },
      h("h2", { text: "Veelgestelde vragen" }),
      items.map(block =>
        h(
          "details",
          {
            class: "faq-item",
            open: openQuestions.has(block.id),
            ontoggle: event => {
              if (event.currentTarget.open) openQuestions.add(block.id);
              else openQuestions.delete(block.id);
            },
          },
          h("summary", { text: block.title }),
          paragraphs(block.body),
        ),
      ),
    );
  }

  /** De paklijst: elke regel met "- " is af te vinken; de vinkjes blijven op de telefoon. */
  function packingSection() {
    const lists = info("paklijst");
    if (!lists.length) return null;
    const ticked = new Set(store.get("paklijst", []));
    const keyOf = (block, line) => `${block.id}:${line}`;
    const all = lists.flatMap(block => block.body.split("\n").map(line => line.trim()).filter(line => line.startsWith("- ")).map(line => keyOf(block, line.slice(2))));
    const done = all.filter(key => ticked.has(key)).length;
    const toggle = key => {
      if (ticked.has(key)) ticked.delete(key);
      else ticked.add(key);
      store.set("paklijst", [...ticked].filter(item => all.includes(item)));
      keepScroll(render);
    };
    return h(
      "section",
      { class: "card packing", id: "paklijst" },
      h("div", { class: "label-row" }, h("h2", {}, icon("paklijst", 20), "Paklijst"), h("span", { class: "muted small", text: `${done} van ${all.length}` })),
      lists.map(block =>
        h(
          "div",
          { class: "packing-group" },
          lists.length > 1 ? h("h3", { text: block.title }) : null,
          h(
            "ul",
            { class: "list plain" },
            block.body
              .split("\n")
              .map(line => line.trim())
              .filter(Boolean)
              .map(line => {
                if (!line.startsWith("- ")) return h("li", { class: "muted small", text: line });
                const key = keyOf(block, line.slice(2));
                const on = ticked.has(key);
                return h(
                  "li",
                  {},
                  h("button", { type: "button", class: `tick${on ? " on" : ""}`, role: "checkbox", "aria-checked": on ? "true" : "false", onclick: () => toggle(key) }, h("span", { class: "tick-box" }, on ? icon("vink", 16) : null), h("span", { text: line.slice(2) })),
                );
              }),
          ),
        ),
      ),
      done ? h("button", { type: "button", class: "button ghost small-button", onclick: () => { store.remove("paklijst"); keepScroll(render); } }, "Opnieuw beginnen") : null,
    );
  }

  /** Opnieuw tekenen zonder naar boven te springen. */
  function keepScroll(fn) {
    const y = window.scrollY;
    fn();
    window.scrollTo(0, y);
  }

  function infoScreen() {
    return h(
      "main",
      { class: "screen" },
      title("Info"),
      days().length
        ? h(
            "section",
            { class: "card" },
            h("h2", { text: "Openingstijden" }),
            h("ul", { class: "list plain" }, days().map(day => h("li", { class: "row" }, h("span", {}, h("strong", { text: day.name }), h("span", { class: "muted small", text: ` ${longDay(day)}` })), h("span", { text: hours(day) || "Volgt" })))),
          )
        : null,
      blocks("info"),
      // Zonder tekst Bereikbaarheid toch de routeknop.
      data.route && !info("info").some(isTravel)
        ? h("section", { class: "card info-block", id: "bereikbaarheid" }, h("h2", { text: "Bereikbaarheid" }), h("p", { class: "muted", text: data.route }), routeButtons(), parkCard())
        : null,
      hasHunt()
        ? h(
            "a",
            { class: "card next-fav", href: "#/robot" },
            h("span", { class: "next-fav-icon kids" }, icon("robot", 22)),
            h("span", { class: "next-fav-main" }, h("span", { class: "label", text: "KOZ Kids" }), h("strong", { text: data.hunt.title || "De speurtocht" }), h("span", { class: "muted small", text: "Scan de borden op het terrein en bouw de robot." })),
            icon("verder", 18),
          )
        : null,
      info("liedboek").length
        ? h(
            "a",
            { class: "card next-fav", href: "#/liedboek" },
            h("span", { class: "next-fav-icon" }, icon("liedboek", 22)),
            h("span", { class: "next-fav-main" }, h("span", { class: "label", text: "Cantus" }), h("strong", { text: "Liedboek" }), h("span", { class: "muted small", text: `${info("liedboek").length} liederen om mee te zingen` })),
            icon("verder", 18),
          )
        : null,
      faqSection(),
      packingSection(),
      h("a", { class: "button ghost", href: "#/hulp" }, icon("hulp", 20), "Hulp en nood"),
      pushCard(),
      installCard(),
      h("a", { class: "button ghost", href: "#/mijn" }, "Jouw gegevens in deze app"),
      sponsorStrip(),
    );
  }

  function helpScreen() {
    return h(
      "main",
      { class: "screen" },
      title("Hulp en nood"),
      h("a", { class: "card emergency", href: "tel:112" }, icon("telefoon", 26), h("span", {}, h("strong", { text: "Levensgevaar? Bel 112" }), h("span", { class: "small", text: "Vertel daarna een medewerker waar je bent." }))),
      blocks("nood"),
      h("a", { class: "button", href: "#/kaart/hulp" }, icon("kaart", 20), "EHBO en hulp op de kaart"),
      lostOpen() ? h("a", { class: "button ghost", href: "#/gevonden" }, icon("zoek", 20), "Iets verloren of gevonden?") : null,
    );
  }

  // --- Eten en drinken: de menukaart per kraam (bezoekers/menu.py) ---------------
  //
  // De organisatie zet per punt op de kaart wat je er kunt krijgen, met de
  // prijs in munten. #/menu toont alle kramen, #/menu/<punt> die ene.

  const menuOf = poi => (poi && Array.isArray(poi.menu) ? poi.menu : []);
  const stalls = () => pois().filter(poi => menuOf(poi).length);
  const coins = price => (typeof price === "number" ? `${String(price).replace(".", ",")} ${price === 1 ? "munt" : "munten"}` : "");
  const MENU_FILTERS = [["", "Alles"], ["vega", "Vegetarisch"], ["nul", "Alcoholvrij"]];
  let menuFilter = "";

  let menuSeen = null;

  function menuRows(poi) {
    return menuOf(poi).filter(item => (menuFilter === "vega" ? item.vegetarian : menuFilter === "nul" ? item.alcohol_free : true));
  }

  function menuCard(poi, rows) {
    return h(
      "section",
      { class: "card menu-card" },
      h(
        "div",
        { class: "menu-head" },
        h("span", { class: "pin-badge small", dataset: { cat: poi.category } }, icon(poiIcon(poi), 16)),
        h("h2", { text: poi.name }),
        h("a", { class: "menu-where", href: `#/punt/${poi.id}`, "aria-label": `${poi.name} op de plattegrond` }, icon("kaart", 18), "Waar?"),
      ),
      h(
        "ul",
        { class: "menu-list" },
        rows.map(item =>
          h(
            "li",
            {},
            h(
              "span",
              { class: "menu-name" },
              h("span", { text: item.name }),
              item.vegetarian ? h("span", { class: "menu-tag vega", text: "Vega" }) : null,
              item.alcohol_free ? h("span", { class: "menu-tag nul", text: "Alcoholvrij" }) : null,
              item.note ? h("span", { class: "muted small menu-note", text: item.note }) : null,
            ),
            h("strong", { class: "menu-price", text: coins(item.price) }),
          ),
        ),
      ),
    );
  }

  function menuScreen(arg) {
    const all = stalls();
    const one = arg ? all.find(poi => poi.id === Number(arg)) : null;
    const back = one ? h("a", { class: "back", href: "#/menu" }, icon("terug", 18), "Alle kramen") : h("a", { class: "back", href: "#/kaart/eten" }, icon("terug", 18), "Kaart");
    if (!all.length) return h("main", { class: "screen" }, back, title("Eten en drinken"), empty("De menukaart volgt", "Wat je bij de kramen en bars kunt krijgen, komt hier te staan."));
    if (arg && !one) return h("main", { class: "screen" }, back, title("Eten en drinken"), empty("Deze kraam heeft nog geen menukaart", "Kijk bij de andere kramen."), h("a", { class: "button ghost", href: "#/menu" }, "Alle kramen"));
    // Een filter van het vorige scherm gaat niet stil mee naar een andere kraam.
    if (menuSeen !== (arg || "")) { menuSeen = arg || ""; menuFilter = ""; }
    const cards = (one ? [one] : all).map(poi => [poi, menuRows(poi)]).filter(([, rows]) => rows.length);
    return h(
      "main",
      { class: "screen" },
      back,
      title(one ? one.name : "Eten en drinken", "Prijzen in munten."),
      h(
        "div",
        { class: "chips scroll", role: "group", "aria-label": "Laat zien" },
        MENU_FILTERS.map(([id, label]) =>
          h("button", { type: "button", class: "chip", "aria-pressed": menuFilter === id ? "true" : "false", onclick: () => { menuFilter = id; keepScroll(render); } }, label),
        ),
      ),
      cards.length ? cards.map(([poi, rows]) => menuCard(poi, rows)) : empty("Niets gevonden", one ? "Deze kraam heeft dat niet op de kaart." : "Geen kraam heeft dat op de kaart."),
      h("a", { class: "button ghost", href: "#/info" }, icon("munt", 20), "Hoe werken munten?"),
    );
  }

  // --- Iets verloren of gevonden (bezoekers/lost.py) ------------------------------
  //
  // Het enige formulier waar je naam en nummer naar KOZ gaan: anders kunnen we
  // je niet terugbellen. Alleen de organisatie ziet het; een maand na het
  // festival is het weg. Melden kan van een week voor tot twee weken erna.

  const LOST_URL = "/api/gevonden";
  const DAY_MS = 24 * 60 * 60 * 1000;
  // Telt elke wissel van scherm, zodat een formulier weet dat je weg bent geweest.
  let visitCount = 0;
  window.addEventListener("hashchange", () => { visitCount += 1; });
  let lostDraft = { kind: "verloren", what: "", where: "", when: "", name: null, contact: "", state: "" };

  function lostOpen(moment = now()) {
    const list = days();
    if (!list.length) return false;
    const start = Math.min(...list.map(day => opensOf(day).getTime()));
    const end = Math.max(...list.map(day => closesOf(day).getTime()));
    return moment.getTime() >= start - 7 * DAY_MS && moment.getTime() <= end + 14 * DAY_MS;
  }

  function lostScreen() {
    const back = h("a", { class: "back", href: "#/hulp" }, icon("terug", 18), "Hulp");
    const draft = lostDraft;
    if (draft.name === null) draft.name = profile.naam || "";
    // Terug op dit scherm na iets anders: geen oude melding of bedankje meer.
    if (draft.seen !== visitCount) { draft.seen = visitCount; if (draft.state !== "late") draft.state = ""; }
    if (draft.state === "sent") {
      const found = draft.kind === "gevonden";
      return h(
        "main",
        { class: "screen" },
        back,
        title("Dankjewel!", found ? "Je melding is binnen. Geef het voorwerp af bij een medewerker; wij zoeken de eigenaar." : "Je melding is binnen. Vinden we het, dan bellen of mailen we je."),
        h("button", { type: "button", class: "button ghost", onclick: () => { lostDraft = { ...lostDraft, what: "", where: "", when: "", state: "" }; render(); } }, "Nog iets melden"),
      );
    }
    if (!lostOpen() && draft.state !== "late") {
      return h("main", { class: "screen" }, back, empty("Melden kan rond het festival", "Vanaf een week voor de eerste dag tot twee weken na de laatste."));
    }
    const field = (id, key, label, attrs) => {
      const input = h("input", { id, maxlength: "120", autocomplete: "off", ...attrs });
      input.value = draft[key];
      input.addEventListener("input", () => { draft[key] = input.value; });
      return [h("label", { for: id, text: label }), input];
    };
    const messages = {
      error: "Versturen lukte niet. Heb je netwerk? Probeer het zo nog eens, of meld het bij een medewerker.",
      refused: "Dat kwam niet goed aan. Kijk na wat je invulde, of meld het bij een medewerker.",
      late: "Melden kan nu niet. Dat kan van een week voor tot twee weken na het festival.",
      busy: "Het is nu te druk. Probeer het over een uur nog eens, of meld het bij een medewerker.",
      what: "Vul in wat het is.",
      contact: "Vul een telefoonnummer of e-mailadres in, zodat we je kunnen bereiken.",
      preview: "Dit is het voorbeeld: hier wordt niets verstuurd.",
    };
    const status = h("p", { class: "muted small", role: "status", text: messages[draft.state] || "" });
    const lost = draft.kind === "verloren";
    return h(
      "main",
      { class: "screen" },
      back,
      title("Verloren of gevonden", "Meld het hier. Alleen de organisatie ziet je melding."),
      h(
        "form",
        {
          class: "card form lost-form",
          novalidate: "",
          onsubmit: async event => {
            event.preventDefault();
            const report = {
              kind: draft.kind,
              what: draft.what.trim().slice(0, 120),
              where: draft.where.trim().slice(0, 120),
              when: draft.when.trim().slice(0, 80),
              name: (draft.name || "").trim().slice(0, 60),
              contact: draft.contact.trim().slice(0, 120),
            };
            // Wie iets vond en geen nummer geeft, blijft anoniem: dan ook geen naam.
            if (report.kind === "gevonden" && !report.contact) report.name = "";
            const digits = report.contact.replace(/\D/g, "").length;
            if (report.what.length < 2) draft.state = "what";
            else if ((report.kind === "verloren" || report.contact) && digits < 6 && !report.contact.includes("@")) draft.state = "contact";
            else if (PREVIEW) draft.state = "preview";
            else {
              const submit = event.target.querySelector("button[type=submit]");
              submit.disabled = true;
              submit.textContent = "Bezig met versturen…";
              // Op een vol veld blijft een verzoek soms hangen: na een kwartminuut stoppen we.
              const abort = new AbortController();
              const timer = setTimeout(() => abort.abort(), 15000);
              try {
                const response = await fetch(LOST_URL, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(report), credentials: "omit", signal: abort.signal });
                const code = response.status;
                draft.state = code === 204 ? "sent" : code === 410 || code === 404 ? "late" : code === 429 ? "busy" : code === 400 || code === 413 || code === 415 ? "refused" : "error";
              } catch (error) {
                draft.state = "error";
              } finally {
                clearTimeout(timer);
              }
            }
            if (draft.state === "sent") render();
            else keepScroll(render);
          },
        },
        h(
          "div",
          { class: "lost-kind", role: "radiogroup", "aria-label": "Wat wil je melden?" },
          [["verloren", "Ik ben iets kwijt"], ["gevonden", "Ik heb iets gevonden"]].map(([id, label]) =>
            h("button", { type: "button", role: "radio", class: "chip", "aria-checked": draft.kind === id ? "true" : "false", onclick: () => { draft.kind = id; draft.state = ""; keepScroll(render); } }, label),
          ),
        ),
        ...field("lost-wat", "what", "Wat is het?", { placeholder: "Bijvoorbeeld zwarte portemonnee", required: "" }),
        ...field("lost-waar", "where", lost ? "Waar ongeveer raakte je het kwijt?" : "Waar vond je het?", { placeholder: "Bijvoorbeeld bij de Mainstage" }),
        ...field("lost-wanneer", "when", "Wanneer ongeveer?", { placeholder: "Bijvoorbeeld vrijdag rond 22:00", maxlength: "80" }),
        ...field("lost-naam", "name", lost ? "Je naam" : "Je naam (mag leeg)", { maxlength: "60", autocomplete: "name" }),
        ...field("lost-contact", "contact", lost ? "Je telefoonnummer of e-mailadres" : "Je telefoonnummer of e-mailadres (mag leeg)", { required: lost ? "" : null, autocapitalize: "none", spellcheck: "false" }),
        h("p", { class: "muted small", text: lost ? "Dit gaat naar de organisatie van KOZ, zodat we je kunnen bereiken. Een maand na het festival wissen we alle meldingen." : "Dit gaat naar de organisatie van KOZ. Geef het voorwerp af bij een medewerker. Een maand na het festival wissen we alle meldingen." }),
        status,
        h("button", { type: "submit", class: "button wide" }, "Versturen"),
      ),
    );
  }

  // --- Zoeken ------------------------------------------------------------------

  const fold = text => String(text || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();

  function searchScreen() {
    const input = h("input", { id: "zoek", type: "search", placeholder: "Act, plek of vraag", autocomplete: "off", enterkeyhint: "search", value: searchQuery, "aria-label": "Zoeken" });
    const results = h("div", { class: "search-results", "aria-live": "polite" });
    const draw = () => {
      const words = fold(searchQuery).split(/\s+/).filter(Boolean);
      const hit = (...fields) => words.every(word => fold(fields.join(" ")).includes(word));
      if (!words.length) {
        results.replaceChildren(h("p", { class: "muted small", text: "Zoek in het programma, op de kaart, in de menukaart en in de info." }));
        return;
      }
      const foundActs = acts().filter(act => hit(act.name, act.description, (stage(act.stage) || {}).name));
      const foundPois = pois().filter(poi => hit(poi.name, poi.description, (category(poi.category) || {}).name));
      const foundInfo = ((data && data.info) || []).filter(block => hit(block.title, block.body));
      const foundFood = stalls().flatMap(poi => menuOf(poi).filter(item => hit(item.name, item.note)).map(item => [poi, item]));
      const lostHit = lostOpen() && words.some(word => word.length > 2 && ["verloren", "gevonden", "kwijt", "voorwerpen"].some(term => term.startsWith(word)));
      const infoLink = block => (block.kind === "nood" ? "#/hulp" : block.kind === "paklijst" ? "#/info/paklijst" : block.kind === "vraag" ? "#/info/vragen" : block.kind === "liedboek" ? `#/liedboek/${block.id}` : "#/info");
      const groups = [
        foundActs.length ? h("section", { class: "block" }, h("h2", { class: "label", text: "Acts" }), h("ul", { class: "list" }, foundActs.slice(0, 20).map(act => actRow(act, { showDay: true })))) : null,
        foundPois.length
          ? h("section", { class: "block" }, h("h2", { class: "label", text: "Op de kaart" }), h("ul", { class: "list plain card" }, foundPois.slice(0, 20).map(poi => h("li", {}, h("a", { href: `#/punt/${poi.id}` }, h("span", { class: "pin-badge small", dataset: { cat: poi.category } }, icon(poiIcon(poi), 16)), h("span", { text: poi.name }), crowdTag(poi))))))
          : null,
        foundFood.length
          ? h("section", { class: "block" }, h("h2", { class: "label", text: "Eten en drinken" }), h("ul", { class: "list plain card" }, foundFood.slice(0, 20).map(([poi, item]) => h("li", {}, h("a", { href: `#/menu/${poi.id}` }, icon("eten", 18), h("span", {}, item.name, h("span", { class: "muted small", text: ` · ${poi.name}` })), h("strong", { class: "menu-price", text: coins(item.price) }))))))
          : null,
        lostHit
          ? h("section", { class: "block" }, h("h2", { class: "label", text: "Hulp" }), h("ul", { class: "list plain card" }, h("li", {}, h("a", { href: "#/gevonden" }, icon("zoek", 18), h("span", { text: "Iets verloren of gevonden melden" })))))
          : null,
        foundInfo.length
          ? h("section", { class: "block" }, h("h2", { class: "label", text: "Info" }), h("ul", { class: "list plain card" }, foundInfo.slice(0, 20).map(block => h("li", {}, h("a", { href: infoLink(block) }, icon(block.kind === "nood" ? "hulp" : "info", 18), h("span", { text: block.title }))))))
          : null,
      ].filter(Boolean);
      results.replaceChildren(...(groups.length ? groups : [empty("Niets gevonden", `Niets voor "${searchQuery}". Probeer een ander woord.`)]));
      paintDots();
    };
    input.addEventListener("input", () => {
      searchQuery = input.value.slice(0, 60);
      draw();
    });
    draw();
    requestAnimationFrame(() => input.focus());
    return h("main", { class: "screen" }, title("Zoeken"), h("div", { class: "search-box" }, icon("zoek", 20), input), results);
  }

  function mineScreen() {
    const name = h("input", { id: "naam", maxlength: "30", autocomplete: "given-name", value: profile.naam || "" });
    const age = h("input", { id: "leeftijd", inputmode: "numeric", pattern: "[0-9]*", maxlength: "2", value: profile.leeftijd ?? "" });
    return h(
      "main",
      { class: "screen" },
      h("a", { class: "back", href: "#/info" }, icon("terug", 18), "Info"),
      title("Jouw gegevens", "Wat je hieronder invult, blijft op deze telefoon. Alleen als je meldingen aanzet, krijgt KOZ iets mee (zie Privacy)."),
      h(
        "form",
        {
          class: "card form",
          onsubmit: event => {
            event.preventDefault();
            profile = { naam: name.value.trim().slice(0, 30), leeftijd: cleanAge(age.value) };
            store.set("profiel", profile);
            location.hash = "#/nu";
          },
        },
        h("label", { for: "naam", text: "Je voornaam (voor de begroeting)" }),
        name,
        h("label", { for: "leeftijd", text: "Je leeftijd" }),
        age,
        h("button", { type: "submit", class: "button", text: "Bewaren" }),
      ),
      h("p", { class: "muted small", text: `Favorieten: ${favourites.size}. Ontmoetingsplek: ${meetingPoint ? "ja" : "nee"}. Fiets of auto: ${parked ? "ja" : "nee"}.` }),
      h(
        "button",
        {
          type: "button",
          class: "button ghost danger",
          onclick: () => {
            if (!window.confirm("Je naam, leeftijd, favorieten, ontmoetingsplek, fiets of auto en paklijst van deze telefoon wissen?")) return;
            favourites = new Set();
            profile = {};
            meetingPoint = null;
            parked = null;
            ["favorieten", "profiel", "plek", "parkeer", "paklijst", "kindkaart"].forEach(key => store.remove(key));
            syncPush();
            render();
          },
        },
        "Wissen van deze telefoon",
      ),
      privacyCard(),
    );
  }

  /** Privacy in gewone taal (M4, december 2026). Vast in de app, zodat hij er
   *  altijd staat; geen tekst van de server. */
  function privacyCard() {
    const lines = [
      "Je hebt geen account nodig. Je naam, leeftijd en plekken blijven op deze telefoon.",
      "Zet je meldingen aan, dan bewaren we een code van deze telefoon met de dagen en favorieten die je koos. Zo kunnen we je berichten sturen.",
      window.Capacitor && window.Capacitor.isNativePlatform && window.Capacitor.isNativePlatform()
        ? "In deze app uit de App Store of Play Store bezorgen Apple of Google de meldingen, met de tekst erbij."
        : "Apple, Google of Mozilla bezorgt ze. Die krijgt alleen een seintje, niet de tekst.",
      "Zet je meldingen uit, dan wissen we de code. Open je de app vier maanden niet, dan verdwijnt hij vanzelf.",
      "De vragen bij de eerste start tellen we alleen op. Een beoordeling en de enquête bewaren we ruim een jaar, zonder naam en zonder internetadres; zet er zelf ook geen namen in.",
      "Meld je iets wat je kwijt bent of gevonden hebt, dan gaat wat je invult (ook je naam en nummer) naar de organisatie. Een maand na het festival wissen we het.",
      "De app draait bij Railway in Amsterdam.",
    ];
    return h("section", { class: "card", id: "privacy" }, h("h2", { text: "Privacy" }), ...lines.map(text => h("p", { class: "muted small", text })), usageCard());
  }

  function cleanAge(value) {
    const number = Number(String(value).trim());
    return Number.isInteger(number) && number >= 0 && number <= 99 && String(value).trim() !== "" ? number : null;
  }

  function ageGroup(age) {
    if (age === null || age === undefined) return "";
    if (age < 12) return "0-11";
    if (age < 18) return "12-17";
    if (age < 25) return "18-24";
    if (age < 40) return "25-39";
    if (age < 60) return "40-59";
    return "60+";
  }

  // --- Eerste start ------------------------------------------------------------

  const GROUPS = [["1", "Alleen"], ["2", "Met z'n 2en"], ["3-4", "3–4"], ["5-8", "5–8"], ["9+", "9 of meer"]];

  /** "6 t/m 8 mei 2027" voor het welkomstscherm, uit de dagen van het pakket. */
  function startDates() {
    const dates = days().map(day => day.date).filter(Boolean).sort();
    if (!dates.length) return "";
    const part = (iso, options) => new Intl.DateTimeFormat("nl-NL", { timeZone: "UTC", ...options }).format(new Date(`${iso}T12:00:00Z`));
    const first = dates[0];
    const last = dates[dates.length - 1];
    const end = part(last, { day: "numeric", month: "long", year: "numeric" });
    if (first === last) return end;
    return `${part(first, first.slice(0, 7) === last.slice(0, 7) ? { day: "numeric" } : { day: "numeric", month: "long" })} t/m ${end}`;
  }

  function startDialog() {
    if (document.getElementById("start")) return;
    let step = 1;
    const answers = { groep: "", dagen: new Set() };
    const dialog = h("dialog", { id: "start", class: "start", "aria-labelledby": "start-title" });
    const name = h("input", { id: "start-naam", maxlength: "30", autocomplete: "given-name" });
    const age = h("input", { id: "start-leeftijd", inputmode: "numeric", pattern: "[0-9]*", maxlength: "2" });
    const postcode = h("input", { id: "start-postcode", inputmode: "numeric", pattern: "[0-9]{4}", maxlength: "4", autocomplete: "postal-code" });
    const abroad = h("input", { id: "start-buitenland", type: "checkbox" });

    function finish(send) {
      profile = { naam: name.value.trim().slice(0, 30), leeftijd: cleanAge(age.value) };
      store.set("profiel", profile);
      if (PREVIEW) store.set("voorbeeld-start-gezien", true);
      else store.set("gestart", true);
      started = !PREVIEW || started;
      if (send) {
        const payload = {};
        const code = postcode.value.trim();
        if (abroad.checked) payload.postcode = "buitenland";
        else if (/^[1-9][0-9]{3}$/.test(code)) payload.postcode = code;
        if (answers.groep) payload.groep = answers.groep;
        if (answers.dagen.size) payload.dagen = [...answers.dagen];
        // Ook op het toestel: welke meldingen bij deze bezoeker horen.
        store.set("dagen", [...answers.dagen]);
        const group = ageGroup(profile.leeftijd);
        if (group) payload.leeftijd = group;
        if (Object.keys(payload).length && !PREVIEW && COUNT_URL) {
          store.set("telling", payload);
          sendCount();
        }
      }
      dialog.close();
      dialog.remove();
      render();
    }

    function draw() {
      const content = [];
      // Twee stappen: waar je bent, als bolletjes bovenaan.
      const dots = h("p", { class: "start-steps", role: "img", "aria-label": `Stap ${step} van 2` }, [1, 2].map(n => h("span", { class: n === step ? "on" : "" })));
      if (step === 1) {
        // De sfeerfoto van vandaag of de eerstvolgende dag, als die er is.
        const cover = (liveDay() || {}).image || coverOf(nextDay() || days()[0]);
        const feature = (iconName, label) => h("li", {}, icon(iconName, 22), h("span", { text: label }));
        content.push(
          cover ? h("div", { class: "start-cover" }, picture(cover, "start-cover-img", true), h("span", { class: "start-cover-shade" })) : null,
          h("div", { class: "start-top" }, h("p", { class: "start-logo" }, logo("big")), dots),
          h(
            "div",
            { class: "start-hero" },
            startDates() ? h("p", { class: "start-when", text: startDates() }) : null,
            h("h2", { id: "start-title" }, "Welkom bij ", h("span", { class: "start-name", text: data.edition || "KOZ Festival" })),
            h("p", { class: "start-lead", text: "Alles voor je festivaldag op één plek. Werkt ook zonder netwerk." }),
          ),
          h("ul", { class: "start-features" }, feature("timetable", "Timetable"), feature("kaart", "Plattegrond"), feature("hart", "Mijn line-up")),
          h(
            "div",
            { class: "card start-card" },
            h("div", { class: "start-fields" }, h("div", {}, h("label", { for: "start-naam", text: "Je voornaam" }), name), h("div", {}, h("label", { for: "start-leeftijd", text: "Leeftijd" }), age)),
            h("p", { class: "muted small", text: "Mag je allebei overslaan. Het blijft op je telefoon." }),
          ),
          h("div", { class: "actions" }, h("button", { type: "button", class: "button", onclick: () => { step = 2; show(); } }, "Volgende")),
        );
      } else {
        content.push(
          h("div", { class: "start-top" }, h("button", { type: "button", class: "start-back", "aria-label": "Terug", onclick: () => { step = 1; show(); } }, icon("terug", 20)), dots),
          h("h2", { id: "start-title", text: name.value.trim() ? `Nog even, ${name.value.trim().slice(0, 30)}` : "Nog even dit" }),
          h("p", { class: "muted", text: "Drie korte vragen die ons helpen KOZ beter te maken. Ze mogen leeg blijven. We tellen alleen op; niets is terug te leiden naar jou." }),
          h("label", { for: "start-postcode", text: "De cijfers van je postcode" }),
          postcode,
          h("label", { class: "check", for: "start-buitenland" }, abroad, "Ik woon niet in Nederland"),
          h("p", { class: "label", text: "Met hoeveel ben je?" }),
          h(
            "div",
            { class: "chips wrap", role: "group", "aria-label": "Groepsgrootte" },
            GROUPS.map(([value, label]) =>
              h("button", { type: "button", class: "chip", "aria-pressed": answers.groep === value ? "true" : "false", onclick: () => { answers.groep = answers.groep === value ? "" : value; draw(); } }, label),
            ),
          ),
          days().length ? h("p", { class: "label", text: "Welke dagen kom je?" }) : null,
          h(
            "div",
            { class: "chips wrap", role: "group", "aria-label": "Dagen" },
            days().map(day =>
              h("button", { type: "button", class: "chip", "aria-pressed": answers.dagen.has(day.id) ? "true" : "false", onclick: () => { answers.dagen.has(day.id) ? answers.dagen.delete(day.id) : answers.dagen.add(day.id); draw(); } }, `${shortDay(day)} ${day.name}`),
            ),
          ),
          h("div", { class: "actions" }, h("button", { type: "button", class: "button", onclick: () => finish(true) }, "Klaar"), h("button", { type: "button", class: "button ghost", onclick: () => finish(false) }, "Overslaan")),
        );
      }
      dialog.replaceChildren(h("div", { class: "start-body" }, content));
    }

    // Een nieuwe stap begint bovenaan, met de kop als plek voor de lezer:
    // zo springt het toetsenbord niet meteen over de foto heen.
    function show() {
      draw();
      dialog.scrollTop = 0;
      const head = dialog.querySelector("#start-title");
      if (head) { head.tabIndex = -1; head.focus({ preventScroll: true }); }
    }

    draw();
    dialog.addEventListener("cancel", event => event.preventDefault());
    document.body.append(dialog);
    dialog.showModal();
    show();
  }

  async function sendCount() {
    const payload = store.get("telling", null);
    if (!payload || !COUNT_URL || PREVIEW || sending) return;
    sending = true;
    try {
      const response = await fetch(COUNT_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        credentials: "omit",
        keepalive: true,
      });
      // 204: geteld. 400/404/413/415: nooit meer proberen. Anders later opnieuw.
      if (response.status < 500 && response.status !== 429) store.remove("telling");
    } catch (error) {
      /* geen netwerk: volgende keer */
    } finally {
      sending = false;
    }
  }

  // --- Kleuren van podia (CSSOM, want inline stijl mag niet) ----------------

  function paintDots() {
    root.querySelectorAll(".dot[data-color]").forEach(dot => {
      if (/^#[0-9A-F]{6}$/i.test(dot.dataset.color)) dot.style.background = dot.dataset.color;
    });
    root.querySelectorAll(".grid-act[data-color]").forEach(block => {
      if (/^#[0-9A-F]{6}$/i.test(block.dataset.color)) block.style.borderLeftColor = block.dataset.color;
    });
  }

  // --- Speurtocht (kids.js) ----------------------------------------------------

  // kids.js laadt vóór dit bestand en geeft een fabriek; die krijgt hier de
  // hulpjes van de app. Zonder kids.js werkt de rest gewoon.
  const robot = typeof window.KOZRobot === "function"
    ? window.KOZRobot({ h, icon, store, title, empty, render, getData: () => data, getProfile: () => profile, preview: PREVIEW })
    : null;

  // --- Start -------------------------------------------------------------------

  window.addEventListener("hashchange", () => {
    render();
    window.scrollTo(0, 0);
    countScreen(route().name);
  });
  window.addEventListener("beforeinstallprompt", event => {
    event.preventDefault();
    installPrompt = event;
    if (route().name === "info") render();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      if (Date.now() - usage.hiddenAt > SESSION_GAP_MS) newSession();
      usage.visibleSince = Date.now();
      sendUsage();
      refresh();
      sendCount();
    } else {
      sendUsage(true);
      usage.hiddenAt = Date.now();
      usage.visibleSince = 0;
    }
  });
  // Wie de app open heeft, telt elke twee minuten mee bij "nu in de app".
  setInterval(() => {
    if (document.visibilityState === "visible") sendUsage();
  }, 2 * 60000);
  window.addEventListener("online", sendCount);
  // De klok loopt door: "Nu" en "Straks" schuiven elke minuut mee, net als de
  // streep "nu" in het blokkenschema.
  setInterval(() => {
    if (document.visibilityState !== "visible" || document.getElementById("start")) return;
    const { name } = route();
    if (["nu", ""].includes(name) || (name === "timetable" && ttState.view === "schema")) keepScroll(render);
  }, 60000);
  // Wie de app open heeft, krijgt een noodmelding, drukte of wijziging binnen
  // een paar minuten; het pakket komt dan meestal als 304 terug.
  setInterval(() => {
    if (document.visibilityState === "visible") refresh();
  }, 4 * 60000);

  render();
  refresh();
  sendCount();
  newSession();
  countScreen(route().name);
  setTimeout(() => sendUsage(), 3000);
  // Een aangemeld toestel houdt zijn favorieten en dagen bij de server actueel.
  syncPush();
  if (!PREVIEW && body.dataset.sw && "serviceWorker" in navigator) {
    // Kwam het netwerk te laat en is het pakket toch nieuw (sw.js), dan meteen
    // opnieuw lezen: een noodmelding wacht niet op de volgende ronde.
    navigator.serviceWorker.addEventListener("message", event => {
      if (event.data && event.data.type === "koz-inhoud") refresh();
    });
    navigator.serviceWorker.register(body.dataset.sw, { scope: "/" }).catch(() => {});
  }
})();
