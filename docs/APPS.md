# De apps in de App Store en de Play Store

Naast de webapps (PWA) komen er twee apps in de stores:

| App | Map | App-id | Opent |
| --- | --- | --- | --- |
| **KOZ Festival** (bezoekers) | `apps/bezoekers` | `nl.kozfestival.app` | https://app.koz-festival.nl |
| **KOZ Crew** (crew en Backstage) | `apps/crew` | `nl.kozfestival.crew` | https://crew.koz-festival.nl, en Backstage |

Het zijn omhulsels (Capacitor) om de bestaande sites: de app laadt de site
van de server. Een nieuwe functie op de site staat dus meteen in de app, zonder
nieuwe versie in de store. Alleen als er iets aan de app zelf verandert (icoon,
naam, een plugin) moet er een nieuwe versie naar de stores.

## Wat de app extra kan

- **Pushmeldingen via Apple en Google** (Firebase Cloud Messaging). Die komen
  betrouwbaarder aan dan webpush, ook op iPhones zonder dat iemand de site op
  het beginscherm hoeft te zetten. De app meldt zich aan met het adres
  `fcm:<token>` op dezelfde routes als de browser (`/api/push` in de
  bezoekersapp, `/api/push/aanmelden/` op crew); de server stuurt er de titel
  en tekst zelf mee (`uren/push_native.py`).
- **Offline**: de bezoekersapp werkt na de eerste keer openen zonder internet
  (dezelfde service worker als de PWA). Op iPhones mag dat alleen voor de
  domeinen in `WKAppBoundDomains` (Info.plist). Zonder verbinding bij de
  allereerste start toont de app `www/offline.html`.
- **Inloggen met een passkey** in de crew-app: dat werkt alleen als de
  koppelbestanden kloppen (zie onder).

Privacy: in de browser krijgen Apple en Google alleen een seintje; in de app
gaat de tekst van de melding via hun servers. Dat staat in de privacytekst van
beide apps.

## Wat Luc moet regelen (eenmalig)

Accounts en sleutels maakt Claude niet aan; die horen bij KOZ.

1. **Apple Developer Program** op naam van de stichting (organisatie, € 99 per
   jaar; daarvoor is een D-U-N-S-nummer nodig, gratis aan te vragen via Apple).
   Noteer de **Team ID**.
2. **Google Play Console** voor de stichting (eenmalig $ 25, met
   identiteitscontrole van de organisatie).
3. **Firebase-project** "KOZ Festival" (console.firebase.google.com):
   - voeg vier apps toe: Android `nl.kozfestival.app` en `nl.kozfestival.crew`,
     iOS met dezelfde twee bundel-id's;
   - zet Google Analytics **uit** (niet nodig, en scheelt een privacyvraag);
   - upload bij Project settings, Cloud Messaging de **APNs-sleutel** (.p8,
     gemaakt in Apple Developer onder Keys, met Apple Push Notifications);
   - maak bij Project settings, Service accounts een **privésleutel** (JSON).
4. **Railway**, variabele `FCM_SERVICE_ACCOUNT` = de hele inhoud van dat
   JSON-bestand. Zonder die variabele stuurt de server niets naar de apps (de
   browsers blijven gewoon werken).
5. **Ondertekensleutel voor Android** (keystore): één keer maken en bewaren in
   de kluis; kwijt = nooit meer een update van dezelfde app. Of laat Google
   Play App Signing de echte sleutel bewaren en gebruik dit als uploadsleutel.
6. **GitHub, Settings, Secrets and variables, Actions**, deze geheimen:

   | Geheim | Inhoud |
   | --- | --- |
   | `BEZOEKERS_GOOGLE_SERVICES_JSON`, `CREW_GOOGLE_SERVICES_JSON` | `google-services.json` per Android-app uit Firebase |
   | `BEZOEKERS_GOOGLE_SERVICE_INFO_PLIST`, `CREW_GOOGLE_SERVICE_INFO_PLIST` | `GoogleService-Info.plist` per iOS-app uit Firebase |
   | `ANDROID_KEYSTORE_BASE64` | de keystore, base64 |
   | `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` | wachtwoord en naam van de sleutel |
   | `APP_STORE_CONNECT_KEY_P8`, `APP_STORE_CONNECT_KEY_ID`, `APP_STORE_CONNECT_ISSUER_ID` | API-sleutel van App Store Connect (Users and Access, Integrations, rol App Manager) |
   | `APPLE_TEAM_ID` | de Team ID uit stap 1 |

7. **Koppelbestanden voor passkeys** (crew-app). Passkeys horen bij
   `koz-festival.nl` (`PASSKEY_RP_ID`), dus de bestanden moeten óók op de
   WordPress-site staan:
   - Railway: `CREW_APP_ANDROID_FINGERPRINTS` (SHA-256 van het
     ondertekencertificaat uit Play Console, App integrity) en
     `CREW_APP_IOS_IDS` (`<TeamID>.nl.kozfestival.crew`). Dan serveert crew
     `/.well-known/assetlinks.json` en `/.well-known/apple-app-site-association`.
   - Dezelfde twee bestanden op `https://koz-festival.nl/.well-known/`, zonder
     doorverwijzing en als `application/json`. Kopieer de inhoud van de crew-versie.

## Een versie bouwen

GitHub, Actions, **Apps bouwen**, Run workflow: kies de app, het platform en
het versienummer. Android levert een ondertekend `.aab` als download (upload
dat in Play Console); iOS gaat rechtstreeks naar App Store Connect (TestFlight).

Lokaal, zonder accounts, kan alleen een proefversie voor Android:

```powershell
docker build -t koz-apps-android -f apps/Dockerfile.android apps
docker run --rm -u root -v "${PWD}/apps/bezoekers:/app" -w /app/android koz-apps-android ./gradlew assembleDebug
```

Na een wijziging in `capacitor.config.json` of een plugin: `npm ci` en
`npx cap sync` in de map van de app (Node 24 of nieuwer).

## Indienen bij de stores

- **Apple** kijkt streng naar apps die "alleen een website" zijn (richtlijn
  4.2). Benoem bij het indienen wat de app extra doet: pushmeldingen,
  offline timetable, favorieten met herinneringen. De crew-app kan als
  **Unlisted App** (alleen via een link te vinden) of via TestFlight; dan geldt
  die toets minder zwaar.
- **Google** vraagt de Data safety-vragenlijst: geen gegevens verkocht, het
  gebruik wordt anoniem geteld (zie docs/BEZOEKERS.md), pushtokens voor
  meldingen.
- Privacyverklaring: https://app.koz-festival.nl (Privacy in de app) en de
  privacypagina van crew.
- Iconen en opstartschermen: `apps/<app>/assets/`; opnieuw maken met
  `npx @capacitor/assets generate`.
