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
