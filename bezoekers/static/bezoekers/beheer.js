// Beheer van de bezoekersapp: punten op de kaart zetten en de kleur van een
// podium tonen. Posities en kleuren gaan via de CSSOM; inline stijlen in de
// HTML staat de CSP niet toe.
(function () {
  "use strict";

  function place(pin, x, y) {
    pin.style.left = x + "%";
    pin.style.top = y + "%";
    pin.hidden = false;
  }

  document.querySelectorAll(".map-pin[data-x]").forEach(function (pin) {
    place(pin, pin.dataset.x, pin.dataset.y);
  });

  document.querySelectorAll(".stage-dot[data-color]").forEach(function (dot) {
    if (/^#[0-9a-f]{6}$/i.test(dot.dataset.color)) dot.style.background = dot.dataset.color;
  });

  document.querySelectorAll("[data-map-pick]").forEach(function (canvas) {
    var form = document.getElementById(canvas.dataset.mapPick);
    var marker = canvas.querySelector("[data-map-marker]");
    if (!form || !marker) return;
    var fieldX = form.querySelector("[data-map-x]");
    var fieldY = form.querySelector("[data-map-y]");
    if (!fieldX || !fieldY) return;

    function fromFields() {
      var x = parseFloat(fieldX.value.replace(",", "."));
      var y = parseFloat(fieldY.value.replace(",", "."));
      if (x >= 0 && x <= 100 && y >= 0 && y <= 100) place(marker, x, y);
    }

    canvas.addEventListener("click", function (event) {
      var box = canvas.getBoundingClientRect();
      if (!box.width || !box.height) return;
      var x = Math.min(100, Math.max(0, (event.clientX - box.left) / box.width * 100));
      var y = Math.min(100, Math.max(0, (event.clientY - box.top) / box.height * 100));
      fieldX.value = x.toFixed(1);
      fieldY.value = y.toFixed(1);
      place(marker, x, y);
    });
    fieldX.addEventListener("input", fromFields);
    fieldY.addEventListener("input", fromFields);
    fromFields();
  });
})();
