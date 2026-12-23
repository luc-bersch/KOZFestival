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
poort: die draait lokaal in Docker de compose-controle, de base-image-digest, de
gedeelde bestanden, ruff, `manage.py check` en `check --deploy`, de
migratiecontrole, de pytest-suite tegen een wegwerp-Postgres, een back-up mét
herstel, de tweede back-upkopie, en tot slot `pip-audit` over de drie
lockbestanden. Eenmalig aanhaken:

```bash
bash scripts/install-hooks.sh   # zet de pre-push hook
bash scripts/gate.sh            # of handmatig draaien
```

De Playwright- en Android-jobs zitten er bewust niet in: die duren minuten en
horen bij een bewuste release, niet bij elke push. Overslaan kan met
`git push --no-verify`.

### Afhankelijkheden bijwerken

Twee poortstappen gaan hierover, en allebei melden ze alleen — bijwerken is een
bewuste handeling, want er is geen bot die het doet.

**Stap 9 (`pip-audit`)** slaat aan zodra een gepind pakket in een advisory
opduikt. De versies staan in `requirements.txt`, `requirements-dev.txt` en
`requirements-backup.in`; de drie `.lock`-bestanden ernaast zijn de door `uv`
opgeloste, hash-vastgezette sluiting daarvan. Werk de bovenste bij en
hercompileer alle drie in één keer, zodat een gedeelde afhankelijkheid niet in
de ene lock vooruit en in de andere achter blijft.

Dezelfde stap kijkt daarnaast op PyPI of er in de gepinde Django-reeks een
nieuwere patch is, en schrijft dan een `LET OP`. Django zet een securityrelease
eerst in zijn release-notes; de advisorydatabase volgt soms pas dagen later. Op
8 oktober 2026 stond de poort daardoor groen terwijl 5.2.18 al uit was. De
opmerking blokkeert niets, want het kan ook een gewone bugfix zijn: lees de
release-notes en beslis.

```bash
docker run --rm -v "$PWD":/src -w /src -u "$(id -u):$(id -g)" -e HOME=/tmp \
  -e PATH=/tmp/.local/bin:/usr/local/bin:/usr/bin:/bin \
  python:3.13-slim sh -ec '
    pip install -q --user uv==0.12.2
    uv pip compile requirements.txt         --generate-hashes --python-version 3.13 -o requirements.lock
    uv pip compile requirements-dev.txt     --generate-hashes --python-version 3.13 -o requirements-dev.lock
    uv pip compile requirements-backup.in   --generate-hashes --python-version 3.13 -o requirements-backup.lock'
```

Staat het gemelde pakket niet in een van de drie bovenste bestanden, dan is het
een afhankelijkheid van een afhankelijkheid. `uv` houdt bij het hercompileren de
bestaande versie aan zolang die nog voldoet, dus die schuift niet vanzelf mee;
noem hem expliciet:

```bash
uv pip compile requirements.txt --generate-hashes --python-version 3.13 \
  --upgrade-package sqlparse -o requirements.lock
```

