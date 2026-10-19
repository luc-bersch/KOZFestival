import type { TemplateStructure } from "@/lib/templates/types";

export const deurneModelCTitle = "Model C - Aanvraagformulier ontheffing Alcoholwet art. 35";
export const deurneModelCFormKey = "model-c-alcoholwet";

// Per-page extracted text from the source PDF, stored as the diff baseline
// for the next revision upload (see plan: Revision / Diff / Prefill Flow).
export const deurneModelCSourceText: string[] = [
  "Model C\nAanvraagformulier ontheffing alcohol schenken art 35\nIn te vullen door gemeente Deurne Datum ontvangst/zaaknummer\n05.13.01 – alcohol schenken, ontheffing Alcoholwet art. 35\nToelichting\nMet dit formulier kunt u een ontheffing aanvragen zoals bedoeld in artikel 35 van de Alcoholwet. Dit doet u als u zwak-alcoholische dranken wilt schenken tijdens een evenement of bijeenkomst. Alleen als het evenement plaatsvindt in een horecagelegenheid met een vergunning hoeft dit niet.\nHet schenken van sterke drank tijdens een evenement is niet toegestaan. Hiervoor kunt u geen ontheffing aanvragen.\n2. GEGEVENS AANVRAGER\nAchternaam M/V\nVoorletters (voornamen)\nGeboortedatum\nAdres\nPostcode, woonplaats\nTelefoonnummer\nE-mailadres\nGEGEVENS BEDRIJF/ORGANISATIE\nKvK-nummer\nVestigingsnummer\nNaam bedrijf/organisatie\nAdres\nPostcode, woonplaats\nNaam contactpersoon bedrijf\nTelefoonnummer\nE-mailadres",
  "2 Locatie en gelegenheid\nOmschrijf de locatie en de gelegenheid waar zwak-alcolholhoudende drank wordt geschonken.\nOmschrijf de ruimte  Binnen in een gebouw / Binnen in een tent / Buiten\nOmschrijf de locatie\nAdres locatie\nOmschrijf de gelegenheid\n3 Dagen en tijdstippen\nVoor welke dagen en welke tijdstippen wordt de ontheffing gevraagd?\nDag Datum Van uur Tot uur\n4 GEGEVENS VERANTWOORDELIJKE 1\nVul hier de gegevens in van degene(n) onder die de directe leiding heeft over de verstrekking van zwak-alcolholhoudende drank.\nAchternaam M/V\nVoorletters (voornamen)\nGeboortedatum\nGeboorteplaats",
  "Telefoonnummer\nE-mailadres\nDe verantwoordelijke verklaart dat hij/zij: de leeftijd van 21 jaar heeft bereikt / niet in enig opzicht van slecht levensgedrag is\n5 GEGEVENS VERANTWOORDELIJKE 2\nVul hier de gegevens in van degene(n) die de directe leiding heeft over de verstrekking van zwak-alcolholhoudende drank.\nGeslachtsnaam M/V\nVoorletters (voornamen)\nGeboortedatum\nGeboorteplaats\nTelefoonnummer\nE-mailadres\nDe verantwoordelijke verklaart dat hij/zij: de leeftijd van 21 jaar heeft bereikt / niet in enig opzicht van slecht levensgedrag is\n6 Terugkerend evenement\nIs het een jaarlijks terugkerend evenement? Ja (vul ook de volgende vraag in) / Nee\nVerklaring bij een jaarlijks terugkerend evenement: het betreft een jaarlijks terugkerende zelfde bijzondere gelegenheid van zeer tijdelijke aard / de verstrekking van zwak-alcoholhoudende drank gebeurt altijd onder onmiddelijke leiding van dezelfde persoon of personen als hierboven genoemd.\n4 BIJLAGEN EN AANVULLINGEN\n1. van elke opgegeven verantwoordelijke: een kopie geldig legitimatiebewijs en een kopie van de geldige 'verklaring sociale hygiëne\n2. omschrijving van het evenement zelf (bijv. folder, flyer e.d.)",
  "Aanvulling/Opmerkingen\n5 ONDERTEKENING AANVRAGER\nPlaats/Datum Deurne,\nHandtekening aanvrager",
];

