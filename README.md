# FeestBouwers

Nederlandstalige Django 5.2-PWA voor fraudebestendige vrijwilligersuren met NTAG 424 DNA SUN/SDM, roterende kiosk-QR's, WebAuthn-passkeys, een rooster, presentierondes, goedkeuringsflows, risicosignalering, meldingen, exports en een hash-gekoppeld auditlog.

Vrijwilligers zonder smartphone klokken met een pasje op een leesstation bij de ingang — dezelfde NTAG 424 DNA-chip als de stickers, maar dan als kaart. Zie [docs/GEBRUIK.md](docs/GEBRUIK.md#pasjes).

Verdiende uren zijn om te zetten in tegoeden — tickets, munten of geld — met eigen regels per tegoedsoort, speciale dagen, een grootboek voor correcties en uitkeringen, en een SEPA-batchbestand voor de bank. Zie [docs/GEBRUIK.md](docs/GEBRUIK.md#tegoeden) voor de bediening en [docs/DESIGN.md](docs/DESIGN.md#tegoeden) voor het waarom.

De interface is in de huisstijl van KOZ Festival en primair voor de telefoon
gemaakt: een menubalk onderin (Klokken, Mijn uren, Check, Beheer, Ik) en de
scanknop binnen bereik van de duim. Opengevouwen of op een tablet krijgen
pagina's twee kolommen en echte tabellen; op een laptop staat de navigatie in
een zijbalk links. De afspraken staan in [docs/UI.md](docs/UI.md). Logo, pictogram en naam zijn per installatie in te stellen onder
Beheer → Platform.

De responsive interface volgt automatisch de lichte of donkere
systeeminstelling van de browser via `prefers-color-scheme`. Er is bewust geen
aparte schakelaar in de app; de kioskweergave behoudt altijd haar contrastrijke
donkerblauwe scanmodus.

Voor de weergave op een telefoon gelden drie afspraken, alle drie afgedekt door
de Playwright-suite:

- geen enkele pagina scrollt zijwaarts, ook niet wanneer een popover openstaat;
- ieder bedienbaar element haalt minimaal 44×44 CSS-pixels;
- een formulierpaneel sluit af met een knop over de volle panelbreedte
  (`.form-panel > .button.primary`). Knoppen die genest in een groep staan,
  zoals *Filteren* en *Wissen*, houden hun eigen breedte.

Tabbladen hebben korte namen en lopen op een smal scherm door naar een tweede
regel; ze worden nooit afgekapt.

Sinds 1.12.0 meet de suite ook boven de telefoonbreedte, want daar zaten de
zwaarste fouten van de UI-audit van 9 oktober 2026: Mijn account op 390,
844×390 (liggend), 820 en 1440 px, en tabellen op 820, 1024 en 1440 px. Tabellen
passen in hun kolom, en een
tabel die toch zijwaarts moet scrollen, toont een schaduwrand en is met het
toetsenbord bereikbaar. De raakvlakken van 44×44 worden ook op 820 px gemeten.
Tabellen staan alleen onder 640 px als kaarten; vanaf 640 px (opengevouwen
OnePlus Open, 680 px breed, en tablets) zijn het echte tabellen.

## Bediening

Alle vier de projecten op deze host delen dezelfde commando's. `make help` geeft
het overzicht.

| Commando | Doet |
|---|---|
| `make up` | back-up, bouwen, starten en verifiëren via `scripts/deploy.sh` |
| `make down` | stack stoppen |
| `make ps` / `make logs` | status en logs |
| `make gate` | de poort die vóór een push moet slagen |
| `make hooks` | de pre-push hook installeren (eenmalig per kloon) |
| `make backup` | nu een back-up maken |
| `make restore` | toont het herstelcommando met de juiste argumenten |
| `make preflight` | productiecontrole: configuratie, back-ups en herstelbewijs |
| `make verify-restore` | hersteltest op de nieuwste back-up — draai dit elk kwartaal |
| `make reset` | alle instance data wissen voor een verse instantie (`ARGS=--with-backups` wist ook de lokale back-ups; `secrets/` en de off-host back-upmap blijven altijd staan) |
| `make swag` | proxy-conf naar SWAG kopiëren en herladen |
| `make deploy` | hetzelfde als `make up` |

### Hoe SWAG deze site serveert

De proxy-conf in [`deploy/swag/`](deploy/swag/) is **leidend**. Het label
`swag=disable` in `compose.yaml` staat er bewust: met `swag=enable` zou
swag-auto-proxy een eigen conf genereren in `/etc/nginx/http.d/`, en nginx laadt
die **vóór** `/config/nginx/proxy-confs/`. Bij een dubbele `server_name` wint de
eerste, dus de handgeschreven conf zou stil genegeerd worden — nginx meldt dan
alleen `conflicting server name ... ignored`.

De overige `swag_*`-labels blijven staan omdat ze documenteren waar de app hangt,
maar ze doen niets meer.

Installeren of bijwerken na een wijziging:

```bash
make swag     # kopieert proxy-, TLS- en logprofiel, draait nginx -t, herlaadt
```

Dat draait eerst `nginx -t` en herlaadt pas als die slaagt, zodat een fout in de
conf de proxy nooit onderuithaalt. **Let op:** dit schrijft buiten deze repo
(standaard `/data/AppData/SWAG`, aan te passen met `SWAG_DIR`).

Wat de conf toevoegt bovenop een kale proxy:

- een **404 op `/healthz`**, zodat de status van de achtergrondworker niet vanaf internet te bevragen is;
- **IP-rate-limits** op nginx-niveau, strenger op de inlog- en registratiepaden;
- een uitzondering voor **`/.well-known/assetlinks.json`**, dat Android zonder redirect en zonder security-headers moet kunnen ophalen om de App Link van de NFC-app te verifiëren.

Er is een **eigen TLS-profiel** (`feestbouwers.ssl.conf`) in plaats van SWAGs algemene
`ssl.conf`. Dat moet: het algemene profiel voegt `Referrer-Policy`,
`X-Frame-Options` en `X-Content-Type-Options` toe terwijl de applicatie die
óók stuurt. De browser krijgt ze dan dubbel en gebruikt de laatste — die van
SWAG. Het eigen profiel houdt bovendien `X-Frame-Options` op `DENY`, strenger dan
SWAGs algemene `SAMEORIGIN`.

Het IP van SWAG op `data_default` staat **twee keer** vastgelegd: in de compose
van de SWAG-stack (`ipv4_address`) en hier in `TRUSTED_PROXY_IPS`. Lopen die
uiteen, dan gooit de app de forwarded headers weg en ontstaat een redirect-lus
over de hele site — die `/healthz` niet ziet, want dat pad is vrijgesteld van de
HTTPS-redirect. `scripts/deploy.sh` vergelijkt de twee bij elke deploy en
waarschuwt; zie [docs/DEPLOY.md](docs/DEPLOY.md#hoe-de-app-bereikbaar-wordt)
voor het volledige verhaal.

---

## Verder lezen

| Document | Waarover |
|---|---|
| [docs/GEBRUIK.md](docs/GEBRUIK.md) | de app bedienen: passkeys, rooster, uren, signalen, beheer |
| [docs/DEPLOY.md](docs/DEPLOY.md) | productie: bereikbaarheid, migraties, back-up, runbook |
| [docs/DESIGN.md](docs/DESIGN.md) | hoe de fraudebestendigheid werkt en waarom |
| [docs/DEV.md](docs/DEV.md) | lokaal draaien, tests, de poort |
| [docs/UI.md](docs/UI.md) | hoe schermen eruitzien: schermklassen, knoppen, lijsten, tekst |
