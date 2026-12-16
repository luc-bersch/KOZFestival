# Afhandeling van de audits

## Audit van 8 oktober 2026

Twintig bevindingen (FB-001 t/m FB-020): vijf middel, elf laag, vier info. Alle
twintig zijn afgehandeld; de vier reproducties uit de audit zijn
regressietests geworden. Per bevinding één commit (FB-015 en FB-016 samen),
met het bevindings-ID in de commitbody.

| ID | Afhandeling | Tests |
|---|---|---|
| FB-001 | Teruggedraaide ronde: geen pain.001 meer (server-side, gelogd), wel een niet-indienbaar CSV-overzicht. Eerste download vastgelegd onder dezelfde rijvergrendeling als terugdraaien; daarna vraagt terugdraaien een bankweigering. Migratie `0049` vult bestaande downloads aan uit het auditlog. | `test_payout_reversal_file.py`, interleaving in `test_financial_interleavings.py`, migratie in `test_financial_migration.py` |
| FB-002 | Functiescheiding in klokken, handmatige uren, controleur-uitklok, `entry_approve`, bulk en `admin_entry_edit`; alleen de enige actieve beheerder met reden, auditregel en hoog signaal. | `test_admin_self_approval.py` |
| FB-003 | Hashversie 2 (positie + tijdstip), verzegeling van versie-1-tijdstippen in migratie `0050`, databasewachters (alleen prefix, alleen via SECURITY DEFINER-functie met ondergrens van een jaar, anker alleen via die functie), aparte applicatierol, `migrate`-service, extern ankerpunt met periodieke controle en melding. | `test_audit_chain_integrity.py` (met een echte PostgreSQL-rol) |
| FB-004 | Stilte per sticker vastgelegd; tap na lange stilte → aandachtspunt; sticker-in/sticker-uit zonder presentiecontrole → beoordeling; twee signalen; restrisico in DESIGN.md. | `test_nfc_freshness.py` |
| FB-005 | Django 5.2.18, locks opnieuw gecompileerd; poortstap 9 meldt nieuwere Django-patches. | `test_dependency_floor.py` |
| FB-006 | `escapejs` uit alle `data-confirm`-attributen. | `test_ui_findings_20261008.py` |
| FB-007 | Formulevoorvoegsels: tab, CR, volle breedte, met spaties ervoor. | `test_export_formula_prefixes.py` |
| FB-008 | Eindlabel "Pasje". | `test_source_labels.py` |
| FB-009 | Pollen vanuit Python in plaats van `wait_for_function` onder de CSP. | e2e `test_kiosk_isolation.py`, 3× achter elkaar groen |
| FB-010 | Kotlin 2.4.21, AGP 9.4.1, Gradle 9.8.0 met wrapperchecksum, verificatiemetadata, core-ktx 1.19.1, gecontroleerde SDK-zip. | 11 Android-unittests en debugbuild in een buildcontainer met lege cache |
| FB-011 | Grenzen, `read_only` + tmpfs, `cap_drop` voor backup, geen Gunicorn-beheersocket, dode `.env`-sleutels weg. | `test_compose_hardening.py`, plus het echte image alleen-lezen gestart |
| FB-012 | Kleuren als classes, htmx zonder inline stijlen, `style-src 'self'`. | `test_customization.py`, `test_ui_findings_20261008.py`, e2e `test_csp_styles.py` |
| FB-013 | 44×44 voor merklink, footer, tekstlinks, checkboxlabels en inline links. | e2e `test_touch_targets.py` over 29 pagina's |
| FB-014 | Kiosk-eyebrow #ff9b76 (6,4:1), badge *Lopend* #9a3a1e (5,6:1). | e2e `test_contrast.py` |
| FB-015 | Eigen `auto_id` voor het filter op het rooster. | `test_ui_findings_20261008.py`, e2e duplicate-id-rondgang |
| FB-016 | Merklink zonder `aria-label`, slogan `aria-hidden`; lijstknop hernoemd. | idem, e2e naamcontrole |
| FB-017 | `j b` in plaats van `d M`. | `test_ui_findings_20261008.py` |
| FB-018 | Optionele off-site kopie met rclone, uit tot ingesteld; luide fout, healthcheck en preflight. | `test_backup_offsite.py`, plus het echte back-upimage tegen rclone's local-backend |
| FB-019 | `sys.executable -m gunicorn`. | `test_request_logging.py` zonder venv op PATH |
| FB-020 | Meldingenstrook als templateblok, leeg op klokbevestiging en foutpagina's. | `test_ui_findings_20261008.py` |

Wat in productie moet gebeuren — databaserol, rechten, de map voor het
ankerpunt, `.env` — staat in DEPLOY.md onder *Databaserollen* en
*Auditketen*. De off-site bestemming (FB-018) is een open keuze.

## Vervolgaudit van 27 september 2026

### FB-1 en FB-3 — uitgegeven autorisaties en wachtwoordherstel

