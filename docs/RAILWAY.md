# KOZ Festival op Railway

De app draait op Railway als één service naast een PostgreSQL-database. Een
push naar `main` van `luc-bersch/kozfestival` rolt automatisch uit.
De build gebruikt de `Dockerfile`. Het startcommando staat in Railway onder
Settings, Deploy, Custom Start Command: `sh scripts/railway_start.sh`
(migraties, eerste beheerder, huisstijl, worker, taakherinneringen en de
webserver). Zonder dat commando start alleen de webserver op poort 8000 en
reageert de app niet. De variabele `PORT` moet gelijk zijn aan de poort van
het domein (nu 3000).

## Variabelen van de service

**Sleutels.** Zet `DJANGO_SECRET_KEY` (lange willekeurige tekst) en
`NFC_MASTER_KEY` (64 hexadecimale tekens) bij voorkeur zelf als variabele in
Railway. Ontbreken ze, dan maakt de app ze bij de eerste start aan en bewaart
ze in de database (`scripts/railway_secrets.py`). Dat werkt, maar wie de
database of een back-up kan lezen heeft dan ook de sleutels, en kan daarmee
klokbewijzen vervalsen. Overstappen op variabelen: lees de huidige waarden
uit de tabel `koz_installatie_geheim` en zet precies die als variabele, want
met nieuwe waarden werken bestaande stickers, pasjes en sessies niet meer.
De deploy-log meldt bij elke start of de sleutels nog uit de database komen.

| Naam | Waarde |
|---|---|
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` |
| `DEBUG` | `0` |
| `ALLOWED_HOSTS` | de domeinen, nu `crew.koz-festival.nl,kozfestival-production.up.railway.app` |
| `CSRF_TRUSTED_ORIGINS` | `https://` + het domein |
| `PASSKEY_RP_ID` | het domein; met Backstage het gedeelde domein (`koz-festival.nl`, zie `docs/BACKSTAGE.md`) |
| `PASSKEY_ORIGIN` | `https://` + het domein |
| `PASSKEY_RP_NAME` | `KOZ Festival` |
| `TRUST_PROXY_HEADERS` | `1` |
| `TRUSTED_PROXY_IPS` | `100.64.0.0/10` (het interne netwerk van Railway) |
| `CLIENT_IP_HEADER` | hoeft niet: op Railway is `X-Real-IP` de standaard. Daaruit leest de app het adres van de bezoeker (voor limieten en het auditlog) |
| `SECURE_COOKIES` | `1`. Op Railway ook de standaard als de variabele ontbreekt; alleen `0` zet het uit |
| `SECURE_SSL_REDIRECT` | `1`. Op Railway ook de standaard als de variabele ontbreekt |
| `SECURE_HSTS_SECONDS` | `31536000` |
| `VISITOR_HOST` | het adres van de bezoekersapp, bijvoorbeeld `app.koz-festival.nl` (zie `docs/BEZOEKERS.md`); leeg = uit |
| `CREW_HOST` | het eigen adres van de crew-app, `crew.koz-festival.nl`; leeg = geen doorverwijzing |
| `CREW_OLD_HOSTS` | oude adressen die naar `CREW_HOST` doorverwijzen, met komma's: `kozfestival-production.up.railway.app` |
| `BACKSTAGE_HOST` | het adres van de organisatie, `backstage.koz-festival.nl` (zie `docs/BACKSTAGE.md`); leeg = alles op het crew-adres. Werkt alleen samen met `CREW_HOST` |
| `INITIAL_ADMIN_USERNAME` | `beheer` |
| `INITIAL_ADMIN_FULL_NAME` | naam van de eerste beheerder |
| `INITIAL_ADMIN_PASSWORD` | zelf kiezen, minstens 12 tekens; na de eerste start weer weghalen |

De eerste beheerder wordt alleen aangemaakt zolang er nog geen actieve
beheerder is, en alleen als `INITIAL_ADMIN_PASSWORD` is gezet.

De tabel `koz_installatie_geheim` hoort bij de installatie: gooi hem niet weg,
want stickers, pasjes en sessies hangen aan die sleutels.

## Back-ups

Sinds 12 december 2026 maakt Railway back-ups van de database (Postgres,
tabblad Backups): elke dag (6 dagen bewaard), elke week (27 dagen) en elke
maand (89 dagen). Terugzetten gaat in hetzelfde tabblad. Een kopie buiten
Railway is er nog niet.

De sleutels `DJANGO_SECRET_KEY`, `NFC_MASTER_KEY` en `VAPID_PRIVATE_KEY`
horen als variabele in de service te staan, niet alleen in de tabel
`koz_installatie_geheim`: anders zitten ze in elke back-up
(`scripts/railway_secrets.py` ruimt de kopie in de database op zodra de
variabele dezelfde waarde heeft).

## Het crew-adres verhuizen (crew.koz-festival.nl)