Draai daarna de hele poort én `make e2e`: stap 6 van de poort en de
browsertests zijn de enige die uitwijzen of een sprong iets breekt. Een
volledig uitgewerkte update-ronde staat in [ONDERHOUD.md](archief/ONDERHOUD.md#afhankelijkheden-bijwerken).

### SEPA-schema's

De twee officiële ISO 20022-schema's (`pain.001.001.03` en `.09`) staan sinds
2.1.0 in `uren/schemas`. De build en de testrun controleren alleen hun
vastgezette SHA-256 met `scripts/fetch_sepa_schemas.py`; er is geen netwerk
naar iso20022.org meer nodig. Alleen `--download` haalt ze opnieuw op, en ook
dan weigert het script een bestand met een andere checksum.

**Stap 2 (image-digests)** meldt met een `LET OP` dat een tag naar een ander
image is gaan wijzen. Dat is normaal — `python:3.13-slim` verschuift bij elke
patchrelease van Python of Debian — en het **blokkeert de push niet**. Wat wél
blokkeert: een image zonder digest, en dezelfde tag die binnen deze repo op twee
verschillende digests staat. Dat onderscheid kwam er
op 5 september 2026, toen alle vier de projecten op deze host tegelijk een
verschoven digest hadden en de poort dus overal rood stond zonder dat er iets mis
was met de code.

Eén valkuil, en die is er zelf ingelopen: als Docker Hub met **429** antwoordt —
te veel verzoeken, wat na een dag bouwen zomaar gebeurt — dan kán deze stap zijn
werk niet doen. Vroeger sloeg hij dan stil over en zag de stap er groen uit,
precies zoals wanneer alles klopt. Een 429 levert nu een `LET OP` op die zegt
dat er níét gecontroleerd is; echt geen netwerk blijft wel stil, want offline is
geen defect.

Controleer bij gelegenheid of het nog is wat je verwacht en pin dan opnieuw —
samen met opnieuw bouwen en uitrollen, want alleen de `FROM`-regel wijzigen laat
de repo een digest noemen die niet is wat er draait:

```bash
docker buildx imagetools inspect python:3.13-slim --format '{{.Manifest.Digest}}'
docker run --rm python:3.13-slim@sha256:NIEUW sh -c 'python --version; cat /etc/debian_version'
```

De digest staat nog op **twee** plekken: `Dockerfile` en `Dockerfile.backup`.
`scripts/gate.sh` en `scripts/test.sh` lezen hem sinds kort uit het `Dockerfile`
in plaats van hem te herhalen, en `PG_IMAGE` komt uit `compose.yaml` — dat scheelt
vier handmatige plekken. Die twee Dockerfiles kunnen elkaar niet lezen, dus die
blijven met de hand gelijk; stap 2 van de poort blokkeert zodra dezelfde tag er op
twee verschillende digests staat.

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
afsluiting, pauzeberekening, bouwdagen met wie komt en wie mee-eet, de
risicosignalering, de reikwijdte van de bulkgoedkeuring, meldingen en
VAPID-ondertekening, exports, auditregistratie,
de tegoedenmotor met verbruik en bevriezing, IBAN- en naamcontrole, het
SEPA-bankbestand, het uitgeven en valideren van pasjes en het klokken daarmee,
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

Voor browserflows, in Docker zonder iets op de host te installeren:

```bash
make e2e          # = bash scripts/test.sh e2e, zo'n tien minuten
E2E_ARGS="-k design_system" bash scripts/test.sh e2e   # een deel van de suite
# Op Windows (Git Bash): zet er MSYS_NO_PATHCONV=1 voor.
```

Lokaal in een eigen venv kan ook:

```bash
playwright install chromium
pytest -m e2e -o addopts=
```

`uren/tests/e2e/test_ui_consistentie.py` hoort daarbij: die controleert op
335, 680 en 1440 px of knoppen naast elkaar even hoog zijn, tikdoelen groot
genoeg zijn en niets buiten beeld valt. Draai `make test` én `make e2e` vóór
elke release; de poort (`make gate`) dekt alleen de eerste.

De release-loadtest draait uitsluitend tegen een wegwerp-Postgres op een eigen
netwerk (zoals `scripts/test.sh`), met een database waarvan de naam op
`_loadtest` eindigt; productie en `.env` blijven buiten beeld. `LOADTEST_PREFIX`
en `LOADTEST_PORT` kiezen de containernamen en de poort:

```bash
scripts/run_load_test.sh
```

WebAuthn-hardware, live cameratoegang en NTAG-personalisatie moeten daarnaast op
de beoogde iOS-/Android-toestellen en fysieke NTAG 424 DNA-tags worden
gevalideerd voordat productiegegevens worden geaccepteerd.
