from django.urls import path

from . import views, views_tickets, views_types

urlpatterns = [
    path("sponsoring/", views.home, name="sponsoring_home"),
    path("sponsoring/deals/", views.deals, name="sponsoring_deals"),
    path("sponsoring/deals/<int:deal_id>/", views.deal, name="sponsoring_deal"),
    path("sponsoring/deals/<int:deal_id>/status/", views.deal_status, name="sponsoring_deal_status"),
    path("sponsoring/deals/<int:deal_id>/regel/", views.line_add, name="sponsoring_line_add"),
    path(
        "sponsoring/deals/<int:deal_id>/vrijkaarten/", views.deal_tickets, name="sponsoring_deal_tickets"
    ),
    path("sponsoring/deals/<int:deal_id>/factuur/", views.deal_invoice, name="sponsoring_deal_invoice"),
    path("sponsoring/deals/<int:deal_id>/verwijderen/", views.deal_delete, name="sponsoring_deal_delete"),
    path("sponsoring/regels/<int:line_id>/", views.line_edit, name="sponsoring_line_edit"),
    path("sponsoring/regels/<int:line_id>/verwijderen/", views.line_delete, name="sponsoring_line_delete"),
    path("sponsoring/pakketten/", views.packages, name="sponsoring_packages"),
    path("sponsoring/pakketten/overnemen/", views.packages_copy, name="sponsoring_packages_copy"),
    path("sponsoring/pakketten/<int:package_id>/", views.package_edit, name="sponsoring_package_edit"),
    path(
        "sponsoring/pakketten/<int:package_id>/verwijderen/",
        views.package_delete,
        name="sponsoring_package_delete",
    ),
    path("sponsoring/ticketsoorten/", views_types.ticket_types, name="sponsoring_ticket_types"),
    path(
        "sponsoring/ticketsoorten/overnemen/",
        views_types.ticket_types_copy,
        name="sponsoring_ticket_types_copy",
    ),
    path(
        "sponsoring/ticketsoorten/<int:type_id>/",
        views_types.ticket_type_edit,
        name="sponsoring_ticket_type_edit",
    ),
    path(
        "sponsoring/ticketsoorten/<int:type_id>/verwijderen/",
        views_types.ticket_type_delete,
        name="sponsoring_ticket_type_delete",
    ),
    path("sponsoring/relaties/", views.relations, name="sponsoring_relations"),
    path("sponsoring/relaties/ophalen/", views.relations_sync, name="sponsoring_relations_sync"),
    path("sponsoring/relaties/dubbel/", views.relation_duplicates, name="sponsoring_relation_duplicates"),
    path("sponsoring/relaties/<int:relation_id>/", views.relation_edit, name="sponsoring_relation_edit"),
    path("sponsoring/relaties/<int:relation_id>/opzoeken/", views.relation_lookup, name="sponsoring_relation_lookup"),
    path(
        "sponsoring/relaties/<int:relation_id>/logo-<str:image_hash>.jpg",
        views.relation_logo,
        name="sponsoring_relation_logo",
    ),
    path(
        "sponsoring/relaties/<int:relation_id>/koppelen/",
        views.relation_merge,
        name="sponsoring_relation_merge",
    ),
    path(
        "sponsoring/relaties/<int:relation_id>/verwijderen/",
        views.relation_delete,
        name="sponsoring_relation_delete",
    ),
    path("sponsoring/importeren/", views.deal_import, name="sponsoring_import"),
    path("sponsoring/instellingen/", views.settings_page, name="sponsoring_settings"),
    path("vrijkaarten/", views_tickets.tickets, name="sponsoring_tickets"),
    path("vrijkaarten/<int:ticket_id>/", views_tickets.ticket_edit, name="sponsoring_ticket_edit"),
    path(
        "vrijkaarten/<int:ticket_id>/uitgegeven/",
        views_tickets.ticket_handed_out,
        name="sponsoring_ticket_handed_out",
    ),
    path(
        "vrijkaarten/<int:ticket_id>/verwijderen/",
        views_tickets.ticket_delete,
        name="sponsoring_ticket_delete",
    ),
]
