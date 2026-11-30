/* KOZ Festival – bezoekersapp.
 *
 * Eén pagina, gevoed door het inhoudspakket (/api/inhoud.json). Het pakket en
 * alles wat de bezoeker zelf kiest (favorieten, naam, leeftijd) staan in
 * localStorage, zodat de app zonder netwerk werkt. Naar de server gaan alleen
 * de antwoorden van de eerste start, één keer, als tellingen (bezoekers/counts.py).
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
  const PREFIX = PREVIEW ? "koz-voorbeeld." : "koz.";
  const TZ = "Europe/Amsterdam";
  const SVG = "http://www.w3.org/2000/svg";

  // --- Opslag op het toestel -----------------------------------------------

  const store = {
    get(key, fallback) {
      try {
        const value = localStorage.getItem(PREFIX + key);
        return value === null ? fallback : JSON.parse(value);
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
  let started = store.get("gestart", false);
  let mapState = { category: "", selected: null };
  let ttState = { day: null, onlyFavourites: false };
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
    terug: ["M15 6l-6 6 6 6"],
    kruis: ["M6 6l12 12M18 6L6 18"],
    plus: ["M12 5v14M5 12h14"],
    min: ["M5 12h14"],
    passend: ["M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"],
    podium: ["M9 18V6l10-2v12", "circle:6.5,18,2.5", "circle:16.5,16,2.5"],
    eten: ["M7 3v8M5 3v4a2 2 0 0 0 4 0V3M7 11v10M17 3c-2 0-3 3-3 6s1 4 3 4v8"],
    voorziening: ["circle:12,12,9", "M12 11v6M12 7.5v.5"],
    attractie: ["M12 3l2.6 5.6 6 .7-4.5 4 1.3 6-5.4-3.1-5.4 3.1 1.3-6-4.5-4 6-.7z"],
    kids: ["rect:5,8,14,11,3", "M12 8V4", "circle:9.5,13.5,1", "circle:14.5,13.5,1"],
    overig: ["circle:12,12,4"],
    munt: ["circle:12,12,9", "M15 9.5a3.5 3.5 0 1 0 0 5M7.5 11h5M7.5 13h5"],
    toilet: ["circle:8,5,2", "circle:16,5,2", "M8 9v11M16 9v11M5 13l3-4 3 4M13 9h6l-1 6h-4z"],
    telefoon: ["M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"],
    beginscherm: ["rect:6,2,12,20,2", "M12 8v6M9 11h6"],
  };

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
        data = fresh;
        store.set("inhoud", data);
        render();
      }
    } catch (error) {
      /* geen netwerk: de bewaarde inhoud blijft staan */
    }
  }

  // --- Favorieten --------------------------------------------------------------

  function toggleFavourite(id) {
    if (favourites.has(id)) favourites.delete(id);
    else favourites.add(id);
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
        aan: ["Meldingen staan aan: nieuws van de organisatie en tien minuten vooraf een seintje voor je favorieten.", "Meldingen uit"],
        uit: ["Krijg nieuws van de organisatie (weer, wijzigingen) en tien minuten vooraf een seintje voor je favoriete acts.", "Meldingen aan"],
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
        show(pushStatus === "aan" ? await window.KOZPush.disable() : await window.KOZPush.enable(store.get("dagen", []), [...favourites]));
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
    let arg = "";
    try {
      arg = parts[1] ? decodeURIComponent(parts[1]) : "";
    } catch (error) {
      /* kapot adres (%E0): zonder argument verder, niet het hele scherm leeg */
    }
    return { name: parts[0] || "nu", arg };
  }

  function header() {
    const live = liveDay();
    const next = live || nextDay();
    const pill = next ? `${shortDay(next)} · ${next.name}` : data && data.edition ? data.edition : "";
    return h(
      "header",
      { class: "top" },
      h("a", { class: "logo", href: "#/nu", "aria-label": "KOZ Festival, naar Nu" }, "KOZ", h("span", { text: "." })),
      pill ? h("span", { class: "pill", text: pill }) : null,
      h("a", { class: "help-button", href: "#/hulp" }, icon("hulp", 18), "Hulp"),
    );
  }

  function tabbar(active) {
    // De Kids-tab alleen als er een speurtocht in het pakket staat (kids.js).
    const tabs = robot && data && data.hunt ? [...TABS.slice(0, 3), ["robot", "Kids"], TABS[3]] : TABS;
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

  function render() {
    const { name, arg } = route();
    const active = { punt: "kaart", act: "timetable", hulp: "", mijn: "info" }[name] ?? name;
    let screen;
    if (closed) screen = h("main", { class: "screen" }, empty("KOZ Festival", "De app is even niet beschikbaar. Kijk later nog eens."));
    else if (!data) screen = h("main", { class: "screen" }, empty("Even geduld", "De app haalt de inhoud op. Zonder netwerk lukt dat de eerste keer niet."));
    else if (name === "timetable") screen = timetableScreen(arg);
    else if (name === "kaart") screen = mapScreen(arg);
    else if (name === "punt") screen = mapScreen("", Number(arg));
    else if (name === "act") screen = actScreen(Number(arg));
    else if (name === "info") screen = infoScreen();
    else if (name === "hulp") screen = helpScreen();
    else if (name === "mijn") screen = mineScreen();
    else if (name === "robot" && robot) screen = robot.screen();
    else screen = nowScreen();
    root.replaceChildren(header(), screen, tabbar(active));
    paintDots();
    if (data && !started && !PREVIEW) startDialog();
    else if (data && !started && PREVIEW && !store.get("voorbeeld-start-gezien", false)) startDialog();
  }

  // --- Nu --------------------------------------------------------------------

  function actRow(act, { showDay = false } = {}) {
    const place = stage(act.stage);
    const day = dayById(act.day);
    const overlap = overlapsOf(act);
    return h(
      "li",
      { class: "act-row" },
      h(
        "a",
        { class: "act-link", href: `#/act/${act.id}` },
        h("span", { class: "time", text: act.start_label }),
        h(
          "span",
          { class: "act-main" },
          h("strong", { text: act.name }),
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
    return h(
      "div",
      { class: "quick-grid" },
      link("#/info", "munt", "Munten", h("strong", { class: "price", text: "€1,99" })),
      link("#/kaart/hulp", "hulp", "EHBO"),
      link("#/kaart/voorziening", "toilet", "Toilet"),
      link("#/kaart/eten", "eten", "Eten"),
    );
  }

  function nowScreen() {
    const moment = now();
    const live = liveDay(moment);
    const parts = [];
    if (profile.naam) parts.push(h("p", { class: "greeting", text: `Hoi ${profile.naam}!` }));

    if (live) {
      const today = actsOf(live.id);
      const playing = today.filter(act => at(act.start) <= moment && moment < endOf(act));
      if (playing.length) {
        playing.forEach((act, index) => {
          const place = stage(act.stage);
          parts.push(
            h(
              "section",
              { class: index === 0 ? "hero" : "hero small" },
              h("p", { class: "eyebrow" }, h("span", { class: "live-dot" }), place ? `Nu op ${place.name}` : "Nu"),
              h("a", { class: "hero-name", href: `#/act/${act.id}`, text: act.name }),
              h("div", { class: "hero-foot" }, h("span", { text: `${act.start_label}${act.end_label ? `–${act.end_label}` : ""}` }), favButton(act, "dark")),
            ),
          );
        });
      } else {
        parts.push(h("section", { class: "hero" }, h("p", { class: "eyebrow", text: live.name }), h("p", { class: "hero-name", text: "Het terrein is open" }), h("p", { text: live.closes ? `Tot ${clock(at(live.closes))}` : "" })));
      }
      const later = today.filter(act => at(act.start) > moment).slice(0, 4);
      parts.push(
        h(
          "section",
          { class: "block" },
          h("h2", { class: "label", text: "Straks" }),
          later.length ? h("ul", { class: "list" }, later.map(act => actRow(act))) : h("p", { class: "muted", text: "Dit was het voor vandaag." }),
        ),
      );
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
          h(
            "section",
            { class: "hero" },
            h("p", { class: "eyebrow", text: next.name }),
            h("p", { class: "hero-name", text: when }),
            h("p", { text: `${longDay(next)}${hours(next) ? ` · ${hours(next)}` : ""}` }),
          ),
        );
        if (days().length > 1) {
          parts.push(
            h(
              "section",
              { class: "block" },
              h("h2", { class: "label", text: data.edition || "Programma" }),
              h(
                "ul",
                { class: "list" },
                days().map(day =>
                  h("li", { class: "day-row" }, h("a", { href: `#/timetable/${day.id}` }, h("strong", { text: day.name }), h("span", { class: "muted small", text: `${longDay(day)}${hours(day) ? ` · ${hours(day)}` : ""}` })), icon("verder", 18)),
                ),
              ),
            ),
          );
        }
      } else if (days().length) {
        parts.push(h("section", { class: "hero" }, h("p", { class: "eyebrow", text: data.edition || "KOZ" }), h("p", { class: "hero-name", text: "Bedankt en tot volgend jaar!" })));
      } else {
        parts.push(empty("Het programma volgt", "Zodra de dagen en tijden bekend zijn, staan ze hier."));
      }
      const mine = acts().filter(act => favourites.has(act.id) && endOf(act) > moment).slice(0, 5);
      if (mine.length) {
        parts.push(h("section", { class: "block" }, h("h2", { class: "label", text: "Jouw favorieten" }), h("ul", { class: "list" }, mine.map(act => actRow(act, { showDay: true })))));
      }
    }
    parts.push(quickLinks());
    return h("main", { class: "screen" }, parts);
  }

  // --- Timetable ---------------------------------------------------------------

  function timetableScreen(arg) {
    const all = days();
    if (!all.length) return h("main", { class: "screen" }, title("Timetable"), empty("Line-up volgt", "De acts en tijden komen hier zodra ze bekend zijn."));
    const chosen = dayById(Number(arg)) || dayById(ttState.day) || defaultDay();
    ttState.day = chosen.id;
    const list = actsOf(chosen.id).filter(act => !ttState.onlyFavourites || favourites.has(act.id));
    const favCount = acts().filter(act => favourites.has(act.id)).length;
    return h(
      "main",
      { class: "screen" },
      title("Timetable"),
      h(
        "div",
        { class: "segmented", role: "group", "aria-label": "Dag" },
        all.map(day =>
          h("a", { href: `#/timetable/${day.id}`, class: "segment", "aria-current": day.id === chosen.id ? "true" : null }, h("span", { class: "small", text: shortDay(day) }), h("strong", { text: day.name.replace(/^KOZ[- ]/i, "") })),
        ),
      ),
      h("p", { class: "muted small", text: [chosen.name, hours(chosen)].filter(Boolean).join(" · ") }),
      h(
        "div",
        { class: "chips", role: "group", "aria-label": "Welke acts" },
        h("button", { type: "button", class: "chip", "aria-pressed": ttState.onlyFavourites ? "false" : "true", onclick: () => { ttState.onlyFavourites = false; render(); } }, "Alles"),
        h("button", { type: "button", class: "chip", "aria-pressed": ttState.onlyFavourites ? "true" : "false", onclick: () => { ttState.onlyFavourites = true; render(); } }, `Mijn favorieten${favCount ? ` (${favCount})` : ""}`),
      ),
      list.length
        ? h("ul", { class: "list" }, list.map(act => actRow(act)))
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
      act.image ? h("img", { class: "act-photo", src: act.image, alt: "", loading: "lazy" }) : null,
      h("div", { class: "act-head" }, h("h1", { text: act.name }), favButton(act)),
      h("p", { class: "muted", text: [day ? longDay(day) : null, `${act.start_label}${act.end_label ? `–${act.end_label}` : ""}`, place ? place.name : null].filter(Boolean).join(" · ") }),
      overlap.length ? h("p", { class: "card warn-card", text: `Overlapt met ${overlap.map(item => item.name).join(", ")}.` }) : null,
      act.description ? paragraphs(act.description) : null,
      place && place.poi ? h("a", { class: "button", href: `#/punt/${place.poi}` }, icon("kaart", 20), `${place.name} op de kaart`) : null,
    );
  }

  // --- Kaart -------------------------------------------------------------------

  function mapScreen(arg, poiId) {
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
    const viewer = mapViewer(data.map, shown, selected, poiId);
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
      selected
        ? h(
            "section",
            { class: "card poi-card", "aria-live": "polite" },
            h("span", { class: "pin-badge", dataset: { cat: selected.category } }, icon(selected.category, 20)),
            h("div", {}, h("strong", { text: selected.name }), h("p", { class: "muted small", text: selected.description || (category(selected.category) || {}).name || "" })),
          )
        : h("p", { class: "muted small", text: "Tik op een punt voor meer informatie. Knijp of scroll om in te zoomen." }),
      h(
        "details",
        { class: "card poi-list" },
        h("summary", { text: `Alle plekken als lijst (${shown.length})` }),
        h(
          "ul",
          { class: "list plain" },
          shown.map(poi => h("li", {}, h("a", { href: `#/punt/${poi.id}` }, h("span", { class: "pin-badge small", dataset: { cat: poi.category } }, icon(poi.category, 16)), h("span", { text: poi.name })))),
        ),
      ),
    );
  }

  function mapViewer(map, points, selected, focusId) {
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
          dataset: { cat: poi.category },
          "aria-label": poi.name,
          onclick: () => {
            if (moved) return;
            mapState.selected = poi.id;
            keepView = true;
            // Kwam je via een link op één punt, dan hoort de link niet meer.
            if (route().name === "punt") history.replaceState(null, "", mapState.category ? `#/kaart/${mapState.category}` : "#/kaart");
            render();
          },
        },
        icon(poi.category, 16),
      );
      pin.style.left = `${poi.x}%`;
      pin.style.top = `${poi.y}%`;
      canvas.append(pin);
    }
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

  function blocks(kind) {
    return info(kind).map(block => h("section", { class: "card info-block" }, h("h2", { text: block.title }), paragraphs(block.body)));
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
      h("a", { class: "button ghost", href: "#/hulp" }, icon("hulp", 20), "Hulp en nood"),
      pushCard(),
      installCard(),
      h("a", { class: "button ghost", href: "#/mijn" }, "Jouw gegevens in deze app"),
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
    );
  }

  function mineScreen() {
    const name = h("input", { id: "naam", maxlength: "30", autocomplete: "given-name", value: profile.naam || "" });
    const age = h("input", { id: "leeftijd", inputmode: "numeric", pattern: "[0-9]*", maxlength: "2", value: profile.leeftijd ?? "" });
    return h(
      "main",
      { class: "screen" },
      h("a", { class: "back", href: "#/info" }, icon("terug", 18), "Info"),
      title("Jouw gegevens", "Alles hieronder blijft op deze telefoon. Er gaat niets naar KOZ."),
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
      h("p", { class: "muted small", text: `Favorieten: ${favourites.size}.` }),
      h(
        "button",
        {
          type: "button",
          class: "button ghost danger",
          onclick: () => {
            if (!window.confirm("Je naam, leeftijd en favorieten van deze telefoon wissen?")) return;
            favourites = new Set();
            profile = {};
            ["favorieten", "profiel"].forEach(key => store.remove(key));
            render();
          },
        },
        "Wissen van deze telefoon",
      ),
    );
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
      if (step === 1) {
        content.push(
          h("p", { class: "logo big" }, "KOZ", h("span", { text: "." })),
          h("h2", { id: "start-title", text: `Welkom bij ${data.edition || "KOZ Festival"}` }),
          h("p", { class: "muted", text: "Timetable, plattegrond en alles wat je moet weten. Werkt ook zonder netwerk." }),
          h("label", { for: "start-naam", text: "Hoe heet je? (mag je overslaan)" }),
          name,
          h("label", { for: "start-leeftijd", text: "Hoe oud ben je? (mag je overslaan)" }),
          age,
          h("p", { class: "muted small", text: "Je naam en leeftijd blijven op je telefoon." }),
          h("div", { class: "actions" }, h("button", { type: "button", class: "button", onclick: () => { step = 2; draw(); } }, "Volgende")),
        );
      } else {
        content.push(
          h("h2", { id: "start-title", text: "Help ons KOZ beter te maken" }),
          h("p", { class: "muted", text: "Drie korte vragen, allemaal mogen ze leeg blijven. We tellen alleen de antwoorden op; ze zijn niet terug te leiden naar jou." }),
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

    draw();
    dialog.addEventListener("cancel", event => event.preventDefault());
    document.body.append(dialog);
    dialog.showModal();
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
  });
  window.addEventListener("beforeinstallprompt", event => {
    event.preventDefault();
    installPrompt = event;
    if (route().name === "info") render();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      refresh();
      sendCount();
    }
  });
  window.addEventListener("online", sendCount);
  // De klok loopt door: "Nu" en "Straks" schuiven elke minuut mee.
  setInterval(() => {
    if (document.visibilityState === "visible" && ["nu", ""].includes(route().name) && !document.getElementById("start")) render();
  }, 60000);

  render();
  refresh();
  sendCount();
  // Een aangemeld toestel houdt zijn favorieten en dagen bij de server actueel.
  syncPush();
  if (!PREVIEW && body.dataset.sw && "serviceWorker" in navigator) {
    navigator.serviceWorker.register(body.dataset.sw, { scope: "/" }).catch(() => {});
  }
})();