export const deurneModelCStructure: TemplateStructure = {
  chapters: [
    {
      type: "chapter",
      key: "toelichting",
      title: "Toelichting",
      children: [
        {
          type: "heading",
          key: "toelichting-tekst",
          text: "Met dit formulier kunt u een ontheffing aanvragen zoals bedoeld in artikel 35 van de Alcoholwet. Dit doet u als u zwak-alcoholische dranken wilt schenken tijdens een evenement of bijeenkomst. Alleen als het evenement plaatsvindt in een horecagelegenheid met een vergunning hoeft dit niet. Het schenken van sterke drank tijdens een evenement is niet toegestaan. Hiervoor kunt u geen ontheffing aanvragen.",
        },
      ],
    },
    {
      type: "chapter",
      key: "gegevens-aanvrager",
      title: "2. Gegevens aanvrager",
      children: [
        { type: "text", key: "aanvrager-achternaam", label: "Achternaam" },
        {
          type: "choice",
          key: "aanvrager-mv",
          label: "M/V",
          multiple: false,
          options: [
            { value: "m", label: "Man" },
            { value: "v", label: "Vrouw" },
          ],
        },
        { type: "text", key: "aanvrager-voorletters", label: "Voorletters (voornamen)" },
        { type: "date", key: "aanvrager-geboortedatum", label: "Geboortedatum" },
        { type: "text", key: "aanvrager-adres", label: "Adres" },
        { type: "text", key: "aanvrager-postcode-woonplaats", label: "Postcode, woonplaats" },
        { type: "text", key: "aanvrager-telefoonnummer", label: "Telefoonnummer" },
        { type: "text", key: "aanvrager-email", label: "E-mailadres" },
      ],
    },
    {
      type: "chapter",
      key: "gegevens-bedrijf",
      title: "Gegevens bedrijf/organisatie",
      children: [
        { type: "text", key: "bedrijf-kvk-nummer", label: "KvK-nummer" },
        { type: "text", key: "bedrijf-vestigingsnummer", label: "Vestigingsnummer" },
        { type: "text", key: "bedrijf-naam", label: "Naam bedrijf/organisatie" },
        { type: "text", key: "bedrijf-adres", label: "Adres" },
        { type: "text", key: "bedrijf-postcode-woonplaats", label: "Postcode, woonplaats" },
        { type: "text", key: "bedrijf-contactpersoon", label: "Naam contactpersoon bedrijf" },
        { type: "text", key: "bedrijf-telefoonnummer", label: "Telefoonnummer" },
        { type: "text", key: "bedrijf-email", label: "E-mailadres" },
      ],
    },
    {
      type: "chapter",
      key: "locatie-gelegenheid",
      title: "2. Locatie en gelegenheid",
      children: [
        {
          type: "heading",
          key: "locatie-intro",
          text: "Omschrijf de locatie en de gelegenheid waar zwak-alcoholhoudende drank wordt geschonken.",
        },
        {
          type: "choice",
          key: "locatie-ruimte",
          label: "Omschrijf de ruimte",
          multiple: false,
          options: [
            { value: "binnen-gebouw", label: "Binnen in een gebouw" },
            { value: "binnen-tent", label: "Binnen in een tent" },
            { value: "buiten", label: "Buiten" },
          ],
        },
        { type: "textarea", key: "locatie-omschrijving", label: "Omschrijf de locatie" },
        { type: "text", key: "locatie-adres", label: "Adres locatie" },
        { type: "textarea", key: "locatie-gelegenheid-omschrijving", label: "Omschrijf de gelegenheid" },
      ],
    },
    {
      type: "chapter",
      key: "dagen-tijdstippen",
      title: "3. Dagen en tijdstippen",
      children: [
        {
          type: "heading",
          key: "dagen-intro",
          text: "Voor welke dagen en welke tijdstippen wordt de ontheffing gevraagd?",
        },
        {
          type: "table",
          key: "dagen-tabel",
          label: "Dagen en tijdstippen",
          scheduleRole: "event",
          columns: [
            { key: "dag", label: "Dag" },
            { key: "datum", label: "Datum" },
            { key: "van", label: "Van uur" },
            { key: "tot", label: "Tot uur" },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "verantwoordelijke-1",
      title: "4. Gegevens verantwoordelijke 1",
      children: [
        {
          type: "heading",
          key: "verantwoordelijke-1-intro",
          text: "Vul hier de gegevens in van degene die de directe leiding heeft over de verstrekking van zwak-alcoholhoudende drank.",
        },
        { type: "text", key: "verantw1-achternaam", label: "Achternaam" },
        {
          type: "choice",
          key: "verantw1-mv",
          label: "M/V",
          multiple: false,
          options: [
            { value: "m", label: "Man" },
            { value: "v", label: "Vrouw" },
          ],
        },
        { type: "text", key: "verantw1-voorletters", label: "Voorletters (voornamen)" },
        { type: "date", key: "verantw1-geboortedatum", label: "Geboortedatum" },
        { type: "text", key: "verantw1-geboorteplaats", label: "Geboorteplaats" },
        { type: "text", key: "verantw1-telefoonnummer", label: "Telefoonnummer" },
        { type: "text", key: "verantw1-email", label: "E-mailadres" },
        {
          type: "choice",
          key: "verantw1-verklaart",
          label: "De verantwoordelijke verklaart dat hij/zij:",
          multiple: true,
          options: [
            { value: "21-jaar", label: "de leeftijd van 21 jaar heeft bereikt" },
            {
              value: "goed-levensgedrag",
              label: "niet in enig opzicht van slecht levensgedrag is",
            },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "verantwoordelijke-2",
      title: "5. Gegevens verantwoordelijke 2",
      children: [
        {
          type: "heading",
          key: "verantwoordelijke-2-intro",
          text: "Vul hier de gegevens in van degene die de directe leiding heeft over de verstrekking van zwak-alcoholhoudende drank.",
        },
        { type: "text", key: "verantw2-achternaam", label: "Geslachtsnaam" },
        {
          type: "choice",
          key: "verantw2-mv",
          label: "M/V",
          multiple: false,
          options: [
            { value: "m", label: "Man" },
            { value: "v", label: "Vrouw" },
          ],
        },
        { type: "text", key: "verantw2-voorletters", label: "Voorletters (voornamen)" },
        { type: "date", key: "verantw2-geboortedatum", label: "Geboortedatum" },
        { type: "text", key: "verantw2-geboorteplaats", label: "Geboorteplaats" },
        { type: "text", key: "verantw2-telefoonnummer", label: "Telefoonnummer" },
        { type: "text", key: "verantw2-email", label: "E-mailadres" },
        {
          type: "choice",
          key: "verantw2-verklaart",
          label: "De verantwoordelijke verklaart dat hij/zij:",
          multiple: true,
          options: [
            { value: "21-jaar", label: "de leeftijd van 21 jaar heeft bereikt" },
            {
              value: "goed-levensgedrag",
              label: "niet in enig opzicht van slecht levensgedrag is",
            },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "terugkerend-evenement",
      title: "6. Terugkerend evenement",
      children: [
        {
          type: "choice",
          key: "terugkerend-ja-nee",
          label: "Is het een jaarlijks terugkerend evenement?",
          multiple: false,
          options: [
            { value: "ja", label: "Ja (vul ook de volgende vraag in)" },
            { value: "nee", label: "Nee" },
          ],
        },
        {
          type: "choice",
          key: "terugkerend-verklaring",
          label: "Verklaring bij een jaarlijks terugkerend evenement",
          multiple: true,
          options: [
            {
              value: "zelfde-gelegenheid",
              label:
                "het betreft een jaarlijks terugkerende zelfde bijzondere gelegenheid van zeer tijdelijke aard",
            },
            {
              value: "zelfde-leiding",
              label:
                "de verstrekking van zwak-alcoholhoudende drank gebeurt altijd onder onmiddellijke leiding van dezelfde persoon of personen als hierboven genoemd",
            },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "bijlagen",
      title: "4. Bijlagen en aanvullingen",
      children: [
        {
          type: "attachment",
          key: "bijlage-legitimatie",
          label:
            "Van elke opgegeven verantwoordelijke: kopie geldig legitimatiebewijs",
        },
        {
          type: "attachment",
          key: "bijlage-sociale-hygiene",
          label:
            "Van elke opgegeven verantwoordelijke: kopie verklaring sociale hygiëne",
        },
        {
          type: "attachment",
          key: "bijlage-omschrijving-evenement",
          label: "Omschrijving van het evenement zelf (bijv. folder, flyer e.d.)",
        },
        {
          type: "textarea",
          key: "aanvulling-opmerkingen",
          label: "Aanvulling/Opmerkingen",
        },
      ],
    },
    {
      type: "chapter",
      key: "ondertekening",
      title: "5. Ondertekening aanvrager",
      children: [
        { type: "text", key: "ondertekening-plaats-datum", label: "Plaats/Datum" },
        {
          type: "heading",
          key: "ondertekening-hint",
          text: "Handtekening aanvrager: dit formulier moet na het printen met de hand ondertekend worden.",
        },
      ],
    },
  ],
};
