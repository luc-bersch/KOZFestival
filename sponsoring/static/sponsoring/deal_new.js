/* Een nieuwe deal: het veld Sponsor als zoeklijst.

   Typen filtert de bekende sponsoren; een tik kiest er een. Staat de naam er
   niet bij, dan is de laatste keuze "Nieuwe sponsor aanmaken" en komen de
   velden voor contactpersoon en e-mail erbij. Zonder dit script werkt het
   formulier ook: de browser toont dan zijn eigen lijst. */
(function () {
  "use strict";

  var MAX_SHOWN = 8;

  function key(text) {
    return text.trim().toLowerCase();
  }

  function setup(form, number) {
    var input = form.querySelector('input[name="relation"]');
    var source = form.querySelector("datalist");
    if (!input || !source) return;
    var names = Array.prototype.map.call(source.options, function (option) { return option.value; });
    var extra = ["contact_person", "email"].map(function (name) {
      var field = form.querySelector('[name="' + name + '"]');
      return field ? field.closest(".field") : null;
    }).filter(Boolean);

    var list = document.createElement("ul");
    list.className = "picker-list";
    list.id = "sponsor-keuzes-" + number;
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", "Sponsoren");
    list.hidden = true;
    input.insertAdjacentElement("afterend", list);
    input.removeAttribute("list");
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", list.id);
    input.setAttribute("aria-expanded", "false");

    var active = -1;

    function known(value) {
      var wanted = key(value);
      return names.some(function (name) { return key(name) === wanted; });
    }

    function showExtra() {
      // Alleen bij een naam die er nog niet is.
      var isNew = key(input.value) !== "" && !known(input.value);
      extra.forEach(function (field) { field.hidden = !isNew; });
    }

    function close() {
      list.hidden = true;
      active = -1;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    }

    function option(label, value, isNew) {
      var item = document.createElement("li");
      item.setAttribute("role", "option");
      item.id = list.id + "-" + list.children.length;
      item.dataset.value = value;
      item.textContent = label;
      if (isNew) item.className = "picker-new";
      list.appendChild(item);
    }

    function render() {
      var typed = input.value.trim();
      var wanted = key(typed);
      list.textContent = "";
      var hits = names.filter(function (name) { return key(name).indexOf(wanted) !== -1; });
      hits.slice(0, MAX_SHOWN).forEach(function (name) { option(name, name, false); });
      if (hits.length > MAX_SHOWN) {
        var more = document.createElement("li");
        more.className = "picker-more";
        more.textContent = "Nog " + (hits.length - MAX_SHOWN) + " meer: typ verder";
        list.appendChild(more);
      }
      if (wanted && !known(typed)) option("Nieuwe sponsor \u201c" + typed + "\u201d aanmaken", typed, true);
      active = -1;
      list.hidden = list.children.length === 0;
      input.setAttribute("aria-expanded", list.hidden ? "false" : "true");
    }

    function options() {
      return Array.prototype.slice.call(list.querySelectorAll('[role="option"]'));
    }

    function mark(index) {
      var all = options();
      if (!all.length) return;
      active = (index + all.length) % all.length;
      all.forEach(function (item, i) { item.setAttribute("aria-selected", i === active ? "true" : "false"); });
      input.setAttribute("aria-activedescendant", all[active].id);
      all[active].scrollIntoView({ block: "nearest" });
    }

    function choose(item) {
      input.value = item.dataset.value;
      close();
      showExtra();
      if (item.classList.contains("picker-new") && extra.length) {
        var first = extra[0].querySelector("input");
        if (first) first.focus();
      }
    }

    input.addEventListener("input", function () { render(); showExtra(); });
    // Pas bij de klik zelf, niet al bij de focus: de lijst maakt het venster
    // hoger, en anders belandt het loslaten van de muis op de eerste keuze.
    input.addEventListener("click", render);
    input.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown") { event.preventDefault(); if (list.hidden) render(); mark(active + 1); }
      else if (event.key === "ArrowUp") { event.preventDefault(); mark(active - 1); }
      else if (event.key === "Enter" && !list.hidden && active >= 0) { event.preventDefault(); choose(options()[active]); }
      else if (event.key === "Escape" && !list.hidden) { event.stopPropagation(); close(); }
    });
    // mousedown: de keuze telt voordat het veld zijn focus verliest.
    list.addEventListener("mousedown", function (event) { event.preventDefault(); });
    list.addEventListener("click", function (event) {
      var item = event.target.closest('[role="option"]');
      if (item) choose(item);
    });
    input.addEventListener("blur", function () { window.setTimeout(close, 150); showExtra(); });

    showExtra();
  }

  Array.prototype.forEach.call(document.querySelectorAll("form[data-deal-new]"), setup);
})();
