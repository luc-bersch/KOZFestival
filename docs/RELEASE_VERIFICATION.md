# Productie-uitrol en verificatie van 19 september 2026

## Uitgevoerde uitrol

De nieuwe web-, worker- en backup-images zijn gebouwd en uitgerold. De worker is
vóór de webmigratie gestopt en daarna opnieuw gestart. Alle drie services zijn
healthy; de webcontrole met `--require-worker` slaagt. Er is geen datareset
uitgevoerd.

De auditrelease wordt rechtstreeks op `main` vastgelegd en naar de bestaande
`hdd`-remote (`/mnt/hdd/git/FeestBouwers.git`) gepubliceerd. Er is geen aparte
featurebranch of pull request in deze werkwijze. De HDD-remote is een lokale
Git-kopie en geen off-host publicatie. Controleer de actuele toestand met
`git status --short --branch` en `git rev-list --left-right --count HEAD...hdd/main`.

Toegepaste urenmigraties: `0045_audit_fixes`, `0046_nfc_key_generations`,
`0047_financial_period_exclusion` en `0048_snapshot_award_notices`.

## Back-up en migratierepetitie

Voor de migratie is met de nieuwe backupcode dit archief gemaakt:

`feestbouwers-20260919T131945Z.sql.gz.enc`

De versleutelde kopie en checksum zijn op zowel de lokale opslag als de aparte
HDD gecontroleerd. Het archief is eerst in een nieuw aangemaakte
`feestbouwers_audit_rehearsal_20260919`-database hersteld. Alle vier migraties
slaagden daar; bestaande account-, uren-, grootboek- en auditrijen en het
grootboektotaal bleven behouden. Deze tijdelijke database is daarna verwijderd.

Ook de operationele `container_verify_restore.sh` is met het echte archief
geslaagd. De productiecontrole voor configuratie, back-ups en herstelbewijs
meldt geen problemen. `check --deploy`, `migrate --check` en `verify_audit`
slagen op de bijgewerkte installatie.

## Software- en toegangscontroles

- 647 backendtests en 71 subtests, 62 browsertests en 11 Android-tests slagen.
- De vijf aanvullende reviewerblockers zijn onafhankelijk opnieuw gecontroleerd
  en gesloten; het bewijs staat in `AUDIT_FIXES.md`.
- De echte TLS/SWAG-route naar `/inloggen/` geeft 200 met beveiligingsheaders.
  `/healthz` is via de publieke route afgeschermd met 404.
- De gepubliceerde App Links bevatten het juiste releasecertificaat.

## Androidrelease

De productiebuild gebruikt `https://feestbouwers.steeghs.cc`, package
`nl.feestbouwers.nfc`, versie 1.2.0 en versionCode 3. De tests zijn ook bij deze
build uitgevoerd. De APK is met de bestaande sleutel ondertekend en via APK
Signature Scheme v3 gecontroleerd.

Gepubliceerd bestand: `private/feestbouwers-nfc-release.apk`.

SHA-256 van de APK:
`8330102e91fca2539608345af299cc02d52e52945edcd7900e10df5f7b91a618`.

Certificaat-SHA-256:
`e3c749359f6ce46f2f05e2e284fcc42d78c38c2ae7db2c4057181cb6f465fb2c`.

Het vorige bestand is behouden met suffix `.pre-audit-20260919`. De nieuwe APK
is niet op een fysiek beheertoestel geïnstalleerd. Echte NTAG-personalisatie,
onderbreking/herstel, bankimport en aflevering door de pushproviders blijven
acceptatiecontroles op de gebruikte apparatuur en diensten.

## Uitgerolde images

- Web: `sha256:4dc2b01f9f650ce2c00183994d382adcf979939034c7f6ae97cf7de6643583ed`
- Worker: `sha256:288ccc763a0579b10dc5d5799a3f817bb71ec078708a8c8e452ec7482ead224b`
- Backup: `sha256:b0bd443585de2e34168b3f1afbf4ad07ab868fb84b03dddfc0fe230cb321c7b5`

De vorige images zijn lokaal behouden met tag `pre-audit-20260919`. Een eventuele
rollback moet ook de gewijzigde schema- en financiële betekenis meenemen.
