# Backstage

De organisatie op een eigen adres: `backstage.koz-festival.nl`. De crew-app
(`crew.koz-festival.nl`) is voor vrijwilligers en gaat over uren en de
checklists van bouw en breek.
Het is één installatie en één database; elk adres toont alleen zijn eigen
schermen. De code staat in `festival/backstage.py`, de tests in
`festival/test_backstage.py`.

Zonder de variabele `BACKSTAGE_HOST` staat het uit en is alles zoals het was.

## Welk scherm waar

| Adres | Schermen |
| --- | --- |
| crew-app | Start, Klokken, Mijn uren, Activiteiten, Beschikbaarheid, Tegoeden, Bouw en breek (afvinken), Mijn account (toestel koppelen), inloggen |
| Backstage | Taken (Mijn week, Vooraf, Bouw en breek, Na afloop, Activiteiten), Sponsoring, Vrijkaarten, Contacten, Showdagen (Draaiboek, Programma, Bands, Shots en effecten), Overleg (Vergaderingen, Besluiten), Vraag het de app, Inrichting, Beheer (`/beheer/`: Overzicht, Planning, Crew, Tegoeden met Vergoedingen, Uitbetalen, Bezoekersapp, Instellingen, Apparaten), Controle (`/controle/`) |
| beide | Bouw en breek (`/organisatie/opbouw/`): de crew vinkt af in de crew-app, de organisatie zet klaar op Backstage |

Mijn week is precies `/organisatie/` (`BACKSTAGE_EXACT`), zodat de rest onder
`/organisatie/` zijn eigen plek houdt. De checklists staan in
`BOTH_PREFIXES`: op het crew-adres kun je er alleen afvinken, met de knop
Klaarzetten naar hetzelfde scherm op Backstage (`views_build.can_manage_here`).

De indeling gaat op het pad (`BACKSTAGE_PREFIXES`). Een oude link of
bladwijzer naar een scherm op het verkeerde adres gaat vanzelf door naar het
goede adres, met hetzelfde pad. Een formulier gaat daarbij niet mee.

Beheer (uren, accounts, uitbetalen), Vergoedingen en de controlerondes vragen
een bevestiging met een toestel (passkey). Dat kan op Backstage omdat de
passkeys voor het gedeelde domein gelden:

- `PASSKEY_RP_ID` = `koz-festival.nl` (niet `crew.koz-festival.nl`).
- `PASSKEY_ORIGIN` = `https://crew.koz-festival.nl`; het Backstage-adres komt
  er vanzelf bij (`settings.PASSKEY_ORIGINS`).
- Zolang `PASSKEY_RP_ID` die twee adressen niet dekt (`backstage.covers`),
  blijven Beheer, Controle en Vergoedingen op het crew-adres
  (`PASSKEY_PREFIXES`). Code en variabele kunnen dus in elke volgorde.
- De overstap van `crew.koz-festival.nl` naar `koz-festival.nl` trekt de oude
  passkeys in (`koz_passkeybeleid`, bij de start): ze werken op het nieuwe
  adres niet meer. Het moment staat in `passkey_rp_changed_at`; passkeys van
  daarvoor tellen niet als "eerder gekoppeld". Iedereen koppelt zijn toestel
  dus zelf opnieuw (Mijn account op het crew-adres), zonder herstel.
- De bevestiging geldt per adres en gaat niet mee met de overstap.
- Wie aanwezigheid controleert maar niet bij de organisatie hoort, mag op
  Backstage alleen de controlerondes zien.
- Links die buiten de app gebruikt worden (uitnodiging, wachtwoordlink,
  kiosk, poster, NFC-sticker) wijzen altijd naar het crew-adres, ook als ze
  op Backstage gemaakt worden (`uren.views.crew_absolute_uri`).

Een nieuw scherm voor de organisatie hoort onder een van de voorvoegsels in
`BACKSTAGE_PREFIXES`, of je voegt het voorvoegsel toe (ook in
`scripts/smoke.py`).

## Startscherm en menu

`/organisatie/backstage/` is het startscherm: de onderdelen ingedeeld als het
menu, met wat erbij hoort als knopje onder de regel, voor wie de module heeft. Het logo en de knop Start wijzen daarheen. De
onderbalk op een telefoon heeft vijf plaatsen (Start, Taken, Sponsors, Kaarten,
Shows); voor een beheerder staat Beheer op de plek van Kaarten. Vrijkaarten,
Contacten, Bezoekersapp, Overleg, Inrichting en Controle bereik je via Start,
als regel of als knopje.
Wat bij elkaar hoort, staat als tabbladen boven de pagina: bij Taken (met
Activiteiten), Showdagen en Overleg.

