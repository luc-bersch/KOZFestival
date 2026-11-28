"""De modulevinkjes voor de formulieren onder Crew.

Zo staan de modules van de festival-app op één plek gedefinieerd
(``festival.access``) en hoeft de urenmodule ze niet te kennen: komt er een
module bij, dan verschijnt het vinkje vanzelf bij account en uitnodiging.
"""

from django import template

from festival.access import MODULE_HINTS, MODULES_FOR_GROUP_INVITES, Module

register = template.Library()


@register.inclusion_tag("festival/_module_checks.html")
def module_checks(selected=None, scope=""):
    """``selected``: de modules die al aan staan. ``scope="groep"`` toont
    alleen wat een groepslink mag uitdelen."""
    selected = set(selected or ())
    allowed = MODULES_FOR_GROUP_INVITES if scope == "groep" else tuple(Module)
    return {
        "modules": [
            {
                "key": module.value,
                "label": module.label,
                "hint": MODULE_HINTS[module],
                "checked": module.value in selected,
            }
            for module in Module
            if module in allowed
        ]
    }


@register.filter
def euro(value):
    """``2200`` wordt ``€ 2.200,00``."""
    try:
        text = f"{value:,.2f}"
    except (TypeError, ValueError):
        return ""
    return "€ " + text.replace(",", "X").replace(".", ",").replace("X", ".")
