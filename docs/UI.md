# De interface

Hoe elk scherm eruitziet en zich gedraagt. Material 3 is de maat, de KOZ-kleuren
zijn de smaak. Vastgelegd bij 2.0 (november 2026), na een screenshotaudit, een
functionele doortest per rol en de besluiten van de eigenaar.

**Het belangrijkste principe:** mensen gebruiken de app maar een paar maanden per
jaar. Op elk scherm moet direct duidelijk zijn wat je kunt doen, zonder een
muur van uitleg. Eén taak per scherm, weinig tekst, uitleg achter een `?`.

`uren/tests/e2e/test_ui_consistentie.py` loopt per rol elke pagina af op 335,
680 en 1440 px en bewaakt de regels die hieronder met ✓ zijn gemarkeerd.

## Schermklassen

| Breedte | Voorbeeld | Navigatie |
|---|---|---|
| < 640 px | telefoon, OnePlus Open dicht (335 px) | balk onderin, max. 5 bestemmingen |
| 640–900 px | OnePlus Open open (680 px), tablet | smalle balk links (rail, 88 px) |
| > 900 px | laptop | zijbalk (272 px) met ook de beheeronderdelen |

- ✓ Geen enkele pagina scrollt zijwaarts.
- Beheer is ingedeeld per taak: **Overzicht · Planning · Crew · Tegoeden ·
  Instellingen**. Op de telefoon opent *Beheer* het overzicht, met de vier
  andere onderdelen als lijst.

## Huisstijl

- Kleuren staan als rollen bovenin `static/uren/app.css` (`--primary`,
  `--secondary-container`, `--card`, `--on-surface-variant`, ...), licht en donker.
  Gebruik nooit een losse kleurcode in een template.
- Rubik voor alles, in drie diktes: 400, 500 en 600 ✓. Bebas Neue alleen voor het
  merk, grote getallen (`.stat-value`, `.big-number`, `.hero-title`) en de kiosk.
- Typografieschaal ✓: 12 (labels, meta), 13 (uitleg onder een veld), 14 (lijst-
  subtekst, knoppen), 16 (tekst, lijsttitels, sectiekoppen), 22 (paginatitel op
  telefoon), 24 (titel van een los scherm), 28 (paginatitel op laptop).
- Vormen: 6 (statuslabel), 8 (veld, menu), 12 (kaart, lijst), 16 (FAB), 28
  (dialoog, sheet), rond (knoppen, chips).
- Geen schaduwen op kaarten; alleen zwevende lagen (menu, FAB, dialoog,
  melding) hebben er een.

## Opbouw van een pagina

```django
{% extends "base.html" %}
{% block back %}{% terug 'admin_settings' 'Instellingen' %}{% endblock %}
{% block page_title %}Klokpunten{% endblock %}
{% block page_actions %}… FAB of menu …{% endblock %}
{% block content %} … {% endblock %}
```

- ✓ Precies één `h1`: de titel in de bovenbalk. Op de telefoon is dat een
  vaste balk met terugpijl (of het merk op een startpagina), op een laptop de
  paginakop met de kruimel erboven.
- Hoogstens één regel intro (`<p class="intro">`); meer uitleg gaat achter
  `{% hulp "…" %}`, de ?-knop.
- Een pagina zonder account of met één boodschap (inloggen, fout, bevestiging)
  erft van `auth.html`: één kaart in het midden, geen navigatie.

## Componenten

| Wat | Klasse | Wanneer |
|---|---|---|
| Hoofdknop | `.button.filled` | ✓ hoogstens één in beeld; de bevestigende actie |
| Veelgebruikt | `.button.tonal` | Goedkeuren, een snelle actie in een rij |
| Gewoon | `.button` (omlijnd) | secundaire keuze |
| Licht | `.button.text` | annuleren, overslaan, actie in een lijstrij |
| Gevaarlijk | `.button.danger` | altijd met `data-confirm` |
| Alleen icoon | `.icon-button` | ✓ altijd een `aria-label` |
| Aanmaken | `.fab` in `page_actions` | rechtsonder op telefoon en rail, in de kop op een laptop |
| Filter | `.chip` | direct toepassen, geen knop *Tonen* |
| Weergave | `.tabs` | broers en zussen van één onderwerp |
| Keuze | `.segmented` | een modus binnen één weergave |
| Status | `.tag` (+ `success`, `warning`, `error`, `neutral`) | alleen als het niet de gewone status is, in de titelregel |

