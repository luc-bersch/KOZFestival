/* Een formulier dat lang duurt (de AI-dienst leest een rider of zoekt een
   bedrijf op): zeg dat het bezig is en voorkom een tweede klik. Zonder
   JavaScript werkt het formulier gewoon; je ziet dan alleen de browser laden. */
(function () {
  "use strict";
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form.matches || !form.matches("form[data-busy-text]")) {
      return;
    }
    if (form.dataset.busy === "1") {
      event.preventDefault();
      return;
    }
    form.dataset.busy = "1";
    var status = form.querySelector("[data-busy-status]");
    if (status) {
      status.textContent = form.dataset.busyText;
    }
    var button = form.querySelector("button[type=submit]");
    if (button) {
      button.setAttribute("aria-disabled", "true");
    }
  });
  // Terug met de knop van de browser: het formulier mag weer.
  window.addEventListener("pageshow", function () {
    document.querySelectorAll("form[data-busy-text]").forEach(function (form) {
      delete form.dataset.busy;
      var status = form.querySelector("[data-busy-status]");
      if (status) {
        status.textContent = "";
      }
      var button = form.querySelector("button[type=submit]");
      if (button) {
        button.removeAttribute("aria-disabled");
      }
    });
  });
})();
