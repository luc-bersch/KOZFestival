# De interface

Hoe elk scherm eruitziet en zich gedraagt, op een telefoon, een opengevouwen
telefoon of tablet, en een laptop. Vastgelegd na de screenshotaudit van
2 november 2026 en gebaseerd op de afspraken in Burrow (`docs/UI.md`) en
Stemspel (`docs/DESIGN.md`, *UI-conventies*). De regels met een controle staan
erbij; de rest is met de hand te bewaken.

## Huisstijl

- Crème `#F5F0DC` en dieppaars `#211A4A` uit het KOZ-logo; roze-rood
  `#D4144A` voor de hoofdactie. Donker volgt het systeem: festivalnacht
  `#0B0720`. Alle kleuren staan als tokens bovenin `static/uren/app.css`.
- Bebas Neue voor koppen en grote getallen, Rubik voor de rest; beide zelf
  gehost (`static/uren/fonts/`). Bij een groot getal staat de eenheid in Rubik
  (`|eenheid`-filter), anders leest Bebas "6 U".
- Geen kleine kapitalen-labels ("eyebrows") boven titels, geen schaduwen, geen
  gekleurde streep links op kaarten.

## Schermklassen

| Breedte | Voorbeeld | Navigatie | Lijsten |
|---|---|---|---|
| < 640 px | telefoon, OnePlus Open dicht (335 px) | tabbalk onderin | kaarten |
| 640–900 px | OnePlus Open open (680 px), tablet | tabbalk onderin | tabellen, twee kolommen |
| > 900 px | laptop, desktop | zijbalk links | tabellen, twee kolommen |

- Geen enkele pagina scrollt zijwaarts (Playwright, alle breedtes).
- Tabellen passen vanaf 640 px in hun kolom (`test_wide_tables_show_every_column`).
- Raakvlakken minstens 44×44 px; velden minstens 48 px hoog.

## Paginakop

- Titel in Bebas, eventueel één korte regel eronder.
- Een pagina onder een andere heeft bovenaan `‹ Ouder` (`.back-link`), nooit
  een knop "Terug naar …" in de pagina.
- Acties van de pagina rechts van de titel; meer dan één: een menu
  (`.row-menu`, bv. *Alle onderdelen* op Beheer).

## Knoppen

- Gevuld roze-rood alleen voor de bevestigende actie van een formulier, en per
  scherm zo min mogelijk.
- Iets aanmaken: kleine omlijnde knop `+ Dienst` die een paneel opent
  (`details.creation-panel`); bij een fout staat het paneel open.
- Verwijderen, intrekken, annuleren: rood omlijnd, met bevestiging.
- Uitgeschakeld ziet er in licht en donker hetzelfde uit, en de reden staat erbij.

## Lijsten

- Een rij: titel en subtitel, rechts hoogstens één actie plus `⋯`
  (`details.row-menu`). Wat zelden nodig is of iets kapotmaakt, staat in het menu.
- Op de telefoon is een tabel een kaart; met `compact-cards` drie regels in
  plaats van één per kolom.
- Eerst de lijst, aanmaken erboven als knop; nooit een open formulier boven de lijst.

## Tekst

- Uitleg van meer dan één zin achter een `i` (`details.help-tip`), naast de
  kop waar hij over gaat.
- Labels zonder dubbele punt (centraal in `uren/apps.py`).
- Eén datumnotatie: `za 14 jun, 18:00` (`uren/timeutils.py`, filters in
  `uren/templatetags/datums.py`). Exports houden `dd-mm-jjjj`.
- Woorden voor mensen: geen interne sleutels, geen technische namen in
  meldingen aan vrijwilligers.

## Functionaliteit blijft

`uren/tests/test_ui_inventory.py` loopt per rol (vrijwilliger, controleur,
beheerder) alle pagina's af en vergelijkt elke link, elk formulier, elk veld en
elke knop met gedrag met de vastgelegde lijst. Een bewuste verplaatsing staat in
`RELOCATED`; een bewuste verwijdering gaat uit de lijst met de reden in de commit.
