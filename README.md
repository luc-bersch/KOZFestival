# KOZ Festival

De app van KOZ Festival: één Django 5.2-PWA met drie adressen.

- **crew.koz-festival.nl**: vrijwilligers klokken hun uren op bouwdagen
  (kiosk-QR, NFC-stickers en pasjes, handmatig), geven aan wanneer ze komen,
  zien hun tegoeden, taken en foto's van de opbouw. Dit is de urenmodule
  (`uren/`), oorspronkelijk FeestBouwers.
- **backstage.koz-festival.nl**: de organisatie: taken, besluiten,
  vergaderingen, bands en draaiboek, sponsoring en vrijkaarten, planning van
  de bouwdagen, crew en tegoeden, en het beheer van de bezoekersapp
  (`festival/`, `sponsoring/`).
- **app.koz-festival.nl**: de bezoekersapp, zonder account: timetable, kaart,
  favorieten, pushmeldingen, info en de speurtocht voor kinderen
  (`bezoekers/`).

De app draait op Railway (één service, één Postgres-database, een bucket voor
foto's). Een push van de branch `koz` naar `github main` rolt uit.

## Lezen

| Document | Waarover |
|---|---|
| [docs/KOZ.md](docs/KOZ.md) | wat de festival-app doet en hoe het in elkaar zit |
| [docs/RAILWAY.md](docs/RAILWAY.md) | productie: variabelen, start, back-ups, onderhoud |
| [docs/BACKSTAGE.md](docs/BACKSTAGE.md) | het adres voor de organisatie en hoe inloggen overgaat |
| [docs/BEZOEKERS.md](docs/BEZOEKERS.md) | de bezoekersapp en de speurtocht |
| [docs/SPONSORING.md](docs/SPONSORING.md) | sponsorpakketten, deals, WeFact, vrijkaarten |
| [docs/BANDS.md](docs/BANDS.md) | bands, riders en het draaiboek |
| [docs/VORMGEVING.md](docs/VORMGEVING.md) | drukwerk bestellen bij TVE en de ontwerpen die de app maakt |
| [docs/OPNAME.md](docs/OPNAME.md) | een vergadering opnemen en laten uitschrijven |
| [docs/GEBRUIK.md](docs/GEBRUIK.md) | de urenmodule bedienen: passkeys, bouwdagen, uren, tegoeden |
| [docs/DESIGN.md](docs/DESIGN.md) | waarom de uren fraudebestendig zijn en het auditlog onwisbaar |
| [docs/UI.md](docs/UI.md) | hoe schermen eruitzien; volg dit voor elk scherm |
| [docs/DEV.md](docs/DEV.md) | lokaal draaien en testen |
| [CHANGELOG.md](CHANGELOG.md) | wat er per keer veranderde |
| [docs/archief/](docs/archief/README.md) | de tijd op de eigen server, en eerdere audits |

## Ontwikkelen

Op Windows is de poort vóór elke push `scripts\koz_check.ps1` (tests,
migratiecontrole, proefdraai van productie) en erna `scripts\koz_check.ps1
-Live`. Elke push draait ook de controle op GitHub (`.github/workflows/`). Zie
[docs/DEV.md](docs/DEV.md) en, voor AI-assistenten, [CLAUDE.md](CLAUDE.md).

De interface is Nederlands, telefoon eerst (335 px), met een strikte CSP:
geen inline stijlen of scripts.