Uitnodigingen en beheerresetgrants controleren bij gebruik de actuele
beheerrechten en actieve status van hun uitgever. Resetgrants controleren ook
de actieve status en badge-onlybeperking van de ontvanger. `User.save` trekt
uitgegeven uitnodigingen, resetgrants en NFC-insteltokens atomair in zodra de
uitgever geen actieve beheerder meer is. Een latere deblokkering of promotie
herstelt die autorisaties niet. Ook bij het reactiveren van een al vóór deze
release inactieve uitgever worden diens oude autorisaties gesloten.

Iedere opgeslagen wachtwoordwijziging trekt open resetgrants voor het account
in. De gewone Django-e-mailreset gebruikt nu dezelfde domeintransactie als
beheerherstel en controleert het token opnieuw op de actuele, vergrendelde
gebruiker. Daardoor kan een aanvraag die al vóór een concurrerende reset was
gevalideerd niet alsnog het nieuwe wachtwoord overschrijven. Een geweigerde
reset verandert het wachtwoord niet; rollback herstelt ook de grantstatus.

`test_authorisation_revocation.py` reproduceerde blokkeren/deblokkeren,
degraderen/promoveren, accountverwijdering, ontbrekende issuer-checks en een
e-mailreset waarna een losse grant nog werkte. PostgreSQL-interleavings
controleren beide volgorden van e-mail-/grantreset, twee e-mailresets en
intrekking van de uitgever tegenover grantgebruik. De tweede schrijver wordt
daadwerkelijk als wachtend op een databasevergrendeling waargenomen. Alle
regressies slagen na herstel. Er is geen nieuwe schemamigratie nodig.

### FB-2 — alleen een werkelijke uitbetaling zet de periode vast

`create_batch` berekent de preview vóór het vastleggen van waarderingsbeleid.
Alleen accounts met een uitbetalingsregel krijgen een snapshot, onder dezelfde
domeinlock en in dezelfde transactie als bankronde en afboeking. Mislukt de
SEPA-validatie, dan worden ook de snapshots teruggedraaid. Een no-op, nulsaldo,
ontbrekende uitbetaalbare soort of onbruikbare bankrekening zet niets vast.

Aanvulling op de audit: de preview controleerde ook de actieve gebruikersstatus
niet. Een geblokkeerd account met geldige bankgegevens werd daadwerkelijk
meegenomen; de regressie gaf €10 in plaats van €5. Zulke accounts staan nu bij
de geweigerde kandidaten en krijgen geen snapshot. Hun aanspraak blijft wel
bestaan. `test_payout_snapshot_scope.py` bewijst bovendien dat een latere
tariefwijziging voor niet-betaalde accounts doorwerkt, terwijl een betaalde
deelnemer op saldo nul blijft en niet dubbel wordt betaald. De bestaande vier
financiële PostgreSQL-interleavings blijven groen. Bestaande snapshots worden
niet verwijderd: zij kunnen een geldige eerdere financiële afsluiting vastleggen.

### FB-4 en FB-5 — logs en HTTP-caches

De oorspronkelijke Gunicorn-start is daadwerkelijk met synthetische token-URL's
aangeroepen; de canary verscheen in paden, querystrings, Referer en User-Agent.
Dockerfile en Compose gebruiken nu dezelfde `RouteLogger`, met vaste
Django-routenamen en een veilige fallback voor onbekende paden. Django-requestlogs
worden eveneens geredigeerd. De subprocessregressie controleert ook een
misvormde HTTP-header en een geforceerde fout buiten Django, zodat Gunicorns
eigen warning- en exceptionpaden niet alsnog tokens loggen.

De echte SWAG-snippets gebruiken vaste routegroepen voor HTTP-redirects en TLS.
Het niet-redigeerbare nginx-foutlog wordt per site onderdrukt; veilige
accesslogs bewaren ook 4xx/5xx en upstreamstatussen. `make swag` kopieert het
nieuwe logprofiel mee. `scripts/test_proxy_logging.py` draait deze configuratie
in een eigen container met synthetische TLS/upstream, controleert `nginx -t` en
test acht tokenroutes plus 200/301/404/429/502. Zowel het lokale nginx-image als
het lokale SWAG-image slaagden; de overgeërfde combined-accesslog bleef leeg.

De centrale headermiddleware geeft alle dynamische responses
`private, no-store, no-cache, max-age=0`, met alleen expliciet publieke
infrastructuur en statische bestanden als uitzondering. De regressies
reproduceerden ontbrekende headers bij bank-XML, acht combinaties van
eigen/beheer-uren/tegoedexports in CSV/XLSX, en weigeringen/foutpaden. Alle
slagen na herstel. De volledige actuele resultaten en uitrolstappen staan
bovenaan `RELEASE_VERIFICATION.md`; de historische resultaten hieronder zijn
geen nieuwe productie- of hardwareacceptatie.

## Eerdere audit: 22 punten en vijf reviewblockers

De latere productie-uitrol, echte back-up-/migratieproeven en ondertekende
Androidrelease zijn vastgelegd in `RELEASE_VERIFICATION.md`. Onderstaande
beschrijving documenteert de voorafgaande geïsoleerde implementatie en tests.

