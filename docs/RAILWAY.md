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
| `ALLOWED_HOSTS` | het domein, bijvoorbeeld `kozfestival-production.up.railway.app` |
| `CSRF_TRUSTED_ORIGINS` | `https://` + het domein |
| `PASSKEY_RP_ID` | het domein |
| `PASSKEY_ORIGIN` | `https://` + het domein |
| `PASSKEY_RP_NAME` | `KOZ Festival` |
| `TRUST_PROXY_HEADERS` | `1` |
| `TRUSTED_PROXY_IPS` | `100.64.0.0/10` (het interne netwerk van Railway) |
| `CLIENT_IP_HEADER` | hoeft niet: op Railway is `X-Real-IP` de standaard. Daaruit leest de app het adres van de bezoeker (voor limieten en het auditlog) |
| `SECURE_COOKIES` | `1` |
| `SECURE_SSL_REDIRECT` | `1` |
| `SECURE_HSTS_SECONDS` | `31536000` |
| `VISITOR_HOST` | het adres van de bezoekersapp, bijvoorbeeld `app.koz-festival.nl` (zie `docs/BEZOEKERS.md`); leeg = uit |
| `INITIAL_ADMIN_USERNAME` | `beheer` |
| `INITIAL_ADMIN_FULL_NAME` | naam van de eerste beheerder |
| `INITIAL_ADMIN_PASSWORD` | zelf kiezen, minstens 12 tekens; na de eerste start weer weghalen |

De eerste beheerder wordt alleen aangemaakt zolang er nog geen actieve
beheerder is, en alleen als `INITIAL_ADMIN_PASSWORD` is gezet.

De tabel `koz_installatie_geheim` hoort bij de installatie: gooi hem niet weg,
want stickers, pasjes en sessies hangen aan die sleutels.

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
