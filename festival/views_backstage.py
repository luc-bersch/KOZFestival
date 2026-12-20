"""Het startscherm van Backstage: alle onderdelen van de organisatie op één
plek, ingedeeld als het menu. De onderbalk op een telefoon heeft maar vijf
plaatsen; wat daar niet staat (Contacten, Bezoekersapp, Besluiten,
Inrichting) vind je hier, als regel of als knopje onder een regel."""

from django.shortcuts import render

from .access import bands_required, is_org_member
from .models import Edition


@bands_required
def start(request):
    user = request.user
    return render(
        request,
        "festival/backstage_start.html",
        {
            "edition": Edition.current(),
            "first_name": (user.get_full_name() or user.username).split()[0],
            "show_org": is_org_member(user),
            "show_admin": user.is_admin,
            "show_check": user.is_controller and user.is_active_operator,
        },
    )