Deze wijziging is voorbereid zonder productie-uitrol, datareset of toegang tot
bestaande databases, secrets, `.env` of back-ups. Verificatie gebruikt uitsluitend
nieuwe `audit-feest-*`-containers en artefacten onder
`/tmp/opencode/feestbouwers-fixes`.

## Financiële betekenis

Verdienregels gelden voor het tijdvak waarin is gewerkt. Een einddatum beëindigt
de opbouw en boekt geen bestaande aanspraak af. De berekening gebruikt resterende
tijdsegmenten; overlappende uitsluitingen vormen een unie.

Bij de eerste bankronde, afsluiting of retentiecompactie van een urenperiode
worden de volledige waarderingsregels, voorwaarden, speciale dagen en eenheden
vastgelegd in een onveranderbare `FinancialPolicyVersion`. Een `FinancialPeriod`
verbindt die versie aan gebruiker en urenperiode. Vanaf dat moment blijven die
voorwaarden voor die periode gelden; wijzigingen in het regelbeheer gelden voor
nog niet vastgezette perioden. Sluit een periode af voordat nieuwe tarieven op
het werk van dezelfde vrijwilligers moeten gaan gelden.

Een correctie van afgesloten uren wordt opnieuw berekend met de vastgelegde
versie. Het verschil wordt als zichtbare, ondertekende grootboekregel geboekt,
met verwijzing naar de urenregistratie en de reden. De originele bevriezing wordt
niet overschreven. Herhaling zonder verschil boekt niets. Deze herwaardering zit
in het opslaan van bestaande uren en geldt ook voor late aanwezigheidscontroles
en herbeoordelingen. De toenmalige uitsluiting van tegoeden en de absolute
datumgrenzen in de oorspronkelijke tijdzone blijven onderdeel van de waardering.
De optionele Django-admin toont uren alleen-lezen; bedrijfswijzigingen verlopen
via de volledige applicatiebeheerflow met revisies en financiële verwerking.

Retentie verwijdert de individuele uren, notities en bewijzen. Voor de financiële
berekening blijven uitsluitend geaggregeerde minuten per grens van de
waarderingsregels en voldane tijdstipvoorwaarden bewaard. Die gegevens bevatten
geen individuele kloktijdstippen, namen, notities of chipgegevens. Verlopen
grootboekregels worden per soort, periode en boekingstype gecompacteerd tot
openingssaldi. Positieve aanspraken, negatieve saldi en reeds uitgekeerde bedragen
blijven daardoor behouden. Ook jongere tegenboekingen bij een verlopen bankronde
worden meegenomen in die compactie.

### Bestaande historie

Migratie `0045_audit_fixes` neemt bestaande bevriezingen over als historische
perioden met hun bestaande bedragen. Zij verzint geen ontbrekende tariefhistorie.
Een dergelijke legacyperiode heeft `policy=NULL`; automatisch herwaarderen van
oude uren wordt dan geweigerd met uitleg. Voor die bestaande historie is een
gecontroleerde reconstructie van de oorspronkelijke voorwaarden nodig voordat
een automatische verschilberekening mogelijk is. De migratie wijzigt geen
bestaande bedragen, urenperioden of accounts en verwijdert geen gegevens.

### Transacties

De lockvolgorde is domeinlock → account-/registratierijen → auditketen.
Bedrijfsmutaties, saldoberekeningen, batchaanmaak en retentie delen dezelfde
PostgreSQL-advisory transaction lock. Dat serialiseert schrijvers bewust; de
gebruikelijke pure paginaqueries blijven parallel. Wachtwoordverificatie en
externe pushaflevering houden de domeinlock niet vast. De interleavingtests
controleren via `pg_stat_activity` dat de tweede schrijver echt geblokkeerd is
voordat de eerste wordt vrijgegeven.

## Vervolgreview: vijf gereproduceerde blockers

Een onafhankelijke reviewer vond na de eerste herstelronde vijf concrete
tekortkomingen die de toenmalige tests niet afdekten. De eerdere groene runs
waren dus geen bewijs dat deze combinaties goed werkten. Deze vervolgfixes zijn
eerst met falende regressies gereproduceerd en daarna opnieuw geverifieerd.
Dit document beschrijft de eigen herstel- en verificatieronde; een onafhankelijke
herbeoordeling van deze laatste wijzigingen is nog niet uitgevoerd.

