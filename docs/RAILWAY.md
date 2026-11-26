# KOZ Festival op Railway

De app draait op Railway als één service naast een PostgreSQL-database. Een
push naar `main` van `luc-bersch/kozfestival` rolt automatisch uit.
`railway.json` bepaalt de build (de `Dockerfile`) en de start
(`scripts/railway_start.sh`: migraties, eerste beheerder, huisstijl, worker,
taakherinneringen en de webserver).

## Variabelen van de service

Geheimen laat je Railway zelf maken met `${{ secret(...) }}`; dan hoeft niemand
ze te kennen of over te typen.

| Naam | Waarde |
|---|---|
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` |
| `DJANGO_SECRET_KEY` | `${{ secret(64) }}` |
| `NFC_MASTER_KEY` | `${{ secret(64, "0123456789abcdef") }}` |
| `DEBUG` | `0` |
| `ALLOWED_HOSTS` | het domein, bijvoorbeeld `kozfestival-production.up.railway.app` |
| `CSRF_TRUSTED_ORIGINS` | `https://` + het domein |
| `PASSKEY_RP_ID` | het domein |
| `PASSKEY_ORIGIN` | `https://` + het domein |
| `PASSKEY_RP_NAME` | `KOZ Festival` |
| `TRUST_PROXY_HEADERS` | `1` |
| `TRUSTED_PROXY_IPS` | `100.64.0.0/10` (het interne netwerk van Railway) |
| `SECURE_COOKIES` | `1` |
| `SECURE_SSL_REDIRECT` | `1` |
| `SECURE_HSTS_SECONDS` | `31536000` |
| `INITIAL_ADMIN_USERNAME` | `beheer` |
| `INITIAL_ADMIN_FULL_NAME` | naam van de eerste beheerder |
| `INITIAL_ADMIN_PASSWORD` | `${{ secret(24) }}`; daarna in de app wijzigen |

De eerste beheerder wordt alleen aangemaakt zolang er nog geen actieve
beheerder is. Het wachtwoord lees je af bij de variabelen in Railway.

Verander `NFC_MASTER_KEY` en `DJANGO_SECRET_KEY` daarna nooit meer: stickers,
pasjes en sessies hangen eraan.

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
