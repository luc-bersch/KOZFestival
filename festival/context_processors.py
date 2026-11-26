from django.utils.functional import SimpleLazyObject

from .access import is_org_member

# Bij welk onderdeel van de organisatiemodule een pagina hoort, voor de
# markering in de navigatie en de tabbladen.
SECTIONS = {
    "start": "start",
    "festival_home": "week",
    "festival_tasks": "taken",
    "festival_task": "taken",
    "festival_task_edit": "taken",
    "festival_decisions": "besluiten",
    "festival_decision_edit": "besluiten",
    "festival_setup": "inrichting",
    "festival_edition_edit": "inrichting",
    "festival_day_edit": "inrichting",
    "festival_category_edit": "inrichting",
}


def navigation(request):
    match = getattr(request, "resolver_match", None)
    name = (match.url_name or "") if match else ""
    user = getattr(request, "user", None)
    return {
        "nav_is_org": SimpleLazyObject(lambda: is_org_member(user)),
        "nav_festival_section": SECTIONS.get(name, ""),
    }
