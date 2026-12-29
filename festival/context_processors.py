from django.utils.functional import SimpleLazyObject

from .access import can_see_bands, can_see_build, can_see_design, can_see_media, is_org_member

# Bij welk onderdeel van de festival-app een pagina hoort, voor de markering in
# de navigatie en de tabbladen.
SECTIONS = {
    "start": "start",
    "festival_home": "week",
    "festival_ask": "vraag",
    "festival_backstage_start": "backstage",
    "festival_activities": "activiteiten",
    "festival_activity": "activiteiten",
    "festival_tasks": "taken",
    "festival_task": "taken",
    "festival_task_edit": "taken",
    "festival_task_lists": "taken",
    "festival_task_list_edit": "taken",
    "festival_list_category_edit": "taken",
    "festival_build_lists": "opbouw",
    "festival_build_list": "opbouw",
    "festival_build_list_edit": "opbouw",
    "festival_rider_checklist": "opbouw",
    "festival_acts": "bands",
    "festival_act": "bands",
    "festival_act_edit": "bands",
    "festival_media_shots": "media",
    "festival_runsheet": "draaiboek",
    "festival_run_item_edit": "draaiboek",
    "festival_design": "vormgeving",
    "festival_design_edit": "vormgeving",
    "festival_design_import": "vormgeving",
    "festival_contacts": "contacten",
    "festival_contact_edit": "contacten",
    "festival_contact_import": "contacten",
    "festival_meetings": "vergaderingen",
    "festival_meeting_agenda": "vergaderingen",
    "festival_meeting": "vergaderingen",
    "festival_meeting_read": "vergaderingen",
    "festival_decisions": "besluiten",
    "festival_decision_edit": "besluiten",
    "festival_setup": "inrichting",
    "festival_edition_edit": "inrichting",
    "festival_day_edit": "inrichting",
    "festival_category_edit": "inrichting",
    "bezoekers_timetable": "bezoekers",
    "bezoekers_usage": "bezoekers",
    "bezoekers_listing_edit": "bezoekers",
    "bezoekers_day_edit": "bezoekers",
    "bezoekers_stage_edit": "bezoekers",
    "bezoekers_map": "bezoekers",
    "bezoekers_poi_edit": "bezoekers",
    "bezoekers_app": "bezoekers",
    "bezoekers_messages": "bezoekers",
    "bezoekers_info": "bezoekers",
    "bezoekers_info_edit": "bezoekers",
    "sponsoring_home": "sponsoring",
    "sponsoring_deals": "sponsoring",
    "sponsoring_deal": "sponsoring",
    "sponsoring_line_edit": "sponsoring",
    "sponsoring_packages": "sponsoring",
    "sponsoring_package_edit": "sponsoring",
    "sponsoring_ticket_types": "sponsoring",
    "sponsoring_ticket_type_edit": "sponsoring",
    "sponsoring_relations": "sponsoring",
    "sponsoring_relation_edit": "sponsoring",
    "sponsoring_import": "sponsoring",
    "sponsoring_settings": "sponsoring",
    "sponsoring_tickets": "vrijkaarten",
    "sponsoring_ticket_edit": "vrijkaarten",
}
ORGANISATION_SECTIONS = {
    "week", "taken", "draaiboek", "contacten", "besluiten", "inrichting", "bezoekers",
    "sponsoring", "vrijkaarten", "vraag",
}


def navigation(request):
    match = getattr(request, "resolver_match", None)
    name = (match.url_name or "") if match else ""
    user = getattr(request, "user", None)
    section = SECTIONS.get(name, "")
    is_org = SimpleLazyObject(lambda: is_org_member(user))
    return {
        "nav_is_org": is_org,
        "nav_can_build": SimpleLazyObject(lambda: can_see_build(user)),
        "nav_can_bands": SimpleLazyObject(lambda: can_see_bands(user)),
        "nav_can_media": SimpleLazyObject(lambda: can_see_media(user)),
        "nav_can_design": SimpleLazyObject(lambda: can_see_design(user)),
        "nav_festival_section": section,
        # De tab Taken licht op bij de onderdelen van de organisatie. Voor de
        # organisatie horen Opbouw en Bands daar ook bij; wie alleen zo'n
        # module heeft, krijgt er een eigen tab voor.
        "nav_in_organisation": section in ORGANISATION_SECTIONS,
        "nav_in_build": section == "opbouw",
        # De tabbladen van de taken: Mijn week, Vooraf, Bouw en breek, Na afloop.
        "nav_task_tabs": section in {"week", "taken", "opbouw"},
        "nav_in_bands": section == "bands",
    }