- ✓ Elke knop is een van deze componenten.
- ✓ Raakvlakken minstens 44×44 px. Een chip ziet er 32 px hoog uit, maar
  het raakvlak is 44 px.

### Lijsten

```html
<ul class="list">
  <li>
    <span class="avatar">V</span>                       <!-- of .item-lead met icoon -->
    <div class="item-main">
      <span class="item-title"><a class="item-link" href="…">Vera</a><span class="tag warning">…</span></span>
      <span class="item-sub">Vrijwilliger · vera@…</span>
    </div>
    <div class="item-trail">… hoogstens één actie + ⋯ …</div>
  </li>
</ul>
```

- Tik op de rij opent hem: de link in de titel rekt uit over de hele rij.
- Rechts hoogstens één actie (bv. ✓ Goedkeuren) en een `⋯`-menu
  (`details.menu` met `.menu-item`'s). Wat iets kapotmaakt staat onderaan in
  het menu, rood, na een streep.
- Past de actie er niet naast, dan schuift hij onder de tekst; de naam wordt
  nooit smaller dan 6,5rem.
- Gegevens met getallen (saldi, uitbetaalregels) zijn een `.table`: vanaf 640 px
  een tabel, daaronder met `.stack-on-phone` een kaart per rij.

### Aanmaken en aanpassen

- **Aanmaken** gebeurt in een sheet: `details.sheet` met de FAB als
  `summary`, in `page_actions`. Op de telefoon schuift hij van onder op, vanaf
  640 px is het een dialoog in het midden. Bij een fout rendert de server hem open.
- **Aanpassen** opent de bewerkpagina in de gedeelde dialoog: een link met
  `data-dialog`. `ui.js` haalt de pagina op en toont de inhoud van `<main>`;
  opslaan gaat met de kop `X-Dialog` en `DialogRedirectMiddleware` maakt van de
  redirect een 204, zodat de melding op de lijst verschijnt. Zonder JavaScript
  is het gewoon een pagina.
- Instellingen staan als lijst; elke rij opent een sheet
  (`<summary class="list-item">`).
- Een schakelaar (`role="switch"`) voor aan/uit.
- Knoppen onder een formulier in `.form-actions`: rechts uitgelijnd, op de
  telefoon onder elkaar met de hoofdknop onderaan.

### Meldingen

- Na een actie: een snackbar onderin (`messages` uit Django), binnen
  duimbereik. Fouten blijven langer staan.
- Bevestigen gaat met `data-confirm="Titel?&#10;Uitleg"` op het formulier;
  `ui.js` toont een dialoog met een rode knop. `data-confirm-label` zet de
  knoptekst, `data-confirm-danger="false"` maakt hem gewoon.
- Een lege lijst krijgt een `.empty`: icoon, één zin, eventueel één actie.
  Nooit een lege tabelkop.

## Tekst

- Woorden voor mensen: *Klokpunten*, *Crew*, *koppel je telefoon* — geen
  passkey, sleutel of interne naam waar dat niet hoeft.
- Labels zonder dubbele punt (centraal in `uren/apps.py`).
- Eén datumnotatie: `za 14 jun, 18:00` (`uren/timeutils.py`, filters `datum`,
  `tijd`, `moment`, `periode`). Exports houden `dd-mm-jjjj`.
- Iconen met `{% icoon "naam" %}` (`uren/templatetags/iconen.py`); nooit een
  losse `<svg>` of tekenteken als icoon.

## Functionaliteit blijft

`uren/tests/test_ui_inventory.py` loopt per rol alle pagina's af en vergelijkt
elke link, elk formulier en elk veld met de vastgelegde lijst. Een bewuste
verplaatsing staat in `RELOCATED`; een bewuste verwijdering gaat uit de lijst
met de reden in de commit.
