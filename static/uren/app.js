(() => {
  const csrf = () => document.cookie.split("; ").find(v => v.startsWith("csrftoken="))?.split("=")[1] || "";
  const fromB64 = value => Uint8Array.from(atob(value.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(value.length / 4) * 4, "=")), c => c.charCodeAt(0));
  const toB64 = buffer => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const credentialJSON = credential => {
    const response = credential.response;
    const data = {
      id: credential.id,
      rawId: toB64(credential.rawId),
      type: credential.type,
      response: { clientDataJSON: toB64(response.clientDataJSON) }
    };
    ["attestationObject", "authenticatorData", "signature", "userHandle"].forEach(key => {
      if (response[key]) data.response[key] = toB64(response[key]);
    });
    if (response.getTransports) data.response.transports = response.getTransports();
    if (credential.authenticatorAttachment) data.authenticatorAttachment = credential.authenticatorAttachment;
    return data;
  };
  const normalizeRegistration = options => {
    options.challenge = fromB64(options.challenge);
    options.user.id = fromB64(options.user.id);
    (options.excludeCredentials || []).forEach(item => item.id = fromB64(item.id));
    return options;
  };
  const normalizeAuthentication = options => {
    options.challenge = fromB64(options.challenge);
    (options.allowCredentials || []).forEach(item => item.id = fromB64(item.id));
    return options;
  };
  const post = async (url, body) => {
    const response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: {"X-CSRFToken": csrf(), "Content-Type": "application/json"},
      body: JSON.stringify(body || {})
    });
    // Een foutpagina (te vaak geprobeerd, server even weg) is geen JSON; dan
    // hoort de gebruiker een gewone zin te zien en geen "Unexpected token <".
    let data;
    try {
      data = await response.json();
    } catch (_) {
      throw new Error(response.status === 429
        ? "Te vaak geprobeerd. Wacht even en probeer het opnieuw."
        : "Bevestigen is niet gelukt. Probeer het opnieuw.");
    }
    if (!response.ok || data.ok === false) throw new Error(data.error || "Bevestigen is niet gelukt.");
    return data;
  };
  // Browsers geven Engelse foutmeldingen ("NotAllowedError", "Registration
  // failed - permission denied"). Een vrijwilliger moet weten wat te doen.
  const readableError = (error, fallback) => {
    const name = error && error.name;
    if (name === "NotAllowedError") return "Geannuleerd of te lang gewacht. Probeer het opnieuw.";
    if (name === "InvalidStateError") return "Dit toestel is al gekoppeld.";
    if (name === "NotSupportedError") return "Dit toestel of deze browser kan dit niet. Probeer Safari of Chrome.";
    if (name === "SecurityError") return "Dit kan alleen in de app via het juiste adres. Open de app opnieuw.";
    if (name === "AbortError") return "Afgebroken. Probeer het opnieuw.";
    const message = (error && error.message) || "";
    if (/permission denied|denied/i.test(message)) return "Meldingen zijn geblokkeerd. Sta ze toe in de instellingen van je browser.";
    // Eigen meldingen van de server zijn al Nederlands; Engelse niet tonen.
    if (message && !/[a-z]+Error\b|failed|not allowed|the operation/i.test(message)) return message;
    return fallback;
  };
  const feedback = (button, text, error = false) => {
    // De dichtstbijzijnde plek: eigen formulier, anders het eigen blok. De
    // terugval op de eerste .inline-feedback van de pagina zette de melding van
    // "Dit toestel toevoegen" bij het e-mailformulier, buiten beeld (UI-FB-10).
    const target = button.closest("form")?.querySelector(".inline-feedback")
      || button.closest("li, article, section, dialog, .card, .sheet-panel")?.querySelector(".inline-feedback");
    if (target) {
      target.textContent = text;
      target.classList.toggle("error", error);
      return;
    }
    // Geen plek in de buurt (bv. een knop in de paginakop): een melding onderin.
    let host = document.querySelector(".snackbars");
    if (!host) {
      host = document.createElement("div");
      host.className = "snackbars";
      host.setAttribute("aria-live", "polite");
      document.body.append(host);
    }
    host.querySelectorAll("[data-feedback-snackbar]").forEach(node => node.remove());
    const bar = document.createElement("div");
    bar.className = `snackbar${error ? " error" : ""}`;
    bar.dataset.feedbackSnackbar = "true";
    bar.setAttribute("role", error ? "alert" : "status");
    const span = document.createElement("span");
    span.textContent = text;
    bar.append(span);
    host.append(bar);
    window.setTimeout(() => bar.remove(), error ? 10000 : 5000);
  };
  const passkeysSupported = () => Boolean(
    window.PublicKeyCredential
    && navigator.credentials
    && navigator.credentials.create
    && navigator.credentials.get
  );
  const requirePasskeySupport = () => {
    if (!passkeysSupported()) {
      throw new Error(
        "Deze browser ondersteunt geen passkeys. Open deze pagina in een recente versie van Safari, Chrome of Edge."
      );
    }
  };
  const authenticate = async (purpose = "privileged") => {
    const rawOptions = await post("/api/passkeys/bevestiging/start/", {purpose});
    if (rawOptions.passkey_required === false) {
      return {ok: true, passkey_required: false, recent_for: 0};
    }
    requirePasskeySupport();
    const options = normalizeAuthentication(rawOptions);
    const credential = await navigator.credentials.get({publicKey: options});
    const result = await post("/api/passkeys/bevestiging/voltooien/", {credential: credentialJSON(credential)});
    if (purpose === "privileged") {
      document.body.dataset.privilegedPasskeyValidUntil = String(
        Math.floor(Date.now() / 1000) + Number(result.recent_for || 0)
      );
    }
    return result;
  };
  const privilegedPasskeyIsRecent = () =>
    Number(document.body.dataset.privilegedPasskeyValidUntil || 0) > Math.floor(Date.now() / 1000);
  const setPasskeyActionPending = pending => {
    if (pending) {
      document.documentElement.dataset.passkeyActionPending = "true";
    } else {
      delete document.documentElement.dataset.passkeyActionPending;
    }
  };
  const passkeyActionIsPending = () =>
    document.documentElement.dataset.passkeyActionPending === "true";
  // Bij een htmx-actie blijft de pagina staan; zonder dit bleef de vlag
  // "bezig met bevestigen" hangen en ververste de live-regio nooit meer.
  document.addEventListener("htmx:afterRequest", () => setPasskeyActionPending(false));
  window.FeestBouwers = {
    confirmPrivileged: async () => {
      if (!privilegedPasskeyIsRecent()) await authenticate("privileged");
    }
  };
  // Sticker of pasje beschrijven: de server geeft een kort geldige deeplink
  // naar de Android-instelapp. De dialoog wordt hier gebouwd, zodat elke
  // pagina met een .provision-tag-knop hem heeft (eerder alleen Klokpunten,
  // waardoor "Beschrijven" op Pasjes een fout gaf).
  const provisionDialog = () => {
    let dialog = document.getElementById("provision-dialog");
    if (dialog) return dialog;
    dialog = document.createElement("dialog");
    dialog.id = "provision-dialog";
    dialog.className = "app-dialog";
    dialog.setAttribute("aria-labelledby", "provision-title");
    dialog.innerHTML = `
      <div class="dialog-surface">
        <div class="sheet-handle" aria-hidden="true"></div>
        <header class="dialog-head"><h2 id="provision-title"></h2>
          <button class="icon-button" type="button" data-provision-close aria-label="Sluiten">×</button></header>
        <div class="dialog-body">
          <p class="muted" data-provision-text></p>
          <div class="form-actions"><a class="button filled" href="#">Instelapp openen</a></div>
          <p class="small muted">De link is 5 minuten geldig.</p>
        </div>
      </div>`;
    dialog.addEventListener("click", event => {
      if (event.target === dialog || event.target.closest("[data-provision-close]")) dialog.close();
    });
    document.body.append(dialog);
    return dialog;
  };
  document.querySelectorAll(".provision-tag").forEach(button => {
    button.addEventListener("click", async () => {
      const row = button.closest("li, .list-item, tr");
      const target = row?.querySelector(".inline-feedback");
      try {
        button.disabled = true;
        await window.FeestBouwers.confirmPrivileged();
        const response = await fetch(button.dataset.url, {
          method: "POST",
          headers: {"X-CSRFToken": csrf()}
        });
        const data = await response.json();
        if (!response.ok) {
          throw new Error(data.error || "De instellink kon niet worden gemaakt.");
        }
        const dialog = provisionDialog();
        dialog.querySelector("h2").textContent = button.dataset.dialogTitle || "Sticker instellen";
        dialog.querySelector("[data-provision-text]").textContent = button.dataset.dialogText
          || "Open de link op de Android-telefoon met de instelapp en houd die daarna bij de sticker.";
        dialog.querySelector("a").href = data.deep_link;
        dialog.showModal();
      } catch (error) {
        if (target) {
          target.textContent = readableError(error, "Bevestigen is niet gelukt.");
          target.classList.add("error");
        }
      } finally {
        button.disabled = false;
      }
    });
  });
  // Kan er op dit toestel überhaupt een passkey worden aangemaakt? Een
  // ingebouwde schermvergrendeling is daarvoor niet de enige weg: met de
  // hybride koppeling pakt de browser een telefoon erbij, en een
  // beveiligingssleutel werkt ook. Alleen als geen van drieën kan, heeft een
  // waarschuwing zin.
  const passkeyEntryAvailable = async () => {
    if (PublicKeyCredential.getClientCapabilities) {
      try {
        const caps = await PublicKeyCredential.getClientCapabilities();
        if (caps) {
          // Onbekende sleutels zijn undefined; dat telt niet als "kan niet".
          const known = ["passkeyPlatformAuthenticator", "hybridTransport",
                         "userVerifyingPlatformAuthenticator"]
            .map(name => caps[name])
            .filter(value => typeof value === "boolean");
          if (known.length) return known.some(Boolean);
        }
      } catch (error) {
        // Oudere browsers kennen de aanroep wel maar geven een fout terug.
      }
    }
    if (!PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable) return true;
    try {
      return await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable();
    } catch (error) {
      return true;
    }
  };
  if (!passkeysSupported()) {
    document.querySelectorAll("[data-passkey-unsupported]").forEach(note => {
      note.hidden = false;
    });
  } else if (document.querySelector("[data-platform-authenticator-unavailable]")) {
    passkeyEntryAvailable().then(available => {
      if (available) return;
      document.querySelectorAll("[data-platform-authenticator-unavailable]").forEach(note => {
        note.hidden = false;
      });
    });
  }

  const policySelect = document.querySelector(
    ".policy-form input[name=passkey_policy]:checked"
  );
  const syncEmergencyFields = () => {
    const selected = document.querySelector(
      ".policy-form input[name=passkey_policy]:checked"
    );
    const fields = document.querySelector("[data-emergency-fields]");
    if (fields) fields.hidden = selected?.value !== "disabled";
  };
  if (policySelect) {
    document.querySelectorAll(".policy-form input[name=passkey_policy]").forEach(
      input => input.addEventListener("change", syncEmergencyFields)
    );
    syncEmergencyFields();
  }
  document.querySelectorAll(".account-policy-form").forEach(form => {
    const select = form.querySelector("select[name$=passkey_requirement]");
    const syncExemptionFields = () => {
      form.querySelectorAll(".policy-exemption-fields").forEach(field => {
        field.hidden = select?.value !== "exempt";
      });
    };
    select?.addEventListener("change", syncExemptionFields);
    syncExemptionFields();
  });

  const breakToggle = document.querySelector("#id_breaks_enabled");
  if (breakToggle) {
    const fields = document.querySelector("[data-break-fields]");
    const syncBreakFields = () => {
      if (fields) fields.hidden = !breakToggle.checked;
    };
    breakToggle.addEventListener("change", syncBreakFields);
    syncBreakFields();
  }

  const syncRichEditor = form => {
    const editor = form?.querySelector("[data-rich-editor]");
    const source = form?.querySelector(".rich-editor-source");
    if (editor && source) source.value = editor.innerHTML;
  };
  const editorRange = (editor, savedRange) => {
    const selection = window.getSelection();
    if (
      selection?.rangeCount
      && editor.contains(selection.getRangeAt(0).commonAncestorContainer)
    ) {
      return selection.getRangeAt(0);
    }
    if (
      savedRange
      && savedRange.startContainer.isConnected
      && editor.contains(savedRange.commonAncestorContainer)
    ) {
      return savedRange;
    }
    const range = document.createRange();
    range.selectNodeContents(editor);
    range.collapse(false);
    return range;
  };
  const selectEditorRange = range => {
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  };
  const wrapEditorSelection = (editor, range, tagName, attributes = {}) => {
    if (range.collapsed) return range;
    const wrapper = document.createElement(tagName);
    Object.entries(attributes).forEach(([name, value]) => {
      wrapper.setAttribute(name, value);
    });
    wrapper.append(range.extractContents());
    range.insertNode(wrapper);
    const updated = document.createRange();
    updated.selectNodeContents(wrapper);
    selectEditorRange(updated);
    return updated;
  };
  const replaceEditorBlock = (editor, range, tagName) => {
    const start = range.startContainer.nodeType === Node.ELEMENT_NODE
      ? range.startContainer
      : range.startContainer.parentElement;
    const current = start?.closest("p, h2, h3, div");
    if (current && editor.contains(current)) {
      const replacement = document.createElement(tagName);
      while (current.firstChild) replacement.append(current.firstChild);
      current.replaceWith(replacement);
      const updated = document.createRange();
      updated.selectNodeContents(replacement);
      selectEditorRange(updated);
      return updated;
    }
    return wrapEditorSelection(editor, range, tagName);
  };
  const makeEditorList = (editor, range) => {
    const start = range.startContainer.nodeType === Node.ELEMENT_NODE
      ? range.startContainer
      : range.startContainer.parentElement;
    const current = start?.closest("p, h2, h3, div");
    const list = document.createElement("ul");
    const item = document.createElement("li");
    list.append(item);
    if (current && editor.contains(current)) {
      while (current.firstChild) item.append(current.firstChild);
      current.replaceWith(list);
    } else if (!range.collapsed) {
      item.append(range.extractContents());
      range.insertNode(list);
    } else {
      item.append(document.createElement("br"));
      range.insertNode(list);
    }
    const updated = document.createRange();
    updated.selectNodeContents(item);
    updated.collapse(false);
    selectEditorRange(updated);
    return updated;
  };
  const insertEditorText = (range, value) => {
    range.deleteContents();
    const node = document.createTextNode(value);
    range.insertNode(node);
    const updated = document.createRange();
    updated.setStartAfter(node);
    updated.collapse(true);
    selectEditorRange(updated);
    return updated;
  };
  document.querySelectorAll("[data-rich-editor-field]").forEach(field => {
    const editor = field.querySelector("[data-rich-editor]");
    const toolbar = field.querySelector(".rich-editor-toolbar");
    const source = field.querySelector(".rich-editor-source");
    if (!editor || !toolbar || !source) return;
    let savedRange;
    const rememberRange = () => {
      const selection = window.getSelection();
      if (
        selection?.rangeCount
        && editor.contains(selection.getRangeAt(0).commonAncestorContainer)
      ) {
        savedRange = selection.getRangeAt(0).cloneRange();
      }
    };
    editor.addEventListener("keyup", rememberRange);
    editor.addEventListener("mouseup", rememberRange);
    editor.addEventListener("focus", rememberRange);
    toolbar.addEventListener("mousedown", event => {
      rememberRange();
      // Het keuzemenu moet wél kunnen openen; alleen bij knoppen mag de
      // selectie in de editor niet verloren gaan.
      if (event.target.closest("[data-rich-token]")) return;
      event.preventDefault();
    });
    toolbar.addEventListener("change", event => {
      const chooser = event.target.closest("[data-rich-token]");
      if (!chooser || !chooser.value) return;
      editor.focus();
      const range = insertEditorText(editorRange(editor, savedRange), chooser.value);
      savedRange = range.cloneRange();
      source.value = editor.innerHTML;
      chooser.selectedIndex = 0;
    });
    toolbar.addEventListener("click", event => {
      const command = event.target.closest("[data-rich-command]")?.dataset.richCommand;
      const block = event.target.closest("[data-rich-block]")?.dataset.richBlock;
      const color = event.target.closest("[data-rich-color]")?.dataset.richColor;
      const placeholder = event.target.closest("[data-rich-placeholder]")?.dataset.richPlaceholder;
      if (!command && !block && !color && !placeholder) return;
      editor.focus();
      let range = editorRange(editor, savedRange);
      if (command === "bold") {
        range = wrapEditorSelection(editor, range, "strong");
      }
      if (command === "italic") {
        range = wrapEditorSelection(editor, range, "em");
      }
      if (command === "underline") {
        range = wrapEditorSelection(editor, range, "u");
      }
      if (command === "insertUnorderedList") {
        range = makeEditorList(editor, range);
      }
      if (block) range = replaceEditorBlock(editor, range, block);
      if (color) {
        // Een vaste class in plaats van style="color: …": de CSP staat geen
        // inline stijlen toe (FB-012), en zo heeft elke kleur een donkere variant.
        range = wrapEditorSelection(
          editor,
          range,
          "span",
          {class: color},
        );
      }
      if (placeholder) {
        let token = "%AANTAL_UREN_GOEDGEKEURD";
        if (placeholder === "calculation") {
          const factor = window.prompt("Hoeveel tegoed krijgt iemand per gewerkt uur?", "10");
          if (factor === null) return;
          if (!/^\d{1,8}(?:[.,]\d{1,4})?$/.test(factor.trim())) {
            window.alert("Vul een positief getal in, bijvoorbeeld 10 of 2,5.");
            return;
          }
          token = `%${factor.trim()}*AANTAL_UREN_GOEDGEKEURD`;
        }
        if (placeholder === "milestone") {
          const hours = window.prompt("Hoeveel goedgekeurde uren zijn nodig?", "15");
          if (hours === null) return;
          if (!/^\d{1,8}(?:[.,]\d{1,4})?$/.test(hours.trim())) {
            window.alert("Vul een positief aantal uren in, bijvoorbeeld 15.");
            return;
          }
          token = `%MINIMAAL_${hours.trim()}_UREN_GEHAALD`;
        }
        range = insertEditorText(range, token);
      }
      savedRange = range.cloneRange();
      source.value = editor.innerHTML;
    });
    editor.addEventListener("input", () => {
      source.value = editor.innerHTML;
    });
  });

  // Inloggen met de telefoon (passkey), zonder gebruikersnaam.
  if (window.PublicKeyCredential) {
    document.querySelectorAll("[data-passkey-login-box]").forEach(box => { box.hidden = false; });
  }
  document.addEventListener("click", async event => {
    const button = event.target.closest("[data-passkey-login]");
    if (!button) return;
    button.disabled = true;
    feedback(button, "Kies je passkey op je telefoon…");
    try {
      const options = await post("/api/passkeys/inloggen/start/", {});
      const credential = await navigator.credentials.get({publicKey: normalizeAuthentication(options)});
      const result = await post("/api/passkeys/inloggen/voltooien/", {
        credential: credentialJSON(credential),
        next: button.dataset.next || ""
      });
      window.location.assign(result.redirect || "/");
    } catch (error) {
      feedback(button, readableError(error, "Inloggen met je telefoon is niet gelukt. Log in met je wachtwoord."), true);
      button.disabled = false;
    }
  });

  document.addEventListener("submit", async event => {
    const form = event.target.closest("form[data-requires-passkey]");
    if (!form || form.dataset.passkeyReady === "true") return;
    syncRichEditor(form);
    if (form.dataset.confirm && form.dataset.confirmed !== "true") {
      event.preventDefault();
      event.stopPropagation();
      const submitter = event.submitter;
      const ok = window.fbConfirm
        ? await window.fbConfirm(form.dataset.confirm, form.dataset)
        : window.confirm(form.dataset.confirm);
      if (!ok) return;
      form.dataset.confirmed = "true";
      form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
      return;
    }
    const purpose = form.dataset.passkeyPurpose || "privileged";
    // Clocking and manual submissions are deliberately bound to one exact
    // action. A recent general admin confirmation may never bypass them.
    if (purpose === "privileged" && privilegedPasskeyIsRecent()) return;
    event.preventDefault();
    event.stopPropagation();
    const button = event.submitter || form.querySelector("button[type=submit], input[type=submit]");
    if (button) button.disabled = true;
    if (button) feedback(button, "Bevestig met de schermvergrendeling van je toestel…");
    setPasskeyActionPending(true);
    try {
      await authenticate(purpose);
      form.dataset.passkeyReady = "true";
      if (button) {
        feedback(button, "Bevestigd. De wijziging wordt opgeslagen.");
        button.disabled = false;
        form.requestSubmit(button);
      } else {
        form.requestSubmit();
      }
    } catch (error) {
      if (button) {
        feedback(button, readableError(error, "Bevestiging geannuleerd."), true);
        button.disabled = false;
      }
      setPasskeyActionPending(false);
    }
  }, true);

  // Na een tik op een NFC-sticker of een QR-scan: direct klokken, zonder nog
  // een keer op de knop te drukken. Alleen als er geen vingerafdruk nodig is
  // (de server zet het attribuut dan niet); de knop blijft staan als
  // terugval zonder JavaScript. Een pagina uit de terug-cache wordt niet
  // opnieuw verstuurd: DOMContentLoaded vuurt dan niet.
  document.querySelectorAll("form[data-auto-submit]").forEach(form => {
    const button = form.querySelector("button[type=submit]");
    if (button) {
      button.disabled = true;
      feedback(button, "Bezig…");
    }
    window.setTimeout(() => {
      if (button) button.disabled = false;
      form.requestSubmit(button || undefined);
    }, 150);
  });

  document.addEventListener("click", async event => {
    const copyButton = event.target.closest("[data-copy-link]");
    const shareButton = event.target.closest("[data-share-link]");
    const linkButton = copyButton || shareButton;
    if (linkButton) {
      const surface = linkButton.closest(".auth-card, .card, .state-page, .pairing-page");
      const input = surface?.querySelector(".copy-field input");
      const target = surface?.querySelector(".inline-feedback");
      const link = input?.value || "";
      if (shareButton && navigator.share) {
        try {
          await navigator.share({
            title: `${document.body.dataset.platformName || "Platform"}-toestel koppelen`,
            text: "Open deze tijdelijke link op het toestel dat je wilt koppelen.",
            url: link
          });
          if (target) target.textContent = "De koppellink is gedeeld.";
        } catch (error) {
          if (error.name !== "AbortError" && target) {
            target.textContent = "Delen is niet gelukt. Kopieer de link.";
            target.classList.add("error");
          }
        }
        return;
      }
      try {
        await navigator.clipboard.writeText(link);
        linkButton.textContent = "Gekopieerd";
        if (target) target.textContent = "De link staat op je klembord.";
      } catch (_) {
        input?.select();
        if (target) {
          target.textContent = "Selecteer en kopieer de link hierboven.";
          target.classList.add("error");
        }
      }
      return;
    }
    const confirmButton = event.target.closest("[data-passkey-confirm]");
    const registerButton = event.target.closest("[data-passkey-register]");
    const confirmRegisterButton = event.target.closest("[data-passkey-confirm-register]");
    if (!confirmButton && !registerButton && !confirmRegisterButton) return;
    const button = confirmButton || registerButton || confirmRegisterButton;
    button.disabled = true;
    feedback(button, "Wacht op bevestiging op je toestel…");
    try {
      if (registerButton || confirmRegisterButton) {
        requirePasskeySupport();
        const nameInput = button.dataset.passkeyNameInput
          ? document.querySelector(button.dataset.passkeyNameInput)
          : null;
        const configuredName = nameInput?.value.trim();
        if (nameInput && !configuredName) {
          nameInput.focus();
          throw new Error("Geef dit toestel eerst een herkenbare naam.");
        }
        if (confirmRegisterButton) {
          await authenticate("passkey_management");
          feedback(button, "Bevestigd. Maak nu de passkey op dit toestel…");
        }
        const options = normalizeRegistration(await post("/api/passkeys/registratie/start/"));
        const credential = await navigator.credentials.create({publicKey: options});
        const name = configuredName || window.prompt(
          "Geef dit toestel een herkenbare naam:",
          "Mijn toestel"
        ) || "Mijn toestel";
        await post("/api/passkeys/registratie/voltooien/", {credential: credentialJSON(credential), name});
      } else {
        await authenticate(button.dataset.passkeyPurpose || "privileged");
      }
      feedback(button, "Bevestigd. De pagina wordt bijgewerkt.");
      const successUrl = button.dataset.passkeySuccessUrl;
      window.setTimeout(
        () => successUrl ? window.location.assign(successUrl) : window.location.reload(),
        350
      );
    } catch (error) {
      feedback(button, readableError(error, "Bevestiging geannuleerd."), true);
      button.disabled = false;
    }
  });

  // De tabstrip van het beheeroverzicht scrollt op een telefoon horizontaal.
  // Na een paginalading staat hij weer op nul, waardoor de actieve tab van vier
  // van de zes onderdelen volledig buiten beeld viel: de gebruiker zag dan
  // nergens in welk onderdeel hij zat. Zet hem daarom bij het laden midden in
  // het zicht. Alleen wanneer de strip echt scrollt, zodat de desktopweergave
  // ongemoeid blijft.
  const activeTab = document.querySelector(".tabs a[aria-current=\"page\"], .tabs a[aria-current=\"true\"]");
  if (activeTab) {
    const strip = activeTab.parentElement;
    if (strip && strip.scrollWidth > strip.clientWidth) {
      const stripBox = strip.getBoundingClientRect();
      const tabBox = activeTab.getBoundingClientRect();
      strip.scrollLeft += (tabBox.left - stripBox.left)
        - (stripBox.width - tabBox.width) / 2;
    }
  }

  const toggle = document.querySelector(".nav-toggle");
  const navigation = document.querySelector(".main-nav");
  // Het geopende menu legt zich over de pagina heen. Zonder deze klasse bleef
  // de inhoud erachter meescrollen, waardoor het menu leek los te laten.
  const scrim = document.querySelector("[data-nav-scrim]");
  const setNavigationOpen = open => {
    navigation?.classList.toggle("is-open", open);
    document.documentElement.classList.toggle("nav-is-open", open);
    if (scrim) scrim.hidden = !open;
  };
  // De sluier sluit het menu. Zonder eigen handler zou een klik erop bij
  // sommige browsers helemaal geen element raken.
  scrim?.addEventListener("click", () => closeNavigation({restoreFocus: true}));
  const closeNavigation = ({restoreFocus = false} = {}) => {
    if (!toggle || !navigation?.classList.contains("is-open")) return;
    toggle.setAttribute("aria-expanded", "false");
    setNavigationOpen(false);
    if (restoreFocus) toggle.focus();
  };
  if (toggle) toggle.addEventListener("click", () => {
    const expanded = toggle.getAttribute("aria-expanded") === "true";
    toggle.setAttribute("aria-expanded", String(!expanded));
    setNavigationOpen(!expanded);
  });

  document.addEventListener("pointerdown", event => {
    if (
      navigation?.classList.contains("is-open")
      && !navigation.contains(event.target)
      && !toggle?.contains(event.target)
    ) {
      closeNavigation();
    }
    document.querySelectorAll(
      "details[data-dismiss-on-outside][open]"
    ).forEach(details => {
      if (!details.contains(event.target)) details.open = false;
    });
  });

  document.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    closeNavigation({restoreFocus: true});
    document.querySelectorAll(
      "details[data-dismiss-on-outside][open]"
    ).forEach(details => {
      details.open = false;
      details.querySelector("summary")?.focus();
    });
  });

  document.querySelectorAll("[data-notifications-expand]").forEach(button => {
    button.addEventListener("click", () => {
      button.closest("[data-notification-strip]")?.classList.add("is-expanded");
      button.setAttribute("aria-expanded", "true");
      button.hidden = true;
    });
  });

  document.querySelectorAll("[data-message]").forEach(message => {
    let timer;
    const dismiss = () => {
      if (!message.isConnected || message.classList.contains("is-leaving")) return;
      message.classList.add("is-leaving");
      window.setTimeout(() => message.remove(), 220);
    };
    const startTimer = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(dismiss, Number(message.dataset.timeout || 5000));
    };
    const pauseTimer = () => window.clearTimeout(timer);
    message.querySelector(".message-close")?.addEventListener("click", dismiss);
    message.addEventListener("mouseenter", pauseTimer);
    message.addEventListener("mouseleave", startTimer);
    message.addEventListener("focusin", pauseTimer);
    message.addEventListener("focusout", startTimer);
    startTimer();
  });

  // Dezelfde notatie als TimeEntry.duration_label op de server, zodat de
  // lopende teller niet in ruwe minuten staat terwijl de totalen eronder in
  // uren en minuten staan.
  const durationLabel = totalMinutes => {
    const hours = Math.floor(totalMinutes / 60);
    const minutes = totalMinutes % 60;
    if (!hours) return `${minutes} min`;
    if (!minutes) return `${hours} u`;
    return `${hours} u ${String(minutes).padStart(2, "0")} min`;
  };
  const updateLiveDurations = () => {
    document.querySelectorAll(".live-duration").forEach(node => {
      const start = new Date(node.dataset.start);
      const label = durationLabel(
        Math.max(0, Math.floor((Date.now() - start) / 60000))
      );
      if (!node.classList.contains("hero-number")) {
        node.textContent = label;
        return;
      }
      // Grote cijfers in de displayletter, eenheden ("u", "min") in gewone
      // letters, zoals de {{ |eenheid }}-filter op de server.
      node.replaceChildren();
      label.split(" ").forEach((part, index) => {
        if (index) node.append(" ");
        if (/^\d/.test(part)) {
          node.append(part);
        } else {
          const unit = document.createElement("span");
          unit.className = "unit";
          unit.textContent = part;
          node.append(unit);
        }
      });
    });
  };
  updateLiveDurations();
  window.setInterval(updateLiveDurations, 30000);

  const initProgressiveLists = (scope = document) => {
    const lists = [];
    if (scope.matches?.("[data-progressive-list]")) lists.push(scope);
    scope.querySelectorAll?.("[data-progressive-list]").forEach(list => lists.push(list));
    lists.forEach(list => {
      if (list.dataset.progressiveReady === "true") return;
      list.dataset.progressiveReady = "true";
      const items = Array.from(list.querySelectorAll(":scope > [data-progressive-item]"));
      const initial = Math.max(1, Number(list.dataset.initialItems || 10));
      const step = Math.max(1, Number(list.dataset.step || 10));
      if (items.length <= initial) return;
      const storageKey = `feestbouwers:list:${list.dataset.listKey || location.pathname}`;
      let visible = Math.max(initial, Number(sessionStorage.getItem(storageKey) || 0));
      const controls = document.createElement("div");
      controls.className = "list-more";
      controls.dataset.progressiveControls = "true";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button text";
      controls.append(button);
      const anchor = list.tagName === "TBODY" ? list.closest(".table") : list;
      anchor.insertAdjacentElement("afterend", controls);
      const render = () => {
        items.forEach((item, index) => item.hidden = index >= visible);
        const remaining = Math.max(0, items.length - visible);
        button.textContent = remaining
          ? `Meer tonen (${remaining} resterend)`
          : "Alles wordt getoond";
        controls.hidden = remaining === 0;
      };
      button.addEventListener("click", () => {
        visible = Math.min(items.length, visible + step);
        sessionStorage.setItem(storageKey, String(visible));
        render();
      });
      // Zoeken of filteren (ui.js) toont alle treffers; daarna weer per tien.
      list.progressiveRender = render;
      list.progressiveControls = controls;
      render();
    });
  };
  initProgressiveLists();

  // Een tabel die toch zijwaarts scrolt, moet met het toetsenbord te bereiken
  // zijn en een naam hebben (axe: scrollable-region-focusable, UI-FB-03).
  // Alleen zolang hij echt scrolt: anders is het een loze tabstop.
  const markScrollableTables = () => {
    document.querySelectorAll(".table").forEach(wrap => {
      const scrolls = wrap.scrollWidth > wrap.clientWidth + 1;
      if (scrolls && !wrap.hasAttribute("tabindex")) {
        const heading = wrap.closest("section, article")?.querySelector("h2, h3");
        wrap.tabIndex = 0;
        wrap.setAttribute("role", "region");
        wrap.setAttribute("aria-label", `${heading?.textContent.trim() || "Tabel"} (scrolt zijwaarts)`);
      } else if (!scrolls && wrap.getAttribute("role") === "region") {
        wrap.removeAttribute("tabindex");
        wrap.removeAttribute("role");
        wrap.removeAttribute("aria-label");
      }
    });
  };
  markScrollableTables();
  window.addEventListener("resize", markScrollableTables, {passive: true});

  document.querySelectorAll("[data-live-url][id]").forEach(initialRegion => {
    const regionId = initialRegion.id;
    let refreshing = false;
    // De vorige serverrespons, om onveranderde verversingen over te slaan.
    // Vergelijken met de innerHTML van de staande regio kon niet: die is na
    // initProgressiveLists aangevuld met hidden-attributen en een
    // "Meer tonen"-knop die in het verse fragment ontbreken, waardoor elke
    // lijst van meer dan tien rijen zichzelf om de vijf seconden verving.
    let lastResponseHtml = null;
    const refresh = async () => {
      const region = document.getElementById(regionId);
      if (
        refreshing ||
        !region ||
        document.hidden ||
        passkeyActionIsPending() ||
        region.contains(document.activeElement) ||
        region.querySelector("details[open], .htmx-request")
      ) return;
      refreshing = true;
      try {
        const response = await fetch(region.dataset.liveUrl, {
          credentials: "same-origin",
          cache: "no-store",
          headers: {"X-Live-Region": "true"}
        });
        if (!response.ok) return;
        const html = await response.text();
        if (html === lastResponseHtml) return;
        const documentFragment = new DOMParser().parseFromString(html, "text/html");
        const updated = documentFragment.getElementById(regionId);
        if (
          !updated ||
          !document.body.contains(region) ||
          passkeyActionIsPending()
        ) return;
        lastResponseHtml = html;
        region.replaceWith(updated);
        if (window.htmx) window.htmx.process(updated);
        updateLiveDurations();
        initProgressiveLists(updated);
        markScrollableTables();
      } catch (_) {
        // Een tijdelijke netwerkfout mag het scherm niet onderbreken.
      } finally {
        refreshing = false;
      }
    };
    // Standaard elke vijf seconden; een scherm dat minder haast heeft (het
    // eigen saldo) zegt dat met data-live-interval. Wie terugkomt naar het
    // tabblad ziet meteen de stand van nu.
    const interval = Math.max(2000, Number(initialRegion.dataset.liveInterval) || 5000);
    window.setInterval(refresh, interval);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
    // Na een actie in de lijst (goedkeuren) meteen verversen, niet pas na vijf seconden.
    document.body.addEventListener("uren-gewijzigd", () => window.setTimeout(refresh, 100));
  });

  // Afvinken ververst alleen de eigen regel (hx-select haalt die uit de
  // pagina waar de server naar terugstuurt). Komt er een andere pagina terug,
  // zoals het inlogscherm na een verlopen sessie, ga daar dan gewoon heen:
  // anders verdween de regel terwijl er niets bewaard was.
  // Een melding onderin, voor wat geen eigen plek op de pagina heeft.
  const snack = (text, error = false) => {
    let host = document.querySelector(".snackbars");
    if (!host) {
      host = document.createElement("div");
      host.className = "snackbars";
      host.setAttribute("aria-live", "polite");
      document.body.append(host);
    }
    host.querySelectorAll("[data-feedback-snackbar]").forEach(node => node.remove());
    const bar = document.createElement("div");
    bar.className = `snackbar${error ? " error" : ""}`;
    bar.dataset.feedbackSnackbar = "true";
    bar.setAttribute("role", error ? "alert" : "status");
    const span = document.createElement("span");
    span.textContent = text;
    bar.append(span);
    host.append(bar);
    window.setTimeout(() => bar.remove(), error ? 10000 : 5000);
  };
  let rowFocus = null;
  document.body.addEventListener("htmx:beforeSwap", event => {
    const form = event.detail.requestConfig?.elt?.closest?.("form[hx-select]");
    if (!form) return;
    // Een fout (403, 404, 500) is geen omleiding: die meldt htmx:responseError.
    const xhr = event.detail.xhr;
    if (event.detail.isError || !xhr || xhr.status >= 300) return;
    const landed = xhr.responseURL;
    const there = landed ? new URL(landed, window.location.href) : null;
    if (there && (there.origin !== window.location.origin || there.pathname !== window.location.pathname)) {
      event.detail.shouldSwap = false;
      window.location.assign(landed);
      return;
    }
    // De melding van de server ("Klaar: ...") staat in de pagina die terugkomt;
    // alleen de regel wordt vervangen, dus tonen we hem zelf.
    const told = new DOMParser().parseFromString(event.detail.xhr.responseText || "", "text/html")
      .querySelector(".snackbars [data-message]");
    if (told) snack(told.querySelector("span")?.textContent.trim() || "", told.classList.contains("error"));
    // Na het verversen staat de focus weer op dezelfde knop van die regel.
    const row = form.closest("li[id]");
    const buttons = row ? [...row.querySelectorAll("button")] : [];
    rowFocus = row ? {id: row.id, index: buttons.indexOf(document.activeElement)} : null;
  });
  document.body.addEventListener("htmx:afterSettle", () => {
    if (!rowFocus) return;
    const {id, index} = rowFocus;
    rowFocus = null;
    if (index < 0) return;
    // Is de regel uit de lijst verdwenen (een taak die klaar is), dan gaat de
    // focus naar de lijst erboven in plaats van nergens heen.
    const row = document.getElementById(id);
    if (row) row.querySelectorAll("button")[index]?.focus({preventScroll: true});
    else {
      const main = document.getElementById("inhoud");
      main?.setAttribute("tabindex", "-1");
      main?.focus({preventScroll: true});
    }
  });

  // Geen netwerk of te traag: zonder melding leek een tik gelukt terwijl er
  // niets bewaard was.
  ["htmx:sendError", "htmx:timeout"].forEach(name => document.body.addEventListener(name, event => {
    const form = event.detail.elt?.closest?.("form");
    const target = form?.querySelector(".inline-feedback")
      || event.detail.elt?.closest?.("li, tr, .task-card, .form-card, section")?.querySelector(".inline-feedback");
    const text = "Geen verbinding: niet bewaard. Probeer het opnieuw.";
    if (!target) { snack(text, true); return; }
    target.textContent = text;
    target.classList.add("error");
  }));

  document.body.addEventListener("htmx:responseError", event => {
    const form = event.detail.elt?.closest?.("form");
    // De plek voor de melding staat vaak naast het formulier in dezelfde
    // regel, niet erin; zonder die tweede blik bleef een fout onzichtbaar.
    const target = form?.querySelector(".inline-feedback")
      || event.detail.elt?.closest?.("li, tr, .task-card, .form-card, section")?.querySelector(".inline-feedback");
    const xhr = event.detail.xhr;
    // Een hele foutpagina is geen melding.
    const text = xhr.responseText && !xhr.responseText.trimStart().startsWith("<") && xhr.responseText.length < 300
      ? xhr.responseText
      : "Opslaan is niet gelukt. Probeer het opnieuw.";
    if (!target) { window.alert(text); return; }
    target.textContent = text;
    target.classList.add("error");
  });

  document.querySelector("[data-notifications-read]")?.addEventListener("click", async event => {
    const strip = event.target.closest("[data-notification-strip]");
    try {
      await fetch("/api/meldingen/gelezen/", {
        method: "POST",
        credentials: "same-origin",
        headers: {"X-CSRFToken": csrf()}
      });
      strip?.remove();
    } catch (_) {
      // Blijft staan; bij de volgende paginalading probeert hij het opnieuw.
    }
  });

  // Web push. De server stuurt berichten zonder inhoud; de service worker
  // haalt de tekst daarna zelf op. Zonder toestemming blijven meldingen
  // gewoon in de app zichtbaar.
  // "Niet nu" onthoudt het toestel zelf; de server weet er niets van.
  const LATER = "koz-push-hint-uit";
  const later = () => { try { return localStorage.getItem(LATER) === "1"; } catch (_) { return false; } };
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-push-later]");
    if (!button) return;
    try { localStorage.setItem(LATER, "1"); } catch (_) { /* dan alleen voor nu */ }
    button.closest("[data-push-section]")?.setAttribute("hidden", "hidden");
  });

  const initPush = async registration => {
    const toggle = document.querySelector("[data-push-toggle]");
    if (!toggle) return;
    const section = toggle.closest("[data-push-section]");
    const unavailable = section?.querySelector("[data-push-unavailable]");
    const extra = section?.querySelector("[data-push-extra]");
    // De sectie zelf blijft altijd staan: meldingen in de app werken ook
    // zonder push, en dit is de enige plek waar dat wordt uitgelegd.
    const explainUnsupported = text => {
      if (unavailable) unavailable.textContent = text;
    };
    // Op een scherm als Shots staat alleen een geheugensteun: die verschijnt
    // pas als aanzetten hier ook echt iets oplevert.
    const hint = Boolean(section?.hasAttribute("data-push-hint"));
    if (!("PushManager" in window) || !("Notification" in window)) {
      if (hint) {
        const standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
        const apple = /iPhone|iPad|iPod/.test(navigator.userAgent)
          || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
        if (apple && !standalone && !later()) {
          explainUnsupported(
            "Op een iPhone of iPad krijg je meldingen als je de app eerst op je beginscherm zet: tik op Deel en kies Zet op beginscherm."
          );
          section.removeAttribute("hidden");
        }
        return;
      }
      explainUnsupported(
        "Deze browser kan geen meldingen buiten de app tonen. In de app zelf zie je ze wel."
      );
      return;
    }
    let key;
    try {
      const response = await fetch("/api/push/sleutel/", {credentials: "same-origin"});
      key = await response.json();
    } catch (_) {
      return;
    }
    if (!key.available) return;
    unavailable?.setAttribute("hidden", "hidden");
    extra?.removeAttribute("hidden");
    toggle.removeAttribute("hidden");

    const feedbackTarget = toggle.closest("[data-push-section]")?.querySelector(".inline-feedback");
    const say = text => { if (feedbackTarget) feedbackTarget.textContent = text; };
    const existing = await registration.pushManager.getSubscription();
    const render = subscribed => {
      toggle.textContent = subscribed ? "Meldingen uitzetten" : "Meldingen aanzetten";
      toggle.dataset.subscribed = subscribed ? "true" : "false";
    };
    render(Boolean(existing));
    // Wie meldingen eerder blokkeerde of "Niet nu" koos, vragen we het niet steeds opnieuw.
    if (hint && !existing && Notification.permission !== "denied" && !later()) section.removeAttribute("hidden");

    toggle.addEventListener("click", async () => {
      toggle.disabled = true;
      try {
        const current = await registration.pushManager.getSubscription();
        if (current) {
          await fetch("/api/push/afmelden/", {
            method: "POST",
            credentials: "same-origin",
            headers: {"X-CSRFToken": csrf(), "Content-Type": "application/json"},
            body: JSON.stringify({endpoint: current.endpoint})
          });
          await current.unsubscribe();
          render(false);
          say("Je krijgt geen meldingen meer op dit toestel.");
          return;
        }
        const permission = await Notification.requestPermission();
        if (permission === "default") {
          say("Je hebt nog niets gekozen. Tik nog een keer en kies Toestaan.");
          return;
        }
        if (permission !== "granted") {
          say("Meldingen zijn geblokkeerd. Sta ze toe in je browserinstellingen.");
          return;
        }
        const subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: fromB64(key.public_key)
        });
        await post("/api/push/aanmelden/", {endpoint: subscription.endpoint});
        render(true);
        say("Dit toestel krijgt voortaan meldingen.");
      } catch (error) {
        say(readableError(error, "Aanmelden voor meldingen is niet gelukt."));
      } finally {
        toggle.disabled = false;
      }
    });
  };

  // In de app uit de App Store of Play Store (Capacitor, docs/APPS.md): meldingen
  // via Firebase. De knop is dezelfde; het toestel meldt zich aan met
  // "fcm:<token>" en de app toont de tekst zelf.
  const capacitor = window.Capacitor;
  const nativeMessaging = () => (capacitor && typeof capacitor.isNativePlatform === "function"
    && capacitor.isNativePlatform() && capacitor.Plugins ? capacitor.Plugins.FirebaseMessaging : null);
  const NATIVE_TOKEN = "koz-fcm-token";
  const initNativePush = async () => {
    const messaging = nativeMessaging();
    const toggle = document.querySelector("[data-push-toggle]");
    // Android wil een kanaal voor meldingen (AndroidManifest: "koz").
    if (capacitor.getPlatform() === "android") messaging.createChannel({id: "koz", name: "Meldingen", importance: 4}).catch(() => {});
    messaging.addListener("notificationActionPerformed", event => {
      const url = event && event.notification && event.notification.data && event.notification.data.url;
      if (typeof url === "string" && url.startsWith("/")) window.location.assign(url);
    });
    if (!toggle) return;
    const section = toggle.closest("[data-push-section]");
    section?.querySelector("[data-push-unavailable]")?.setAttribute("hidden", "hidden");
    section?.querySelector("[data-push-extra]")?.removeAttribute("hidden");
    toggle.removeAttribute("hidden");
    const feedbackTarget = section?.querySelector(".inline-feedback");
    const say = text => { if (feedbackTarget) feedbackTarget.textContent = text; };
    const saved = () => { try { return localStorage.getItem(NATIVE_TOKEN) || ""; } catch (_) { return ""; } };
    const render = on => {
      toggle.textContent = on ? "Meldingen uitzetten" : "Meldingen aanzetten";
      toggle.dataset.subscribed = on ? "true" : "false";
    };
    const granted = (await messaging.checkPermissions()).receive === "granted";
    render(granted && Boolean(saved()));
    const send = (path, token) => fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: {"X-CSRFToken": csrf(), "Content-Type": "application/json"},
      body: JSON.stringify({endpoint: `fcm:${token}`})
    });
    // Een token kan vernieuwd worden; bij het openen opnieuw melden.
    if (granted && saved()) {
      messaging.getToken().then(({token}) => {
        if (token && token !== saved()) {
          send("/api/push/aanmelden/", token);
          try { localStorage.setItem(NATIVE_TOKEN, token); } catch (_) { /* niet erg */ }
        }
      }).catch(() => {});
    }
    toggle.addEventListener("click", async () => {
      toggle.disabled = true;
      try {
        if (toggle.dataset.subscribed === "true") {
          if (saved()) await send("/api/push/afmelden/", saved());
          await messaging.deleteToken().catch(() => {});
          try { localStorage.removeItem(NATIVE_TOKEN); } catch (_) { /* niet erg */ }
          render(false);
          say("Je krijgt geen meldingen meer op dit toestel.");
          return;
        }
        if ((await messaging.requestPermissions()).receive !== "granted") {
          say("Meldingen zijn geblokkeerd. Sta ze toe in de instellingen van je telefoon.");
          return;
        }
        const {token} = await messaging.getToken();
        const response = await send("/api/push/aanmelden/", token);
        if (!response.ok) throw new Error(`push ${response.status}`);
        try { localStorage.setItem(NATIVE_TOKEN, token); } catch (_) { /* niet erg */ }
        render(true);
        say("Dit toestel krijgt voortaan meldingen.");
      } catch (error) {
        say(readableError(error, "Aanmelden voor meldingen is niet gelukt."));
      } finally {
        toggle.disabled = false;
      }
    });
  };

  if (nativeMessaging()) {
    initNativePush();
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/service-worker.js").catch(() => {});
  } else if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/service-worker.js").then(initPush).catch(() => {});
  }
})();