| Reviewpunt | Oorzaak en herstel | Regressiebewijs |
|---|---|---|
| R1: opnieuw afronden na clipping | Een afgeknipte registratie kreeg ten onrechte een nieuwe minutenverdeling. De berekening bewaart nu de oorspronkelijke begin/eindbasis en netto minuten bij iedere clip en kopie. Alle vensters gebruiken dezelfde cumulatieve functie `F(eind) - F(begin)`, met gehele microseconden. Ook gedeeltelijk verbruik gebruikt die oorspronkelijke basis. | `test_review_blockers.py`: nacht 23:00–07:00, pauze 31, regel vanaf middernacht, venster 00:00–02:21, drempel 2,20 uur. Dat venster heeft **132 minuten**, dus terecht **€100 vóór én na retentie**, bij zowel optellen als hoogste-regel. Ook gedeeltelijk verbruik wordt getest. |
| R2: melding verwijst naar verwijderde regel | Meldingen worden geïdentificeerd door een blijvende `rule_identity`; de relatie met de nog bestaande bewerkbare regel is optioneel en wordt `NULL` bij verwijderen. De unieke grens blijft gebruiker + oorspronkelijke regelidentiteit + urenperiode. | Twee volledige goedkeuringsflows met echte PostgreSQL-commits: regel verwijderd vóór het behalen, en verwijderd nadat de eerste melding al bestaat. Goedkeuring commit en de melding verschijnt slechts eenmaal. Een migratietest controleert behoud van bestaande marker, identiteit en tijdstip. |
| R3: nieuwe grootboeksoort verdwijnt | De historische snapshot begrenst de **verdienregels**, niet de verzameling rekeningsoorten. Historische soorten worden gecombineerd met actuele soorten; nieuwe soorten krijgen geen historische verdienregels, maar hun boekingen tellen wel mee. Expliciete filters blijven gelden, ook bij hergebruikte contexten. | Vastgezette periode → nieuwe geldsoort + nieuwe regel → correctie +€25. Saldo €25, verdiend €0; gecontroleerd zonder filter, met typefilter, met gefilterde en eerder opgebouwde context, via CSV-export en echte batchaanmaak. Ook een inactieve soort met schuld blijft zichtbaar. |
| R4: behouden uren ontbreken bij kandidaten | `accounts_with_credits()` neemt nu ook financiële perioden met behouden input in de **huidige** urenperiode mee. Daardoor delen de export en bankpreview dezelfde complete accountselectie. | €50 uitsluitend uit oude uren, geen grootboek: na retentie geen `TimeEntry` meer, toch saldo/export/kandidaat €50. Een echte bankronde betaalt eenmaal €50; daarna saldo nul en geen tweede kandidaat. |
| R5: vertraagde response of leesfout lekt vorige persoon | Iedere kaartpresentatie maakt onmiddellijk een nieuwe UI-generatie en wist naam, details, saldo en keuzes, vóór parsing of busy-controle. Dat geldt ook voor onleesbare, onbekende en misvormde kaarten. Verouderde responses worden genegeerd en oude callbacks kunnen geen verzoek meer versturen. Een nieuwe scan tijdens een lopend verzoek wordt niet stilzwijgend in de wachtrij gezet. | Twaalf Chromium-scenario's: vertraagde keuze-/saldoresponse gevolgd door een busy-scan, leesfout of onbekende kaart; bestaande keuze/saldo gevolgd door leesfout, onbekende of misvormde kaart. Requests worden gecontroleerd vastgehouden en daarna vrijgegeven. Ook verwijderde maar nog vastgehouden knopcallbacks worden aangeroepen om te bewijzen dat zij niets meer versturen. |

De eerste backendreproductie gaf 8 falende testmethoden plus 3 falende subtests
(pytest: `11 failed, 1 passed`), waaronder de daadwerkelijke foreign-keyfout bij
commit. De eerste Chromiumreproductie toonde na de tweede kaart nog `Hallo Alice`.
De testopstelling verzamelt statische bestanden nu bij iedere testsessie opnieuw,
zodat een bestaand manifest nooit reden is om gewijzigde kioskcode niet te testen.

Aanvullende migratie: `0048_snapshot_award_notices`. Deze kopieert bestaande
regel-ID's naar `rule_identity`, maakt de live relatie optioneel en verplaatst
de unieke constraint. Zij wijzigt geen bedragen, uren of bestaande meldingtijdstippen.
De allocatiebasis van R1 blijft alleen in het rekengeheugen; retentie bewaart nog
steeds aggregaten en kopieert geen individuele kloktijdstippen naar het archief.

## Status per oorspronkelijk auditpunt

De testnamen hieronder verwijzen naar
`uren/tests/test_audit_fix_regressions.py`, tenzij een ander bestand is genoemd.

