/* Een vergadering opnemen (festival/views_recording.py).

   De microfoon wordt opgenomen in delen van een kwartminuut. Elk deel gaat
   meteen naar de app, zodat er bij een lege batterij of een verbroken
   verbinding bijna niets weg is; zonder verbinding wachten de delen hier tot
   het weer kan. Stopt de microfoon vanzelf (een telefoon die naar een andere
   app gaat), dan begint Verder opnemen een nieuw stuk. */
(function () {
  "use strict";
  var root = document.querySelector("[data-recorder]");
  if (!root) {
    return;
  }
  var startButton = root.querySelector("[data-record-start]");
  var live = root.querySelector("[data-record-live]");
  var idle = root.querySelector("[data-record-idle]");
  var waiting = root.querySelector("[data-record-waiting]");
  var note = root.querySelector("[data-record-note]");
  var clock = root.querySelector("[data-record-clock]");
  var stateText = root.querySelector("[data-record-state]");
  var meter = root.querySelector("[data-record-meter]");
  var pauseButton = root.querySelector("[data-record-pause]");
  var stopButton = root.querySelector("[data-record-stop]");
  var doneButton = root.querySelector("[data-record-done]");
  var systemRow = root.querySelector("[data-record-system-row]");
  var systemBox = root.querySelector("[data-record-system]");
  if (!startButton || !live || !doneButton) {
    return;
  }
  var SLICE_MS = 15000;
  var base = root.dataset.base;

  // Het token uit het cookie, bij elk verzoek opnieuw: na opnieuw inloggen in
  // een ander tabblad is het een ander token en moet de opname door kunnen.
  function token() {
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : root.dataset.csrf;
  }

  var stream = null;
  // Bij computergeluid erbij: de microfoon en het gedeelde tabblad of scherm,
  // die samen in één opname gaan.
  var extras = [];
  var recorder = null;
  var recordingId = null;
  var queue = [];
  var pinger = null;
  var sending = false;
  var failures = 0;
  var stopping = false;
  var leaving = false;
  var elapsed = 0;
  var lastTick = 0;
  var ticker = null;
  var wakeLock = null;
  var audio = null;
  var analyser = null;
  var levels = null;
  var quietSince = 0;

  function say(text, warning) {
    note.textContent = text || "";
    note.classList.toggle("warning", Boolean(text && warning));
  }

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
    startButton.hidden = true;
    say("Deze browser kan niet opnemen. Gebruik Chrome, Edge of Safari, of plak de notulen hieronder.", true);
    return;
  }

  // Het geluid van de computer meenemen kan alleen op een computer.
  // Alleen Chrome en Edge geven er geluid bij; Firefox en Safari niet.
  var chromium = Boolean(navigator.userAgentData && (navigator.userAgentData.brands || []).some(function (brand) {
    return brand.brand === "Chromium";
  }));
  if (systemRow && chromium && navigator.mediaDevices.getDisplayMedia && !/Android|iPhone|iPad|iPod/.test(navigator.userAgent)) {
    systemRow.hidden = false;
  }

  function shareComputer() {
    return navigator.mediaDevices.getDisplayMedia({video: {frameRate: 1}, audio: true}).catch(function () {
      throw new Error("Er is niets gedeeld. Tik opnieuw op Opname starten en kies een tabblad of het hele scherm.");
    }).then(function (shared) {
      if (!shared.getAudioTracks().length) {
        shared.getTracks().forEach(function (track) {
          track.stop();
        });
        throw new Error("Er komt geen geluid mee. Tik opnieuw op Opname starten en zet bij het kiezen Tabbladaudio ook delen of Systeemaudio ook delen aan.");
      }
      return shared;
    });
  }

  function mix(context, microphone, shared) {
    var out = context.createMediaStreamDestination();
    // Een stilgevallen geluidsmenger neemt stilte op: weer aanzetten.
    context.onstatechange = function () {
      if (context.state === "suspended" && recorder) {
        context.resume().catch(function () {
          interrupted("Het mengen van het geluid is gestopt. Tik op Verder opnemen om door te gaan; wat er al was, is bewaard.");
        });
      }
    };
    context.createMediaStreamSource(microphone).connect(out);
    context.createMediaStreamSource(new MediaStream(shared.getAudioTracks())).connect(out);
    microphone.getTracks().forEach(function (track) {
      track.onended = function () {
        interrupted();
      };
    });
    shared.getTracks().forEach(function (track) {
      track.onended = function () {
        interrupted("Het delen van het computergeluid is gestopt. Tik op Verder opnemen om door te gaan; wat er al was, is bewaard.");
      };
    });
    return out.stream;
  }

  function pickType() {
    var options = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
    for (var index = 0; index < options.length; index += 1) {
      if (MediaRecorder.isTypeSupported(options[index])) {
        return options[index];
      }
    }
    return "";
  }

  function two(value) {
    return value < 10 ? "0" + value : String(value);
  }

  function showClock() {
    var total = Math.floor(elapsed / 1000);
    clock.textContent = Math.floor(total / 3600) + ":" + two(Math.floor((total % 3600) / 60)) + ":" + two(total % 60);
  }

  function tick() {
    var now = Date.now();
    if (recorder && recorder.state === "recording") {
      elapsed += now - lastTick;
      showClock();
      level(now);
    }
    lastTick = now;
  }

  function level(now) {
    if (!analyser) {
      return;
    }
    analyser.getByteTimeDomainData(levels);
    var peak = 0;
    for (var index = 0; index < levels.length; index += 1) {
      peak = Math.max(peak, Math.abs(levels[index] - 128) / 128);
    }
    meter.value = Math.min(1, peak * 1.5);
    if (peak > 0.02) {
      quietSince = now;
      if (note.dataset.kind === "stil") {
        delete note.dataset.kind;
        say("");
      }
    } else if (now - quietSince > 30000 && !note.textContent) {
      note.dataset.kind = "stil";
      say("Ik hoor al een halve minuut niets. Staat de goede microfoon aan?", true);
    }
  }

  function keepAwake() {
    if (!navigator.wakeLock || wakeLock || !recorder || document.visibilityState !== "visible") {
      return;
    }
    navigator.wakeLock.request("screen").then(function (lock) {
      wakeLock = lock;
      lock.addEventListener("release", function () {
        wakeLock = null;
      });
    }).catch(function () {});
  }

  function release() {
    extras.forEach(function (extra) {
      extra.getTracks().forEach(function (track) {
        track.onended = null;
        track.stop();
      });
    });
    extras = [];
    if (stream) {
      stream.getTracks().forEach(function (track) {
        track.onended = null;
        track.stop();
      });
      stream = null;
    }
    if (audio) {
      audio.close().catch(function () {});
      audio = null;
      analyser = null;
    }
    if (wakeLock) {
      wakeLock.release().catch(function () {});
    }
    if (ticker) {
      window.clearInterval(ticker);
      ticker = null;
    }
    if (pinger) {
      window.clearInterval(pinger);
      pinger = null;
    }
    recorder = null;
  }

  function post(path, body, type) {
    var headers = {"X-CSRFToken": token()};
    if (type) {
      headers["Content-Type"] = type;
    }
    return fetch(base + path, {method: "POST", headers: headers, body: body, credentials: "same-origin", redirect: "manual"});
  }

  function loggedOut(response) {
    return response.type === "opaqueredirect" || response.status === 403;
  }

  function waitingText() {
    return queue.length > 1 ? " Er wachten " + queue.length + " delen." : "";
  }

  // Alles staat op de server: afsluiten en de pagina opnieuw laden.
  function done() {
    say("De opname is bewaard. Een ogenblik…");
    post("opname/klaar/?antwoord=kort", null).then(function (response) {
      if (!response.ok) {
        throw new Error(loggedOut(response) ? "uitgelogd" : "mislukt");
      }
      leaving = true;
      window.location.reload();
    }).catch(function (error) {
      say(error && error.message === "uitgelogd"
        ? "Je bent uitgelogd. Log in een ander tabblad opnieuw in en laat deze pagina open; alles is bewaard."
        : "Afsluiten lukt even niet. Alles is bewaard; we proberen het opnieuw. Laat deze pagina open.", true);
      window.setTimeout(done, 5000);
    });
  }

  function retryLater() {
    failures += 1;
    window.setTimeout(pump, Math.min(30, 2 * failures) * 1000);
  }

  function pump() {
    if (sending) {
      return;
    }
    if (!queue.length) {
      if (stopping && !recorder) {
        done();
      }
      return;
    }
    sending = true;
    var item = queue[0];
    post("opname/" + item.id + "/deel/" + item.number + "/?s=" + item.seconds, item.blob, "application/octet-stream").then(function (response) {
      sending = false;
      if (response.ok) {
        queue.shift();
        if (failures) {
          failures = 0;
          say("");
        }
        pump();
      } else if (response.status === 409 || response.status === 413 || response.status === 404) {
        // Afgesloten, weggegooid of vol: dit stuk kan er niet meer bij.
        queue = queue.filter(function (other) {
          return other.id !== item.id;
        });
        if (recordingId === item.id) {
          interrupted(response.status === 413 ? "De opname is vol. Tik op Stoppen en uitschrijven." : "Deze opname is op een ander toestel afgesloten.");
        }
        pump();
      } else {
        say((loggedOut(response)
          ? "Je bent uitgelogd. Log in een ander tabblad opnieuw in en laat deze pagina open; de opname loopt hier door."
          : "Bewaren lukt even niet. De opname loopt door en wordt bewaard zodra het weer kan.") + waitingText(), true);
        retryLater();
      }
    }).catch(function () {
      sending = false;
      say("Geen verbinding. De opname loopt door en wordt bewaard zodra het weer kan." + waitingText(), true);
      retryLater();
    });
  }

  function interrupted(text) {
    if (stopping) {
      return;
    }
    var active = recorder;
    recordingId = null;
    if (active && active.state !== "inactive") {
      active.stop();
    }
    release();
    live.hidden = true;
    idle.hidden = false;
    startButton.hidden = false;
    startButton.querySelector("span").textContent = "Verder opnemen";
    doneButton.hidden = false;
    say(text || "De microfoon is gestopt. Tik op Verder opnemen om door te gaan; wat er al was, is bewaard.", true);
  }

  function begin(media, type, context) {
    var data = new FormData();
    data.append("mime", type || "audio/webm");
    return post("opname/start/", data).then(function (response) {
      if (loggedOut(response)) {
        throw new Error("Je bent uitgelogd. Ververs de pagina en log opnieuw in.");
      }
      return response.json().catch(function () {
        return {ok: false};
      });
    }).then(function (answer) {
      if (!answer.ok) {
        throw new Error(answer.error || "De opname kon niet beginnen. Ververs de pagina en probeer het opnieuw.");
      }
      var id = answer.id;
      var mine = new MediaRecorder(media, type ? {mimeType: type, audioBitsPerSecond: 32000} : {audioBitsPerSecond: 32000});
      stream = media;
      recorder = mine;
      recordingId = id;
      var number = 0;
      mine.ondataavailable = function (event) {
        if (event.data && event.data.size) {
          queue.push({id: id, number: number, blob: event.data, seconds: Math.round(elapsed / 1000)});
          number += 1;
          pump();
        }
      };
      mine.onerror = function () {
        interrupted();
      };
      mine.onstop = function () {
        if (stopping) {
          release();
          pump();
        }
      };
      media.getTracks().forEach(function (track) {
        track.onended = function () {
          interrupted();
        };
      });
      try {
        audio = context;
        analyser = audio.createAnalyser();
        analyser.fftSize = 512;
        levels = new Uint8Array(analyser.fftSize);
        audio.createMediaStreamSource(media).connect(analyser);
      } catch (error) {
        analyser = null;
      }
      mine.start(SLICE_MS);
      lastTick = Date.now();
      quietSince = lastTick;
      ticker = window.setInterval(tick, 250);
      // Een seintje per minuut, ook in een pauze: de opname loopt nog.
      pinger = window.setInterval(function () {
        if (recordingId === id) {
          post("opname/" + id + "/leeft/", null).catch(function () {});
        }
      }, 60000);
      // Vanaf nu sluit je af met de knoppen van deze pagina, niet met de
      // knoppen die er al stonden: die weten niet wat hier nog wacht.
      root.querySelectorAll("[data-record-server]").forEach(function (form) {
        form.hidden = true;
      });
      doneButton.hidden = true;
      keepAwake();
      root.classList.remove("paused");
      pauseButton.querySelector("span").textContent = "Pauze";
      stateText.textContent = "wordt opgenomen";
      idle.hidden = true;
      if (waiting) {
        waiting.hidden = true;
      }
      live.hidden = false;
      say("");
      showClock();
    });
  }

  startButton.addEventListener("click", function () {
    if (recorder || startButton.getAttribute("aria-disabled") === "true") {
      return;
    }
    startButton.setAttribute("aria-disabled", "true");
    say("Even geduld…");
    // Hier, direct in de tik: op een iPhone blijft de geluidsmeter anders stil.
    var context = null;
    try {
      var Context = window.AudioContext || window.webkitAudioContext;
      context = new Context();
      context.resume().catch(function () {});
    } catch (error) {
      context = null;
    }
    // Eerst het delen: de browser staat dat alleen direct na een tik toe.
    var wantSystem = Boolean(systemBox && systemBox.checked && systemRow && !systemRow.hidden);
    (wantSystem ? shareComputer() : Promise.resolve(null)).then(function (shared) {
      if (shared) {
        extras.push(shared);
        if (!context) {
          throw new Error("Deze browser kan het geluid van de computer niet mengen. Haal het vinkje weg en probeer het opnieuw.");
        }
      }
      return navigator.mediaDevices.getUserMedia({
        audio: {channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true}
      }).then(function (microphone) {
        if (!shared) {
          return microphone;
        }
        extras.push(microphone);
        return mix(context, microphone, shared);
      });
    }).then(function (media) {
      return begin(media, pickType(), context).catch(function (error) {
        media.getTracks().forEach(function (track) {
          track.stop();
        });
        throw error;
      });
    }).catch(function (error) {
      if (context && audio !== context) {
        context.close().catch(function () {});
      }
      release();
      var denied = error && (error.name === "NotAllowedError" || error.name === "SecurityError");
      var missing = error && (error.name === "NotFoundError" || error.name === "NotReadableError");
      say(denied ? "De browser mag de microfoon niet gebruiken. Sta dat toe bij het slotje in de adresbalk en probeer het opnieuw."
        : missing ? "Er is geen microfoon gevonden."
        : (error && error.message) || "De opname kon niet beginnen.", true);
    }).then(function () {
      startButton.removeAttribute("aria-disabled");
    });
  });

  pauseButton.addEventListener("click", function () {
    if (!recorder || pauseButton.getAttribute("aria-disabled") === "true") {
      return;
    }
    if (recorder.state === "recording") {
      recorder.pause();
      // Wat er tot nu toe is, gaat meteen weg; in de pauze wacht er niets.
      recorder.requestData();
      root.classList.add("paused");
      pauseButton.querySelector("span").textContent = "Verder";
      stateText.textContent = "gepauzeerd";
      meter.value = 0;
    } else if (recorder.state === "paused") {
      recorder.resume();
      lastTick = Date.now();
      quietSince = lastTick;
      root.classList.remove("paused");
      pauseButton.querySelector("span").textContent = "Pauze";
      stateText.textContent = "wordt opgenomen";
    }
  });

  stopButton.addEventListener("click", function () {
    if (stopping) {
      return;
    }
    stopping = true;
    stopButton.setAttribute("aria-disabled", "true");
    pauseButton.setAttribute("aria-disabled", "true");
    stateText.textContent = "wordt bewaard";
    say("Het laatste stukje wordt bewaard. Laat deze pagina open.");
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    } else {
      release();
      pump();
    }
  });

  // De microfoon stopte eerder; wat er is, mag uitgeschreven worden.
  doneButton.addEventListener("click", function () {
    if (stopping || recorder) {
      return;
    }
    stopping = true;
    doneButton.setAttribute("aria-disabled", "true");
    startButton.hidden = true;
    say("Het laatste stukje wordt bewaard. Laat deze pagina open.");
    pump();
  });

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState !== "visible" || !recorder) {
      return;
    }
    lastTick = Date.now();
    keepAwake();
    var ended = !stream || stream.getTracks().some(function (track) {
      return track.readyState === "ended";
    });
    if (ended || recorder.state === "inactive") {
      interrupted();
    }
  });

  window.addEventListener("beforeunload", function (event) {
    if (!leaving && (recorder || queue.length)) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
})();