// Afdrukknoppen (poster, dienstoverzicht): de CSP staat geen inline onclick toe.
document.addEventListener("click", event => {
  if (event.target.closest("[data-print]")) window.print();
});

// Onderbalk altijd in beeld. In de geïnstalleerde app op een iPhone kan het
// scherm na het inloggen op het andere adres hoger zijn dan wat je ziet
// (de ruimte van het toetsenbord blijft hangen): de onderbalk en de laatste
// regels vallen dan onder de rand. Het zichtbare deel (visualViewport) klopt
// wel; het verschil gaat als --vv-gap naar de opmaak (app.css), die alles aan
// de onderrand omhoog zet. Alleen in de geïnstalleerde app: een gewone browser
// heeft balken die in- en uitschuiven en daar hoort een verschil bij.
(() => {
  const view = window.visualViewport;
  const installed = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  if (!view || !installed) return;
  const root = document.documentElement;
  const TEXT = /^(text|search|email|number|tel|url|password|date|time|datetime-local|month|week)$/;
  let current = 0;
  let queued = false;
  const typing = () => {
    const el = document.activeElement;
    if (!el) return false;
    if (el.isContentEditable || el.tagName === "TEXTAREA") return true;
    return el.tagName === "INPUT" && TEXT.test(el.type);
  };
  const measure = () => {
    queued = false;
    // Tijdens typen (toetsenbord) of inzoomen hoort het verschil erbij: laat
    // staan wat er stond.
    if (typing() || Math.abs(view.scale - 1) >= 0.01) return;
    let gap = Math.round(window.innerHeight - view.height - view.offsetTop);
    if (gap < 8) gap = 0;
    if (gap === current) return;
    current = gap;
    // Via het CSSOM, dus toegestaan onder style-src 'self'.
    if (gap) root.style.setProperty("--vv-gap", `${gap}px`);
    else root.style.removeProperty("--vv-gap");
  };
  const soon = () => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(measure);
  };
  const later = () => setTimeout(soon, 300);
  view.addEventListener("resize", soon);
  window.addEventListener("resize", soon);
  window.addEventListener("pageshow", soon);
  window.addEventListener("orientationchange", later);
  document.addEventListener("focusout", later);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) soon(); });
  soon();
})();

// Inloggen: het toetsenbord dicht voordat de pagina wisselt, zodat een iPhone
// de ruimte ervan niet meeneemt naar het volgende scherm.
document.addEventListener("submit", event => {
  const el = document.activeElement;
  if (event.target.closest(".auth-card") && el && typeof el.blur === "function") el.blur();
});