| Nr. | Punt | Afhandeling | Bewijs / regressietest |
|---|---|---|---|
| 1 | Reset tijdens uitbetalen telt dubbel | Gemeenschappelijke domeintransactie, consistente herlezing van gebruiker en saldo. | `test_financial_interleavings.py`: beide volgorden van reset en batch. |
| 2 | Verbruik onthoudt geen tijdvak | Resterende intervallen, cumulatieve minutenallocatie en unie van uitsluitingen. | `test_consumption_tracks_the_actual_part_of_one_shift`, `test_exclusions_are_a_union_intersected_with_scope`. |
| 3 | Regelverval wist verdiensten | Geldigheid wordt op gewerkte tijd toegepast; periodetermen worden historisch vastgelegd. | `test_rule_expiration_does_not_remove_earned_or_frozen_money`. |
| 4 | Oude urencorrectie wijzigt saldo niet | Verschilboeking volgens oorspronkelijke beleidssnapshot, uitsluiting en tijdzone; ook bij late controles/herbeoordeling. Django-admin kan de beheerflow niet omzeilen. Geen verzonnen legacywaardering; ontbrekende termen geven een gecontroleerde weigering. | Tests voor historische correcties, uitsluiting, tijdzonewijziging, late observatie/hergoedkeuring, Django-admin en legacyweigering; `test_financial_migration.py`. |
| 5 | Retentie wijzigt saldi | Financiële aggregaten en openingsboekingen behouden de berekeningsbasis en saldi. | Tests voor actuele verdiensten, gespreide boekingsdatums, drempels en pauze-/dagallocatie bij retentie. |
| 6 | Goedkeuring van verouderde rekeninggegevens | POST is gebonden aan fingerprint van ID, naam, IBAN en wijzigingsmoment. | `test_stale_payout_approval_does_not_approve_replacement`. |
| 7 | Onjuist SEPA .09-schema | Versieafhankelijke datum/BIC-elementen; runtime XSD-validatie vóór definitieve boeking. Ophalen heeft een eigen toestelbevestiging en bevestigt geen bankuitvoering. | `test_both_sepa_versions_validate_and_remain_byte_stable`, officiële .03- en .09-XSD's; `e2e/test_payout_download.py`. |
| 8 | Unicode-IBAN | NFKC-normalisatie gevolgd door strikte ASCII-validatie. | `test_iban_normalises_fullwidth_and_rejects_other_unicode`. |
| 9 | Verwijderen beschadigt bankbestand | Open bankronde blokkeert accountverwijdering; expliciete bankuitvoering; volledige scrub van naam/IBAN/omschrijving; geanonimiseerde ronde geeft geen bankbestand. | `test_delete_requires_bank_resolution_and_scrubs_remittance`. |
| 10 | Dubbele handmatige boeking bij retry | UUID-operatie-identiteit, unieke databaseconstraint en controle op dezelfde payload. Verschillende formulieren hebben verschillende identiteiten. | `test_repeated_booking_is_exactly_once`. |
| 11 | Vermeend verkeerde NFC-bytevolgorde | **Auditconclusie gecorrigeerd na officiële protocolcontrole.** ASCII is MSB-first, cryptografische binaire invoer LSB-first. Expliciete strikte parsers en grens-/vectortests toegevoegd. | `test_nxp_vector_reaches_http_parser`, `test_counter_boundaries_and_malformed_input`, Android `SdmProfileTest`. |
| 12 | Android weigert pasjespad | Beide expliciete SDM-paden toegestaan op de vastgezette origin. | Android `serverStickerAndBadgeContractsAreBothAccepted`. |
| 13 | Versleuteld metadata-profiel bij plaintext-URL | `MetaRead=E` en passende offsets; expliciete Full-schrijfmodus, correcte key-change-response/CRC en niet-geauthenticeerde proeftap. | Android `SdmProfileTest`, `Ev2ProtocolTest` met gepubliceerde NXP-vectoren. Hardwareacceptatie blijft nodig. |
| 14 | Verlopen token verliest sleuteltransitie | Duurzame `TagKeyTransition`; nieuwe autorisatie hervat dezelfde oude/nieuwe sleutels. Afronding is idempotent. | `test_expired_authorisation_resumes_same_physical_transition`. |
| 15 | Pasjesbewijs bruikbaar na intrekking | Account, rol, pasje en sleutelgeneratie worden opnieuw gecontroleerd onder de transactie. | `test_pending_choice_rechecks_badge_and_account`. |
| 16 | Keuzes/tegoeden vorige persoon blijven zichtbaar | Persoonsgebonden UI-generaties, leegmaken van alle inhoud en onbruikbare oude callbacks. | `e2e/test_kiosk_isolation.py`: twee echte browsertests met gesimuleerde Web NFC-events. |
| 17 | Push-SSRF en synchroon netwerkwerk | Exacte provider-/padallowlist, publieke DNS-resultaten, IP-pinning met TLS-hostnaamcontrole, geen redirects, totale afleverdeadline, vijf abonnementen per account en duurzame outbox. | `InputAndTransportTests`, inclusief langzaam aangeleverde headers en echte HTTP-responseparsing; `PushOutboxTests`. |
| 18 | Formule in Excel-totalen | Dezelfde tekstbescherming in alle tabbladen. | `test_formula_name_is_text_in_all_export_sheets`. |
| 19 | Verlopen herstel blokkeert nieuwe aanvraag | Verlopen goedkeuring wordt afgesloten voordat opnieuw wordt aangevraagd. | `test_expired_approved_recovery_can_be_requested_again`. |
| 20 | Oude resetgrant omzeilt badge-only | Grants worden ingetrokken; reset en authenticatiebackend weigeren badge-only. | `test_preexisting_password_reset_cannot_reenable_badge_only`. |
| 21 | Lockinversies/deadlocks | Eén lockhiërarchie over webmutaties, services, financiële berekening en retentie. | `test_financial_interleavings.py`: beheer/eigen correctie en beheer/retentie. |
| 22 | Mislukte dump levert groene back-up | Bash met `pipefail`; herstel met `ON_ERROR_STOP` en één transactie. | `BackupFailureTests`: beide scripts, lege en gedeeltelijke dumpfout; afzonderlijke geïsoleerde backup/restorecontrole. |

## Officiële protocollen en aanvullende NFC-correcties

Geraadpleegd:

- NXP `NT4H2421Gx`, rev. 3.0, §9.3.1 en §9.3.3: ASCII-counter is **MSB first**;
  de binaire counter voor cryptografie is **LSB first**.
  <https://cache.nxp.com/docs/en/data-sheet/NT4H2421Gx.pdf>
- NXP `AN12196`, rev. 2.0 van 4 maart 2025, SHA-256
  `23b79cdf0a7a68bcf80e5386a6cc49893169456c988d7d61328cbf7b1e390691`.
  <https://cache.nxp.com/docs/en/application-note/AN12196.pdf>
- AN12196 tabel 21: volledig beschermde WriteData-opdracht en response-MAC;
  tabel 25: CRC32 voor sleutelvervanging; tabel 26: vervanging van de actieve
  managementsleutel retourneert alleen `9100`.

De oorspronkelijke audit verwarde bij punt 11 de gedecrypteerde binaire
`3D0000` uit de NXP-vector met plaintext ASCII-mirroring. De correcte URL-waarde
voor die vector is `00003D`. Een little-endian ASCII-parser zou juist een fout
introduceren en is daarom niet de uiteindelijke implementatie.

SDM inschakelen reset de kaartcounter. Migratie `0046_nfc_key_generations` voegt
daarom een niet-wrappende sleutelgeneratie toe. Counter-uniciteit en bewijzen zijn
aan die generatie gekoppeld; een nieuwe sleutel mag met counter 1 beginnen,
terwijl oude bewijzen niet geldig worden. Een reeds afgeronde instelsessie laat
Android niet opnieuw de kaartconfiguratie en counter resetten. Intrekking
beëindigt bestaande instelautorisaties; de transitie blijft hervatbaar na een
nieuwe expliciete beheerautorisatie.

## SEPA-schema's en dependencies

`lxml==6.1.3` is toegevoegd aan de hash-vastgezette runtime- en devrequirements.
De toegevoegde wheelhash is voor de gebruikte CPython 3.13 Linux-amd64-runtime;
de sdisthash is eveneens opgenomen.

Sinds 2.1.0 staan deze officiële bestanden in de repo onder `uren/schemas` (O-13).
`scripts/fetch_sepa_schemas.py` controleert bij elke build en testrun de
volledige bytes; alleen met `--download` haalt het ze opnieuw bij iso20022.org:

- `.03`: `6bb5c6f24250ab807f31f6164142bafd6d43bad8d162a926e258ff4c11e128af`
- `.09`: `de038b373e47b0077b1832ddd81f4b2f1eb25d35721f62da1e38b7f5a09fda24`

De runtime-image bevat de schema's read-only onder `/app/uren/schemas`.
Validatie gebruikt geen netwerk en schakelt entity-resolutie uit. Een andere
`SEPA_SCHEMA_DIR` kan nog steeds; geef die map dan mee aan het script, dat de
gecontroleerde bestanden erheen kopieert. Een ontbrekend of ongeldig schema maakt de
controle niet stilzwijgend groen.

## Push en worker

Ondersteunde endpoints zijn expliciet beperkt tot FCM, Mozilla Web Push en
Apple Web Push, met de bijbehorende paden. Andere providers moeten bewust in de
allowlist en tests worden toegevoegd. Abonnementen worden ook bij aflevering
opnieuw gevalideerd. De hostnaam wordt één keer naar publieke adressen opgelost;
de socket gebruikt het gekozen IP, TLS blijft de oorspronkelijke hostnaam
verifiëren. HTTP-redirects worden niet gevolgd. Een totale deadline omvat DNS,
verbinden, TLS, verzenden en iedere onderliggende response-read; langzaam
binnenkomende headerbytes kunnen de timeout niet telkens opnieuw laten beginnen.

Webverzoeken schrijven/coalesceren `PushDelivery`-taken. `runworker` verwerkt
maximaal tien taken per cyclus buiten de domeintransactie, met leases,
generatienummers en maximaal vijf pogingen met backoff. Een nieuwe melding
tijdens een lopende aflevering blijft in de wachtrij. Meldingen blijven in de
app beschikbaar als push definitief niet aankomt.

## Verificatie en releasegrenzen

De actuele controles na herstel van de vijf reviewblockers zijn geslaagd. De geïsoleerde hulpmiddelen en JUnit-rapporten staan onder
`/tmp/opencode/feestbouwers-fixes`; de testcontainers krijgen afzonderlijke
CPU-, geheugen- en proceslimieten.

