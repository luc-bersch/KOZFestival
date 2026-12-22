"""De opzet van de teksten voor Info, Veelgestelde vragen, Paklijst en Hulp.

Wat tussen [haken] staat moet de organisatie nog invullen; zo'n tekst blijft
verborgen tot dat gebeurd is. Sinds 1 december 2026 staat er niets meer tussen
haken: de hulpteksten noemen alleen wat zeker is (EHBO en garderobe staan op de
kaart, lockers via de ticketshop), niet de infostand of een prijs. De rest komt uit het ontwerp (``Bezoekers app/``),
de plattegrond van 2027 en www.koz-festival.nl (home, plan je bezoek, FAQ,
huisregels, KOZ Kids en KOZ-Festival, gelezen op 30 november 2026). Het adres
(Walsbergseweg) bevestigde de eigenaar. Bereikbaarheid kreeg op 2 december 2026 de
trein erbij (station Deurne, festivalinfo.nl); een buslijn naar het terrein noemen we
niet, want die is niet zeker.
"""

from .models import InfoBlock

# De tip onder Bereikbaarheid. Tot 2 december 2026 stond hier "zet op de kaart";
# de parkeerplaatsen liggen buiten de plattegrond, dus nu met de gps.
OLD_TRAVEL_TIP = "Tip: zet op de kaart waar je fiets of auto staat. Dan vind je hem 's nachts zo terug."
TRAVEL_TIP = "Tip: tik hieronder op Mijn fiets staat hier of Mijn auto staat hier als je hem neerzet. Dan wijst de app je 's nachts de weg terug."

# De tekst Bereikbaarheid van vóór 2 december 2026 (koz_bezoekersapp_bereikbaarheid).
OLD_TRAVEL = (
    "KOZ Festival is aan de Walsbergseweg in Deurne, vlak bij Helmond en een halfuur rijden van Eindhoven.\n\n"
    "Parkeren is gratis en er is genoeg plek; verkeersregelaars wijzen je de weg. Je fiets stal je bij het "
    "terrein."
)

INFO = InfoBlock.Kind.INFO
FAQ = InfoBlock.Kind.FAQ
PACKING = InfoBlock.Kind.PACKING
HELP = InfoBlock.Kind.HELP

