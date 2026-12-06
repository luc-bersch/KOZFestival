"""Kleine hulpfuncties die alle schermen van de festival-app delen."""

from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme


def back(request, fallback):
    """Terug naar het scherm waar de actie vandaan kwam, met filters en al.

    Het formulier stuurt dat scherm mee als ``next``. Alleen een adres op deze
    site wordt gevolgd; al het andere gaat naar ``fallback``, zodat een
    verzonnen ``next`` niemand naar een andere site kan sturen.
    """
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(target)
    return redirect(fallback)


def no_edition(request):
    """Zonder huidige editie valt er niets te tonen; leg uit hoe dat komt."""
    return render(request, "festival/no_edition.html")


def to_anchor(url_name, pk, anchor=""):
    """Redirect naar een detailpagina, eventueel naar een onderdeel daarvan."""
    response = redirect(url_name, pk)
    if anchor:
        response["Location"] += f"#{anchor}"
    return response


# Een toevoegformulier staat vaak op dezelfde pagina als het venster waarin je
# een bestaand item aanpast. Met eigen id's wijst elk label naar zijn eigen
# veld; anders zet een tik op een label het veld in het andere formulier om.
NEW_IDS = "nieuw-%s"


def search_term(request, name="q"):
    """De zoektekst uit de adresbalk: ingekort, en zonder het nul-teken waar
    de database op stukloopt."""
    return request.GET.get(name, "").replace("\x00", "").strip()[:100]


def wanted(request, current):
    """De stand die de gebruiker met een vinkje bedoelt.

    Het formulier stuurt mee wat het wil bereiken (``done`` = 1 of 0), afgeleid
    van wat er op dat moment op het scherm stond. Zo klapt een vinkje niet
    terug als twee mensen dezelfde regel aantikken of iemand dubbel tikt: de
    tweede tik vraagt om de stand die er al is. Zonder ``done`` (een oud
    formulier) wisselt de stand.
    """
    value = request.POST.get("done")
    if value == "1":
        return True
    if value == "0":
        return False
    return not current


def as_id(value):
    """Een nummer uit een formulier of adres, of None als het er geen is."""
    value = (value or "").strip()
    return int(value) if value.isdecimal() and len(value) < 12 else None
