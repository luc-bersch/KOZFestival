/* KOZ Kids – de speurtocht "Bouw de robot".
 *
 * Laadt vóór app.js en geeft een fabriek (window.KOZRobot) die app.js aanroept
 * met zijn hulpjes. Alles speelt zich op de telefoon af: spelers, voortgang en
 * het diploma staan in localStorage, er gaat niets naar de server. Zonder
 * netwerk werkt het dus ook.
 *
 * Adressen (achter het hekje, zodat een QR-code ook zonder netwerk opent):
 *   #/robot                 overzicht, robot en posten
 *   #/robot/bord/<code>     vanaf de QR-code op een bord
 *   #/robot/post/<id>       de opdracht bij een gescand bord
 *   #/robot/scan            scannen met de camera of de code intypen
 *   #/robot/spelers         spelers toevoegen en wisselen
 *   #/robot/diploma         het diploma met de code voor de infostand
 *
 * Strenge CSP: alleen DOM-methodes en classes, kleur van de robot via CSSOM.
 */
(() => {
  "use strict";

  // Zelfde tekens als bezoekers/models_hunt.py (geen 0/O, 1/I, enz.).
  const CODE_ALPHABET = "ACDEFHJKMNPRTUVWXY34679";
  const COLORS = ["#FF4F81", "#FFC43D", "#2ED3B7", "#B79BFF", "#3D7BFF", "#FF8A3D"];
  const COLOR_NAMES = { "#FF4F81": "roze", "#FFC43D": "geel", "#2ED3B7": "groen", "#B79BFF": "paars", "#3D7BFF": "blauw", "#FF8A3D": "oranje" };
  const SYMBOLS = ["🤖", "⚙️", "🔩", "🔋", "💡", "🚀", "📡", "🧲"];
  const SVG = "http://www.w3.org/2000/svg";
  // Aankleden (in de coördinaten van de robot, 120 × 162). De gouden kroon
  // verdien je met de podiumcode; de rest mag meteen zodra de kop er is.
  const OUTFITS = [
    { id: "", name: "Niets" },
    { id: "pet", name: "Pet", shapes: [["rect", { x: 36, y: 12, width: 48, height: 13, rx: 6 }], ["rect", { x: 74, y: 20, width: 24, height: 5, rx: 2.5 }]] },
    { id: "bril", name: "Zonnebril", shapes: [["rect", { x: 39, y: 34, width: 18, height: 12, rx: 4 }], ["rect", { x: 63, y: 34, width: 18, height: 12, rx: 4 }], ["rect", { x: 55, y: 37, width: 10, height: 3, rx: 1.5 }]] },
    { id: "strik", name: "Strik", shapes: [["path", { d: "M46 58 L60 64 L46 70 Z" }], ["path", { d: "M74 58 L60 64 L74 70 Z" }], ["circle", { cx: 60, cy: 64, r: 3.5 }]] },
    { id: "kroon", name: "Gouden kroon", crown: true, shapes: [["path", { d: "M38 24 L40 8 L50 17 L60 4 L70 17 L80 8 L82 24 Z" }]] },
  ];

  // Wat de robot zegt. Deze zinnen, de uitleg en de opdrachten staan ook als
  // ingesproken geluid in bezoekers/static/bezoekers/stem/ (scripts/stem.sh);
  // een tekst zonder geluid leest de telefoon zelf voor.
  // STEM-BEGIN
  const LINES = {
    start: "Help! Ik ben uit elkaar gevallen bij het opbouwen van het festival. Mijn onderdelen liggen verstopt op het terrein. Wil jij mij weer in elkaar zetten?",
    halfway: "Ik voel me al een stuk beter. Zoek je verder?",
    almost: "Nog één onderdeel en dan ben ik helemaal heel!",
    complete: "Ik ben helemaal heel! Dankjewel, uitvinder! Haal snel je diploma op.",
    wrong: "Oeps, dat klopt nog niet. Probeer het nog eens!",
    hint: "Bijna! Kijk eens naar de hint.",
    solution: "Dat was een lastige. Je krijgt het onderdeel toch!",
    part: "Joepie, weer een onderdeel erbij! Ik word steeds sterker.",
    antenne: "Piep piep! Met mijn antenne hoor ik weer alles.",
    kop: "Hé, ik kan weer zien! Hallo daar!",
    lijf: "Mijn hart klopt weer. Boem, boem, boem!",
    linkerarm: "Kijk eens, ik kan weer zwaaien!",
    rechterarm: "Twee armen! Nu kan ik klappen.",
    benen: "Ik kan weer staan. Tijd om te dansen!",
    gouden: "Wauw, het gouden tandwiel! Daar glim ik helemaal van.",
    code: "Gekraakt! De geheime code zet mij helemaal aan.",
    kroon: "Een gouden kroon! Nu ben ik de koning van het festival.",
    diploma: "Wat ben jij een goede uitvinder. Laat dit diploma zien en haal je beloning op!",
  };
  // STEM-END

  /** Zelfde sleutel als scripts/stem.mjs: de naam van het geluidsbestand. */
  async function voiceKey(text) {
    if (!(window.crypto && crypto.subtle)) return "";
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`koz-stem2:${String(text).trim()}`));
    return [...new Uint8Array(digest)].slice(0, 8).map(b => b.toString(16).padStart(2, "0")).join("");
  }

  /** Zoals normalise() in bezoekers/models_hunt.py. */
  function normalise(text) {
    return String(text || "").normalize("NFKD").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
  }

  async function secretHash(value) {
    if (!(window.crypto && crypto.subtle)) return null;
    const bytes = new TextEncoder().encode(`koz-robot:${normalise(value)}`);
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, "0")).join("");
  }

  function randomCode(length) {
    const values = new Uint32Array(length);
    crypto.getRandomValues(values);
    return [...values].map(v => CODE_ALPHABET[v % CODE_ALPHABET.length]).join("");
  }

  /** Diplomacode: vijf willekeurige tekens en een controleteken, zodat de
   *  infostand een verzonnen of verkeerd overgetypte code herkent. Zelfde
   *  rekensom als diploma_code_ok() in bezoekers/models_hunt.py. */
  function diplomaCode() {
    const body = randomCode(5);
    const sum = [...body].reduce((total, ch, i) => total + (i + 1) * CODE_ALPHABET.indexOf(ch), 0);
    return body + CODE_ALPHABET[sum % CODE_ALPHABET.length];
  }

  function diplomaOk(code) {
    if (typeof code !== "string" || !new RegExp(`^[${CODE_ALPHABET}]{6}$`).test(code)) return false;
    const sum = [...code.slice(0, 5)].reduce((total, ch, i) => total + (i + 1) * CODE_ALPHABET.indexOf(ch), 0);
    return code[5] === CODE_ALPHABET[sum % CODE_ALPHABET.length];
  }

  function randomId() {
    return randomCode(10);
  }

  function shuffle(list) {
    const copy = [...list];
    for (let i = copy.length - 1; i > 0; i -= 1) {
      const j = Math.floor(Math.random() * (i + 1));
      [copy[i], copy[j]] = [copy[j], copy[i]];
    }
    return copy;
  }

  window.KOZRobot = app => {
    const { h, icon, store, empty } = app;
    let state = load();
    // Per opdracht: hoe vaak fout, en tijdelijke spelstand (puzzel, memory).
    let attempt = { key: "", tries: 0, feedback: "", game: null, mood: "" };
    let scanner = null;
    // Het onderdeel dat net verdiend is: dat springt erin en de robot zegt iets.
    let justEarned = null;

    // --- Opslag ---------------------------------------------------------------

    function load() {
      const saved = store.get("robot", null);
      if (saved && Array.isArray(saved.players)) {
        // Een kapotte speler (oude versie, met de hand veranderd) laat de rest staan.
        saved.players = saved.players.filter(p => p && typeof p === "object" && !Array.isArray(p));
        return saved;
      }
      return { players: [], current: null };
    }

    function save() {
      store.set("robot", state);
    }

    function hunt() {
      const data = app.getData();
      return data && data.hunt ? data.hunt : null;
    }

    function player() {
      return state.players.find(p => p.id === state.current) || state.players[0] || null;
    }

    function regularPosts() {
      return hunt().posts.filter(post => !post.bonus);
    }

    function isDone(p, post) {
      return Boolean(p && p.done && p.done[post.id]);
    }

    function complete(p) {
      // Wie zijn diploma al heeft, houdt het, ook als er later een bord bij komt.
      if (p && p.diploma) return true;
      const posts = regularPosts();
      return posts.length > 0 && posts.every(post => isDone(p, post));
    }

    function levelName(id) {
      const level = hunt().levels.find(item => item.id === id);
      return level ? level.name : id;
    }

    function go(hash) {
      if (location.hash === hash) app.render();
      else location.hash = hash;
    }

    // --- Voorlezen ------------------------------------------------------------

    // Een ingesproken zin (bezoekers/static/bezoekers/stem/) klinkt overal
    // hetzelfde en werkt zonder netwerk zodra hij één keer gespeeld is; de
    // stem van de telefoon is er alleen voor teksten zonder geluid. Het
    // opzoeken gebeurt vooraf: Safari speelt alleen geluid binnen een tik, en
    // een hash berekenen is asynchroon.
    //
    // Afspelen via Web Audio, niet via <audio>: een <audio> vraagt stukjes
    // (Range) op, en die bewaart de service worker niet. Met fetch() komt het
    // hele bestand in de cache en werkt het daarna ook zonder netwerk.
    const voiceUrls = new Map();
    const clips = new Map();
    let audioCtx = null;
    let source = null;
    let speakToken = 0;

    function prepareVoice() {
      const hu = hunt();
      const known = (hu && hu.voice) || {};
      if (!Object.keys(known).length) return;
      const texts = [...Object.values(LINES), hu.intro];
      for (const post of hu.posts) for (const task of Object.values(post.tasks)) texts.push(task.prompt, task.hint);
      for (const text of texts) {
        if (!text || voiceUrls.has(text)) continue;
        voiceUrls.set(text, "");
        voiceKey(text).then(key => {
          if (!known[key]) return;
          voiceUrls.set(text, known[key]);
          // Alvast ophalen, zodat de robot op het terrein ook zonder netwerk praat.
          clipData(known[key]);
        });
      }
    }

    function context() {
      const Context = window.AudioContext || window.webkitAudioContext;
      if (!Context) return null;
      if (!audioCtx) {
        audioCtx = new Context();
        // iOS 17+: ook geluid met de stilknop aan, net als een video.
        if (navigator.audioSession) {
          try {
            navigator.audioSession.type = "playback";
          } catch (error) {
            /* oudere iOS */
          }
        }
      }
      if (audioCtx.state === "suspended") audioCtx.resume().catch(() => {});
      return audioCtx;
    }

    function clipData(url) {
      if (!clips.has(url)) {
        clips.set(url, fetch(url).then(response => (response.ok ? response.arrayBuffer() : null)).catch(() => null));
      }
      return clips.get(url);
    }

    async function clipBuffer(ctx, url) {
      const data = await clipData(url);
      if (!data) {
        clips.delete(url);
        return null;
      }
      try {
        // Een kopie: decodeAudioData maakt de buffer leeg.
        return await new Promise((resolve, reject) => ctx.decodeAudioData(data.slice(0), resolve, reject));
      } catch (error) {
        return null;
      }
    }

    function voiceOn() {
      return state.voice !== false;
    }

    function hush() {
      speakToken += 1;
      if (source) {
        try {
          source.stop();
        } catch (error) {
          /* al gestopt */
        }
        source = null;
      }
      if ("speechSynthesis" in window) speechSynthesis.cancel();
    }

    function phoneVoice(text) {
      if (!("speechSynthesis" in window)) return;
      const speech = new SpeechSynthesisUtterance(text);
      speech.lang = "nl-NL";
      speech.rate = 0.9;
      speechSynthesis.speak(speech);
    }

    /** Laat de robot iets zeggen. ``force``: ook als de stem uit staat (de knop). */
    function speak(text, { force = false } = {}) {
      if (!text || (!force && !voiceOn())) return;
      hush();
      const url = voiceUrls.get(text);
      // De context binnen de tik maken of wekken; het afspelen mag daarna.
      const ctx = url ? context() : null;
      if (!ctx) {
        phoneVoice(text);
        return;
      }
      const token = speakToken;
      clipBuffer(ctx, url).then(buffer => {
        if (token !== speakToken) return;
        // iOS laat een geluidscontext buiten een tik (na een scan) soms stil
        // staan; dan liever de stem van de telefoon dan niets.
        if (!buffer || ctx.state !== "running") {
          phoneVoice(text);
          return;
        }
        source = ctx.createBufferSource();
        source.buffer = buffer;
        source.connect(ctx.destination);
        source.start();
      });
    }

    function readAloud(text) {
      if (!text || !(voiceUrls.get(text) || "speechSynthesis" in window)) return null;
      return h("button", { type: "button", class: "button ghost small robot-read", onclick: () => speak(text, { force: true }) }, "🔊 Voorlezen");
    }

    /** De robot met een tekstballon. */
    function robotSays(p, text, { small = false, mood = "" } = {}) {
      return h(
        "div",
        { class: `robot-talk${small ? " small" : ""}` },
        robotDrawing(p, { big: !small, mood }),
        h(
          "div",
          { class: "robot-bubble" },
          h("p", { text }),
          voiceUrls.get(text) || "speechSynthesis" in window
            ? h("button", { type: "button", class: "robot-speaker", "aria-label": "Laat de robot het zeggen", onclick: () => speak(text, { force: true }) }, "🔊")
            : null,
        ),
      );
    }

    function progressLine(p) {
      const posts = regularPosts();
      const done = posts.filter(post => isDone(p, post)).length;
      if (complete(p)) return p.master ? LINES.code : LINES.complete;
      if (!done) return LINES.start;
      if (done === posts.length - 1) return LINES.almost;
      if (done * 2 >= posts.length) return LINES.halfway;
      const last = posts.filter(post => isDone(p, post)).sort((a, b) => String(p.done[b.id].at).localeCompare(String(p.done[a.id].at)))[0];
      return lineFor(last);
    }

    /** Typefouten mogen: bij een woord van vijf letters of meer telt één
     *  letter verschil (verwisseld, vergeten of te veel) nog als goed. */
    function closeEnough(given, answers) {
      const word = normalise(given);
      return answers.some(answer => answer === word || (answer.length >= 5 && distance(answer, word) <= 1));
    }

    /** Aantal tikfouten tussen twee woorden (Damerau-Levenshtein, beperkt). */
    function distance(a, b) {
      if (Math.abs(a.length - b.length) > 1) return 2;
      const d = Array.from({ length: a.length + 1 }, (_, i) => [i, ...Array(b.length).fill(0)]);
      for (let j = 1; j <= b.length; j += 1) d[0][j] = j;
      for (let i = 1; i <= a.length; i += 1) {
        for (let j = 1; j <= b.length; j += 1) {
          d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
          if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) d[i][j] = Math.min(d[i][j], d[i - 2][j - 2] + 1);
        }
      }
      return d[a.length][b.length];
    }

    function lineFor(post) {
      if (post.bonus) return LINES.gouden;
      return LINES[normalise(post.part)] || LINES.part;
    }

    // --- De robot -------------------------------------------------------------

    // Plekken voor de onderdelen, in de volgorde van de posten: antenne, kop,
    // lijf, linkerarm, rechterarm, benen. Meer posten krijgen een bout erbij.
    const SLOTS = [
      [["rect", { x: 57, y: 4, width: 6, height: 18, rx: 3 }], ["circle", { cx: 60, cy: 6, r: 6 }]],
      [["rect", { x: 34, y: 22, width: 52, height: 40, rx: 12 }]],
      [["rect", { x: 28, y: 66, width: 64, height: 58, rx: 10 }]],
      [["rect", { x: 8, y: 70, width: 16, height: 46, rx: 8 }]],
      [["rect", { x: 96, y: 70, width: 16, height: 46, rx: 8 }]],
      [["rect", { x: 36, y: 128, width: 18, height: 30, rx: 6 }], ["rect", { x: 66, y: 128, width: 18, height: 30, rx: 6 }]],
    ];

    function shape(tag, attrs) {
      const element = document.createElementNS(SVG, tag);
      Object.entries(attrs).forEach(([k, v]) => element.setAttribute(k, v));
      return element;
    }

    // Wat een onderdeel de robot laat doen (kids.css): de antenne knippert, de
    // kop knippert met zijn ogen, het lijf krijgt een kloppend hart, de armen
    // zwaaien en met benen danst hij. Klaar: hij danst en glimt.
    const ALIVE = ["has-antenne", "has-kop", "has-lijf", "has-links", "has-rechts", "has-benen"];

    /** Wat de robot aan heeft; de kroon alleen als hij verdiend is. */
    function outfitOf(p) {
      const outfit = p && OUTFITS.find(item => item.id && item.id === p.outfit);
      return outfit && (!outfit.crown || p.crown) ? outfit : null;
    }

    function hasHead(p) {
      const head = regularPosts()[1];
      return Boolean(head && isDone(p, head)) || complete(p);
    }

    function robotDrawing(p, { big = false, mood = "" } = {}) {
      const svg = document.createElementNS(SVG, "svg");
      svg.setAttribute("viewBox", "0 0 120 162");
      const posts = regularPosts();
      const done = posts.filter(post => isDone(p, post)).length;
      const classes = ["robot-art", big ? "big" : "", mood];
      posts.forEach((post, index) => { if (isDone(p, post) && ALIVE[index]) classes.push(ALIVE[index]); });
      if (complete(p)) classes.push("is-klaar");
      svg.setAttribute("class", classes.filter(Boolean).join(" "));
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", `Robot: ${done} van de ${posts.length} onderdelen`);
      const body = shape("g", { class: "robot-body" });
      posts.forEach((post, index) => {
        const parts = SLOTS[index] || [["circle", { cx: 40 + ((index - SLOTS.length) % 4) * 13, cy: 95 + Math.floor((index - SLOTS.length) / 4) * 13, r: 5 }]];
        const fresh = justEarned && justEarned.post === post.id && justEarned.player === (p && p.id);
        const group = shape("g", { class: `slot slot-${index}${isDone(p, post) ? " on" : ""}${fresh ? " fresh" : ""}` });
        for (const [tag, attrs] of parts) group.append(shape(tag, { ...attrs, class: isDone(p, post) ? "part on" : "part" }));
        if (index === 0 && isDone(p, post)) group.append(shape("circle", { cx: 60, cy: 6, r: 3, class: "light" }));
        if (index === 2 && isDone(p, post)) group.append(shape("path", { d: "M60 104 l-8 -8 a5 5 0 0 1 8 -6 a5 5 0 0 1 8 6 z", class: "heart" }));
        body.append(group);
      });
      // Ogen en mond als de kop er is.
      if (posts[1] && isDone(p, posts[1])) {
        const face = shape("g", { class: "face" });
        for (const cx of [48, 72]) face.append(shape("circle", { cx, cy: 40, r: 5, class: "eye blink" }));
        face.append(shape("rect", { x: 48, y: 50, width: 24, height: 4, rx: 2, class: "eye mouth" }));
        body.append(face);
        const outfit = outfitOf(p);
        if (outfit) {
          const worn = shape("g", { class: `acc acc-${outfit.id}` });
          for (const [tag, attrs] of outfit.shapes) worn.append(shape(tag, attrs));
          body.append(worn);
        }
      }
      svg.append(body);
      if (p && p.color && /^#[0-9A-F]{6}$/i.test(p.color)) svg.style.setProperty("--robot", p.color);
      return svg;
    }

    // --- Schermen -------------------------------------------------------------

    function screen() {
      const parts = location.hash.replace(/^#\/?/, "").split("/");
      const view = parts[1] || "";
      let arg = "";
      try {
        arg = parts[2] ? decodeURIComponent(parts[2]) : "";
      } catch (error) {
        /* kapot adres (%E0): behandelen als onbekende code */
      }
      // Ook bij opnieuw tekenen van het scanscherm: de oude video hangt nergens meer.
      stopScanner();
      const main = h("main", { class: "screen robot" });
      if (!hunt()) {
        main.append(empty("Speurtocht", "De speurtocht staat nog niet in de app."));
        return main;
      }
      prepareVoice();
      let parts2;
      if (view === "bord") parts2 = boardScreen(arg);
      else if (view === "mee") parts2 = moveScreen(arg);
      else if (view === "spelers" || !player()) parts2 = playersScreen();
      else if (view === "post") parts2 = postScreen(Number(arg));
      else if (view === "scan") parts2 = scanScreen();
      else if (view === "diploma") parts2 = diplomaScreen();
      else parts2 = overviewScreen();
      main.append(...parts2.filter(Boolean));
      return main;
    }

    function playerBar() {
      const p = player();
      if (!p) return null;
      return h(
        "a",
        { class: "robot-player", href: "#/robot/spelers" },
        h("span", { class: "robot-avatar", text: (p.name || "?").slice(0, 1).toUpperCase() }),
        h("span", {}, h("strong", { text: p.name }), " · ", levelName(p.level)),
        state.players.length > 1 ? h("span", { class: "muted small", text: "Wisselen" }) : h("span", { class: "muted small", text: "Spelers" }),
      );
    }

    function overviewScreen() {
      const hu = hunt();
      const p = player();
      const posts = regularPosts();
      const bonus = hu.posts.filter(post => post.bonus);
      const done = posts.filter(post => isDone(p, post)).length;
      const out = [
        playerBar(),
        h("div", { class: "title" }, h("h1", { text: hu.title }), h("p", { class: "muted", text: `${done} van de ${posts.length} onderdelen` })),
        h("div", { class: "robot-stage" }, robotSays(p, progressLine(p))),
      ];
      if (complete(p)) {
        out.push(h("a", { class: "button wide", href: "#/robot/diploma" }, "🎉 Je robot is klaar! Naar je diploma"));
      } else {
        out.push(h("a", { class: "button wide", href: "#/robot/scan" }, icon("plus", 20), "Scan een robotbord"));
      }
      if (p.level === "meester" && hu.codeword_length) out.push(codePanel(p));
      out.push(
        h("h2", { class: "label", text: "De borden" }),
        h("ul", { class: "list robot-posts" }, posts.map(post => postRow(p, post))),
      );
      if (bonus.length) {
        out.push(h("h2", { class: "label", text: "Bonus: het gouden tandwiel" }), h("ul", { class: "list robot-posts" }, bonus.map(post => postRow(p, post))));
      }
      // Extra's na de borden: de borden zijn het spel.
      if (hu.stage_code_hash) out.push(stagePanel(p));
      if (hasHead(p) && !complete(p)) out.push(dressCard(p));
      if (hu.intro) out.push(h("details", { class: "card robot-intro" }, h("summary", { text: "Hoe werkt het?" }), h("p", { text: hu.intro }), readAloud(hu.intro)));
      out.push(
        h(
          "button",
          { type: "button", class: "button ghost wide", "aria-pressed": voiceOn() ? "true" : "false", onclick: () => { state.voice = !voiceOn(); if (!state.voice) hush(); save(); app.render(); } },
          voiceOn() ? "🔊 Robotstem aan" : "🔇 Robotstem uit",
        ),
      );
      return out;
    }

    function postRow(p, post) {
      const done = isDone(p, post);
      const scanned = p.scanned && p.scanned[post.id];
      return h(
        "li",
        { class: done ? "robot-post done" : "robot-post" },
        h("span", { class: "robot-check", "aria-hidden": "true", text: done ? "✓" : post.bonus ? "★" : String(post.number) }),
        h(
          "span",
          { class: "act-main" },
          h("strong", { text: post.part }),
          h("span", { class: "muted small", text: done ? "Verdiend!" : post.place || "Zoek het bord op het terrein" }),
        ),
        !done && scanned ? h("a", { class: "chip", href: `#/robot/post/${post.id}` }, "Verder") : null,
        !done && !scanned && post.poi ? h("a", { class: "chip", href: `#/punt/${post.poi}` }, "Kaart") : null,
      );
    }

    function codePanel(p) {
      const hu = hunt();
      // Alleen de posten die een letter geven, in hun volgorde.
      const lettered = regularPosts().filter(post => post.tasks.meester.letter);
      const letters = lettered.map(post => (isDone(p, post) ? post.tasks.meester.letter : "")).join("");
      const panel = h("section", { class: "card robot-code" }, h("h2", { text: "Geheime code" }));
      const got = lettered.map(post => h("span", { class: "robot-letter", text: isDone(p, post) ? post.tasks.meester.letter : "?" }));
      panel.append(h("div", { class: "robot-letters", "aria-label": `Letters: ${letters || "nog geen"}` }, got));
      if (p.master) {
        panel.append(h("p", { class: "robot-ok", text: "Gekraakt! Je robot staat aan. 🤖" }));
        return panel;
      }
      const input = h("input", { type: "text", id: "robot-code", maxlength: String(hu.codeword_length + 4), autocomplete: "off", autocapitalize: "characters", spellcheck: "false" });
      const feedback = h("p", { class: "muted small", "aria-live": "polite" });
      panel.append(
        h("p", { class: "muted small", text: `Elke post geeft een letter. Samen vormen ze een woord van ${hu.codeword_length} letters dat de robot aanzet.` }),
        h("label", { for: "robot-code", text: "Het geheime woord" }),
        h(
          "form",
          {
            class: "robot-answer",
            onsubmit: async event => {
              event.preventDefault();
              const hash = await secretHash(input.value);
              if (hash && hash === hu.codeword_hash) {
                p.master = true;
                save();
                app.render();
              } else {
                feedback.textContent = "Nog niet goed. Probeer de letters in een andere volgorde.";
              }
            },
          },
          input,
          h("button", { type: "submit", class: "button" }, "Kraak"),
        ),
        feedback,
      );
      return panel;
    }

    /** De podiumcode: het kinderpodium roept hem om, wie hem intypt krijgt de
     *  gouden kroon. Voor elk niveau, en niemand raakt erdoor geblokkeerd. */
    function stagePanel(p) {
      const hu = hunt();
      const panel = h("section", { class: "card robot-code" }, h("h2", { text: "Podiumcode 👑" }));
      if (p.crown) {
        const text = !hasHead(p)
          ? "Je hebt de gouden kroon! Je ziet hem zodra je robot een kop heeft."
          : outfitOf(p) && outfitOf(p).crown
            ? "Je robot draagt de gouden kroon. 👑"
            : "Je hebt de gouden kroon! Zet hem op bij Kleed je robot aan.";
        panel.append(h("p", { class: "robot-ok", text }));
        return panel;
      }
      const input = h("input", { type: "text", id: "robot-podium", maxlength: "16", autocomplete: "off", autocapitalize: "characters", spellcheck: "false" });
      const feedback = h("p", { class: "muted small", "aria-live": "polite" });
      panel.append(
        h("p", { class: "muted small", text: `Voor een gouden kroon voor je robot. ${hu.stage_when || ""} Vraag een groot iemand om mee te luisteren en te typen.`.replace(/\s+/g, " ").trim() }),
        h("label", { for: "robot-podium", text: "De podiumcode" }),
        h(
          "form",
          {
            class: "robot-answer",
            onsubmit: async event => {
              event.preventDefault();
              const hash = await secretHash(input.value);
              if (!hash) {
                feedback.textContent = "Dit lukt niet op deze telefoon. Vraag het bij de infostand.";
                return;
              }
              if (hash === hu.stage_code_hash) {
                p.crown = true;
                p.outfit = "kroon";
                save();
                speak(LINES.kroon);
                app.render();
              } else {
                feedback.textContent = "Dat is hem niet. Luister goed bij het podium!";
              }
            },
          },
          input,
          h("button", { type: "submit", class: "button" }, "Check"),
        ),
        feedback,
      );
      return panel;
    }

    /** Kleur en iets om aan te trekken; bewaard bij de speler. */
    function dressCard(p) {
      const colors = h(
        "div",
        { class: "robot-colors", role: "group", "aria-label": "Kleur van je robot" },
        COLORS.map(color => {
          const swatch = h("button", { type: "button", class: "robot-swatch", "aria-pressed": p.color === color ? "true" : "false", "aria-label": `Kleur ${COLOR_NAMES[color] || color}`, onclick: () => { p.color = color; save(); app.render(); } });
          swatch.style.background = color;
          return swatch;
        }),
      );
      const outfits = h(
        "div",
        { class: "chips wrap robot-outfits", role: "group", "aria-label": "Wat heeft je robot aan?" },
        OUTFITS.filter(item => !item.crown || p.crown).map(item =>
          h("button", { type: "button", class: "chip", "aria-pressed": (p.outfit || "") === item.id ? "true" : "false", onclick: () => { p.outfit = item.id; save(); app.render(); } }, item.name),
        ),
      );
      return h("section", { class: "card" }, h("h2", { text: "Kleed je robot aan" }), h("p", { class: "label", text: "Kleur" }), colors, h("p", { class: "label", text: "Aan" }), outfits);
    }

    // --- Spelers --------------------------------------------------------------

    function advisedLevel() {
      const age = Number(app.getProfile().leeftijd);
      if (!age) return "uitvinder";
      if (age <= 5) return "robotje";
      if (age <= 8) return "uitvinder";
      return "meester";
    }

    function playersScreen() {
      const hu = hunt();
      const out = [h("div", { class: "title" }, h("h1", { text: hu.title }), h("p", { class: "muted", text: "Wie gaat er spelen? Meerdere kinderen op één telefoon kan." }))];
      if (!state.players.length && iphoneTab()) {
        out.push(h("p", { class: "card robot-tip small", text: "Tip voor je iPhone: zet de app eerst op je beginscherm (Deel, Zet op beginscherm) en begin daar. Dan werkt hij ook zonder netwerk en blijft je robot bewaard." }));
      }
      if (state.players.length) {
        out.push(
          h(
            "ul",
            { class: "list" },
            state.players.map(p =>
              h(
                "li",
                { class: "robot-post" },
                h("span", { class: "robot-avatar", text: (p.name || "?").slice(0, 1).toUpperCase() }),
                h("span", { class: "act-main" }, h("strong", { text: p.name }), h("span", { class: "muted small", text: `${levelName(p.level)} · ${regularPosts().filter(post => isDone(p, post)).length} van de ${regularPosts().length}` })),
                h("button", { type: "button", class: "chip", "aria-pressed": p.id === player().id ? "true" : "false", onclick: () => { state.current = p.id; save(); go("#/robot"); } }, p.id === player().id ? "Speelt" : "Kies"),
              ),
            ),
          ),
        );
      }
      let level = advisedLevel();
      const name = h("input", { type: "text", id: "robot-naam", maxlength: "20", autocomplete: "off", placeholder: "Bijvoorbeeld Noor" });
      const levels = h("div", { class: "robot-levels", role: "radiogroup", "aria-label": "Niveau" });
      const drawLevels = () =>
        levels.replaceChildren(
          ...hu.levels.map(item =>
            h(
              "button",
              { type: "button", role: "radio", class: "robot-level", "aria-checked": item.id === level ? "true" : "false", onclick: () => { level = item.id; drawLevels(); } },
              h("strong", { text: item.name }),
              h("span", { class: "muted small", text: item.advice }),
            ),
          ),
        );
      drawLevels();
      out.push(
        h(
          "form",
          {
            class: "card robot-new",
            onsubmit: event => {
              event.preventDefault();
              const p = { id: randomId(), name: name.value.trim().slice(0, 20) || "Uitvinder", level, done: {}, scanned: {}, color: COLORS[state.players.length % COLORS.length] };
              state.players.push(p);
              state.current = p.id;
              save();
              keepStorage();
              const pending = store.get("robot-bord", "");
              store.remove("robot-bord");
              go(pending ? `#/robot/bord/${pending}` : "#/robot");
            },
          },
          h("h2", { text: state.players.length ? "Nog een speler" : "Nieuwe speler" }),
          h("label", { for: "robot-naam", text: "Bijnaam" }),
          name,
          h("p", { class: "muted small", text: "Alleen een bijnaam, en die blijft op deze telefoon." }),
          h("p", { class: "label", text: "Niveau" }),
          levels,
          h("p", { class: "muted small", text: "De leeftijd is een advies: iedereen mag elk niveau kiezen." }),
          h("button", { type: "submit", class: "button wide" }, "Start"),
        ),
      );
      if (state.players.length) out.push(moveCard());
      out.push(pasteCard());
      if (state.players.length) out.push(h("a", { class: "button ghost wide", href: "#/robot" }, "Terug naar de robot"));
      return out;
    }

    // --- Meenemen naar de app op het beginscherm of een andere telefoon -------
    //
    // Op een iPhone zijn Safari en de app op het beginscherm twee aparte
    // opslagplekken: wie halverwege de app installeert, ziet zijn robot daar
    // niet. De voortgang gaat daarom mee als code (kopiëren en plakken) of als
    // link (#/robot/mee/<code>, het deel achter het hekje komt nooit bij de
    // server). Overnemen voegt alleen toe: niets op het toestel gaat verloren.

    const MOVE_PREFIX = "KOZ1";
    const MAX_PLAYERS = 10;

    function keepStorage() {
      // Vraag de browser de voortgang niet op te ruimen als de opslag vol raakt.
      if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
    }

    function iphoneTab() {
      const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
      const installed = navigator.standalone === true || (window.matchMedia && matchMedia("(display-mode: standalone)").matches);
      return ios && !installed && !app.preview;
    }

    function toBase64Url(text) {
      let binary = "";
      new TextEncoder().encode(text).forEach(byte => { binary += String.fromCharCode(byte); });
      return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    }

    function fromBase64Url(text) {
      const binary = atob(text.replace(/-/g, "+").replace(/_/g, "/"));
      return new TextDecoder().decode(Uint8Array.from(binary, ch => ch.charCodeAt(0)));
    }

    /** names: ook de bijnamen. Kopiëren (naar je eigen app) doet dat wel,
     *  een gedeelde link (die in chats belandt) niet. */
    function moveCode({ names = true } = {}) {
      const players = state.players.map(p => ({
        i: p.id,
        n: names ? p.name : "",
        l: p.level,
        c: p.color,
        d: Object.keys(p.done || {}).map(Number),
        s: Object.keys(p.scanned || {}).map(Number),
        m: p.master ? 1 : 0,
        k: p.diploma || "",
        r: names ? p.robotName || "" : "",
        o: p.outfit || "",
        q: p.crown ? 1 : 0,
      }));
      return MOVE_PREFIX + toBase64Url(JSON.stringify(players));
    }

    /** Leest een code of link; alles wordt gecontroleerd, want hij kan van
     *  iedereen komen. Geeft een lijst spelers of null. */
    function readMoveCode(text) {
      const match = new RegExp(`${MOVE_PREFIX}([A-Za-z0-9_-]{4,6000})`).exec(String(text || "").replace(/\s+/g, ""));
      if (!match) return null;
      let raw;
      try {
        raw = JSON.parse(fromBase64Url(match[1]));
      } catch (error) {
        return null;
      }
      if (!Array.isArray(raw) || !raw.length) return null;
      const postIds = new Set(hunt().posts.map(post => post.id));
      const levels = new Set(hunt().levels.map(level => level.id));
      const ids = list => (Array.isArray(list) ? list.filter(id => Number.isInteger(id) && postIds.has(id)) : []);
      const text20 = value => (typeof value === "string" ? value.trim().slice(0, 20) : "");
      const players = raw.slice(0, MAX_PLAYERS).filter(item => item && typeof item === "object").map(item => {
        const marks = list => Object.fromEntries(ids(list).map(id => [id, true]));
        const done = Object.fromEntries(ids(item.d).map(id => [id, { at: new Date().toISOString(), tries: 0 }]));
        return {
          id: typeof item.i === "string" && /^[A-Z0-9]{4,12}$/.test(item.i) ? item.i : randomId(),
          name: text20(item.n) || "Uitvinder",
          level: levels.has(item.l) ? item.l : "uitvinder",
          color: COLORS.includes(item.c) ? item.c : COLORS[0],
          done,
          scanned: { ...marks(item.s), ...marks(item.d) },
          master: item.m === 1,
          // Een diploma telt alleen mee met een geldige code en alle borden af.
          diploma: diplomaOk(item.k) && regularPosts().every(post => done[post.id]) ? item.k : undefined,
          robotName: text20(item.r) || undefined,
          crown: item.q === 1,
          outfit: OUTFITS.some(outfit => outfit.id && outfit.id === item.o) ? item.o : "",
        };
      });
      return players.length ? players : null;
    }

    function takeOver(players) {
      for (const incoming of players) {
        const mine = state.players.find(p => p.id === incoming.id);
        if (mine) {
          mine.done = { ...incoming.done, ...(mine.done || {}) };
          mine.scanned = { ...incoming.scanned, ...(mine.scanned || {}) };
          mine.master = mine.master || incoming.master;
          mine.diploma = mine.diploma || incoming.diploma;
          mine.robotName = mine.robotName || incoming.robotName;
          mine.crown = mine.crown || incoming.crown;
          mine.outfit = mine.outfit || incoming.outfit;
        } else if (state.players.length < MAX_PLAYERS) {
          state.players.push(incoming);
        }
      }
      if (!state.players.some(p => p.id === state.current)) {
        const arrived = players.find(incoming => state.players.some(p => p.id === incoming.id));
        if (arrived) state.current = arrived.id;
      }
      save();
      keepStorage();
    }

    function moveScreen(code) {
      const players = readMoveCode(code);
      const back = h("a", { class: "button ghost wide", href: "#/robot" }, "Naar de robot");
      if (!players) return [empty("Deze code werkt niet", "Kopieer hem nog eens helemaal, of vraag een nieuwe link."), back];
      const total = regularPosts().length;
      return [
        h("div", { class: "title" }, h("h1", { text: "Robots overnemen" }), h("p", { class: "muted", text: "Deze spelers komen op deze telefoon. Wat hier al staat, blijft staan." })),
        h(
          "ul",
          { class: "list" },
          players.map(p =>
            h(
              "li",
              { class: "robot-post" },
              h("span", { class: "robot-avatar", text: p.name.slice(0, 1).toUpperCase() }),
              h("span", { class: "act-main" }, h("strong", { text: p.name }), h("span", { class: "muted small", text: `${levelName(p.level)} · ${regularPosts().filter(post => p.done[post.id]).length} van de ${total}` })),
            ),
          ),
        ),
        h("button", { type: "button", class: "button wide", onclick: () => { takeOver(players); location.replace("#/robot"); } }, "Overnemen"),
        back,
      ];
    }

    function moveCard() {
      const feedback = h("p", { class: "muted small", "aria-live": "polite" });
      const copy = h("button", {
        type: "button",
        class: "button ghost",
        onclick: async () => {
          try {
            await navigator.clipboard.writeText(moveCode());
            feedback.textContent = "Gekopieerd. Open de app op je beginscherm en plak hem bij Spelers.";
          } catch (error) {
            feedback.textContent = "Kopiëren lukt niet. Gebruik Delen.";
          }
        },
      }, "Kopieer");
      const share = navigator.share
        ? h("button", {
            type: "button",
            class: "button ghost",
            onclick: () => navigator.share({ title: "Mijn robot", text: "Mijn robot van de KOZ-speurtocht", url: `${location.origin}/#/robot/mee/${moveCode({ names: false })}` }).catch(() => {}),
          }, "Delen")
        : null;
      return h(
        "section",
        { class: "card robot-move" },
        h("h2", { text: "Meenemen" }),
        iphoneTab()
          ? h("p", { class: "small", text: "Tip voor je iPhone: zet de app op je beginscherm (Deel, Zet op beginscherm) en speel daar verder. Safari en de app bewaren de robot apart, dus neem hem mee: kopieer hier en plak hem in de app." })
          : h("p", { class: "muted small", text: "Naar de app op je beginscherm of een andere telefoon? Kopieer je robots en plak ze daar bij Spelers." }),
        h("div", { class: "robot-move-buttons" }, copy, share),
        feedback,
      );
    }

    function pasteCard() {
      const input = h("textarea", { id: "robot-mee", rows: "3", autocomplete: "off", autocapitalize: "none", spellcheck: "false", placeholder: "KOZ1…" });
      const feedback = h("p", { class: "muted small", "aria-live": "polite" });
      return h(
        "details",
        { class: "card robot-intro" },
        h("summary", { text: "Al begonnen op een andere plek? Plak je robots" }),
        h(
          "form",
          {
            class: "robot-paste",
            onsubmit: event => {
              event.preventDefault();
              const match = new RegExp(`${MOVE_PREFIX}[A-Za-z0-9_-]+`).exec(input.value.replace(/\s+/g, ""));
              if (match && readMoveCode(match[0])) go(`#/robot/mee/${match[0]}`);
              else feedback.textContent = "Dat is geen robotcode. Kopieer hem nog eens helemaal.";
            },
          },
          h("label", { for: "robot-mee", text: "Je robotcode" }),
          input,
          h("button", { type: "submit", class: "button" }, "Overnemen"),
        ),
        feedback,
      );
    }

    // --- Een bord scannen -----------------------------------------------------

    function boardScreen(code) {
      const holder = h("div", {}, h("p", { class: "muted", text: "Even kijken welk bord dit is…" }));
      findPost(code).then(post => {
        if (!post) {
          holder.replaceChildren(empty("Dit bord kennen we niet", "Klopt de code? Typ hem anders zelf in."), h("a", { class: "button wide", href: "#/robot/scan" }, "Code intypen"));
          return;
        }
        if (!player()) {
          // Eerst een speler; daarna gaat het vanzelf verder bij dit bord.
          store.set("robot-bord", code);
          location.replace("#/robot/spelers");
          return;
        }
        const p = player();
        p.scanned = p.scanned || {};
        p.scanned[post.id] = true;
        save();
        location.replace(`#/robot/post/${post.id}`);
      });
      return [holder];
    }

    async function findPost(code) {
      const hash = await secretHash(code);
      if (!hash) return null;
      return hunt().posts.find(post => post.code_hash === hash) || null;
    }

    function stopScanner() {
      if (scanner) {
        scanner.stop();
        scanner = null;
      }
    }

    function scanScreen() {
      const input = h("input", { type: "text", id: "robot-bordcode", maxlength: "8", autocomplete: "off", autocapitalize: "characters", spellcheck: "false", placeholder: "Bijvoorbeeld K7RT4" });
      const feedback = h("p", { class: "muted small", "aria-live": "polite" });
      const out = [playerBar(), h("div", { class: "title" }, h("h1", { text: "Scan een bord" }), h("p", { class: "muted", text: "Richt de camera op de QR-code van een robotbord." }))];
      if ((document.body.dataset.qr || "BarcodeDetector" in window) && navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
        const video = h("video", { class: "robot-video", playsinline: true, muted: true });
        const start = h("button", { type: "button", class: "button wide" }, "Camera aan");
        start.addEventListener("click", () => startScanner(video, start, feedback));
        out.push(h("div", { class: "robot-camera" }, video), start);
      } else {
        out.push(h("p", { class: "muted", text: "Gebruik de camera van je telefoon om de QR-code te scannen, of typ de code van het bord hieronder." }));
      }
      out.push(
        h(
          "form",
          {
            class: "card robot-answer",
            onsubmit: async event => {
              event.preventDefault();
              const code = input.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
              if (await findPost(code)) go(`#/robot/bord/${code}`);
              else feedback.textContent = "Deze code kennen we niet. Kijk nog eens goed op het bord.";
            },
          },
          h("label", { for: "robot-bordcode", text: "Of typ de code onder de QR-code" }),
          input,
          h("button", { type: "submit", class: "button" }, "Zoek"),
        ),
        feedback,
        h("a", { class: "button ghost wide", href: "#/robot" }, "Terug"),
      );
      return out;
    }

    const onScanScreen = () => /^#\/?robot\/scan\b/.test(location.hash);

    /** De scanner van de crew-app (qr-scanner, MIT) laadt pas als iemand de
     *  camera aanzet. Hij gebruikt BarcodeDetector waar die er is (Android) en
     *  anders zijn eigen decoder in een worker (iPhone). */
    let qrLoading = null;
    function loadQr() {
      if (window.QrScanner) return Promise.resolve(window.QrScanner);
      const src = document.body.dataset.qr;
      if (!src) return Promise.reject(new Error("geen scanner"));
      if (!qrLoading) {
        qrLoading = new Promise((resolve, reject) => {
          const script = document.createElement("script");
          script.src = src;
          script.onload = () => (window.QrScanner ? resolve(window.QrScanner) : reject(new Error("geen scanner")));
          script.onerror = () => { qrLoading = null; reject(new Error("scanner laadt niet")); };
          document.head.append(script);
        });
      }
      return qrLoading;
    }

    /** Wat een gescande code betekent: een bord, of voortgang van een ander toestel. */
    function scanTarget(text) {
      const board = /#\/robot\/bord\/([A-Z0-9]+)/i.exec(text || "");
      if (board) return `#/robot/bord/${board[1].toUpperCase()}`;
      const move = /#\/robot\/mee\/([A-Za-z0-9_-]+)/.exec(text || "");
      if (move) return `#/robot/mee/${move[1]}`;
      return "";
    }

    async function startScanner(video, button, feedback) {
      // Nooit twee camera's tegelijk.
      stopScanner();
      button.disabled = true;
      feedback.textContent = "Camera starten…";
      try {
        const QrScanner = await loadQr();
        if (!onScanScreen() || !video.isConnected) return;
        let done = false;
        const qr = new QrScanner(
          video,
          result => {
            const target = scanTarget(result && result.data);
            if (!target || done) return;
            done = true;
            stopScanner();
            go(target);
          },
          { preferredCamera: "environment", returnDetailedScanResult: true, maxScansPerSecond: 8 },
        );
        // Uit (app op de achtergrond, ander scherm): de knop komt terug.
        scanner = { stop: () => { qr.destroy(); button.hidden = false; button.disabled = false; } };
        await qr.start();
        // Weggegaan terwijl de camera opstartte: meteen weer uit.
        if (!onScanScreen() || !video.isConnected) {
          stopScanner();
          return;
        }
        button.hidden = true;
        feedback.textContent = "";
      } catch (error) {
        stopScanner();
        button.disabled = false;
        feedback.textContent = "De camera mag niet of werkt niet. Typ de code van het bord in.";
      }
    }

    // De camera gaat uit zodra je ergens anders heen gaat of de app verlaat.
    window.addEventListener("hashchange", () => {
      if (!onScanScreen()) stopScanner();
      // De robot praat niet door op andere schermen.
      if (!/^#\/?robot\b/.test(location.hash)) hush();
    });
    document.addEventListener("visibilitychange", () => { if (document.visibilityState !== "visible") stopScanner(); });

    // --- De opdracht ----------------------------------------------------------

    function postScreen(postId) {
      const hu = hunt();
      const post = hu.posts.find(item => item.id === postId);
      const p = player();
      if (!post) return [empty("Dit bord bestaat niet meer", ""), h("a", { class: "button wide", href: "#/robot" }, "Terug")];
      if (!(p.scanned && p.scanned[post.id]) && !isDone(p, post)) {
        return [playerBar(), empty(`Zoek eerst het bord: ${post.part}`, post.place || ""), h("a", { class: "button wide", href: "#/robot/scan" }, "Scan het bord"), parentTip(post)];
      }
      const task = post.tasks[p.level] || { kind: "scan" };
      const key = `${p.id}:${post.id}`;
      if (attempt.key !== key) attempt = { key, tries: (p.tries && p.tries[post.id]) || 0, feedback: "", game: null, mood: "" };
      const head = [
        playerBar(),
        h("div", { class: "title" }, h("p", { class: "eyebrow", text: post.bonus ? "Gouden tandwiel" : `Bord ${post.number}` }), h("h1", { text: post.part })),
      ];
      if (isDone(p, post)) return [...head, earned(p, post, task)];
      if (task.kind === "scan") {
        finish(p, post);
        return [...head, earned(p, post, task)];
      }
      const card = h(
        "section",
        { class: "card robot-task" },
        task.prompt ? robotSays(p, task.prompt, { small: true, mood: attempt.mood }) : null,
        taskBody(p, post, task),
        attempt.feedback ? h("p", { class: "robot-feedback", role: "status", text: attempt.feedback }) : null,
        attempt.tries >= 2 && task.hint ? h("p", { class: "robot-hint" }, h("strong", { text: "Hint: " }), task.hint) : null,
      );
      return [...head, card, parentTip(post), h("a", { class: "button ghost wide", href: "#/robot" }, "Terug naar de robot")];
    }

    /** De tip voor de ouder, ingeklapt; ook al bij het zoeken van het bord. */
    function parentTip(post) {
      if (!post.parent_tip) return null;
      return h("details", { class: "card robot-parent-tip" }, h("summary", { text: "Tip voor de ouder" }), h("p", { text: post.parent_tip }), readAloud(post.parent_tip));
    }

    function finish(p, post) {
      p.done = p.done || {};
      if (!p.done[post.id]) {
        p.done[post.id] = { at: new Date().toISOString(), tries: attempt.tries };
        justEarned = { post: post.id, player: p.id, spoken: false };
        save();
      }
    }

    function earned(p, post, task) {
      if (justEarned && justEarned.post === post.id && !justEarned.spoken) {
        // Net verdiend (binnen de tik op het antwoord): de robot zegt het meteen.
        justEarned.spoken = true;
        const fresh = justEarned;
        speak(complete(p) ? LINES.complete : lineFor(post));
        setTimeout(() => { if (justEarned === fresh) justEarned = null; }, 1500);
      }
      const letter = p.level === "meester" && task.letter ? task.letter : "";
      return h(
        "section",
        { class: "card robot-earned" },
        robotSays(p, complete(p) ? LINES.complete : lineFor(post), { mood: "cheer" }),
        h("h2", { text: post.bonus ? "Je hebt het gouden tandwiel! ⭐" : `Je hebt ${post.part.toLowerCase().startsWith("de ") ? post.part : `de ${post.part.toLowerCase()}`}! 🎉` }),
        letter ? h("p", {}, "Je letter voor de geheime code: ", h("span", { class: "robot-letter big", text: letter })) : null,
        complete(p)
          ? h("a", { class: "button wide", href: "#/robot/diploma" }, "Je robot is klaar! Naar je diploma")
          : h("a", { class: "button wide", href: "#/robot/scan" }, "Volgende bord scannen"),
        h("a", { class: "button ghost wide", href: "#/robot" }, "Bekijk je robot"),
      );
    }

    /** Fout antwoord: na twee keer de hint, na drie keer de oplossing en toch
     *  het onderdeel (niemand mag vastlopen). Een verenigingscode niet: die
     *  krijg je bij de workshop. */
    function wrong(p, post, task, solution) {
      attempt.tries += 1;
      // Bewaard, zodat herladen de hint en de oplossing niet terugdraait.
      p.tries = { ...(p.tries || {}), [post.id]: attempt.tries };
      save();
      attempt.mood = "shake";
      if (attempt.tries >= 3 && solution !== undefined) {
        attempt.feedback = `Het goede antwoord was: ${solution}. Je krijgt het onderdeel toch!`;
        finish(p, post);
        if (justEarned) justEarned.spoken = true;
        speak(LINES.solution);
      } else if (attempt.tries >= 2 && task.hint) {
        attempt.feedback = "Bijna! Kijk naar de hint.";
        speak(LINES.hint);
      } else {
        attempt.feedback = "Nog niet goed, probeer het nog eens.";
        speak(LINES.wrong);
      }
      app.render();
      attempt.mood = "";
    }

    function right(p, post) {
      attempt.feedback = "";
      finish(p, post);
      app.render();
    }

    function answerForm(inputAttrs, check) {
      const input = h("input", { id: "robot-antwoord", autocomplete: "off", ...inputAttrs });
      setTimeout(() => input.focus(), 50);
      return h(
        "form",
        { class: "robot-answer", onsubmit: event => { event.preventDefault(); if (input.value.trim()) check(input.value); } },
        h("label", { for: "robot-antwoord", class: "visually-hidden", text: "Je antwoord" }),
        input,
        h("button", { type: "submit", class: "button" }, "Klaar"),
      );
    }

    function taskBody(p, post, task) {
      switch (task.kind) {
        case "doe":
          return [
            h("p", { class: "muted small", text: "Gelukt? Laat een grote het bevestigen." }),
            h("button", { type: "button", class: "button wide", onclick: () => right(p, post) }, "✓ Gelukt!"),
          ];
        case "getal":
          return [answerForm({ type: "number", inputmode: "numeric", min: "0", max: "9999" }, value => (Number(value) === Number(task.answer) ? right(p, post) : wrong(p, post, task, task.answer)))];
        case "woord":
          return [answerForm({ type: "text", maxlength: "40", autocapitalize: "none", spellcheck: "false" }, value => (closeEnough(value, task.answers || []) ? right(p, post) : wrong(p, post, task, task.solution)))];
        case "keuze":
          return [
            h(
              "div",
              { class: "robot-choices" },
              (task.options || []).map(option =>
                h("button", { type: "button", class: "button ghost wide", onclick: () => (normalise(option) === normalise(task.answer) ? right(p, post) : wrong(p, post, task, task.answer)) }, option),
              ),
            ),
          ];
        case "vereniging":
          return [
            h("p", { class: "muted small", text: "Vraag de code aan de vereniging bij de workshop." }),
            answerForm({ type: "text", maxlength: "20", autocapitalize: "characters", spellcheck: "false" }, async value => ((await secretHash(value)) === task.code_hash ? right(p, post) : wrong(p, post, task, undefined))),
          ];
        case "puzzel":
          return puzzle(p, post, task);
        case "memory":
          return memory(p, post, task);
        default:
          return [h("button", { type: "button", class: "button wide", onclick: () => right(p, post) }, "Verder")];
      }
    }

    // --- Schuifpuzzel ---------------------------------------------------------

    function puzzle(p, post, task) {
      const size = task.size === 4 ? 4 : 3;
      if (!attempt.game || attempt.game.type !== "puzzel") {
        // Schudden met echte zetten vanaf de oplossing: dan is hij altijd op te lossen.
        let tiles = [...Array(size * size).keys()].map(n => (n + 1) % (size * size));
        let blank = tiles.indexOf(0);
        let last = -1;
        for (let i = 0; i < size * size * 25; i += 1) {
          const options = neighbours(blank, size).filter(n => n !== last);
          const pick = options[Math.floor(Math.random() * options.length)];
          [tiles[blank], tiles[pick]] = [tiles[pick], tiles[blank]];
          last = blank;
          blank = pick;
        }
        if (solved(tiles)) {
          // Toevallig weer opgelost: nog één echte zet, dan blijft hij oplosbaar.
          const pick = neighbours(blank, size)[0];
          [tiles[blank], tiles[pick]] = [tiles[pick], tiles[blank]];
        }
        attempt.game = { type: "puzzel", tiles, moves: 0 };
      }
      const game = attempt.game;
      const grid = h("div", { class: `robot-puzzle size-${size}`, role: "group", "aria-label": "Schuifpuzzel" });
      game.tiles.forEach((tile, index) => {
        grid.append(
          tile === 0
            ? h("span", { class: "tile blank", "aria-hidden": "true" })
            : h("button", {
                type: "button",
                class: "tile",
                "aria-label": `Stukje ${tile}`,
                onclick: () => {
                  const blank = game.tiles.indexOf(0);
                  if (!neighbours(blank, size).includes(index)) return;
                  [game.tiles[blank], game.tiles[index]] = [game.tiles[index], game.tiles[blank]];
                  game.moves += 1;
                  if (solved(game.tiles)) right(p, post);
                  else app.render();
                },
              }, String(tile)),
        );
      });
      return [
        h("p", { class: "muted small", text: "Tik op een stukje naast het lege vakje. Zet de nummers op volgorde, met het lege vakje rechtsonder." }),
        grid,
        h("p", { class: "muted small", text: game.moves === 1 ? "1 zet" : `${game.moves} zetten` }),
        game.moves >= 40 ? h("button", { type: "button", class: "button ghost wide", onclick: () => right(p, post) }, "Te moeilijk? Sla over") : null,
      ];
    }

    function neighbours(index, size) {
      const row = Math.floor(index / size);
      const col = index % size;
      const out = [];
      if (row > 0) out.push(index - size);
      if (row < size - 1) out.push(index + size);
      if (col > 0) out.push(index - 1);
      if (col < size - 1) out.push(index + 1);
      return out;
    }

    function solved(tiles) {
      return tiles.every((tile, index) => tile === (index + 1) % tiles.length);
    }

    // --- Memory ---------------------------------------------------------------

    function memory(p, post, task) {
      const pairs = Math.min(Math.max(task.pairs || 4, 2), SYMBOLS.length);
      if (!attempt.game || attempt.game.type !== "memory") {
        const cards = shuffle([...SYMBOLS.slice(0, pairs), ...SYMBOLS.slice(0, pairs)]);
        attempt.game = { type: "memory", cards, open: [], found: [], turns: 0, busy: false };
      }
      const game = attempt.game;
      const grid = h("div", { class: `robot-memory pairs-${pairs}`, role: "group", "aria-label": "Memory" });
      game.cards.forEach((symbol, index) => {
        const shown = game.open.includes(index) || game.found.includes(index);
        grid.append(
          h(
            "button",
            {
              type: "button",
              class: shown ? "card-tile shown" : "card-tile",
              "aria-label": shown ? symbol : "Dicht kaartje",
              disabled: game.found.includes(index) ? true : null,
              onclick: () => {
                if (game.busy || shown) return;
                game.open.push(index);
                if (game.open.length === 2) {
                  game.turns += 1;
                  const [a, b] = game.open;
                  if (game.cards[a] === game.cards[b]) {
                    game.found.push(a, b);
                    game.open = [];
                    if (game.found.length === game.cards.length) return right(p, post);
                  } else {
                    game.busy = true;
                    setTimeout(() => { game.open = []; game.busy = false; app.render(); }, 900);
                  }
                }
                app.render();
              },
            },
            shown ? symbol : "?",
          ),
        );
      });
      return [h("p", { class: "muted small", text: "Draai twee kaartjes om. Zijn ze hetzelfde, dan blijven ze open." }), grid, h("p", { class: "muted small", text: game.turns === 1 ? "1 beurt" : `${game.turns} beurten` })];
    }

    // --- Het diploma ----------------------------------------------------------

    /** "Een robotsticker." wordt "een robotsticker", zodat de zin loopt. */
    function phrase(text) {
      const clean = String(text || "").trim().replace(/[.!]+$/, "");
      return clean ? clean.charAt(0).toLowerCase() + clean.slice(1) : "";
    }

    function rewardText(hu, p) {
      const parts = [phrase(hu.reward) || "je beloning"];
      if (p.master && phrase(hu.master_reward)) parts.push(phrase(hu.master_reward));
      return `Laat dit zien bij ${phrase(hu.reward_place) || "de infostand"}. Je krijgt ${parts.join(" en ")}.`;
    }

    // --- Het diploma als plaatje ----------------------------------------------
    //
    // Getekend op een canvas met dezelfde vormen als de robot op het scherm.
    // Zonder de code voor de beloning: het plaatje gaat de groepsapp in.
    // Het plaatje staat al klaar vóór de tik, want Safari deelt alleen binnen
    // de tik zelf.

    function cssVar(name, fallback) {
      return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
    }

    function drawShapes(ctx, shapes, fill, stroke) {
      for (const [tag, a] of shapes) {
        const path = new Path2D();
        if (tag === "rect") {
          if (path.roundRect) path.roundRect(a.x, a.y, a.width, a.height, a.rx || 0);
          else path.rect(a.x, a.y, a.width, a.height);
        } else if (tag === "circle") {
          path.arc(a.cx, a.cy, a.r, 0, Math.PI * 2);
        } else {
          path.addPath(new Path2D(a.d));
        }
        ctx.fillStyle = fill;
        ctx.fill(path);
        if (stroke) {
          ctx.strokeStyle = stroke;
          ctx.stroke(path);
        }
      }
    }

    function fitText(ctx, text, y, maxWidth, size, weight, family) {
      let px = size;
      do {
        ctx.font = `${weight} ${px}px ${family}`;
        px -= 4;
      } while (ctx.measureText(text).width > maxWidth && px > 24);
      ctx.fillText(text, 540, y);
    }

    function diplomaCanvas(p) {
      const hu = hunt();
      const ink = cssVar("--ink", "#160F2E");
      const yellow = cssVar("--yellow", "#FFC43D");
      const pink = cssVar("--pink", "#FF4F81");
      const family = cssVar("--head", "system-ui, sans-serif");
      const canvas = document.createElement("canvas");
      canvas.width = 1080;
      canvas.height = 1350;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = yellow;
      ctx.fillRect(0, 0, 1080, 1350);
      ctx.strokeStyle = ink;
      ctx.lineWidth = 10;
      ctx.strokeRect(36, 36, 1008, 1278);
      ctx.fillStyle = ink;
      ctx.textAlign = "center";
      ctx.textBaseline = "alphabetic";
      fitText(ctx, "UITVINDERSDIPLOMA", 150, 900, 48, 800, family);
      fitText(ctx, p.name || "Uitvinder", 270, 900, 120, 800, family);
      fitText(ctx, `heeft als ${levelName(p.level)} een robot gebouwd!`, 340, 900, 44, 600, family);
      if (p.robotName) fitText(ctx, `Mijn robot heet ${p.robotName}.`, 400, 900, 44, 600, family);
      // De robot, vier keer zo groot, met alle onderdelen.
      ctx.save();
      ctx.translate(300, 440);
      ctx.scale(4, 4);
      ctx.lineWidth = 2;
      const color = p.color && /^#[0-9A-F]{6}$/i.test(p.color) ? p.color : pink;
      regularPosts().forEach((post, index) => drawShapes(ctx, SLOTS[index] || [], color, ink));
      drawShapes(ctx, [["circle", { cx: 60, cy: 6, r: 3 }]], yellow, null);
      drawShapes(ctx, [["path", { d: "M60 104 l-8 -8 a5 5 0 0 1 8 -6 a5 5 0 0 1 8 6 z" }]], pink, ink);
      drawShapes(ctx, [["circle", { cx: 48, cy: 40, r: 5 }], ["circle", { cx: 72, cy: 40, r: 5 }], ["rect", { x: 48, y: 50, width: 24, height: 4, rx: 2 }]], ink, null);
      const outfit = outfitOf(p);
      if (outfit) drawShapes(ctx, outfit.shapes, outfit.id === "kroon" || outfit.id === "strik" ? yellow : ink, ink);
      ctx.restore();
      ctx.fillStyle = ink;
      if (p.master) fitText(ctx, "Meester-uitvinder: de geheime code gekraakt!", 1180, 900, 40, 700, family);
      fitText(ctx, `${hu.title} · KOZ Kids`, 1255, 900, 36, 600, family);
      return canvas;
    }

    // Het laatst gemaakte plaatje, met waar het van is: zelfde speler, naam,
    // kleur en kleding hoeft niet opnieuw. ``diplomaToken`` voorkomt dat een
    // trager oud plaatje een nieuwer overschrijft.
    let diploma = { key: "", file: null };
    let diplomaToken = 0;

    function diplomaKey(p) {
      return JSON.stringify([p.id, p.name, p.robotName, p.color, outfitOf(p) && outfitOf(p).id, p.master, p.level]);
    }

    /** Het lettertype moet geladen zijn, anders tekent het canvas in een
     *  ander lettertype. Hoogstens twee seconden wachten. */
    function fontsReady() {
      const family = cssVar("--head", "system-ui").split(",")[0].trim();
      const load = document.fonts && document.fonts.load ? Promise.all([document.fonts.load(`800 48px ${family}`), document.fonts.load(`600 48px ${family}`)]).catch(() => null) : Promise.resolve();
      return Promise.race([load, new Promise(resolve => setTimeout(resolve, 2000))]);
    }

    function prepareDiploma(p, button, note) {
      const key = diplomaKey(p);
      const ready = file => {
        button.disabled = false;
        button.onclick = () => shareDiploma(file, button, note);
      };
      if (diploma.key === key && diploma.file) {
        diplomaToken += 1; // een trager plaatje van een tussenstand telt niet meer
        ready(diploma.file);
        return;
      }
      const token = ++diplomaToken;
      // Nooit een oud plaatje (met een oude naam) delen: wachten op het nieuwe.
      button.disabled = true;
      button.onclick = null;
      fontsReady().then(() => {
        if (token !== diplomaToken) return;
        let canvas;
        try {
          canvas = diplomaCanvas(p);
        } catch (error) {
          canvas = null;
        }
        const failed = () => { note.textContent = "Een plaatje maken lukt niet op deze telefoon. Maak een schermafbeelding van je diploma."; };
        if (!canvas) return failed();
        canvas.toBlob(blob => {
          if (token !== diplomaToken) return;
          if (!blob) return failed();
          diploma = { key, file: new File([blob], "robotdiploma.png", { type: "image/png" }) };
          ready(diploma.file);
        }, "image/png");
      });
    }

    function downloadDiploma(file, note) {
      const url = URL.createObjectURL(file);
      const link = h("a", { href: url, download: file.name, hidden: true });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      note.textContent = "Het plaatje staat bij je downloads.";
    }

    function shareDiploma(file, button, note) {
      // Delen meteen in de tik (Safari wil dat); lukt delen niet, dan als download.
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        navigator
          .share({ files: [file], title: "Mijn robotdiploma" })
          .then(() => { note.textContent = "Gedeeld! 🎉"; })
          .catch(error => { if (!error || error.name !== "AbortError") downloadDiploma(file, note); });
        return;
      }
      downloadDiploma(file, note);
    }

    function builtLine(p) {
      return `heeft als ${levelName(p.level)} een robot gebouwd${p.robotName ? `: ${p.robotName}` : ""}!`;
    }

    function diplomaScreen() {
      const hu = hunt();
      const p = player();
      if (!complete(p)) return [playerBar(), empty("Nog niet klaar", "Verzamel eerst alle onderdelen van je robot."), h("a", { class: "button wide", href: "#/robot" }, "Terug")];
      if (!p.diploma) {
        p.diploma = diplomaCode();
        save();
      }
      const robotName = h("input", { type: "text", id: "robot-robotnaam", maxlength: "20", value: p.robotName || "", placeholder: "Bijvoorbeeld Bliep" });
      const built = h("p", { text: builtLine(p) });
      const share = h("button", { type: "button", class: "button wide", disabled: "" }, "📸 Bewaar of deel je diploma");
      const shareNote = h("p", { class: "muted small robot-share-note", "aria-live": "polite", text: "Op het plaatje staan je bijnaam en je robot, niet de code." });
      // Bij elke letter bewaren en alleen de zin bijwerken: een hele nieuwe
      // pagina zou de tik op de deelknop opslokken.
      let typing = null;
      robotName.addEventListener("input", () => {
        p.robotName = robotName.value.trim().slice(0, 20);
        save();
        built.textContent = builtLine(p);
        clearTimeout(typing);
        typing = setTimeout(() => prepareDiploma(p, share, shareNote), 300);
      });
      prepareDiploma(p, share, shareNote);
      return [
        playerBar(),
        h(
          "section",
          { class: "robot-diploma" },
          h("p", { class: "eyebrow", text: "Uitvindersdiploma" }),
          h("h1", { text: p.name }),
          built,
          robotDrawing(p, { big: true }),
          p.master ? h("p", { class: "robot-ok", text: "En de geheime code gekraakt. Meester-uitvinder! ⭐" }) : null,
          h("p", { class: "label", text: "Code voor de beloning" }),
          h("p", { class: "robot-diploma-code", text: p.diploma }),
          h("p", { class: "muted small", text: rewardText(hu, p) }),
        ),
        h("section", { class: "card" }, h("label", { for: "robot-robotnaam", text: "Geef je robot een naam" }), robotName),
        share,
        shareNote,
        dressCard(p),
        hu.stage_code_hash ? stagePanel(p) : null,
        h("a", { class: "button ghost wide", href: "#/robot" }, "Terug naar de robot"),
      ];
    }

    return { screen };
  };
})();
