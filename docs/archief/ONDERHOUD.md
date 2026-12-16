# Onderhoud

Dit document is voor wie FeestBouwers zelf in de lucht houdt. Het zegt wat je
wanneer doet, hoe je een update veilig uitrolt en wat je doet als iets rood
wordt. De achtergrond staat in [DEPLOY.md](DEPLOY.md) en [DEV.md](../DEV.md); hier
staan de stappen.

Alle commando's draai je op de server in `/data/FeestBouwers`.

## Wat wanneer

| Wanneer | Wat | Hoe |
|---|---|---|
| Elke bouwdag | Health, signalen, wachtrij | [Dagelijkse controle](DEPLOY.md#dagelijkse-controle) |
| Elke week | Auditketen, schijf, kiosk | [Wekelijkse controle](DEPLOY.md#wekelijkse-controle) |
| Elke maand | Updates bekijken | [Afhankelijkheden bijwerken](#afhankelijkheden-bijwerken) |
| Elk kwartaal | Hersteltest | `make verify-restore`, daarna `make preflight` |
| Elk kwartaal | Backblaze-kopie terughalen en openen | [Hersteltest van de off-site kopie](#hersteltest-van-de-off-site-kopie) |
| Eind seizoen | Seizoen afsluiten, tegoeden uitreiken | [Seizoen afsluiten](../GEBRUIK.md#seizoen-afsluiten-een-nieuwe-urenperiode-starten) |
| Jaarlijks | Bewaartermijnen, privacytekst, beheerders | [Jaarlijks](#jaarlijks) |

Een Django-securityrelease wacht niet op de maandronde. Zie
[Securityrelease](#securityrelease).

## Afhankelijkheden bijwerken

Er is geen bot die dit doet. Doe het maandelijks, en direct bij een
securityrelease.

1. **Kijk wat er is.** `make gate` draait in stap 9 `pip-audit` over de drie
   lockbestanden. Een nieuwere Django-patch geeft daar een `LET OP`.
2. **Kies.** Neem patches en kleine versies. Laat een nieuwe hoofdversie
   (Django 6, `webauthn` 3) liggen tot je er tijd voor hebt: die vraagt eigen
   werk en een eigen release. Neem een release pas als die minstens een week
   of twee oud is, tenzij het een securityrelease is.
3. **Pas de versies aan** in `requirements.txt`, `requirements-dev.txt` en
   `requirements-backup.in`.
4. **Hercompileer alle drie de locks in één keer** (zie het commando in
   [DEV.md](../DEV.md#afhankelijkheden-bijwerken)). Controleer met
   `git diff -- 'requirements*.lock' | grep -E '^[-+][a-z]'` dat alleen
   verandert wat je verwacht.
5. **Pas eventueel `uren/tests/test_dependency_floor.py` aan** als de update
   een securityfix is. Die test houdt de ondergrens vast.
6. **Test:** `make gate` en daarna `make e2e`. Beide moeten groen zijn.
7. **Leg vast** in `CHANGELOG.md` onder een nieuw versienummer (patch: `2.1.1`).
8. **Commit, tag en rol uit:**

   ```bash
   git add -A -- . ':!.claude'
   git commit -m "chore: 2.1.1 — Django 5.2.x"
   git tag v2.1.1
   git push hdd main v2.1.1
   make deploy
   ```

`make deploy` maakt eerst een back-up, bouwt het image, wacht op `/healthz` en
draait de productiecontrole. Groen is groen; een rode stap zie je meteen.

### Securityrelease

Django kondigt securityreleases aan op
<https://www.djangoproject.com/weblog/>. Lees bij een nieuwe 5.2-patch de
release-notes (`docs.djangoproject.com/en/5.2/releases/5.2.NN/`). Raakt een fix
iets wat de app gebruikt (uploads, formulieren, sessies, headers), rol dan
dezelfde week uit via de stappen hierboven. GIS-fixes raken FeestBouwers niet.

Django 5.2 krijgt securityfixes tot april 2028. Plan de overstap naar de
volgende LTS ruim daarvoor, buiten het opbouwseizoen.

### Basisimages

`make gate` meldt een verschoven digest van `python:3.13-slim` of `postgres`
met een `LET OP`. Dat blokkeert niets. Werk de digest bij volgens
[DEV.md](../DEV.md#afhankelijkheden-bijwerken) (stap 2), in `Dockerfile` én
`Dockerfile.backup`, en rol daarna uit zoals hierboven.

## Als iets rood wordt

### De deploy wordt rood

`scripts/deploy.sh` stopt bij de eerste fout en zegt welke stap het was.

- **Back-up mislukt:** er is niets veranderd. Kijk met `docker compose logs
  backup` waarom. Meestal is dat schijfruimte (zie hieronder) of een
  ontbrekend secret.
- **Health wordt niet groen:** kijk met `docker compose logs web worker
  migrate`. Een mislukte migratie staat in `migrate`. Rol terug volgens
  [Terugrollen](DEPLOY.md#terugrollen); de back-up van stap 2 is van vlak
  voor de migratie.
- **Productiecontrole meldt iets:** de app draait. Lees de melding; het is
  configuratie (`.env`, secrets) of een verlopen hersteltest.

### De site is onbereikbaar

1. `make ps`: draaien alle containers en zijn ze `healthy`?
2. `docker compose exec web python manage.py healthcheck --target web`.
   Werkt dat wel, dan zit het probleem tussen SWAG en de app. Kijk of
   `feestbouwers.subdomain.conf` nog in SWAG staat (`make swag`).
3. `/healthz` geeft 503: database of worker is weg. Zie
   [Database- of workerstoring](DEPLOY.md#database--of-workerstoring).

### De schijf loopt vol

`df -h / /mnt/hdd`. De back-ups staan in `./backups` (zelfde schijf als de
app) en in `BACKUP_REMOTE_PATH` op `/mnt/hdd`. De back-upcontainer ruimt oude
back-ups zelf op volgens de bewaarregels. Gooi nooit met de hand de nieuwste
back-up weg, en raak `secrets/` nooit aan: zonder `backup_encryption_key` is
elke back-up onleesbaar. Docker-rommel opruimen kan veilig met
`docker image prune` (alleen ongebruikte images).

### De auditketen is gebroken

Rode balk bovenaan beheer, of `AUDITKETEN GEBROKEN` in de workerlogs. Dat is een
beveiligingsincident, geen storing. Volg [Auditketen](DEPLOY.md#auditketen):
eerst een back-up maken, niets resetten.

### Een beheerder kan niet meer inloggen

- Wachtwoord vergeten: een andere beheerder maakt onder **Crew → persoon →
  Wachtwoord vergeten** een link. Is er geen andere beheerder:
  `docker compose exec web python manage.py changepassword GEBRUIKERSNAAM`.
- Telefoon met de passkey kwijt: zie *Toestel kwijt* in
  [GEBRUIK.md](../GEBRUIK.md#toestel-kwijt).
- *Even wachten* na foute pogingen: na een kwartier kan het weer, en vanaf een
  ander netwerk direct.

Zorg dat er altijd **twee** beheerders zijn. Met één beheerder is elk van
deze gevallen een probleem op de server in plaats van in de app.

## Hersteltest van de off-site kopie

`make verify-restore` test de lokale back-up. De kopie in Backblaze test het
niet. Doe één keer per kwartaal:

1. Haal de nieuwste `feestbouwers-*.sql.gz.enc` uit Backblaze naar
   `./backups/` (met een andere naam dan de lokale bestanden, bijvoorbeeld
   `feestbouwers-b2-DATUM.sql.gz.enc`).
2. `docker compose run --rm --no-deps backup /app/scripts/container_verify_restore.sh /backups/feestbouwers-b2-DATUM.sql.gz.enc`
3. Groen betekent dat de kopie compleet is en dat de sleutel past. Haal het
   bestand daarna weer weg.

Bewaar `secrets/backup_encryption_key` op een tweede plek buiten deze server
en buiten Backblaze, bijvoorbeeld in een wachtwoordmanager. Zonder die
sleutel zijn alle back-ups waardeloos als de server verloren gaat.

## Jaarlijks

- Kloppen `PRIVACY_HOURS_RETENTION_YEARS` en `PRIVACY_AUDIT_RETENTION_YEARS`
  nog met het beleid van KOZ? Zie [Bewaartermijnen](DEPLOY.md#bewaartermijnen).
- Klopt de privacytekst nog (**Instellingen → Platform**)?
- Wie is beheerder? Haal mensen die gestopt zijn eruit.
- Wil je met een lege administratie beginnen: `make reset` (zie
  [Verse instantie](DEPLOY.md#verse-instantie)). Meestal is *Seizoen afsluiten*
  genoeg: dat bewaart vorige seizoenen alleen-lezen.

## Met een AI-assistent verder

`CLAUDE.md` in de root beschrijft voor een AI-assistent hoe deze repo werkt:
de commando's, de huisregels en wat niet mag. Geef een assistent altijd de
opdracht om eerst `make test` en `make e2e` te draaien voordat die iets
oplevert, en laat commit, tag en uitrol pas doen nadat jij het hebt gezien.
