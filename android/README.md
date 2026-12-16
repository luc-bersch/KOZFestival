# FeestBouwers NFC-beheerapp

Native Kotlin-app voor Android 10+ (`minSdk 29`) met `IsoDep` reader mode.

De app:

1. opent uitsluitend vanuit een vijf minuten geldige deep link die in het webbeheer na recente admin-passkeybevestiging is gemaakt;
2. vraagt ook lokaal om sterke biometrie of de pincode, het patroon of
   wachtwoord van het beheertoestel;
3. vraagt de server na de fysieke tap om een nieuwe willekeurige AES-128 tagsleutel;
4. selecteert de NTAG 424 DNA NDEF-applicatie, voert EV2-authenticatie uit, vervangt fabrieks- of bestaande sleutels, schrijft de NDEF-URL, configureert UID/counter/SDMMAC-mirroring en vergrendelt de configuratie;
5. leest een dynamische proeftap en laat UID, teller en CMAC door de server valideren.

De server bewaart een duurzame sleuteltransitie totdat de proeftap slaagt. Een
mislukte of gedeeltelijke flow activeert de tag niet. De app detecteert per
sleutel of de overgang al is uitgevoerd. Ook na het verlopen van de tijdelijke
autorisatie kan beheer een nieuwe instellink maken die dezelfde onafgemaakte
transitie hervat. Na succesvolle serverafronding wordt bij een retry niet opnieuw
gepersonaliseerd. Zie `docs/archief/AUDIT_FIXES.md` voor de officiële protocolbronnen,
countergeneraties en de nog benodigde hardwareacceptatie.

De provisioning-API vervoert tagsleutels en accepteert daarom uitsluitend HTTPS. Bij gebruik via een server-IP moet het TLS-certificaat dat IP-adres als Subject Alternative Name bevatten en door het Android-toestel worden vertrouwd.

## Gesigneerde release bouwen

De signing-keystore hoort buiten de repository en wordt uitsluitend als build secret aangeleverd. Maak een nieuwe keystore bijvoorbeeld zo:

```bash
keytool -genkeypair -v \
  -keystore /secure/feestbouwers-release.jks \
  -alias feestbouwers \
  -keyalg RSA -keysize 4096 -validity 10000
```

Bewaar deze keystore en de wachtwoorden in een passwordmanager en back-up. Verlies betekent dat bestaande installaties niet met dezelfde app-identiteit kunnen worden bijgewerkt.

Bouwen kan vanuit Android Studio (JDK 17, Android SDK-platform 37 en
build-tools 36.0.0) of via:

```bash
cd android
export FEESTBOUWERS_KEYSTORE_FILE=/secure/release.jks
export FEESTBOUWERS_KEYSTORE_PASSWORD='...'
export FEESTBOUWERS_KEY_ALIAS='feestbouwers'
export FEESTBOUWERS_KEY_PASSWORD='...'
export FEESTBOUWERS_PROVISION_ORIGIN='https://feestbouwers.steeghs.cc'
./build-release.sh
```

Publiceer `app/build/outputs/apk/release/app-release.apk` via de read-only `ANDROID_APK_PATH`-mount van de webcontainer. Controleer vóór productie de signing certificate fingerprint, NXP EV2/SDM-testvectors en de volledige personalisatie op de daadwerkelijk ingekochte NTAG 424 DNA-revisie.

De toolchain is vastgezet en wordt gecontroleerd, zodat een gemanipuleerde
download de build breekt in plaats van stil mee te bouwen:

- `./gradlew` haalt Gradle 9.8.0 op en controleert de zip tegen
  `distributionSha256Sum` in `gradle/wrapper/gradle-wrapper.properties`;
- `gradle/verification-metadata.xml` bevat de SHA-256 van elke plugin en
  afhankelijkheid. Na het bijwerken van een versie opnieuw schrijven met
  `./gradlew --write-verification-metadata sha256 help :app:testDebugUnitTest :app:assembleDebug :app:assembleRelease`
  en het verschil nalopen voordat het wordt gecommit;
- `Dockerfile.build` controleert de commandline-tools-zip tegen een SHA-256 en
  staat op een digest van `gradle:9.8-jdk17`.

AGP 9 compileert Kotlin zelf; de Kotlin Gradle-plugin staat in
`build.gradle.kts` op 2.4.21 (CVE-2026-53914 is opgelost in 2.4.20).

Een reproduceerbare buildomgeving staat in `Dockerfile.build`. Unit-tests en
een debugbuild, zonder signing:

```bash
docker build -t feestbouwers-android-build -f android/Dockerfile.build android
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$PWD/android:/workspace/android" \
  feestbouwers-android-build ./gradlew --no-daemon :app:testDebugUnitTest :app:assembleDebug
```

Voor de gesigneerde release geldt: de draaiende
webcontainer krijgt de signingmap niet. Alleen de tijdelijke buildcontainer
krijgt `/run/android-signing` read-only en gebruikt:

```bash
docker build -t feestbouwers-android-build -f android/Dockerfile.build .
docker run --rm \
  -e FEESTBOUWERS_PROVISION_ORIGIN=https://feestbouwers.steeghs.cc \
  -v "$PWD:/workspace:rw" \
  -v "/beveiligd/android-signing:/run/android-signing:ro" \
  feestbouwers-android-build ./build-release-from-secrets.sh
```

De huidige release-identiteit heeft SHA-256-certificaatvingerafdruk:
`E3:C7:49:35:9F:6C:E4:6F:2F:05:E2:E2:84:FC:C4:2D:78:C3:8C:2A:E7:DB:2C:40:57:18:1C:B6:F4:65:FB:2C`.
Controleer deze waarde bij iedere later gebouwde release.

Een fysieke NTAG is niet nodig om de app te compileren of te signeren. Hij is wel nodig voor de laatste end-to-endtest van authenticatie, sleutelvervanging, SDM-configuratie en proeftap.

De release accepteert provisioning-, validatie- en SDM-adressen uitsluitend op
de origin uit `FEESTBOUWERS_PROVISION_ORIGIN`. Daardoor kan een vervalste deep
link geen tagsleutel naar een andere server laten sturen. Bouw voor een ander
productiedomein altijd een nieuwe release met exact die HTTPS-origin.
