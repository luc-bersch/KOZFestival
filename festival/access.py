"""Wie mag bij welke module van de festival-app.

- **Organisatie**: taken, besluiten en het klaarzetten van checklists.
- **Opbouw**: checklists bekijken en afvinken. Organisatieleden hebben dit
  er vanzelf bij; de opbouwploeg krijgt alleen deze module.
- **Bands**: acts en hun rider bekijken en afvinken, voor wie de artiesten
  ontvangt. Ook dit heeft de organisatie er vanzelf bij.
- **Media**: fotografen zien de shots, pakken er een op en vinken hem af.
  Ook dit heeft de organisatie er vanzelf bij; zij kent de shots toe.
- Beheerders mogen alles: zij richten de app in en bepalen wie wat ziet.

De module Uren is het bestaande recht "eigen uren" van de urenmodule en staat
hier dus niet. Modules worden ingesteld onder Crew, op dezelfde plek en met
dezelfde toestelbevestiging als de overige rechten van een account.
"""

from functools import wraps

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q

from uren.decorators import _pending_response

from . import limits
from .models import ModuleAccess

Module = ModuleAccess.Module
MODULE_KEYS = tuple(Module.values)
# Wat een beheerder bij het vinkje ziet staan.
MODULE_HINTS = {
    Module.ORGANISATION: "taken, besluiten, checklists en bands klaarzetten",
    Module.BUILD: "checklists bekijken en afvinken; krijgt als opbouwploeg de vrijwilligersvergoeding",
    Module.BANDS: "bands en riders bekijken en afvinken",
    Module.MEDIA: "voor fotografen: de shots zien, oppakken en afvinken",
    Module.DESIGN: "voor de vormgever: de bestellijst voor drukwerk en de ontwerpen op Backstage",
}
# Een groepslink maakt accounts die meteen actief zijn; daarmee geef je geen
# toegang tot de organisatie, net zomin als beheerrechten. Ook niet tot Bands:
# daar staan telefoonnummers van artiesten.
MODULES_FOR_GROUP_INVITES = (Module.BUILD,)


def _active(user):
    return bool(user and user.is_authenticated and user.is_active_operator)


def modules_of(user):
    """De modules die dit account uitdrukkelijk heeft gekregen."""
    return set(
        ModuleAccess.objects.filter(user=user).values_list("module", flat=True)
    )


def has_module(user, module):
    """Mag dit account bij de module? Beheerders altijd; de organisatie ook
    bij Opbouw en Bands."""
    if not _active(user):
        return False
    if user.is_admin:
        return True
    allowed = {module}
    if module in (Module.BUILD, Module.BANDS, Module.MEDIA, Module.DESIGN):
        allowed.add(Module.ORGANISATION)
    return ModuleAccess.objects.filter(user=user, module__in=allowed).exists()


def is_org_member(user):
    return has_module(user, Module.ORGANISATION)


def can_see_build(user):
    return has_module(user, Module.BUILD)


def can_see_bands(user):
    return has_module(user, Module.BANDS)


def can_see_design(user):
    return has_module(user, Module.DESIGN)


def can_see_media(user):
    return has_module(user, Module.MEDIA)


def crew_group(user):
    """Bij welke groep iemand hoort voor de uren: ``organisatie`` (uren worden
    alleen geregistreerd), ``opbouw`` (krijgt de vrijwilligersvergoeding) of
    leeg. Volgt uit de modules: wie de organisatie heeft of beheerder is, hoort
    bij de organisatie; wie alleen Opbouw heeft bij de opbouwploeg."""
    if getattr(user, "is_admin", False):
        return Module.ORGANISATION.value
    modules = modules_of(user)
    if Module.ORGANISATION in modules:
        return Module.ORGANISATION.value
    if Module.BUILD in modules:
        return Module.BUILD.value
    return ""


def set_module(user, module, enabled, actor=None):
    """Zet één module voor een account aan of uit. Geeft terug of er iets
    veranderde."""
    if module not in MODULE_KEYS:
        raise ValueError(f"Onbekende module: {module}")
    if enabled:
        _, created = ModuleAccess.objects.get_or_create(
            user=user, module=module, defaults={"added_by": actor}
        )
        return created
    deleted, _ = ModuleAccess.objects.filter(user=user, module=module).delete()
    return bool(deleted)


def requested_modules(data):
    """De aangevinkte modules uit een formulier van Crew."""
    return [module for module in MODULE_KEYS if data.get(module) == "on"]


def sync_modules(user, wanted, actor=None):
    """Maakt de modules van een account gelijk aan ``wanted``.

    Geeft de wijzigingen terug als ``{"toegevoegd": [...], "weggehaald": [...]}``
    zodat de aanroeper ze in het auditlog kan zetten.
    """
    wanted = {module for module in wanted if module in MODULE_KEYS}
    current = modules_of(user)
    for module in wanted - current:
        set_module(user, module, True, actor)
    for module in current - wanted:
        set_module(user, module, False, actor)
    return {
        "toegevoegd": sorted(wanted - current),
        "weggehaald": sorted(current - wanted),
    }


def org_users():
    """Actieve accounts aan wie een taak kan worden toegewezen."""
    User = get_user_model()
    return (
        User.objects.filter(status=User.Status.ACTIVE, is_active=True)
        .filter(Q(module_access__module=Module.ORGANISATION) | Q(is_admin=True))
        .order_by("full_name", "username")
        .distinct()
    )


def build_users():
    """Actieve accounts die opbouwlijsten zien: aanspreekpunt van een lijst."""
    User = get_user_model()
    return (
        User.objects.filter(status=User.Status.ACTIVE, is_active=True)
        .filter(
            Q(module_access__module__in=(Module.ORGANISATION, Module.BUILD))
            | Q(is_admin=True)
        )
        .order_by("full_name", "username")
        .distinct()
    )


def band_users():
    """Actieve accounts die de bands zien: begeleider van een act."""
    User = get_user_model()
    return (
        User.objects.filter(status=User.Status.ACTIVE, is_active=True)
        .filter(
            Q(module_access__module__in=(Module.ORGANISATION, Module.BANDS))
            | Q(is_admin=True)
        )
        .order_by("full_name", "username")
        .distinct()
    )


def media_users():
    """Actieve accounts met de module Media: fotografen aan wie een shot kan
    worden toegekend. De organisatie staat er niet vanzelf bij."""
    User = get_user_model()
    return (
        User.objects.filter(status=User.Status.ACTIVE, is_active=True)
        .filter(module_access__module=Module.MEDIA)
        .order_by("full_name", "username")
        .distinct()
    )


def _module_required(module):
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_active_operator:
                return _pending_response(request)
            if not has_module(request.user, module):
                raise PermissionDenied
            # Elke schrijfactie telt mee voor een limiet per account. Hier, en
            # niet per view, zodat een nieuwe view hem niet kan vergeten. Met
            # een bestand erbij telt de strengere uploadlimiet: zo omzeilt een
            # leeg meegestuurd bestand niets, ook niet op een route die geen
            # upload verwacht.
            if request.method == "POST":
                rule = limits.UPLOAD if request.FILES else limits.WRITE
                blocked = limits.limited(request, rule)
                if blocked:
                    return blocked
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


org_required = _module_required(Module.ORGANISATION)
build_required = _module_required(Module.BUILD)
bands_required = _module_required(Module.BANDS)
media_required = _module_required(Module.MEDIA)
design_required = _module_required(Module.DESIGN)
