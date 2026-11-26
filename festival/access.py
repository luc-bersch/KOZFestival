"""Wie mag bij de organisatiemodules.

Organisatieleden (``OrgMember``) en beheerders. Beheerders horen er altijd bij:
zij richten edities, dagen en categorieën in en bepalen wie lid is.
"""

from functools import wraps

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q

from uren.decorators import _pending_response

from .models import OrgMember


def is_org_member(user):
    if not (user and user.is_authenticated and user.is_active_operator):
        return False
    if user.is_admin:
        return True
    return OrgMember.objects.filter(user=user).exists()


def set_org_member(user, member, actor=None):
    """Zet de module Organisatie voor een account aan of uit.

    Wordt aangeroepen vanuit Crew (account aanpassen, uitnodiging aannemen),
    zodat modules en rechten op één plek worden ingesteld. Geeft terug of er
    iets veranderde.
    """
    if member:
        _, created = OrgMember.objects.get_or_create(
            user=user, defaults={"added_by": actor}
        )
        return created
    deleted, _ = OrgMember.objects.filter(user=user).delete()
    return bool(deleted)


def org_users():
    """Actieve accounts aan wie een taak kan worden toegewezen."""
    User = get_user_model()
    return (
        User.objects.filter(status=User.Status.ACTIVE, is_active=True)
        .filter(Q(org_membership__isnull=False) | Q(is_admin=True))
        .order_by("full_name", "username")
        .distinct()
    )


def org_required(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_active_operator:
            return _pending_response(request)
        if not is_org_member(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapped
