import type { TemplateStructure } from "@/lib/templates/types";

export const deurneVeiligheidsplanTitle = "Veiligheidsplan Evenementen gemeente Deurne";
export const deurneVeiligheidsplanFormKey = "veiligheidsplan";

// Per-page extracted text from the source PDF (condensed to headings/labels),
// stored as the diff baseline for the next revision upload.
export const deurneVeiligheidsplanSourceText: string[] = [
  "Veiligheidsplan\nEvenementen gemeente Deurne\nNaam organisator: Versie:",
  "Inhoudsopgave: Algemene gegevens, Gegevens organisator, Activiteitenprofiel, Publieksprofiel, Ruimtelijk profiel, Draaiboek, Telefoonlijsten, Veiligheid, Gezondheid, Brandveiligheid, Verkeer, Scenario's, Maatregelen",
  "1. Algemene gegevens\n1.1 Gegevens organisator\nNaam organisator (rechtspersoon of natuurlijk persoon)\nAdres\nPostcode en woonplaats\nContactpersoon tijdens evenement: Naam, Telefoonnummer, Emailadres\n1.2 Activiteitenprofiel\nOmschrijving evenement\nOmschrijving artiestenprofiel (indien van toepassing)\nData en tijdstippen evenement\nData en tijdstippen op- en afbouw (aangeven per dag)\nKaartverkoop of vrije toegang?\n1.3 Publieksprofiel\nOmschrijving doelgroep",
  "Totaal aantal bezoekers\nAantal bezoekers op piekmoment (en wanneer)\nAantal deelnemers\n1.4 Ruimtelijk profiel\nLocatie evenement\nOmschrijving locatie\nOmschrijving, afmetingen en aantal van de te plaatsen objecten (toiletwagens, podia, tenten, kramen, tafels etc.)\n2. Draaiboek\nDatum Tijd Omschrijving",
  "3. Telefoonlijsten\n3.1 Telefoonlijst organisatie tijdens evenement\nNaam Functie Taken Telefoonnummer\n3.2 Algemene telefoonlijst\nNaam Functie Telefoonnummer\nAlgemeen alarmnummer hulpverleningsdiensten 112\nPolitie 0900-8844\nZiekenhuis",
  "4. Veiligheid\n4.1 Inzet gecertificeerde beveiligers en/of servicemedewerkers\n4.1.1 Gegevens beveiligingsbedrijf\nNaam beveiligingsbedrijf, ND nummer, Adres, Postcode en woonplaats, Contactpersoon tijdens evenement\n4.1.2 Rol en taken beveiliging\nBeveiligers, Servicemedewerkers\n4.1.3 Inzetschema\nDag Tijden Aantal beveiligers Aantal servicemedewerkers Taak",
  "5. Gezondheid\n5.1 Inzet zorgverleners\n5.1.1 Gegevens evenementenzorgorganisatie\nNaam organisatie, Adres, Postcode en woonplaats, Contactpersoon tijdens evenement\n5.1.2 Zorgverleners\nWelk zorgniveau (VNEZ) Aantal\n5.2 Alcohol- en drugsbeleid\n5.3 Sanitaire voorzieningen",
  "6. Brandveiligheid\n6.1 Algemene omschrijving maatregelen brandveiligheid\n7. Verkeer\nAls u straten afsluit, voegt u een verkeersplan toe.\n8. Scenario's\nU werkt in ieder geval het scenario extreem weer en vechtpartij uit.",
  "8.1 Scenario extreem weer (uitgewerkt voorbeeld sportevenement)\nHoe ziet het scenario eruit? Welke maatregelen treft u om de kans te verkleinen? Welke maatregelen treft u wanneer het scenario zich voordoet?",
  "Wie speelt welke rol? Wanneer/hoe/door wie gecommuniceerd met hulpdiensten? Wie maakt de plaats van het incident toegankelijk? Wie vangt de hulpdiensten op?\n8.2 Scenario extreem weer",
  "8.2 Scenario extreem weer (vervolg)",
  "8.3 Scenario vechtpartij",
  "8.3 Scenario vechtpartij (vervolg)\n8.4 Scenario ...",
  "8.4 Scenario ... (vervolg)",
  "9. Maatregelen\nZijn er naast de maatregelen die hierboven genoemd zijn nog andere (preventieve) veiligheidsmaatregelen genomen?\n9.1 Maatregel gehele ontruiming (uitgewerkt voorbeeld muziekfestival)\nHoe ziet de maatregel eruit? Hoe en door wie wordt besloten? Wie heeft de leiding?",
  "Wie doet tijdens het uitvoeren van de maatregel wat?\n9.2 Maatregel ontruiming\n9.3 Maatregel",
];