| Controle | Resultaat |
|---|---|
| Volledige Django/PostgreSQL-suite, vervolgreview | **647 passed**, 71 subtests; 62 E2E-tests apart uitgevoerd. Geen falende tests. |
| Volledige Playwright-suite, Chromium, vervolgreview | **62 passed**, inclusief veertien leesstationtests en de bankdownloadflow. |
| PostgreSQL-interleavings | Vier tests, inbegrepen bij de 647; blokkering daadwerkelijk waargenomen in PostgreSQL. |
| Migratiecompatibiliteit | Upgrade 0044 → 0048 behoudt bestaande synthetische bevriezing; upgrade 0047 → 0048 behoudt bestaande meldingen bij verwijderen van hun regel. Inbegrepen bij de 647. |
| Android, eerdere herstelronde | **11 unit-/protocoltests**, nul fouten; releasebuild met testcertificaat geslaagd; APK Signature Scheme v3 geverifieerd. Niet opnieuw uitgevoerd in deze uitsluitend financiële/UI-vervolgreview. |
| Django `check`, `check --deploy` | Geen problemen; deploycheck met een afzonderlijke veilige testconfiguratie, zonder productie-omgeving. |
| `makemigrations --check --dry-run` | Geen ontbrekende migraties. |
| Ruff, `git diff --check`, runtime `pip check` | Geslaagd. |
| `pip-audit` op runtime-, dev- en backup-lockfiles | Geen bekende kwetsbaarheden gevonden; de advisorycontrole is daadwerkelijk uitgevoerd. |
| Runtime-imagebuild, vervolgreview | Nieuw `audit-feest-runtime` gebouwd uit de actuele code, inclusief opnieuw verzamelde kioskbestanden en gepinde ISO-schema's. |
| Backup-image en synthetische backup/restore, eerdere herstelronde | Encryptie/checksum/herstel geslaagd: 65 migraties, 1 account, 10 registraties. Extra controle: EUR 50 grootboek, 1 financiële periode en 1 beleidssnapshot behouden; herstelde auditketen geldig. Niet opnieuw uitgevoerd voor de meldingenmigratie. |
| Worker | Eén echte cyclus in de wegwerpdatabase; heartbeatcontrole geslaagd; auditketen geldig. |
| Piekproef | 100 vooraf bevestigde inklokacties, concurrency 20: 100 HTTP 302, 100 registraties, 100 auditregels. 8,14 s totaal, 12,3 acties/s, p95 1,858 s, maximum 1,994 s; testwebcontainer begrensd op 1 CPU/512 MiB. |

De eerste ontwikkelruns waren niet groen: er waren oude testfixtures zonder
boekingsidentiteit, een tijdelijke foutieve counterinterpretatie, en drie tests
die nog het oude rollback-/push-/badge-onlygedrag verwachtten. Die oorzaken zijn
opgelost en de volledige suite is daarna opnieuw uitgevoerd. Een eerste volledige
run werd door de commandotimeout afgebroken; dat is niet als geslaagd bewijs gebruikt.

### Exacte uitgevoerde testcommando's

Vanuit `/data/FeestBouwers`, met de expliciete mounts en testomgeving uit de
onderstaande tijdelijke wrappers:

Laatste vervolgreview:

```bash
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh ruff check --no-cache uren feestbouwers scripts
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python manage.py check
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python manage.py makemigrations --check --dry-run
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python -m pytest --ds=test_settings -p no:cacheprovider --junitxml=/work/review-backend.xml
AUDIT_IMAGE=audit-feest-browser bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python -m pytest --ds=test_settings -p no:cacheprovider -m e2e --basetemp=/work/review-browser-tests --junitxml=/work/review-browser.xml uren/tests/e2e
docker build --memory=2g --tag audit-feest-runtime .
docker image inspect --format '{{.Id}}' audit-feest-runtime
```

Actuele rapporten: `review-backend.xml` en `review-browser.xml` onder de tijdelijke
map. De onderstaande commando's en oudere rapporten horen bij de eerste herstelronde:

```bash
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh ruff check --no-cache uren feestbouwers scripts
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python manage.py check
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python manage.py makemigrations --check --dry-run
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python manage.py migrate --noinput
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python -m pytest --ds=test_settings -p no:cacheprovider --junitxml=/work/backend.xml
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python -m pytest --ds=test_settings -p no:cacheprovider uren/tests/test_credits_payouts.py
AUDIT_IMAGE=audit-feest-browser bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python -m pytest --ds=test_settings -p no:cacheprovider -m e2e --basetemp=/work/browser-tests-final --junitxml=/work/browser.xml uren/tests/e2e

docker build --memory=2g --tag audit-feest-android-tested --build-context app=/data/FeestBouwers --file /tmp/opencode/feestbouwers-fixes/Dockerfile.android /tmp/opencode/feestbouwers-fixes
# De Android-build voert uit:
# gradle --no-daemon --max-workers=2 -Dorg.gradle.jvmargs=-Xmx1024m testDebugUnitTest assembleRelease
# /opt/android-sdk/build-tools/35.0.0/apksigner verify --verbose app/build/outputs/apk/release/app-release.apk

bash /tmp/opencode/feestbouwers-fixes/run-backup.sh /app/scripts/container_backup.sh
bash /tmp/opencode/feestbouwers-fixes/run-backup.sh /app/scripts/container_verify_restore.sh /backups/feestbouwers-20260919T094848Z.sql.gz.enc
bash /tmp/opencode/feestbouwers-fixes/run-backup.sh bash /work/restore-financial.sh /backups/feestbouwers-20260919T094848Z.sql.gz.enc
AUDIT_DATABASE=audit_feest_restorefinancial_final bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python manage.py verify_audit

bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python manage.py runworker --once
bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python manage.py healthcheck --target worker
AUDIT_DATABASE=audit_feest_loadtest bash /tmp/opencode/feestbouwers-fixes/run-tests.sh python scripts/load_test_clocking.py --users 100 --concurrency 20 --url http://audit-feest-loadweb:8000
docker run --rm --name audit-feest-advisories --memory 512m --cpus 1 --pids-limit 128 audit-feest-security pip-audit --no-deps --disable-pip --progress-spinner off -r requirements.lock -r requirements-dev.lock -r requirements-backup.lock
```

