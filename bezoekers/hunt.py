"""Wat de speurtocht naar de app stuurt, en het voorbeeld uit het ontwerp.

Net als ``content.py`` noemt ``bundle`` elk veld bij naam. De antwoorden staan
in het pakket, want het spel moet zonder netwerk werken en na drie keer fout
de oplossing tonen. Alleen de codes van de borden en van de verenigingen en de
geheime code staan er als hash in: die moet je echt bij het bord of de
vereniging halen.
"""

from django.db import transaction

from . import voice
from .models import Poi
from .models_hunt import Hunt, HuntPost, HuntTask, normalise, secret_hash

LEVELS = [value for value, _ in HuntTask.Level.choices]
LEVEL_NAMES = {"robotje": "Robotje", "uitvinder": "Uitvinder", "meester": "Meester-uitvinder"}
LEVEL_ADVICE = {"robotje": "0–5 jaar, samen met een ouder", "uitvinder": "6–8 jaar", "meester": "9–12 jaar"}

# Hoe groot de schuifpuzzel en het memoryspel per niveau zijn.
PUZZLE_SIZE = {"robotje": 3, "uitvinder": 3, "meester": 4}
MEMORY_PAIRS = {"robotje": 3, "uitvinder": 4, "meester": 6}


def visible(edition):
    """De speurtocht als hij zichtbaar is gemaakt, anders ``None``."""
    return Hunt.objects.filter(edition=edition, published=True).first()


def _task(task):
    kind = task.kind
    item = {"kind": kind, "prompt": task.prompt, "hint": task.hint, "letter": task.letter.upper()}
    if kind == HuntTask.Kind.CHOICE:
        item["options"] = task.option_list()
        item["answer"] = task.answer.strip()
    elif kind == HuntTask.Kind.NUMBER:
        item["answer"] = task.answer.strip()
    elif kind == HuntTask.Kind.TEXT:
        # Alle goede antwoorden, al in de vorm waarin de app vergelijkt.
        item["answers"] = [normalise(part) for part in task.answer.split("|") if normalise(part)]
        item["solution"] = task.answer.split("|")[0].strip()
    elif kind == HuntTask.Kind.CLUB:
        item["code_hash"] = secret_hash(task.answer)
    elif kind == HuntTask.Kind.PUZZLE:
        item["size"] = PUZZLE_SIZE[task.level]
    elif kind == HuntTask.Kind.MEMORY:
        item["pairs"] = MEMORY_PAIRS[task.level]
    return item


def bundle(hunt, poi_ids):
    """De speurtocht voor het inhoudspakket. ``poi_ids``: de punten die in het
    pakket staan; een post verwijst alleen naar een zichtbaar punt."""
    posts = []
    for post in hunt.posts.filter(active=True).prefetch_related("tasks"):
        tasks = {task.level: _task(task) for task in post.tasks.all()}
        # Een niveau zonder opdracht: dan is het bord scannen genoeg.
        for level in LEVELS:
            tasks.setdefault(level, {"kind": "scan", "prompt": "", "hint": "", "letter": ""})
        posts.append(
            {
                "id": post.pk,
                "number": post.number,
                "part": post.part,
                "place": post.place,
                "poi": post.poi_id if post.poi_id in poi_ids else None,
                "bonus": post.bonus,
                "code_hash": secret_hash(post.code),
                "parent_tip": post.parent_tip,
                "tasks": tasks,
            }
        )
    return {
        "title": hunt.title,
        "intro": hunt.intro,
        "reward": hunt.reward,
        "master_reward": hunt.master_reward,
        "reward_place": hunt.reward_place,
        "codeword_hash": secret_hash(hunt.codeword) if normalise(hunt.codeword) else None,
        "codeword_length": len(normalise(hunt.codeword)),
        # De podiumcode, als hash: je moet hem echt bij het podium horen.
        "stage_code_hash": secret_hash(hunt.stage_code) if normalise(hunt.stage_code) else None,
        "stage_when": hunt.stage_when if normalise(hunt.stage_code) else "",
        "levels": [
            {"id": level, "name": LEVEL_NAMES[level], "advice": LEVEL_ADVICE[level]} for level in LEVELS
        ],
        "posts": posts,
        # Ingesproken zinnen: alleen sleutels en adressen van eigen bestanden.
        "voice": voice.urls(),
    }


# --- Het voorbeeld uit het ontwerp (Bezoekers app/02-KOZ-Kids-game.md) ----------

