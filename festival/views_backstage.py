"""Het startscherm van Backstage: alle onderdelen van de organisatie op één
plek, ingedeeld als het menu. De onderbalk op een telefoon heeft maar vijf
plaatsen; wat daar niet staat (Contacten, Bezoekersapp, Besluiten,
Inrichting) vind je hier, als regel of als knopje onder een regel."""

from django.shortcuts import render

from .access import bands_required, is_org_member
from .models import Edition


def _counts(user, edition):
    """Wat er op je wacht, als regel onder de knoppen: zo is Start meer dan
    een menu."""
    from django.utils import timezone

    from bezoekers.models import LostReport

    from .models import Meeting, Task

    # Riderregels zijn ook taken, maar staan bij de band en niet in de lijst.
    open_tasks = Task.objects.filter(edition=edition, act__isnull=True).exclude(status=Task.Status.DONE)
    return {
        "mine": open_tasks.filter(assignee=user).count(),
        "nobody": open_tasks.filter(assignee__isnull=True).count(),
        "next_meeting": Meeting.objects.filter(edition=edition, held_on__gte=timezone.localdate())
        .only("title", "held_on")
        .order_by("held_on", "pk")
        .first(),
        "lost": LostReport.objects.filter(edition=edition, handled_at__isnull=True).count(),
    }


@bands_required
def start(request):
    user = request.user
    edition = Edition.current()
    return render(
        request,
        "festival/backstage_start.html",
        {
            "edition": edition,
            "counts": _counts(user, edition) if edition and is_org_member(user) else None,
            "first_name": (user.get_full_name() or user.username).split()[0],
            "show_org": is_org_member(user),
            "show_admin": user.is_admin,
            "show_check": user.is_controller and user.is_active_operator,
        },
    )