De piekproef gebruikt een aparte `_loadtest`-database en synthetische, vooraf
bevestigde sessies. Dit meet de klok-/database-/auditketen, niet de snelheid van
menselijke toestelbevestiging of NFC-radioverkeer.

Gebouwde lokale testimages: `audit-feest-python`, `audit-feest-browser`,
`audit-feest-android-tools`, `audit-feest-android-tested`, `audit-feest-runtime`,
`audit-feest-backup`, `audit-feest-load`, `audit-feest-security`. De tijdelijke PostgreSQL-container
gebruikte dezelfde vastgezette PostgreSQL 17-imagedigest als de repository, op
een eigen netwerk en met een eigen tmpfs-database. De eerste herstelronde gebruikte
twee eigen testcontainers; de vervolgreview een nieuw aangemaakte PostgreSQL-
testcontainer. Alleen deze eigen resources worden na verificatie opgeruimd,
na controle van hun oorspronkelijke container-ID's en eigenaarslabel.
De testimages, hulpmiddelen en rapporten blijven beschikbaar. Geen vooraf
bestaande productiecontainer is gestopt; er is geen productie-composecommando
uitgevoerd.

Om de weggegooide testdatabase voor een herhaling opnieuw aan te maken:

```bash
docker network create --label audit.owner=feest-fixes audit-feest-net
docker run --detach --name audit-feest-pg --label audit.owner=feest-fixes --network audit-feest-net --memory 768m --cpus 1 --pids-limit 128 --tmpfs /var/lib/postgresql/data:rw,size=512m -e POSTGRES_DB=audit_feest -e POSTGRES_USER=audit_feest -e POSTGRES_PASSWORD=isolated-audit-test-password postgres:17-alpine@sha256:18cfe3ef5e6815560c98237d6216d1e5119702fb0f3894c8785dd58b8bbe5d73
# Wacht op een geslaagde TCP-query voordat je de tests start:
docker exec -e PGPASSWORD=isolated-audit-test-password audit-feest-pg psql -h 127.0.0.1 -U audit_feest -d audit_feest -tAc 'SELECT 1'
```

Deze gepubliceerde credentials zijn uitsluitend voor de synthetische testomgeving.
De backup-/loadfixtures hebben hun eigen setup onder dezelfde tijdelijke map;
de reguliere Django-suite bouwt zelf haar afzonderlijke testdatabase op.

### Benodigd voor uitrol door de hoofdbeheerder

1. Bouw de nieuwe web-/worker-/backup-images. De runtimebuild haalt de gepinde
   ISO-schema's op; runtimeverzoeken hebben daarvoor geen netwerk nodig.
2. Voer de behoudende migraties `0045_audit_fixes`,
   `0046_nfc_key_generations`, `0047_financial_period_exclusion` en
   `0048_snapshot_award_notices` uit via de gewone beheerste uitrolroute.
   `0047` legt de uitsluiting vast voor nieuwe
   historische waarderingen; legacyperioden zonder oorspronkelijke termen
   blijven herkenbaar en worden niet stilzwijgend herberekend. `0048` behoudt de
   identiteit van meldingen onafhankelijk van het bestaan van de bewerkbare regel.
3. Laat de nieuwe worker meelopen; deze verwerkt ook de push-outbox.
4. Bouw Android met de echte signing-identiteit en gewenste origin, controleer
   de App Links en voer de hieronder genoemde hardwareacceptatie uit.
5. Eventuele bestaande financiële legacyperioden zonder oorspronkelijke
   tariefgegevens vragen reconstructie voor automatische historische correcties.
   Bestaande bedragen worden tot die tijd behouden; een datareset is niet nodig.

Er is geen APK met de productiesleutel ondertekend of gepubliceerd. De geteste
releasebuild gebruikt een nieuw testcertificaat en de origin
`https://feestbouwers.example`. Voor uitrol moet de hoofdbeheerder met de echte
signing-identiteit en productie-origin bouwen. De nieuwe Android-versie is
`versionCode=3`, `versionName=1.2.0`.

Echte NTAG 424 DNA-hardware is niet beschikbaar in deze omgeving. Voor
vrijgave moeten een fabriekskaart, herpersonalisatie en onderbreking/herstart na
iedere sleutel-/bestandsstap op de gebruikte kaartrevisie worden getest. De
unit- en protocoltests bewijzen softwarecontracten en bekende cryptografische
vectoren, geen succesvolle radio-/kaartinteractie.

Een bankacceptatie-/importtest, werkelijke pushaflevering op de drie
browserplatforms en operationeel herstel van bestaande productieback-ups zijn
niet uitgevoerd. Er is geen productieconfiguratie of bestaande data veranderd.