const scenarioFields = [
  { type: "text" as const, key: "titel", label: "Titel van het scenario (bijv. Extreem weer, Vechtpartij)" },
  { type: "textarea" as const, key: "hoe-ziet-eruit", label: "Hoe ziet het scenario eruit voor uw evenement?" },
  { type: "textarea" as const, key: "maatregelen-verkleinen", label: "Welke maatregelen treft u om de kans op het scenario te verkleinen?" },
  { type: "textarea" as const, key: "maatregelen-bij-optreden", label: "Welke maatregelen treft u wanneer het scenario zich voordoet?" },
  { type: "textarea" as const, key: "rolverdeling", label: "Wie speelt tijdens het scenario welke rol?" },
  { type: "textarea" as const, key: "communicatie-hulpdiensten", label: "Wanneer, hoe en door wie wordt gecommuniceerd met de hulpdiensten?" },
  { type: "textarea" as const, key: "toegankelijk-maken", label: "Wie maakt de plaats van het incident toegankelijk?" },
  { type: "textarea" as const, key: "opvangen-hulpdiensten", label: "Wie vangt de hulpdiensten op en gidst hen naar het incident?" },
];

const maatregelFields = [
  { type: "text" as const, key: "titel", label: "Titel van de maatregel (bijv. Gehele ontruiming)" },
  { type: "textarea" as const, key: "hoe-ziet-eruit", label: "Hoe ziet de maatregel eruit voor uw evenement?" },
  { type: "textarea" as const, key: "besluitvorming", label: "Hoe en door wie wordt besloten tot het uitvoeren van de maatregel?" },
  { type: "textarea" as const, key: "leiding", label: "Wie heeft de leiding over het uitvoeren van de maatregel?" },
  { type: "textarea" as const, key: "wie-doet-wat", label: "Wie doet tijdens het uitvoeren van de maatregel wat?" },
];