K = HuntTask.Kind
EXAMPLE = [
    (
        "Antenne", "Reuzenrad", "reuzenrad",
        {
            "robotje": (K.CONFIRM, "Wijs alle kleuren van de bakjes van het reuzenrad aan.", "", "", ""),
            "uitvinder": (K.NUMBER, "Hoeveel bakjes heeft het reuzenrad?", "", "12", "Tel ze samen met iemand, één voor één."),
            "meester": (K.TEXT, "Ik draai rond maar kom nergens. Wat ben ik?", "", "reuzenrad|het reuzenrad|draaimolen", "Kijk eens omhoog."),
        },
        "R",
    ),
    (
        "Kop", "Kinderpodium", "kinderpodium",
        {
            "robotje": (K.CONFIRM, "Doe de robotdans na: armen recht, draaien en piepen!", "", "", ""),
            "uitvinder": (K.CHOICE, "Wat staat er op het doek van het podium?", "Een robot\nEen raket\nEen draak", "Een robot", "Loop naar de voorkant van het podium."),
            "meester": (K.CHOICE, "Je staat met je rug naar het podium. Wat zie je recht voor je?", "De ingang\nDe bar\nDe draaimolen", "De draaimolen", "Kijk op de kaart in de app."),
        },
        "O",
    ),
    (
        "Lijf", "Draaimolen", "draaimolen",
        {
            "robotje": (K.CONFIRM, "Welk dier zit er op de draaimolen? Wijs het aan en maak zijn geluid.", "", "", ""),
            "uitvinder": (K.PUZZLE, "Leg de stukjes van het robotlijf in de goede volgorde.", "", "", ""),
            "meester": (K.CHOICE, "Tandwiel A draait rechtsom en duwt B, B duwt C en C duwt D. Welke kant draait D op?", "Rechtsom\nLinksom", "Linksom", "Twee tandwielen naast elkaar draaien altijd tegen elkaar in."),
        },
        "B",
    ),
    (
        "Linkerarm", "Food corner", "eten",
        {
            "robotje": (K.CONFIRM, "Zoek iets geels in de buurt en wijs het aan.", "", "", ""),
            "uitvinder": (K.NUMBER, "Je hebt 3 frietjes en krijgt er 4 bij. Hoeveel frietjes heb je nu?", "", "7", "Tel op je vingers: 3 en dan nog 4."),
            "meester": (K.PUZZLE, "Schuif de stukjes van de robotarm op hun plek.", "", "", ""),
        },
        "O",
    ),
    (
        "Rechterarm", "Workshop van de verenigingen", "",
        {
            "robotje": (K.CLUB, "Doe mee met de workshop. De vereniging geeft je een code.", "", "KOZ", ""),
            "uitvinder": (K.CLUB, "Doe mee met de workshop. De vereniging geeft je een code.", "", "KOZ", ""),
            "meester": (K.CLUB, "Doe mee met de workshop. De vereniging geeft je een code.", "", "KOZ", ""),
        },
        "T",
    ),
    (
        "Benen", "Entree", "ingang",
        {
            "robotje": (K.SCAN, "", "", "", ""),
            "uitvinder": (K.MEMORY, "Zoek de paren. Lukt het in één keer?", "", "", ""),
            "meester": (K.CHOICE, "Zet in de goede volgorde: wat bouw je het eerst aan een robot?", "Benen, lijf, kop\nKop, benen, lijf\nLijf, kop, benen", "Benen, lijf, kop", "Een robot moet eerst kunnen staan."),
        },
        "",
    ),
]


@transaction.atomic
def seed_example(hunt):
    """Zet de zes posten uit het ontwerp klaar, met opdrachten voor alle drie
    de niveaus. Alleen als er nog geen posten zijn; geeft het aantal terug."""
    if hunt.posts.exists():
        return 0
    pois = list(Poi.objects.filter(edition=hunt.edition))
    for number, (part, place, poi_word, tasks, letter) in enumerate(EXAMPLE, start=1):
        poi = next((p for p in pois if poi_word and poi_word in p.name.casefold()), None)
        post = HuntPost.objects.create(hunt=hunt, number=number, part=part, place=place, poi=poi)
        for level, (kind, prompt, options, answer, hint) in tasks.items():
            HuntTask.objects.create(
                post=post, level=level, kind=kind, prompt=prompt, options=options,
                answer=answer, hint=hint, letter=letter if level == "meester" else "",
            )
    if not normalise(hunt.codeword):
        hunt.codeword = "ROBOT"
        hunt.save(update_fields=["codeword", "updated_at"])
    return len(EXAMPLE)
