import type { TemplateStructure } from "@/lib/templates/types";

export const deurneEvenementenvergunningTitle = "Aanvraagformulier evenementenvergunning";
export const deurneEvenementenvergunningFormKey = "evenementenvergunning";

export const deurneEvenementenvergunningStructure: TemplateStructure = {
  chapters: [
    {
      type: "chapter",
      key: "aanvrager",
      title: "1. Gegevens van de aanvrager / organisator",
      children: [
        { type: "text", key: "aanvrager-naam", label: "Naam stichting/vereniging/persoon" },
        { type: "text", key: "aanvrager-adres", label: "Adres" },
        { type: "text", key: "aanvrager-postcode-woonplaats", label: "Postcode en woonplaats" },
        { type: "text", key: "aanvrager-contactpersoon", label: "Contactpersoon" },
        { type: "text", key: "aanvrager-telefoonnummer", label: "Telefoonnummer" },
        { type: "text", key: "aanvrager-email", label: "E-mail" },
        { type: "text", key: "aanvrager-vestigingsnummer-kvk", label: "Vestigingsnummer Kamer van Koophandel" },
      ],
    },
    {
      type: "chapter",
      key: "evenement",
      title: "2. Gegevens evenement",
      children: [
        { type: "text", key: "evenement-naam", label: "Naam evenement" },
        { type: "text", key: "evenement-gelegenheid", label: "Ter gelegenheid waarvan" },
        { type: "text", key: "evenement-locatie", label: "Locatie van het evenement" },
        { type: "text", key: "evenement-oppervlakte", label: "Oppervlakte van de locatie" },
        { type: "text", key: "evenement-contactpersoon", label: "Naam contactpersoon tijdens evenement" },
        { type: "text", key: "evenement-telefoonnummer", label: "Telefoonnummer tijdens evenement" },
        {
          type: "table",
          key: "evenement-datums-tijdstippen",
          label: "A. Datums en tijdstippen (incl. op- en afbouw)",
          scheduleRole: "eventBuildupBreakdown",
          columns: [
            { key: "omschrijving", label: "Omschrijving (bijv. Datum, Datum opbouwen, Datum afbreken)" },
            { key: "datum", label: "Datum" },
            { key: "van", label: "Van uur" },
            { key: "tot", label: "Tot uur" },
          ],
        },
        {
          type: "textarea",
          key: "evenement-omschrijving",
          label:
            "B. Omschrijving (soort / doelstellingen). Voor optocht of bijvoorbeeld wielerwedstrijd ook parcours bijvoegen.",
        },
        {
          type: "attachment",
          key: "evenement-programma-bijlage",
          label: "Programma / parcours (indien van toepassing)",
        },
        {
          type: "choice",
          key: "evenement-leeftijdsgroepen",
          label: "C. Aangeven leeftijdsgroepen",
          multiple: true,
          options: [
            { value: "0-12-met-ouders", label: "0 - 12 jaar (met aanwezigheid ouders)" },
            { value: "0-12-zonder-ouders", label: "0 - 12 jaar (zonder aanwezigheid ouders)" },
            { value: "12-18", label: "12 - 18 jaar" },
            { value: "18-30", label: "18 - 30 jaar" },
            { value: "30-45", label: "30 - 45 jaar" },
            { value: "45-plus", label: "> 45 jaar" },
            { value: "alle-leeftijden", label: "Alle leeftijden" },
          ],
        },
        {
          type: "table",
          key: "evenement-aantal-bezoekers",
          label: "D. Aantal bezoekers / deelnemers (bij een meerdaags evenement aantallen per dag)",
          columns: [
            { key: "datum", label: "Datum" },
            { key: "bezoekers", label: "Aantal bezoekers gelijktijdig" },
            { key: "deelnemers", label: "Aantal deelnemers gelijktijdig" },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "terrein",
      title: "3. Evenemententerrein",
      children: [
        {
          type: "heading",
          key: "terrein-intro",
          text: "Bij deze aanvraag moet u een gedetailleerde plattegrond op schaal 1:1000 bijvoegen, met o.a. de indeling van het terrein, in-/uit-/nooduitgangen met doorgangsbreedte, afstand tot omliggende gebouwen, blusmiddelen, nood- en transparantverlichting en wegafzettingen. Bij tenten ook een plattegrondtekening van de tent inclusief tentboek. Zonder deze plattegrond(en) kan de aanvraag niet in behandeling worden genomen.",
        },
        {
          type: "attachment",
          key: "terrein-plattegrond",
          label: "Plattegrond evenemententerrein (schaal 1:1000)",
        },
        {
          type: "attachment",
          key: "terrein-tent-plattegrond",
          label: "Plattegrondtekening tent + tentboek (indien van toepassing)",
        },
        {
          type: "table",
          key: "terrein-objecten",
          label: "Plaatsing objecten (bijv. podium, tenten, kramen, tappunten, terras, toiletten, douches, drinkwatervoorziening, barbecue/frituren, speeltoestellen/attracties, stoelenplan, overig)",
          columns: [
            { key: "object", label: "Object" },
            { key: "aanwezig", label: "Ja/Nee" },
            { key: "aantal", label: "Aantal" },
            { key: "afmetingen", label: "Afmetingen" },
            { key: "toelichting", label: "Toelichting" },
          ],
        },
        {
          type: "table",
          key: "terrein-veiligheidsvoorzieningen",
          label: "Aanwezige veiligheidsvoorzieningen (bijv. nooduitgangen, organisatiekantoor, EHBO-plaats, brandblussers, generatoren, verlichte calamiteitenroute)",
          columns: [
            { key: "voorziening", label: "Voorziening" },
            { key: "aanwezig", label: "Ja/Nee" },
            { key: "aantal", label: "Aantal" },
            { key: "afmetingen", label: "Afmetingen" },
            { key: "toelichting", label: "Toelichting" },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "verkeer",
      title: "4. Verkeersmaatregelen",
      children: [
        { type: "checkbox", key: "verkeer-parkeergelegenheid", label: "A. Parkeergelegenheid aanwezig (op tekening aangeven)" },
        { type: "text", key: "verkeer-parkeergelegenheid-aantal", label: "Aantal parkeerplaatsen" },
        { type: "text", key: "verkeer-parkeergelegenheid-locatie", label: "Locatie parkeergelegenheid" },
        { type: "checkbox", key: "verkeer-fietsenstallingen", label: "B. Fietsenstallingen aanwezig (op tekening aangeven)" },
        { type: "text", key: "verkeer-fietsenstallingen-aantal", label: "Aantal fietsenstallingen" },
        { type: "text", key: "verkeer-fietsenstallingen-locatie", label: "Locatie fietsenstallingen" },
        {
          type: "table",
          key: "verkeer-afsluiting-straten",
          label: "C. Afsluiting straten / pleinen",
          columns: [
            { key: "straatnaam", label: "Straatnaam" },
            { key: "datum", label: "Datum" },
            { key: "van", label: "Van uur" },
            { key: "tot", label: "Tot uur" },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "muziek",
      title: "5. Muziek en geluidsniveau",
      children: [
        { type: "checkbox", key: "muziek-ja", label: "A. Wilt u muziek ten gehore brengen?" },
        { type: "checkbox", key: "muziek-ander-geluid", label: "B. Wilt u ander geluid ten gehore brengen? (omroepen / anders)" },
        {
          type: "choice",
          key: "muziek-binnen-buiten",
          label: "C. Wilt u dit binnen of buiten of beide doen?",
          multiple: false,
          options: [
            { value: "binnen", label: "Binnen" },
            { value: "buiten", label: "Buiten" },
            { value: "beide", label: "Beide" },
          ],
        },
        {
          type: "choice",
          key: "muziek-versterkt",
          label: "D. Versterkte of onversterkte muziek?",
          multiple: false,
          options: [
            { value: "versterkt", label: "Versterkt" },
            { value: "onversterkt", label: "Onversterkt" },
          ],
        },
        {
          type: "choice",
          key: "muziek-levend",
          label: "E. Levende of mechanische muziek?",
          multiple: false,
          options: [
            { value: "levend", label: "Levend" },
            { value: "mechanisch", label: "Mechanisch" },
          ],
        },
        {
          type: "text",
          key: "muziek-soort",
          label: "F. Soort muziek (Klassiek / Levenslied / (Hard-)rock / Top 40 / House / anders)",
        },
        {
          type: "table",
          key: "muziek-tijden",
          label: "G. Wanneer en op welke tijden wilt u muziek ten gehore brengen, inclusief soundcheck?",
          scheduleRole: "soundcheck",
          columns: [
            { key: "datum", label: "Datum" },
            { key: "van", label: "Van uur" },
            { key: "tot", label: "Tot uur" },
          ],
        },
        {
          type: "choice",
          key: "muziek-max-db",
          label: "Maximale geluidsniveau, gemeten op 2 meter van de bron",
          multiple: false,
          options: [
            { value: "75", label: "75 dB(A)" },
            { value: "80", label: "80 dB(A)" },
            { value: "90", label: "90 dB(A)" },
            { value: "100", label: "100 dB(A)" },
            { value: "110", label: "110 dB(A)" },
            { value: "120", label: "120 dB(A)" },
          ],
        },
      ],
    },
    {
      type: "chapter",
      key: "drank",
      title: "6. Drankverstrekking",
      children: [
        {
          type: "checkbox",
          key: "drank-alcohol",
          label: "A. Wilt u (zwak)alcoholische drank verstrekken?",
        },
        {
          type: "heading",
          key: "drank-alcohol-hint",
          text: "Zo ja, dan moet hiervoor ook een ontheffing op grond van artikel 35 van de Alcoholwet worden aangevraagd (zie het formulier Model C in deze gemeente).",
        },
        {
          type: "textarea",
          key: "drank-maatregelen-onder-18",
          label: "B. Welke maatregelen neemt u om alcoholgebruik onder de 18 jaar te voorkomen?",
        },
        {
          type: "textarea",
          key: "drank-kenbaar-onder-18",
          label: "C. Op welke wijze wordt dit aan bezoekers jonger dan 18 jaar kenbaar gemaakt?",
        },
        {
          type: "textarea",
          key: "drank-maatregelen-boven-18",
          label: "D. Welke maatregelen neemt u om alcoholmisbruik door bezoekers van 18 jaar en ouder te voorkomen?",
        },
        {
          type: "textarea",
          key: "drank-kenbaar-boven-18",
          label: "E. Op welke wijze wordt dit aan bezoekers ouder dan 18 jaar kenbaar gemaakt?",
        },
      ],
    },
    {
      type: "chapter",
      key: "overnachten",
      title: "7. Wordt er gekampeerd of overnacht?",
      children: [
        { type: "checkbox", key: "overnachten-ja", label: "Wordt er gekampeerd of overnacht?" },
        { type: "text", key: "overnachten-locatie", label: "Locatie" },
        { type: "text", key: "overnachten-aantal-personen", label: "Aantal personen" },
        { type: "text", key: "overnachten-kampeermiddelen", label: "Aantal kampeermiddelen / welke" },
        { type: "text", key: "overnachten-periode", label: "Periode van/tot" },
      ],
    },
    {
      type: "chapter",
      key: "sanitair",
      title: "8. Sanitaire voorzieningen",
      children: [
        { type: "checkbox", key: "sanitair-toiletten", label: "A. Toiletvoorzieningen aanwezig" },
        { type: "text", key: "sanitair-toiletten-aantal", label: "Aantal toiletten" },
        { type: "checkbox", key: "sanitair-douches", label: "B. Douchevoorzieningen aanwezig" },
        { type: "text", key: "sanitair-douches-aantal", label: "Aantal douches" },
      ],
    },
    {
      type: "chapter",
      key: "gezondheid",
      title: "9. Gezondheid",
      children: [
        { type: "checkbox", key: "gezondheid-ehbo", label: "A. Is er EHBO aanwezig?" },
        { type: "text", key: "gezondheid-ehbo-aantal", label: "Aantal EHBO'ers" },
        {
          type: "text",
          key: "gezondheid-ehbo-niveau",
          label: "B. Wat is het niveau van de EHBO'ers? (Basic Life Support / Advanced Life Support etc.)",
        },
        {
          type: "textarea",
          key: "gezondheid-medische-voorzieningen",
          label: "C. Welke medische voorzieningen zijn er? (EHBO-post, ambulance, AED etc.)",
        },
        { type: "checkbox", key: "gezondheid-piercing-tatoeage", label: "D. Vinden er activiteiten plaats als piercing- of tatoeagezetters?" },
        { type: "checkbox", key: "gezondheid-levende-dieren", label: "E. Zijn er levende dieren bij het evenement betrokken?" },
      ],
    },
    {
      type: "chapter",
      key: "veiligheid",
      title: "10. Openbare orde en veiligheid",
      children: [
        {
          type: "choice",
          key: "veiligheid-maatregelen",
          label: "A. Welke veiligheidsmaatregelen heeft u genomen?",
          multiple: true,
          options: [
            { value: "beveiligingspersoneel", label: "Beveiligingspersoneel" },
            { value: "toegangscontrole", label: "Toegangscontrole" },
            { value: "cameratoezicht", label: "Cameratoezicht" },
            { value: "verlichting", label: "Verlichting" },
          ],
        },
        { type: "checkbox", key: "veiligheid-beveiligingsbedrijf-ingehuurd", label: "B. Heeft u een beveiligingsbedrijf ingehuurd?" },
        { type: "text", key: "veiligheid-beveiligingsbedrijf-naam", label: "C. Naam beveiligingsbedrijf" },
        { type: "text", key: "veiligheid-beveiligingsbedrijf-adres", label: "Adres" },
        { type: "text", key: "veiligheid-beveiligingsbedrijf-nd-nummer", label: "ND-nummer" },
        { type: "text", key: "veiligheid-beveiligingsbedrijf-contactpersoon", label: "Naam contactpersoon op evenement" },
        { type: "text", key: "veiligheid-beveiligingsbedrijf-telefoonnummer", label: "Telefoonnummer contactpersoon" },
      ],
    },
    {
      type: "chapter",
      key: "milieu",
      title: "11. Milieu",
      children: [
        {
          type: "textarea",
          key: "milieu-maatregelen",
          label: "A. Welke maatregelen neemt u om vervuiling van het terrein te voorkomen?",
        },
      ],
    },
    {
      type: "chapter",
      key: "materialen-gemeente",
      title: "12. Gebruik materialen gemeente",
      children: [
        {
          type: "heading",
          key: "materialen-gemeente-spelregels",
          text: "Spelregels: op is op, vraag niet meer materialen aan dan nodig, bezorgen/ophalen tijdens openingstijden gemeentewerf (ma-vr 07:30-16:30), materialen op één locatie afgeleverd en opgehaald, alleen gebruiken waarvoor bedoeld, afvalbakken leeg en schoon opleveren, schade komt voor rekening van de organisatie.",
        },
        {
          type: "textarea",
          key: "materialen-gemeente-omschrijving",
          label: "Gebruik materialen gemeente (bijv. dranghekken of afvalbakken)",
        },
      ],
    },
    {
      type: "chapter",
      key: "overige-aanvullingen",
      title: "13. Overige aanvullingen",
      children: [
        {
          type: "textarea",
          key: "overige-aanvullingen-omschrijving",
          label: "Overige aanvullingen (bijv. gebruik stroomkasten, uitschakelen carillon)",
        },
      ],
    },
    {
      type: "chapter",
      key: "ondertekening",
      title: "13. Ondertekening",
      children: [
        { type: "text", key: "ondertekening-plaatsnaam", label: "Plaatsnaam" },
        { type: "date", key: "ondertekening-datum", label: "Datum" },
        {
          type: "heading",
          key: "ondertekening-hint",
          text: "Handtekening aanvrager/organisator: dit formulier moet na het printen met de hand ondertekend worden.",
        },
      ],
    },
  ],
};

export const deurneEvenementenvergunningSourceText: string[] = [
  "Aanvraagformulier evenementenvergunning\n1. Gegevens van de aanvrager / organisator\nNaam stichting/vereniging/persoon, Adres, Postcode en woonplaats, Contactpersoon, Telefoonnummer, E-mail, Vestigingsnummer Kamer van Koophandel\n2. Gegevens evenement\nNaam evenement, Ter gelegenheid waarvan, Locatie van het evenement, Oppervlakte van de locatie, Naam contactpersoon tijdens evenement, Telefoonnummer tijdens evenement\nA. Datums en tijdstippen\nDatum Tijdstip: Datum, Datum opbouwen, Datum afbreken (van uur tot uur)\nB. Omschrijving (soort / doelstellingen), zo mogelijk programma bijvoegen. Voor optocht of bijvoorbeeld wielerwedstrijd ook parcours bijvoegen.",
  "C. Aangeven leeftijdsgroepen\nJa/Nee: 0-12 jaar (met aanwezigheid ouders), 0-12 jaar (zonder aanwezigheid ouders), 12-18 jaar, 18-30 jaar, 30-45 jaar, >45 jaar, Alle leeftijden\nD. Aantal bezoekers / deelnemers (bij een meerdaags evenement aantallen per dag)\nDatum, Aantal bezoekers gelijktijdig, Aantal deelnemers gelijktijdig\n3. Evenemententerrein (tekening op schaal 1:1000 bijvoegen)\nPlaatsing objecten Ja/Nee Aantal Afmetingen Toelichting: Podium, Tenten, Kramen, Tappunten, Terras, Toiletten, Douches, Drinkwatervoorziening voor bezoekers, Barbecue/frituren, Speeltoestellen/attracties, Stoelenplan, Overige objecten\nZijn de volgende onderdelen aanwezig: Nooduitgangen, Organisatiekantoor, EHBO-plaats",
  "Brandblussers, Generatoren, Verlichte calamiteitenroute\nBij deze aanvraag moet u een gedetailleerde plattegrond op schaal 1:1000 bijvoegen met o.a. indeling terrein, in-/uit-/nooduitgangen met doorgangsbreedte, afstand tot omliggende gebouwen, blusmiddelen, nood- en transparantverlichting, wegafzettingen. Bij tenten ook plattegrondtekening van de tent en tentboek. Zonder deze plattegrond(en) kan de aanvraag niet in behandeling worden genomen.\n4. Verkeersmaatregelen\nA. Parkeergelegenheid (op tekening aangeven)\nB. Fietsenstallingen (op tekening aangeven)\nC. Afsluiting straten / pleinen: Straatnaam, Datum, Tijdstip\n5. Muziek en geluidsniveau\nA. Wilt u muziek ten gehore brengen?\nB. Wilt u ander geluid ten gehore brengen? (omroepen / anders)\nC. Wilt u dit binnen of buiten of beide doen?",
  "D. Versterkte of onversterkte muziek?\nE. Levende of mechanische muziek?\nF. Soort muziek: Klassiek / Levenslied / (Hard-)rock / Top 40 / House / anders?\nG. Wanneer en op welke tijden wilt u muziek ten gehore brengen, inclusief soundcheck?\nMaximale geluidsniveau gemeten op 2 meter van de bron: 75/80/90/100/110/120 dB(A)\n6. Drankverstrekking\nA. Wilt u (zwak)alcoholische drank verstrekken? Zo ja, ontheffing artikel 35 Alcoholwet vereist.\nB. Welke maatregelen neemt u om alcoholgebruik onder de 18 jaar te voorkomen?\nC. Op welke wijze wordt dit aan bezoekers jonger dan 18 jaar kenbaar gemaakt?",
  "D. Welke maatregelen neemt u om alcoholmisbruik door bezoekers van 18 jaar en ouder te voorkomen?\nE. Op welke wijze wordt dit aan bezoekers ouder dan 18 jaar kenbaar gemaakt?\n7. Wordt er gekampeerd of overnacht?\nLocatie, Aantal personen, Aantal kampeermiddelen/welke, Periode van/tot\n8. Sanitaire voorzieningen\nA. Toiletvoorzieningen\nB. Douchevoorzieningen\n9. Gezondheid\nA. Is er EHBO aanwezig? Aantal EHBO'ers\nB. Wat is het niveau van de EHBO'ers? (Basic Life Support / Advanced Life Support etc.)\nC. Welke medische voorzieningen zijn er? (EHBO-post, ambulance, AED etc.)",
  "D. Vinden er activiteiten plaats als piercing- of tatoeagezetters?\nE. Zijn er levende dieren bij het evenement betrokken?\n10. Openbare orde en veiligheid\nA. Welke veiligheidsmaatregelen heeft u genomen? Beveiligingspersoneel, Toegangscontrole, Cameratoezicht, Verlichting\nB. Heeft u een beveiligingsbedrijf ingehuurd?\nC. Gegevens beveiligingsbedrijf: Naam, Adres, ND-nummer, Naam contactpersoon op evenement, Telefoonnummer contactpersoon\n11. Milieu\nA. Welke maatregelen neemt u om vervuiling van het terrein te voorkomen?\n12. Gebruik materialen gemeente\nBijvoorbeeld over het gebruik van dranghekken of afvalbakken",
  "Spelregels gebruik materialen: op is op, vraag niet meer aan dan nodig, bezorgen/ophalen tijdens openingstijden gemeentewerf ma-vr 07:30-16:30, één locatie, alleen gebruiken waarvoor bedoeld, afvalbakken leeg en schoon opleveren, schade voor rekening organisatie.\n13. Overige aanvullingen\nBijvoorbeeld over het gebruik van stroomkasten, uitschakelen carillon\n13. Ondertekening\nPlaatsnaam, Datum, Handtekening aanvrager/organisator",
];
