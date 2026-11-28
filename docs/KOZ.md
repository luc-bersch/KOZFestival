# KOZ Festival-app

FeestBouwers is hierin de urenmodule (`uren/`). Alles wat de festival-app
daaraan toevoegt staat in de Django-app `festival/`.

## Modules

| Module | Wat | Wie |
|---|---|---|
| Uren | klokken, eigen uren, tegoeden (`uren/`, start op `/klokken/`) | het recht "eigen uren" |
| Organisatie | taken, besluiten, Mijn week, opbouwlijsten en bands klaarzetten | module `organisatie` |
| Opbouw | opbouwlijsten bekijken en afvinken | module `opbouw`, en de organisatie |
| Bands | per act de rider afvinken in twee stappen: vooraf geregeld, op de dag klaar | module `bands`, en de organisatie |

Beheerders mogen alles. Modules stel je in onder Beheer, Crew, bij het account
of de uitnodiging (`festival/access.py`, tabel `ModuleAccess`). Een groepslink
kan alleen Uren en Opbouw uitdelen (bij Bands staan telefoonnummers van
artiesten). Iedereen komt binnen op het startscherm
(`/`, `festival/views_start.py`), dat per module een blok toont.

Een module toevoegen: een waarde in `ModuleAccess.Module`, een regel in
`MODULE_HINTS`, een decorator in `access.py`, een blok op het startscherm en de
routes in `festival/urls.py`. De vinkjes onder Crew verschijnen vanzelf.

## Wat waar staat

| Bestand | Inhoud |
|---|---|
| `festival/views_tasks.py` | taken, stappen, bijlagen, reacties, Mijn week |
| `festival/views_build.py` | opbouwlijsten |
| `festival/views_bands.py` | bands en riders |
| `festival/views.py` | besluiten en Inrichting (edities, dagen, categorieën) |
| `festival/files.py` | foto's en pdf's inlezen, verkleinen, serveren |
| `festival/limits.py` | grenzen en snelheidslimieten |
| `festival/notify.py` | meldingen en herinneringen |
| `festival/rollover.py` | jaarlijkse taken en lijsten naar een nieuwe editie |

## Testen en uitrollen

```powershell
.\scripts\koz_check.ps1            # tests, migraties, proefuitrol met rooktest
.\scripts\koz_check.ps1 -Volledig  # idem met de hele urensuite (ruim 20 minuten)
git push github koz:main           # uitrollen (Railway bouwt en start)
.\scripts\koz_check.ps1 -Live      # rooktest op het echte adres, controleert de commit
```

De poort stopt de uitrol niet vanzelf: draai hem vóór elke push en rol niet uit
als hij faalt. `scripts/smoke.py` leest alleen en is veilig tegen productie.

Tests staan naast de code: `festival/test_*.py`. `test_beveiliging.py` bewaakt
de toegang op elke route en elk punt uit de beveiligingsreview; faalt daar
iets, los dan de oorzaak op en pas niet de test aan.

## Beveiliging in het kort

- Elke route vraagt een ingelogd, geactiveerd account met de juiste module;
  klaarzetten en aanpassen van opbouwlijsten en bands alleen de organisatie, Inrichting
  alleen beheerders. Wijzigen gaat alleen via POST met CSRF-token.
- Modules wijzigen gebeurt onder Crew, met toestelbevestiging, en komt in het
  auditlog (`account.modules_updated`). Verwijderen van taken, besluiten en
  lijsten en het herschrijven van een besluit ook (`festival.*`).
- Uploads: alleen JPG, PNG, WebP en pdf, herkend aan de inhoud. Foto's worden
  opnieuw als JPEG opgeslagen (zonder locatiegegevens), een pdf gaat altijd als
  download met de extensie `.pdf`. Grenzen: 12 MB per foto, 5 MB per pdf, 26
  megapixel, 10 per keer, 40 per taak of lijst, en een limiet per account per
  vijf minuten.
- Op Railway weigert de app te starten met de ontwikkelsleutel
  (`feestbouwers/settings.py`).

Nog open: bewaartermijnen en het verwijderen van accounts uit de urenmodule
kennen de tabellen van `festival` nog niet (namen in logboekregels blijven
staan), er zijn geen back-ups op Railway, en de sleutels staan daar in de
database tot ze als variabele zijn gezet (zie `docs/RAILWAY.md`).