export const deurneVeiligheidsplanStructure: TemplateStructure = {
  chapters: [
    {
      type: "chapter",
      key: "algemene-gegevens",
      title: "1. Algemene gegevens",
      children: [
        {
          type: "chapter",
          key: "gegevens-organisator",
          title: "1.1 Gegevens organisator",
          children: [
            { type: "text", key: "org-naam", label: "Naam organisator (rechtspersoon of natuurlijk persoon)" },
            { type: "text", key: "org-adres", label: "Adres" },
            { type: "text", key: "org-postcode-woonplaats", label: "Postcode en woonplaats" },
            { type: "text", key: "org-contact-naam", label: "Contactpersoon tijdens evenement - Naam" },
            { type: "text", key: "org-contact-telefoonnummer", label: "Contactpersoon tijdens evenement - Telefoonnummer" },
            { type: "text", key: "org-contact-email", label: "Contactpersoon tijdens evenement - Emailadres" },
          ],
        },
        {
          type: "chapter",
          key: "activiteitenprofiel",
          title: "1.2 Activiteitenprofiel",
          children: [
            { type: "textarea", key: "activiteit-omschrijving", label: "Omschrijving evenement" },
            { type: "textarea", key: "activiteit-artiestenprofiel", label: "Omschrijving artiestenprofiel (indien van toepassing)" },
            { type: "textarea", key: "activiteit-data-tijdstippen", label: "Data en tijdstippen evenement", scheduleRole: "event" },
            { type: "textarea", key: "activiteit-op-afbouw", label: "Data en tijdstippen op- en afbouw (aangeven per dag)", scheduleRole: "buildupBreakdown" },
            { type: "textarea", key: "activiteit-kaartverkoop", label: "Kaartverkoop of vrije toegang? Als er kaartverkoop is, hoe verloopt deze?" },
          ],
        },
        {
          type: "chapter",
          key: "publieksprofiel",
          title: "1.3 Publieksprofiel",
          children: [
            { type: "textarea", key: "publiek-doelgroep", label: "Omschrijving doelgroep" },
            { type: "text", key: "publiek-totaal-bezoekers", label: "Totaal aantal bezoekers" },
            { type: "text", key: "publiek-piekmoment", label: "Aantal bezoekers op piekmoment (en wanneer)" },
            { type: "text", key: "publiek-deelnemers", label: "Aantal deelnemers" },
          ],
        },
        {
          type: "chapter",
          key: "ruimtelijk-profiel",
          title: "1.4 Ruimtelijk profiel",
          children: [
            { type: "textarea", key: "ruimtelijk-locatie", label: "Locatie evenement" },
            { type: "textarea", key: "ruimtelijk-omschrijving", label: "Omschrijving locatie" },
            { type: "textarea", key: "ruimtelijk-objecten", label: "Omschrijving, afmetingen en aantal van de te plaatsen objecten (toiletwagens, podia, tenten, kramen, tafels etc.)" },
            { type: "attachment", key: "ruimtelijk-situatietekening", label: "Situatietekening (met de geplaatste objecten)" },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "draaiboek",
      title: "2. Draaiboek",
      children: [
        {
          type: "heading",
          key: "draaiboek-intro",
          text: "Geef aan wat er grofweg gebeurt van start opbouw tot einde afbouw, inclusief het evenement zelf en de programmering.",
        },
        {
          type: "table",
          key: "draaiboek-tabel",
          label: "Draaiboek",
          columns: [
            { key: "datum", label: "Datum" },
            { key: "tijd", label: "Tijd" },
            { key: "omschrijving", label: "Omschrijving" },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "telefoonlijsten",
      title: "3. Telefoonlijsten",
      children: [
        {
          type: "table",
          key: "telefoonlijst-organisatie",
          label: "3.1 Telefoonlijst organisatie tijdens evenement",
          columns: [
            { key: "naam", label: "Naam" },
            { key: "functie", label: "Functie" },
            { key: "taken", label: "Taken" },
            { key: "telefoonnummer", label: "Telefoonnummer" },
          ],
        },
        {
          type: "table",
          key: "telefoonlijst-algemeen",
          label: "3.2 Algemene telefoonlijst (denk aan 112, politie, ziekenhuizen)",
          columns: [
            { key: "naam", label: "Naam" },
            { key: "functie", label: "Functie" },
            { key: "telefoonnummer", label: "Telefoonnummer" },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "veiligheid",
      title: "4. Veiligheid",
      children: [
        {
          type: "chapter",
          key: "beveiliging",
          title: "4.1 Inzet gecertificeerde beveiligers en/of servicemedewerkers",
          children: [
            { type: "text", key: "beveiliging-bedrijfsnaam", label: "Naam beveiligingsbedrijf" },
            { type: "text", key: "beveiliging-nd-nummer", label: "ND nummer" },
            { type: "text", key: "beveiliging-adres", label: "Adres" },
            { type: "text", key: "beveiliging-postcode-woonplaats", label: "Postcode en woonplaats" },
            { type: "text", key: "beveiliging-contact-naam", label: "Contactpersoon tijdens evenement - Naam" },
            { type: "text", key: "beveiliging-contact-telefoonnummer", label: "Contactpersoon tijdens evenement - Telefoonnummer" },
            { type: "text", key: "beveiliging-contact-email", label: "Contactpersoon tijdens evenement - Emailadres" },
            {
              type: "table",
              key: "beveiliging-rol-taken",
              label: "Rol en taken beveiliging",
              columns: [
                { key: "rol", label: "Rol (beveiligers / servicemedewerkers)" },
                { key: "aantal", label: "Aantal" },
                { key: "omschrijving", label: "Omschrijving rol/taken" },
              ],
            },
            {
              type: "table",
              key: "beveiliging-inzetschema",
              label: "Inzetschema",
              columns: [
                { key: "dag", label: "Dag" },
                { key: "tijden", label: "Tijden" },
                { key: "aantal-beveiligers", label: "Aantal beveiligers" },
                { key: "aantal-servicemedewerkers", label: "Aantal servicemedewerkers" },
                { key: "taak", label: "Taak" },
              ],
            },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "gezondheid",
      title: "5. Gezondheid",
      children: [
        {
          type: "chapter",
          key: "zorgverleners",
          title: "5.1 Inzet zorgverleners",
          children: [
            { type: "text", key: "zorg-organisatie-naam", label: "Naam organisatie" },
            { type: "text", key: "zorg-adres", label: "Adres" },
            { type: "text", key: "zorg-postcode-woonplaats", label: "Postcode en woonplaats" },
            { type: "text", key: "zorg-contact-naam", label: "Contactpersoon tijdens evenement - Naam" },
            { type: "text", key: "zorg-contact-telefoonnummer", label: "Contactpersoon tijdens evenement - Telefoonnummer" },
            { type: "text", key: "zorg-contact-email", label: "Contactpersoon tijdens evenement - Emailadres" },
            {
              type: "table",
              key: "zorg-niveau",
              label: "Zorgverleners (volgens de Veldnorm Evenementenzorg)",
              columns: [
                { key: "zorgniveau", label: "Zorgniveau" },
                { key: "aantal", label: "Aantal" },
              ],
            },
          ],
        },
        { type: "textarea", key: "alcohol-drugsbeleid", label: "5.2 Alcohol- en drugsbeleid" },
        { type: "textarea", key: "sanitaire-voorzieningen", label: "5.3 Sanitaire voorzieningen" },
      ],
    },
    {
      type: "chapter",
      key: "brandveiligheid",
      title: "6. Brandveiligheid",
      children: [
        { type: "textarea", key: "brandveiligheid-maatregelen", label: "Welke preventieve maatregelen treft u?" },
      ],
    },
    {
      type: "chapter",
      key: "verkeer",
      title: "7. Verkeer",
      children: [
        {
          type: "heading",
          key: "verkeer-intro",
          text: "Als u straten afsluit, voegt u een verkeersplan toe met de verkeersmaatregelen, borden/hekken (bebordingsplan) en de calamiteitenroute.",
        },
        { type: "textarea", key: "verkeer-maatregelen", label: "Omschrijving verkeersmaatregelen" },
        { type: "attachment", key: "verkeer-verkeersplan", label: "Verkeersplan / bebordingsplan (indien van toepassing)" },
      ],
    },
    {
      type: "chapter",
      key: "scenarios",
      title: "8. Scenario's",
      children: [
        {
          type: "heading",
          key: "scenarios-intro",
          text: "Werk in ieder geval de scenario's 'extreem weer' en 'vechtpartij' uit, plus het scenario met het meest relevante risico voor uw evenement.",
        },
        {
          type: "repeatableSection",
          key: "scenarios-lijst",
          label: "Scenario's",
          instanceLabel: "Scenario",
          fields: scenarioFields,
        },
      ],
    },
    {
      type: "chapter",
      key: "maatregelen",
      title: "9. Maatregelen",
      children: [
        {
          type: "heading",
          key: "maatregelen-intro",
          text: "Werk in ieder geval de maatregel 'ontruiming' uit, plus andere voor uw evenement relevante maatregelen die volgen uit de hierboven besproken scenario's.",
        },
        { type: "textarea", key: "maatregelen-overig", label: "Zijn er naast de hieronder uitgewerkte maatregelen nog andere (preventieve) veiligheidsmaatregelen genomen?" },
        {
          type: "repeatableSection",
          key: "maatregelen-lijst",
          label: "Maatregelen",
          instanceLabel: "Maatregel",
          fields: maatregelFields,
        },
      ],
    },
  ],
};
