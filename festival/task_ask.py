"""Een vraag over een taak stellen via WhatsApp, de telefoon of de mail.

De app verstuurt zelf niets: het zijn gewone links die de eigen app van de
organisator openen, met de taak al in het bericht. Wie er op tikt, kiest
zelf of het bericht weg gaat."""

from urllib.parse import quote

from django.utils import formats


def wa_number(phone):
    """Een Nederlands of internationaal nummer zoals wa.me het wil: alleen
    cijfers, met landcode. Leeg als er geen bruikbaar nummer staat."""
    # "+31 (0)6 ..." is hetzelfde nummer als "+31 6 ...".
    raw = (phone or "").strip().replace("(0)", "")
    digits = "".join(ch for ch in raw if ch.isdigit())
    if raw.startswith("+"):
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 10:
        # Zonder landcode nemen we aan dat het een Nederlands nummer is; een
        # andere lengte is dat niet, en dan liever geen knop dan een verkeerde.
        return "31" + digits[1:]
    else:
        return ""
    if digits.startswith("310"):
        digits = "31" + digits[3:]
    return digits if 9 <= len(digits) <= 15 else ""


def question(task):
    """De eerste regel van het bericht: waar het over gaat."""
    text = f"Vraag over '{task.title}' (KOZ Festival"
    if task.due_date:
        text += f", klaar vóór {formats.date_format(task.due_date, 'j F')}"
    return text + "): "


def links(task):
    """De knoppen bij een taak. Met een contact: rechtstreeks naar die persoon.
    Altijd: WhatsApp openen en zelf kiezen aan wie."""
    text = question(task)
    contact = task.contact
    out = {"contact": contact, "share": "https://wa.me/?text=" + quote(text, safe="")}
    if contact is None:
        return out
    first_name = contact.person.split()[0] if contact.person.strip() else ""
    # "Dhr." of "J." is geen voornaam om iemand mee aan te spreken.
    if first_name.endswith("."):
        first_name = ""
    out["first_name"] = first_name
    greeting = f"Hoi {first_name}, " if first_name else "Hoi, "
    opening = greeting + text[0].lower() + text[1:]
    number = wa_number(contact.phone)
    if number:
        out["whatsapp"] = f"https://wa.me/{number}?text=" + quote(opening, safe="")
    if contact.phone:
        out["tel"] = "tel:+" + number if number else "tel:" + quote(
            "".join(ch for ch in contact.phone if ch.isdigit() or ch == "+"), safe="+"
        )
    if contact.email:
        out["mail"] = (
            "mailto:" + quote(contact.email, safe="@") + "?subject=" + quote(f"Vraag over {task.title} (KOZ Festival)", safe="")
            + "&body=" + quote(greeting.rstrip(", ") + ",\n\nIk heb een vraag over " + task.title + ":\n\n", safe="")
        )
    return out
