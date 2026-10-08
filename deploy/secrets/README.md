# Secrets voor de bind mount

Maak op de host de map uit `SECRETS_PATH` en plaats daarin bestanden die alleen
leesbaar zijn voor de beheerder en de Docker-service:

```text
postgres_password       willekeurig databasewachtwoord
django_secret_key       minimaal 50 willekeurige tekens
nfc_master_key          exact 32 willekeurige bytes als 64 hextekens
backup_encryption_key   exact 32 willekeurige bytes (64 hextekens); apart van database/NFC
initial_admin_password  sterk wachtwoord voor uitsluitend de eerste start
smtp_password           optioneel; wijs SMTP_PASSWORD_PATH naar dit bestand
vapid_private_key       optioneel; PEM voor web push, wijs VAPID_KEY_PATH hierheen
postgres_app_password   wachtwoord van de applicatierol (POSTGRES_APP_USER); wijs POSTGRES_APP_PASSWORD_PATH hierheen
rclone.conf             optioneel; rclone-remote voor de off-site back-up, wijs BACKUP_OFFSITE_RCLONE_CONFIG_PATH hierheen
android-signing/        afzonderlijke map voor de Android-release-identiteit
  android_release_keystore.jks
  android_keystore_password
```

Voorbeeld voor nieuwe willekeurige waarden:

```bash
# django_secret_key (minimaal 50 tekens):
openssl rand -base64 48
# nfc_master_key en backup_encryption_key (exact 32 bytes):
openssl rand -hex 32
```

De `backup_encryption_key` moet precies 32 bytes opleveren: gebruik
`openssl rand -hex 32` (64 hextekens) of `openssl rand -base64 32`. Een waarde
als `openssl rand -base64 36` levert 36 bytes en wordt geweigerd.

Maak elk bestand aan **voordat** de stack start. Wijst `VAPID_KEY_PATH` of
`SMTP_PASSWORD_PATH` naar een pad dat nog niet bestaat, dan maakt Docker daar
bij het starten een lege *map* van in plaats van te falen. De service komt dan
gewoon op, maar leest nooit een sleutel: web push blijft stil zonder foutmelding.
Herstellen kost een `rmdir`, het bestand aanmaken en
`docker compose rm -sf web worker` — een `restart` is niet genoeg, want het
mounttype ligt vast in de container.

De waarden mogen geen extra aanhalingstekens bevatten. Het
`initial_admin_password` wordt alleen gelezen als `INITIAL_ADMIN_USERNAME` nog
niet bestaat; een wijziging van dit bestand reset een bestaand wachtwoord niet.

Niet de hele map maar alleen de per service benodigde bestanden worden
read-only gekoppeld. Daardoor kan de draaiende webapp de Android-keystore en het
eenmalige bootstrapwachtwoord niet lezen. Neem secrets niet op in Git, een
Docker-image of een gewone databaseback-up. Bewaar vooral `nfc_master_key` en
`backup_encryption_key` afzonderlijk en versleuteld. Zonder de eerste sleutel
kunnen bestaande NFC-stickers niet meer worden gevalideerd; zonder de tweede
zijn databaseback-ups niet herstelbaar. De tweede back-upopslag hoort daarom
niet de enige kopie van de encryptiesleutel te bevatten.

Back-up ook de volledige map `android-signing` afzonderlijk en versleuteld.
Zonder dezelfde keystore kunnen reeds geïnstalleerde exemplaren van de NFC-app
niet onder dezelfde app-identiteit worden bijgewerkt. De buildcontainer krijgt
uitsluitend deze submap als read-only mount en nooit de overige applicatiesecrets.
