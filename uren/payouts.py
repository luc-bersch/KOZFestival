"""Hulpmiddelen rond de tenaamstelling van een uitbetaalrekening.

De naam bij een rekeningnummer is offline niet te controleren; alleen een
dienst als de IBAN-Naam Check weet het zeker, en die bestaat bovendien alleen
voor Nederlandse rekeningen. Wat hier staat is daarom geen bewijs maar een
signaal: wijkt de tenaamstelling zichtbaar af van de accountnaam, dan moet een
beheerder er even naar kijken.

De vergelijking is bewust ruim. "J. de Vries", "Jan de Vries" en "Vries, Jan de"
horen alle drie bij dezelfde persoon; een rekening op naam van een ouder hoort
juist wél op te vallen.
"""

import unicodedata

# Tussenvoegsels dragen geen onderscheidende betekenis en staan bij banken vaak
# ergens anders dan in de accountnaam.
INFIXES = {
    "van", "de", "der", "den", "het", "ten", "ter", "te", "op", "aan", "in",
    "uit", "bij", "voor", "tot", "vd", "vand", "d", "l", "la", "le", "du",
    "des", "von", "zu", "of", "the", "el", "al", "ben", "bin",
}


def _strip_accents(text):
    normalised = unicodedata.normalize("NFKD", text)
    return "".join(
        character for character in normalised if not unicodedata.combining(character)
    )


def name_tokens(name):
    """De betekenisdragende delen van een naam, genormaliseerd."""
    cleaned = _strip_accents(name or "").casefold()
    cleaned = "".join(
        character if character.isalnum() else " " for character in cleaned
    )
    return [
        token
        for token in cleaned.split()
        if token and token not in INFIXES
    ]


def names_look_alike(holder_name, account_name):
    """Horen deze twee namen plausibel bij dezelfde persoon?

    De achternaam — het langste deel — moet overeenkomen. De overige delen
    mogen initialen zijn: "J." bij "Jan" telt als hetzelfde.
    """
    holder = name_tokens(holder_name)
    account = name_tokens(account_name)
    if not holder or not account:
        return False
    if set(holder) == set(account):
        return True
    holder_surname = max(holder, key=len)
    account_surname = max(account, key=len)
    if holder_surname != account_surname:
        return False
    holder_rest = [token for token in holder if token != holder_surname]
    account_rest = [token for token in account if token != account_surname]
    if not holder_rest or not account_rest:
        # Alleen een achternaam bekend: dat is te weinig om af te keuren.
        return True
    return _initials(holder_rest) == _initials(account_rest)


def _initials(tokens):
    return {token[0] for token in tokens if token}