## Inloggen en de overstap

Inloggen kan alleen op het crew-adres. Wie daar is ingelogd en de module
Organisatie heeft, stapt met één tik over naar Backstage (de link Backstage in
het menu, bij Taken en op het startscherm) en hoeft niet opnieuw in te loggen.
Wie alleen de module Bands heeft, komt op Backstage alleen bij Bands.

Er is bewust geen gedeeld cookie voor heel `koz-festival.nl`: dat zou ook naar
de publiekssite en elk ander subdomein gaan. De overstap werkt zo:

1. Backstage zet in de browser een eigen cookie met een willekeurige waarde
   (`__Host-overstap`, tien minuten, HttpOnly) en stuurt door naar
   `crew…/overstap/`, met alleen de hash van die waarde.
2. Het crew-adres maakt, voor wie is ingelogd en op Backstage iets te zoeken
   heeft, een ondertekend kaartje, legt het vast (tabel `HandoffNonce`) en
   stuurt terug naar `backstage…/overstap/aankomst/`.
3. Backstage streept het kaartje af en wisselt het in voor een eigen sessie.

Wat het kaartje veilig maakt:

- het geldt één minuut en wordt bij de eerste aankomst afgestreept, ook als
  die wordt geweigerd. Een kaartje dat het crew-adres niet heeft vastgelegd,
  geldt niet, ook niet met een geldige ondertekening;
- het werkt alleen in de browser die bij stap 1 het cookie kreeg. Een kaartje
  dat uitlekt, is elders niets waard, en niemand kan een ander ongemerkt onder
  zijn eigen account laten werken;
- het vervalt als het account intussen is gedeactiveerd, zijn module kwijt is
  of een ander wachtwoord heeft;
- het leidt alleen naar een scherm van Backstage, nooit naar een ander adres.

De sessie op Backstage hangt aan de sessie op het crew-adres waarmee het
kaartje is gemaakt, en leeft zolang die bestaat. Afmelden op het crew-adres,
daar als iemand anders inloggen (een gedeelde laptop), een ander wachtwoord of
een verlopen sessie beëindigt dus ook Backstage; wie nog is ingelogd, stapt
bij de volgende klik vanzelf opnieuw over. Afmelden op Backstage meldt ook het
crew-adres af. Een sessie van Backstage geldt alleen op Backstage: wie haar
cookie op het crew-adres aanbiedt, is daar niemand en de sessie is weg. De
bevestiging met een toestel gaat niet mee. Wie zijn module
verliest, kan op Backstage meteen niets meer. Elke overstap staat in de
activiteit (*Overgestapt naar Backstage*).

Het sessiecookie heet in productie `__Host-sessionid`: de browser neemt het
alleen aan van het adres zelf, over https. Een ander subdomein van
`koz-festival.nl` kan er dus geen voor de crew-app of Backstage klaarzetten.

De inlogpagina en de afmeldknop zijn formulieren die naar het andere adres
doorverwijzen. Daarom staan met Backstage de twee eigen adressen in
`form-action` van de Content-Security-Policy; verder niets.

## Aanzetten

1. Railway, Settings, Networking: domein `backstage.koz-festival.nl`
   toevoegen (poort 3000). Bij de DNS-beheerder de CNAME zetten die Railway
   opgeeft.
2. Wacht tot `https://backstage.koz-festival.nl` antwoordt.
3. Variabele `BACKSTAGE_HOST` = `backstage.koz-festival.nl`. `CREW_HOST`
   moet al gezet zijn. `ALLOWED_HOSTS` hoeft niet te worden aangepast.
   Zet tegelijk `PASSKEY_RP_ID` op `koz-festival.nl` (zie boven).
4. Inrichting, Beveiliging meldt het adres. `scripts\koz_check.ps1 -Live`
   loopt Backstage vanzelf mee na.

Uitzetten: de variabele weghalen. Alles staat dan weer op het crew-adres.

Backstage is als eigen app op het beginscherm te zetten (naam *KOZ
Backstage*). Meldingen (push) horen bij het crew-adres.