Gedaan op 29 november 2026: domein in Railway, CNAME `crew` en TXT
`_railway-verify.crew` bij Superior (cp.superior.nl), variabelen gezet.
Let op: het wildcard-record `*` wijst naar de webhosting; een nieuw subdomein
heeft dus altijd een eigen record nodig.

De crew-app staat op `crew.koz-festival.nl`; het Railway-adres stuurt door
(`festival/hosts.py`): GET met een 301, de rest met een 308, pad en
zoekparameters blijven staan. NFC-stickers, kiosk-QR's en bladwijzers met het
oude adres werken dus gewoon. Volgorde:

1. Railway, Settings, Networking: domein `crew.koz-festival.nl` toevoegen
   (poort 3000). Bij de DNS-beheerder de CNAME zetten die Railway opgeeft.
2. Wacht tot `https://crew.koz-festival.nl` het inlogscherm geeft.
3. Variabelen: `ALLOWED_HOSTS` = beide adressen,
   `CSRF_TRUSTED_ORIGINS` = `https://crew.koz-festival.nl`,
   `PASSKEY_RP_ID` = `crew.koz-festival.nl` (met Backstage: `koz-festival.nl`),
   `PASSKEY_ORIGIN` = `https://crew.koz-festival.nl`,
   `CREW_HOST` = `crew.koz-festival.nl`,
   `CREW_OLD_HOSTS` = `kozfestival-production.up.railway.app`.
4. Inrichting, Beveiliging meldt of het klopt.

Passkeys en pushabonnementen horen bij een adres. Na de herstart met de
nieuwe `PASSKEY_RP_ID` trekt `koz_passkeybeleid` de oude passkeys in (ze werken
daar niet meer); iedereen kan daarna gewoon opnieuw een toestel koppelen en
meldingen opnieuw aanzetten. De app
zelf (op het beginscherm) moet opnieuw worden toegevoegd.

## Passkeys optioneel

Bij de start zet `koz_passkeybeleid` het passkeybeleid één keer op
"Optioneel", maar alleen als nog nooit iemand het beleid koos. Inloggen met een
wachtwoord is dan genoeg: crew uitnodigen, klokken en beheren kan zonder
passkey. Wie wel een passkey heeft, bevestigt er het beleid, zijn eigen
toestellen, rekeningnummer en e-mailadres mee, en als beheerder of controleur
zijn beheeracties. Een nieuw wachtwoord laat alle passkeys van dat account
vervallen. Terugzetten kan onder Instellingen, Beveiliging.

Wie een telefoon koppelt, kan op het inlogscherm **Inloggen met je telefoon**
kiezen: zonder gebruikersnaam en wachtwoord. Een passkey hoort bij het adres
(`PASSKEY_RP_ID`); na de verhuizing naar crew.koz-festival.nl, en weer na de
overstap naar koz-festival.nl (Beheer op Backstage), koppelt iedereen opnieuw.
Tot een beheerder opnieuw koppelt, vragen zijn beheeracties bij optioneel
beleid geen bevestiging: koppel dus direct na de overstap opnieuw.

## Verschillen met een eigen server

- **Back-ups.** De back-upcontainer uit `compose.yaml` draait hier niet. Zet
  back-ups van de database aan in Railway of maak ze zelf; zonder back-up is
  alles weg bij een fout.
- **Auditketen.** Het externe ankerpunt staat in `/tmp` en verdwijnt bij een
  herstart. Voor een blijvend ankerpunt: een volume en `AUDIT_CHECKPOINT_PATH`.
- **Pushberichten.** Werken pas met `VAPID_PRIVATE_KEY` en `VAPID_CONTACT`
  (`python manage.py generate_vapid_key`). Zonder staan meldingen alleen in de
  app.
- **Mail.** Zonder `EMAIL_HOST` is er geen "wachtwoord vergeten"; een beheerder
  maakt dan een herstellink onder Crew.
- **Foto's van de opbouw.** Een Railway-bucket in hetzelfde project, gekoppeld
  met verwijzingen (zo komt de sleutel nooit in beeld):
  `MEDIA_BUCKET=${{<bucket>.BUCKET}}`, `MEDIA_ENDPOINT=${{<bucket>.ENDPOINT}}`,
  `MEDIA_REGION=${{<bucket>.REGION}}`,
  `MEDIA_ACCESS_KEY_ID=${{<bucket>.ACCESS_KEY_ID}}` en
  `MEDIA_SECRET_ACCESS_KEY=${{<bucket>.SECRET_ACCESS_KEY}}`. Zet bij de bucket
  onder Settings › Browser access (CORS) een regel voor
  `https://crew.koz-festival.nl` (methoden POST en GET). Zegt het tabblad
  Credentials van de bucket dat hij path-style gebruikt, zet dan ook
  `MEDIA_PATH_STYLE=1`. Zonder deze variabelen staat het tabblad *Foto's* uit.
