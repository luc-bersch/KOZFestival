# Ontwikkelen

Lokaal draaien, tests en de poort vóór een push.

## Lokaal ontwikkelen

Python 3.13 wordt ondersteund.

```bash
python -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.lock
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver
```

`createsuperuser` maakt direct een actief account met beheerrechten aan en hoeft
alleen bij de eerste inrichting te worden uitgevoerd.

WebAuthn werkt alleen op `localhost` of HTTPS. De lokale defaults gebruiken `rp_id=localhost` en `origin=http://localhost:8000`.

### De poort vóór een push

Er draait geen CI. De enige remote is `hdd`, een back-upkopie op een tweede
schijf waar de hook de poort bewust overslaat. `scripts/gate.sh` is dus de enige
poort: die draait lokaal in Docker de compose-controle, de base-image-digest,
ruff, `manage.py check` en `check --deploy`, de migratiecontrole, de pytest-suite
tegen een wegwerp-Postgres, en tot slot een back-up mét herstel. Eenmalig
aanhaken:

```bash
bash scripts/install-hooks.sh   # zet de pre-push hook
bash scripts/gate.sh            # of handmatig draaien
```

De Playwright- en Android-jobs zitten er bewust niet in: die duren minuten en
horen bij een bewuste release, niet bij elke push. Overslaan kan met
`git push --no-verify`.

## Testen

```bash
pytest
python manage.py verify_audit
python manage.py check --deploy
```

De Django-suite dekt cryptografie, replay/tellervolgorde, sessiebinding,
intrekking, QR-deadlines, de aparte afrondtermijn bij een last-second scan,
hergebruik per vrijwilliger, idempotentie, passkeybeleid en uitzonderingen,
bevestigingsniveaus, handmatige revisies, presentierisico's, automatische
afsluiting, pauzeberekening, het rooster met overlapcontrole, de
risicosignalering, de reikwijdte van de bulkgoedkeuring, meldingen en
VAPID-ondertekening, exports, auditregistratie
en de pagina-afhankelijke camera- en contentbeveiliging. De Playwright-suite controleert daarnaast de scanner op
mobiel en desktop, weigering van externe QR-URL's, een geldig ondertekend
kioskbewijs, de echte lokale decoder met QR-foto, en de drie layoutafspraken
hierboven: de actieve beheertab blijft op een telefoon in beeld, de popover met
accountacties past binnen het scherm — ook op de ingesprongen rij van een
account dat op activatie wacht — en de knop van een formulierpaneel spant de
volle panelbreedte.

De foutpagina's worden met `DEBUG=False` getest en lopen dan door
`ManifestStaticFilesStorage`. De suite verzamelt daarom eenmalig zelf de
statische bestanden wanneer `staticfiles/staticfiles.json` nog ontbreekt; een
losse `collectstatic` vooraf is niet nodig.

Voor browserflows:

```bash
playwright install chromium
pytest -m e2e -o addopts=
```

De release-loadtest draait uitsluitend tegen een automatisch aangemaakte
database waarvan de naam op `_loadtest` eindigt:

```bash
scripts/run_load_test.sh
```

WebAuthn-hardware, live cameratoegang en NTAG-personalisatie moeten daarnaast op
de beoogde iOS-/Android-toestellen en fysieke NTAG 424 DNA-tags worden
gevalideerd voordat productiegegevens worden geaccepteerd.
