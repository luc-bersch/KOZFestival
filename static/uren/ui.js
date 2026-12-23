// Interface-gedrag van het ontwerpsysteem (docs/UI.md): dialogen en sheets,
// bevestigingen, de bovenbalk en kleine hulpmiddelen. Alles werkt ook zonder
// dit script: een dialooglink opent dan een gewone pagina, een sheet is een
// <details> die openklapt en een bevestiging valt terug op window.confirm.
(() => {
  "use strict";

  const csrf = () => document.cookie.split("; ").find(row => row.startsWith("csrftoken="))?.split("=")[1] || "";

  // ---- Bevestigen -------------------------------------------------------
  // Een eigen dialoog in plaats van window.confirm: dezelfde vorm als de rest
  // van de app, een duidelijke knoptekst en een rode knop bij iets dat niet
  // terug te draaien is.
  let confirmDialog;
  const buildConfirm = () => {
    confirmDialog = document.createElement("dialog");
    confirmDialog.className = "app-dialog confirm";
    confirmDialog.setAttribute("aria-labelledby", "confirm-title");
    confirmDialog.innerHTML = `
      <div class="dialog-surface">
        <div class="sheet-handle" aria-hidden="true"></div>
        <header class="dialog-head"><h2 id="confirm-title"></h2></header>
        <div class="dialog-body">
          <p data-confirm-text></p>
          <div class="form-actions">
            <button type="button" class="button text" value="cancel">Annuleren</button>
            <button type="button" class="button filled" value="ok"></button>
          </div>
        </div>
      </div>`;
    document.body.append(confirmDialog);
    return confirmDialog;
  };
  const fbConfirm = (message, options = {}) => new Promise(resolve => {
    const dialog = confirmDialog || buildConfirm();
    const [title, ...rest] = String(message).split("\n");
    dialog.querySelector("h2").textContent = title;
    const body = dialog.querySelector("[data-confirm-text]");
    body.textContent = rest.join("\n").trim();
    body.hidden = !body.textContent;
    dialog.querySelector('[value="cancel"]').textContent = options.confirmCancel || "Annuleren";
    const ok = dialog.querySelector('[value="ok"]');
    ok.textContent = options.confirmLabel || "Doorgaan";
    ok.classList.toggle("danger", options.confirmDanger !== "false");
    const finish = value => {
      dialog.close();
      resolve(value);
    };
    dialog.onclick = event => {
      const button = event.target.closest("button[value]");
      if (button) finish(button.value === "ok");
      else if (event.target === dialog) finish(false);
    };
    dialog.oncancel = event => { event.preventDefault(); finish(false); };
    dialog.showModal();
    dialog.querySelector('[value="cancel"]').focus();
  });
  window.fbConfirm = fbConfirm;

  // ---- Melding onderin --------------------------------------------------
  const fbSnackbar = (text, {error = false} = {}) => {
    let host = document.querySelector(".snackbars");
    if (!host) {
      host = document.createElement("div");
      host.className = "snackbars";
      host.setAttribute("aria-live", "polite");
      document.body.append(host);
    }
    const bar = document.createElement("div");
    bar.className = `snackbar${error ? " error" : ""}`;
    bar.setAttribute("role", error ? "alert" : "status");
    const span = document.createElement("span");
    span.textContent = text;
    bar.append(span);
    host.append(bar);
    window.setTimeout(() => {
      bar.classList.add("is-leaving");
      window.setTimeout(() => bar.remove(), 220);
    }, error ? 10000 : 5000);
  };
  window.fbSnackbar = fbSnackbar;
  // Een htmx-actie kan een melding meesturen: HX-Trigger {"melding": "..."}.
  document.addEventListener("melding", event => {
    if (event.detail?.value) fbSnackbar(event.detail.value);
  });

  // Formulieren met data-confirm zonder passkey (die met passkey regelt app.js).
  document.addEventListener("submit", async event => {
    const form = event.target;
    if (!form.matches?.("form[data-confirm]:not([data-requires-passkey])")) return;
    if (form.dataset.confirmed === "true") return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const submitter = event.submitter;
    if (await fbConfirm(form.dataset.confirm, form.dataset)) {
      form.dataset.confirmed = "true";
      form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
      window.setTimeout(() => { delete form.dataset.confirmed; }, 0);
    }
  }, true);

  document.addEventListener("htmx:confirm", event => {
    if (!event.detail.question) return;
    event.preventDefault();
    const element = event.detail.elt;
    fbConfirm(event.detail.question, element?.dataset || {}).then(ok => {
      if (ok) event.detail.issueRequest(true);
    });
  });

  // ---- Dialogen ---------------------------------------------------------
  // Een link met data-dialog laadt de pagina en toont alleen de inhoud van
  // <main> in de gedeelde dialoog. Opslaan gaat via fetch met de kop
  // X-Dialog; de server antwoordt bij een redirect met 204 en X-Location
  // (uren.middleware.DialogRedirectMiddleware), zodat de melding pas op de
  // volgende pagina wordt getoond.
  const dialog = document.getElementById("app-dialog");
  const dialogBody = dialog?.querySelector(".dialog-body");
  const dialogTitle = dialog?.querySelector("#app-dialog-title");
  let opener = null;

  const fillDialog = (html, fallbackTitle) => {
    const doc = new DOMParser().parseFromString(html, "text/html");
    const content = doc.querySelector("[data-dialog-content]") || doc.querySelector("main");
    if (!content) return false;
    const title = doc.querySelector("[data-dialog-title]")?.textContent.trim()
      || doc.querySelector(".top-bar-title")?.textContent.trim()
      || fallbackTitle || "";
    dialogTitle.textContent = title;
    dialogBody.replaceChildren(...Array.from(content.childNodes).map(node => document.importNode(node, true)));
    dialogBody.querySelectorAll(".page-only").forEach(node => node.remove());
    if (window.htmx) window.htmx.process(dialogBody);
    return true;
  };

  const openDialog = async (url, fallbackTitle, trigger) => {
    opener = trigger || document.activeElement;
    try {
      const response = await fetch(url, {credentials: "same-origin", headers: {"X-Dialog": "1"}});
      if (!response.ok || !fillDialog(await response.text(), fallbackTitle)) {
        window.location.assign(url);
        return;
      }
    } catch (_) {
      window.location.assign(url);
      return;
    }
    dialog.dataset.url = url;
    dialog.showModal();
    const field = dialogBody.querySelector("input:not([type=hidden]):not([disabled]), select, textarea");
    if (field && window.matchMedia("(min-width: 640px)").matches) field.focus();
    else dialog.querySelector("[data-dialog-close]")?.focus();
  };

  document.addEventListener("click", event => {
    const link = event.target.closest("a[data-dialog]");
    if (!link || !dialog || event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
    event.preventDefault();
    link.closest("details[open]")?.removeAttribute("open");
    openDialog(link.href, link.dataset.dialogTitle || link.textContent.trim(), link);
  });

  const closeDialog = () => {
    dialog.close();
    dialogBody.replaceChildren();
    opener?.focus?.();
  };
  dialog?.addEventListener("click", event => {
    if (event.target.closest("[data-dialog-close]") || event.target === dialog) {
      event.preventDefault();
      closeDialog();
    }
  });
  dialog?.addEventListener("cancel", event => { event.preventDefault(); closeDialog(); });

  dialog?.addEventListener("submit", async event => {
    const form = event.target;
    if (event.defaultPrevented || form.method.toLowerCase() !== "post" || form.hasAttribute("data-no-dialog")) return;
    event.preventDefault();
    const submitter = event.submitter;
    // Eerst de gegevens verzamelen, dan pas de knop uitzetten: de naam en
    // waarde van een uitgeschakelde knop gaan niet mee.
    let body;
    try {
      body = new FormData(form, submitter || undefined);
    } catch (_) {
      body = new FormData(form);
    }
    if (submitter) submitter.disabled = true;
    try {
      // form.action geeft bij een formulier zonder action-attribuut de URL
      // van de pagina eronder (de lijst); dan hoort het naar de bewerkpagina.
      const response = await fetch(form.getAttribute("action") || dialog.dataset.url, {
        method: "POST", body, credentials: "same-origin",
        headers: {"X-Dialog": "1", "X-CSRFToken": csrf()}
      });
      const location = response.headers.get("X-Location");
      // Terug naar dezelfde pagina met alleen een ander anker laadt niets
      // opnieuw: dan bleef de oude tekst staan. Daarom dan echt verversen.
      const go = url => {
        const target = new URL(url, window.location.href);
        if (target.origin === window.location.origin && target.pathname === window.location.pathname
            && target.search === window.location.search) {
          if (target.hash) window.history.replaceState(null, "", target.hash);
          window.location.reload();
        } else {
          window.location.assign(target.href);
        }
      };
      if (location) { go(location); return; }
      if (response.redirected) { go(response.url); return; }
      if (response.headers.get("Content-Type")?.includes("text/html")) {
        fillDialog(await response.text(), dialogTitle.textContent);
        dialogBody.querySelector(".errorlist, [aria-invalid=true]")?.scrollIntoView({block: "center"});
        return;
      }
      window.location.reload();
    } catch (_) {
      form.setAttribute("data-no-dialog", "");
      form.requestSubmit(submitter || undefined);
    } finally {
      if (submitter) submitter.disabled = false;
    }
  });

  // ---- Sheets (details.sheet) ------------------------------------------
  const closeSheet = sheet => {
    sheet.open = false;
    sheet.querySelector("summary")?.focus();
  };
  document.addEventListener("toggle", event => {
    const sheet = event.target;
    if (!sheet.matches?.("details.sheet") || !sheet.open) return;
    const field = sheet.querySelector(".sheet-panel input:not([type=hidden]):not([disabled]), .sheet-panel select, .sheet-panel textarea");
    if (field && window.matchMedia("(min-width: 640px)").matches) field.focus();
    else sheet.querySelector("[data-sheet-close]")?.focus();
  }, true);
  document.addEventListener("click", event => {
    const close = event.target.closest("[data-sheet-close]");
    if (close) { closeSheet(close.closest("details.sheet")); return; }
    const sheet = event.target.matches?.("details.sheet[open]") ? event.target : null;
    if (sheet) { event.preventDefault(); closeSheet(sheet); }
  });
  document.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    document.querySelectorAll("details.sheet[open]").forEach(closeSheet);
  });

  // Een link naar #id van een sheet opent die sheet.
  // Een # met een los %-teken is geen geldige codering; dat is dan gewoon
  // geen id, en mag de rest van het script niet stoppen.
  const hashId = hash => {
    try { return decodeURIComponent(hash.slice(1)); } catch (_) { return ""; }
  };
  const openFromHash = () => {
    const id = hashId(location.hash);
    const target = id ? document.getElementById(id) : null;
    if (target && target.matches("details")) target.open = true;
  };
  openFromHash();
  window.addEventListener("hashchange", openFromHash);
  document.addEventListener("click", event => {
    const link = event.target.closest('a[href^="#"]');
    const target = link && document.getElementById(hashId(link.hash));
    if (target?.matches("details.sheet")) {
      event.preventDefault();
      link.closest("details[open]")?.removeAttribute("open");
      target.open = true;
    }
  });

  // ---- Doorlopende tabs en chips: vervaagde rand zolang er meer is -----
  const markScrollable = () => {
    document.querySelectorAll(".tabs, .chips").forEach(strip => {
      const scrolls = strip.scrollWidth > strip.clientWidth + 1;
      strip.classList.toggle("is-scrollable", scrolls);
      strip.classList.toggle("at-end", scrolls && strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 2);
    });
  };
  markScrollable();
  // Het tabblad waar je bent staat in beeld, ook als de rij breder is dan het scherm.
  document.querySelectorAll(".tabs.is-scrollable, .chips.is-scrollable").forEach(strip => {
    const current = strip.querySelector("[aria-current]");
    if (current) strip.scrollLeft = Math.max(0, current.offsetLeft - (strip.clientWidth - current.offsetWidth) / 2);
  });
  markScrollable();
  window.addEventListener("resize", markScrollable, {passive: true});
  document.addEventListener("scroll", event => {
    if (event.target.matches?.(".tabs, .chips")) markScrollable();
  }, true);

  // ---- Een melding of fout in een formulier in beeld brengen ------------
  // Bijvoorbeeld de bevestiging bij meer dan twaalf uur: die viel op een
  // telefoon onder de menubalk.
  const alertInForm = document.querySelector("main form [role=alert], main form .has-error");
  if (alertInForm && !alertInForm.closest("details:not([open]), dialog")) {
    alertInForm.scrollIntoView({block: "center"});
  }

  // ---- Bovenbalk ---------------------------------------------------------
  const topBar = document.querySelector(".top-bar");
  if (topBar) {
    const sync = () => topBar.classList.toggle("is-scrolled", window.scrollY > 4);
    window.addEventListener("scroll", sync, {passive: true});
    sync();
  }

  // ---- Filters die direct toepassen -------------------------------------
  // Een keuzelijst met data-autosubmit verstuurt zijn formulier bij wijzigen;
  // de knop "Tonen" blijft alleen zichtbaar zonder JavaScript.
  document.addEventListener("change", event => {
    const field = event.target.closest("[data-autosubmit]");
    if (field?.form) field.form.requestSubmit();
  });
  document.querySelectorAll("[data-autosubmit]").forEach(field => {
    field.form?.querySelectorAll("[data-autosubmit-fallback]").forEach(button => { button.hidden = true; });
  });
  // Zoeken zonder knop: na een korte pauze.
  document.querySelectorAll("input[data-live-search]").forEach(input => {
    let timer;
    input.form?.querySelectorAll("[data-autosubmit-fallback]").forEach(button => { button.hidden = true; });
    input.addEventListener("input", () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => input.form.requestSubmit(), 350);
    });
  });

  // ---- Zoeken en filteren in een lijst (zonder herladen) ---------------
  // <input data-filter-input="x">, <button data-filter-chip="x" data-filter-value="tag">
  // en <ul data-filter-list="x"> met per rij data-filter-text en data-filter-tags.
  const applyFilter = name => {
    const list = document.querySelector(`[data-filter-list="${name}"]`);
    if (!list) return;
    const query = (document.querySelector(`[data-filter-input="${name}"]`)?.value || "").trim().toLowerCase();
    const tag = document.querySelector(`[data-filter-chip="${name}"][aria-pressed="true"]`)?.dataset.filterValue || "";
    let shown = 0;
    if (!query && !tag && list.progressiveRender) {
      list.hidden = false;
      list.progressiveRender();
      const empty = document.querySelector(`[data-filter-empty="${name}"]`);
      if (empty) empty.hidden = true;
      return;
    }
    if (list.progressiveControls) list.progressiveControls.hidden = true;
    list.querySelectorAll(":scope > [data-filter-text]").forEach(item => {
      const match = (!query || item.dataset.filterText.includes(query))
        && (!tag || (item.dataset.filterTags || "").split(" ").includes(tag));
      item.hidden = !match;
      if (match) shown += 1;
    });
    const empty = document.querySelector(`[data-filter-empty="${name}"]`);
    if (empty) empty.hidden = shown > 0;
    list.hidden = shown === 0;
  };
  document.addEventListener("input", event => {
    const name = event.target.dataset?.filterInput;
    if (name) applyFilter(name);
  });
  document.addEventListener("click", event => {
    const chip = event.target.closest("[data-filter-chip]");
    if (!chip) return;
    document.querySelectorAll(`[data-filter-chip="${chip.dataset.filterChip}"]`).forEach(other => {
      other.setAttribute("aria-pressed", String(other === chip));
    });
    applyFilter(chip.dataset.filterChip);
  });

  // ---- Uitleg per telefoon ----------------------------------------------
  // Alleen de uitleg voor het eigen toestel; onbekend toestel: allebei.
  const ua = navigator.userAgent;
  const platform = /iPhone|iPad|iPod/.test(ua) ? "ios" : /Android/.test(ua) ? "android" : "";
  if (platform) {
    document.querySelectorAll("[data-platform-only]").forEach(node => {
      node.hidden = node.dataset.platformOnly !== platform;
    });
  }

  // ---- Menu's ------------------------------------------------------------
  // Een menu-item dat iets op dezelfde pagina opent, sluit het menu.
  document.addEventListener("click", event => {
    const item = event.target.closest(".menu-panel .menu-item");
    if (item && !item.closest("form")) item.closest("details")?.removeAttribute("open");
  });
})();
