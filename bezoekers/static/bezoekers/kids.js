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
  const SYMBOLS = ["🤖", "⚙️", "🔩", "🔋", "💡", "🚀", "📡", "🧲"];
  const SVG = "http://www.w3.org/2000/svg";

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
    let attempt = { key: "", tries: 0, feedback: "", game: null };
    let scanner = null;

    // --- Opslag ---------------------------------------------------------------

    function load() {
      const saved = store.get("robot", null);
      if (saved && Array.isArray(saved.players)) return saved;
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

    function readAloud(text) {
      if (!("speechSynthesis" in window) || !text) return null;
      return h(
        "button",
        {
          type: "button",
          class: "button ghost small robot-read",
          onclick: () => {
            speechSynthesis.cancel();
            const speech = new SpeechSynthesisUtterance(text);
            speech.lang = "nl-NL";
            speech.rate = 0.9;
            speechSynthesis.speak(speech);
          },
        },
        "🔊 Voorlezen",
      );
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

    function robotDrawing(p, { big = false } = {}) {
      const svg = document.createElementNS(SVG, "svg");
      svg.setAttribute("viewBox", "0 0 120 162");
      svg.setAttribute("class", big ? "robot-art big" : "robot-art");
      svg.setAttribute("role", "img");
      const posts = regularPosts();
      const done = posts.filter(post => isDone(p, post)).length;
      svg.setAttribute("aria-label", `Robot: ${done} van de ${posts.length} onderdelen`);
      posts.forEach((post, index) => {
        const parts = SLOTS[index] || [["circle", { cx: 40 + ((index - SLOTS.length) % 4) * 13, cy: 95 + Math.floor((index - SLOTS.length) / 4) * 13, r: 5 }]];
        for (const [tag, attrs] of parts) {
          const shape = document.createElementNS(SVG, tag);
          Object.entries(attrs).forEach(([k, v]) => shape.setAttribute(k, v));
          shape.setAttribute("class", isDone(p, post) ? "part on" : "part");
          svg.append(shape);
        }
      });
      // Ogen en mond als de kop er is.
      if (posts[1] && isDone(p, posts[1])) {
        for (const cx of [48, 72]) {
          const eye = document.createElementNS(SVG, "circle");
          eye.setAttribute("cx", cx);
          eye.setAttribute("cy", 40);
          eye.setAttribute("r", 5);
          eye.setAttribute("class", "eye");
          svg.append(eye);
        }
        const mouth = document.createElementNS(SVG, "rect");
        Object.entries({ x: 48, y: 50, width: 24, height: 4, rx: 2, class: "eye" }).forEach(([k, v]) => mouth.setAttribute(k, v));
        svg.append(mouth);
      }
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
      if (view !== "scan") stopScanner();
      const main = h("main", { class: "screen robot" });
      if (!hunt()) {
        main.append(empty("Speurtocht", "De speurtocht staat nog niet in de app."));
        return main;
      }
      let parts2;
      if (view === "bord") parts2 = boardScreen(arg);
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
        h("div", { class: "robot-stage" }, robotDrawing(p, { big: true })),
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
      if (hu.intro) out.push(h("details", { class: "card robot-intro" }, h("summary", { text: "Hoe werkt het?" }), h("p", { text: hu.intro }), readAloud(hu.intro)));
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
      if (state.players.length) out.push(h("a", { class: "button ghost wide", href: "#/robot" }, "Terug naar de robot"));
      return out;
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
      if ("BarcodeDetector" in window && navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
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

    async function startScanner(video, button, feedback) {
      // Nooit twee camera's tegelijk.
      stopScanner();
      let stream = null;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
        const detector = new window.BarcodeDetector({ formats: ["qr_code"] });
        let running = true;
        const own = stream;
        scanner = { stop: () => { running = false; own.getTracks().forEach(track => track.stop()); } };
        video.srcObject = stream;
        await video.play();
        button.hidden = true;
        const tick = async () => {
          // Weg van het scanscherm, of het scherm is opnieuw opgebouwd: camera uit.
          if (!running || !onScanScreen() || !video.isConnected) {
            if (running) stopScanner();
            return;
          }
          try {
            const codes = await detector.detect(video);
            const match = codes.map(c => /#\/robot\/bord\/([A-Z0-9]+)/i.exec(c.rawValue || "")).find(Boolean);
            if (match) {
              stopScanner();
              go(`#/robot/bord/${match[1].toUpperCase()}`);
              return;
            }
          } catch (error) {
            /* volgende beeld */
          }
          setTimeout(tick, 250);
        };
        tick();
      } catch (error) {
        if (stream && !scanner) stream.getTracks().forEach(track => track.stop());
        stopScanner();
        feedback.textContent = "De camera mag niet of werkt niet. Typ de code van het bord in.";
      }
    }

    // De camera gaat uit zodra je ergens anders heen gaat of de app verlaat.
    window.addEventListener("hashchange", () => { if (!onScanScreen()) stopScanner(); });
    document.addEventListener("visibilitychange", () => { if (document.visibilityState !== "visible") stopScanner(); });

    // --- De opdracht ----------------------------------------------------------

    function postScreen(postId) {
      const hu = hunt();
      const post = hu.posts.find(item => item.id === postId);
      const p = player();
      if (!post) return [empty("Dit bord bestaat niet meer", ""), h("a", { class: "button wide", href: "#/robot" }, "Terug")];
      if (!(p.scanned && p.scanned[post.id]) && !isDone(p, post)) {
        return [playerBar(), empty(`Zoek eerst het bord: ${post.part}`, post.place || ""), h("a", { class: "button wide", href: "#/robot/scan" }, "Scan het bord")];
      }
      const task = post.tasks[p.level] || { kind: "scan" };
      const key = `${p.id}:${post.id}`;
      if (attempt.key !== key) attempt = { key, tries: (p.tries && p.tries[post.id]) || 0, feedback: "", game: null };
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
        task.prompt ? h("p", { class: "robot-prompt", text: task.prompt }) : null,
        task.prompt ? readAloud(task.prompt) : null,
        taskBody(p, post, task),
        attempt.feedback ? h("p", { class: "robot-feedback", role: "status", text: attempt.feedback }) : null,
        attempt.tries >= 2 && task.hint ? h("p", { class: "robot-hint" }, h("strong", { text: "Hint: " }), task.hint) : null,
      );
      return [...head, card, h("a", { class: "button ghost wide", href: "#/robot" }, "Terug naar de robot")];
    }

    function finish(p, post) {
      p.done = p.done || {};
      if (!p.done[post.id]) {
        p.done[post.id] = { at: new Date().toISOString(), tries: attempt.tries };
        save();
      }
    }

    function earned(p, post, task) {
      const letter = p.level === "meester" && task.letter ? task.letter : "";
      return h(
        "section",
        { class: "card robot-earned" },
        robotDrawing(p),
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
      if (attempt.tries >= 3 && solution !== undefined) {
        attempt.feedback = `Het goede antwoord was: ${solution}. Je krijgt het onderdeel toch!`;
        finish(p, post);
      } else {
        attempt.feedback = attempt.tries >= 2 && task.hint ? "Bijna! Kijk naar de hint." : "Nog niet goed, probeer het nog eens.";
      }
      app.render();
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
          return [answerForm({ type: "text", maxlength: "40", autocapitalize: "none", spellcheck: "false" }, value => ((task.answers || []).includes(normalise(value)) ? right(p, post) : wrong(p, post, task, task.solution)))];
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

    function diplomaScreen() {
      const hu = hunt();
      const p = player();
      if (!complete(p)) return [playerBar(), empty("Nog niet klaar", "Verzamel eerst alle onderdelen van je robot."), h("a", { class: "button wide", href: "#/robot" }, "Terug")];
      if (!p.diploma) {
        p.diploma = diplomaCode();
        save();
      }
      const robotName = h("input", { type: "text", id: "robot-robotnaam", maxlength: "20", value: p.robotName || "", placeholder: "Bijvoorbeeld Bliep" });
      robotName.addEventListener("change", () => { p.robotName = robotName.value.trim().slice(0, 20); save(); app.render(); });
      const colors = h(
        "div",
        { class: "robot-colors", role: "radiogroup", "aria-label": "Kleur van je robot" },
        COLORS.map(color => {
          const swatch = h("button", { type: "button", role: "radio", class: "robot-swatch", "aria-checked": p.color === color ? "true" : "false", "aria-label": `Kleur ${color}`, onclick: () => { p.color = color; save(); app.render(); } });
          swatch.style.background = color;
          return swatch;
        }),
      );
      return [
        playerBar(),
        h(
          "section",
          { class: "robot-diploma" },
          h("p", { class: "eyebrow", text: "Uitvindersdiploma" }),
          h("h1", { text: p.name }),
          h("p", { text: `heeft als ${levelName(p.level)} een robot gebouwd${p.robotName ? `: ${p.robotName}` : ""}!` }),
          robotDrawing(p, { big: true }),
          p.master ? h("p", { class: "robot-ok", text: "En de geheime code gekraakt. Meester-uitvinder! ⭐" }) : null,
          h("p", { class: "label", text: "Code voor de beloning" }),
          h("p", { class: "robot-diploma-code", text: p.diploma }),
          h("p", { class: "muted small", text: rewardText(hu, p) }),
        ),
        h("section", { class: "card" }, h("label", { for: "robot-robotnaam", text: "Geef je robot een naam" }), robotName, h("p", { class: "label", text: "En een kleur" }), colors),
        h("a", { class: "button ghost wide", href: "#/robot" }, "Terug naar de robot"),
      ];
    }

    return { screen };
  };
})();