STARTER_TEXTS = [
    (
        INFO,
        "Munten en betalen",
        "Een munt kost €1,99. Een bier is 1 munt, een Stëlz 2 munten.\n\n"
        "Op vrijdag en zaterdag betaal je op het terrein met munten. Je koopt ze met pin of contant bij de "
        "muntverkoop (Munten op de kaart). Op donderdag heb je geen munten nodig.\n\n"
        "- Munten worden niet teruggenomen.\n"
        "- Munten van vorige edities gelden niet.",
    ),
    (
        INFO,
        "KOZ Kids",
        "Donderdag 6 mei (Hemelvaartsdag) van 14:00 tot 18:00, voor kinderen tot ongeveer 12 jaar. "
        "Oudere broers en zussen zijn ook welkom. Met de robot-speurtocht: kijk onder Kids.\n\n"
        "Begeleiders betalen €2,50.",
    ),
    (
        INFO,
        "Line-up",
        "KOZ-Cantus (donderdagavond): Cantuccini, een cantusband van veertien man, en K3 Tribute.\n\n"
        "KOZ-Tribute (vrijdag): Jut & Jul, Ages of Rock, Little Lion Band (Mumford & Sons), Dowwen Hèze "
        "(Rowwen Hèze), Bad Medicine (Bon Jovi), Voltbeat (Volbeat) en Straatwaarde.\n\n"
        "KOZ-Festival (zaterdag): op de Mainstage, KOZ Harder en KOZ Groove. De line-up volgt.\n\n"
        "Alle speeltijden staan in de timetable.",
    ),
    (
        INFO,
        "Bereikbaarheid",
        "KOZ Festival is aan de Walsbergseweg in Deurne, vlak bij Helmond en een halfuur rijden van Eindhoven.\n\n"
        "- Met de auto: parkeren is gratis en er is genoeg plek; verkeersregelaars wijzen je de weg.\n"
        "- Met de fiets: je stalt je fiets bij het terrein.\n"
        "- Met de trein: stap uit op station Deurne (tussen Eindhoven en Venlo). Plan het laatste stuk met de "
        "OV-reisplanner hieronder.\n\n" + TRAVEL_TIP,
    ),
    (
        INFO,
        "Huisregels",
        "- Je komt alleen binnen met een geldig ticket of polsbandje. Je polsbandje is persoonlijk.\n"
        "- Donderdagavond en vrijdag 18+, zaterdag 16+. Alcohol pas vanaf 18 jaar.\n"
        "- Neem een echt legitimatiebewijs mee: paspoort, ID-kaart of rijbewijs. Een foto of digitale kopie "
        "telt niet.\n"
        "- Tassen en kleding kunnen bij de ingang worden gecontroleerd.\n"
        "- Roken alleen op de aangewezen plekken, niet in de tenten.\n"
        "- Wie het terrein verlaat, kan niet meer terug. Is er een belangrijke reden, bespreek dat dan bij de "
        "ingang.",
    ),
    (
        HELP,
        "EHBO",
        "De EHBO-post staat op de plattegrond: zoek op EHBO. Voel je je niet goed, of zie je iemand die hulp "
        "nodig heeft? Ga naar de EHBO-post of spreek een medewerker of beveiliger aan.\n\n"
        "Bij levensgevaar bel je meteen 112.",
    ),
    (
        HELP,
        "Hulp nodig?",
        "Spreek een medewerker of beveiliger aan; zij helpen je verder. Gaat het om je gezondheid, ga dan naar "
        "de EHBO-post (zie de plattegrond).\n\n"
        "Bij levensgevaar bel je meteen 112.",
    ),
    (
        HELP,
        "Kind kwijt?",
        "Blijf rustig en spreek meteen een medewerker of beveiliger aan. Zij helpen zoeken.\n\n"
        "- Spreek vooraf met je kind een vaste plek af.\n"
        "- Zet je telefoonnummer op een polsbandje of briefje.",
    ),
    # --- Veelgestelde vragen: de kop is de vraag ---------------------------------
    (
        FAQ,
        "Waar koop ik munten?",
        "Bij de muntverkoop; zoek op de kaart naar Munten. Je betaalt met pin of contant. Een munt kost €1,99.",
    ),
    (
        FAQ,
        "Wat mag niet mee naar binnen?",
        "- Wapens en drugs\n"
        "- Eigen eten en drinken\n"
        "- Glas, blikjes en plastic flessen\n"
        "- Vuurwerk en fakkels\n"
        "- (Vape)rookmachines\n"
        "- Professionele foto- en videoapparatuur, tenzij je toestemming hebt\n\n"
        "Zonnebrand mag wel mee.",
    ),
    (
        FAQ,
        "Mogen kinderen mee?",
        "Op KOZ Kids (donderdagmiddag) juist wel: dat is voor kinderen tot ongeveer 12 jaar. Voor de andere "
        "onderdelen geldt een minimumleeftijd: donderdagavond en vrijdag 18+, zaterdag 16+.",
    ),
    (
        FAQ,
        "Waar kan ik parkeren?",
        "Bij het terrein. Parkeren is gratis en er is genoeg plek; verkeersregelaars wijzen je de weg. "
        "Met de fiets kun je stallen bij het terrein.",
    ),
    (
        FAQ,
        "Kan ik een locker huren?",
        "Ja, via de ticketshop (tickets.koz-festival.nl). Bij een weekendlocker is één dag gratis.",
    ),
    (
        FAQ,
        "Ik ben mijn ticket kwijt. Wat nu?",
        "Vraag hem opnieuw op via v2.rdtickets.nl/lost.",
    ),
    (
        FAQ,
        "Is er drinkwater?",
        "Bij hoge temperaturen zijn er watertappunten op het terrein.",
    ),
    (
        FAQ,
        "Is het terrein toegankelijk met een rolstoel?",
        "Het terrein is bereikbaar met een rolstoel, maar het blijft een weiland. Hulp nodig? Spreek een "
        "medewerker aan.",
    ),
    (
        FAQ,
        "Werkt de app zonder netwerk?",
        "Ja. Open de app één keer met netwerk, dan staan de timetable, de kaart, deze info en de speurtocht "
        "op je telefoon. Zet hem op je beginscherm, dan vind je hem snel terug.",
    ),
    (
        FAQ,
        "Hoe spreken we af als we elkaar kwijtraken?",
        "Zet onder Kaart jullie ontmoetingsplek neer en deel hem met je groep. "
        "De plek blijft op je telefoon staan, ook zonder netwerk.",
    ),
    (
        FAQ,
        "Kan ik zien wanneer mijn favoriete acts spelen?",
        "Tik op het hartje bij een act. Onder Mijn schema staan al je favorieten, en de app waarschuwt als "
        "twee ervan tegelijk zijn. Met meldingen aan krijg je een kwartier vooraf een seintje. Je kunt je "
        "schema ook in je agenda zetten of delen met je groep.",
    ),
    (
        FAQ,
        "Wat weet de app over mij?",
        "Bijna niets. Je naam, leeftijd, ontmoetingsplek en paklijst blijven op je "
        "telefoon. Naar KOZ gaan alleen de antwoorden op de vragen bij de eerste start, als losse tellingen. "
        "Meld je iets als verloren of gevonden, dan krijgt KOZ wat je daar invult; een maand na het festival "
        "gooien we dat weg. "
        "Zet je meldingen aan, dan krijgt KOZ ook het pushadres van je telefoon, de dagen die je koos en je "
        "favoriete acts: zo weet de app voor wie de herinnering een kwartier vooraf is. Zet je meldingen uit, "
        "dan gaat dat weer weg.",
    ),
    (
        FAQ,
        "Is er een garderobe?",
        "Ja, de garderobe staat op de plattegrond. Liever een locker? Die huur je via de ticketshop, waar je "
        "ook de prijs ziet. Bij een weekendlocker krijg je één dag gratis.",
    ),
    # --- Paklijst: elke regel met "- " is in de app af te vinken ---------------------
    (
        PACKING,
        "Niet vergeten",
        "- Je ticket\n"
        "- Legitimatiebewijs (paspoort, ID-kaart of rijbewijs)\n"
        "- Telefoon, opgeladen\n"
        "- Powerbank en kabel\n"
        "- Pinpas of contant geld voor munten\n"
        "- Regenjas of poncho\n"
        "- Zonnebrand en een pet\n"
        "- Oordopjes",
    ),
    (
        PACKING,
        "Met kinderen",
        "- Gehoorbescherming voor je kind\n"
        "- Polsbandje met je telefoonnummer\n"
        "- Een extra trui voor als het afkoelt\n"
        "- Doekjes en pleisters",
    ),
]


def seed_missing(edition, user=None):
    """Zet de teksten klaar die er nog niet zijn (op kop), verborgen.
    Geeft het aantal nieuwe teksten."""
    existing = set(InfoBlock.objects.filter(edition=edition).values_list("title", flat=True))
    created = 0
    for position, (kind, title, body) in enumerate(STARTER_TEXTS):
        if title in existing:
            continue
        InfoBlock.objects.create(
            edition=edition, kind=kind, title=title, body=body, position=position, updated_by=user
        )
        created += 1
    return created


def missing(edition):
    existing = set(InfoBlock.objects.filter(edition=edition).values_list("title", flat=True))
    return [title for _, title, _ in STARTER_TEXTS if title not in existing]
