"""Het beheer van de bezoekersapp, onder /organisatie/bezoekers/ op het
crew-adres. De publieke routes staan in ``urls_public.py``."""

from django.urls import path

from . import urls_hunt, views, views_extra, views_feedback, views_live

urlpatterns = [
    path("", views.timetable, name="bezoekers_timetable"),
    path("programma/", views.programme_seed, name="bezoekers_programme_seed"),
    path("act/<int:act_id>/", views.listing_edit, name="bezoekers_listing_edit"),
    path(
        "act/<int:act_id>/foto-<str:image_hash>.jpg",
        views.listing_image,
        name="bezoekers_listing_image",
    ),
    path("dag/<int:day_id>/", views.day_edit, name="bezoekers_day_edit"),
    path("dag/<int:day_id>/zichtbaar/", views.day_publish, name="bezoekers_day_publish"),
    path("podium/<int:stage_id>/", views.stage_edit, name="bezoekers_stage_edit"),
    path("podium/<int:stage_id>/verwijderen/", views.stage_delete, name="bezoekers_stage_delete"),
    path("kaart/", views.site_map, name="bezoekers_map"),
    path("kaart/punten/", views.poi_import, name="bezoekers_poi_import"),
    path("kaart/zichtbaar/", views.site_map_visibility, name="bezoekers_map_visibility"),
    path("kaart/beeld-<str:image_hash>.jpg", views.site_map_image, name="bezoekers_map_image"),
    path("kaart/punt/<int:poi_id>/", views.poi_edit, name="bezoekers_poi_edit"),
    path("kaart/punt/<int:poi_id>/verwijderen/", views.poi_delete, name="bezoekers_poi_delete"),
    path("app/", views.app_status, name="bezoekers_app"),
    path("meldingen/", views.messages_page, name="bezoekers_messages"),
    path("meldingen/<int:message_id>/niet-versturen/", views.message_cancel, name="bezoekers_message_cancel"),
    path("app/open/", views.app_open, name="bezoekers_app_open"),
    path("app/noodmelding/", views_live.alert, name="bezoekers_alert"),
    path("feedback/", views_feedback.feedback_page, name="bezoekers_feedback"),
    path("feedback/<int:feedback_id>/weghalen/", views_feedback.feedback_delete, name="bezoekers_feedback_delete"),
    path("na-afloop/", views_extra.farewell_page, name="bezoekers_farewell"),
    path("na-afloop/foto-<str:image_hash>.jpg", views_extra.farewell_photo, name="bezoekers_farewell_photo"),
    path("partners/", views_extra.sponsors_page, name="bezoekers_sponsors"),
    path("partners/<int:sponsor_id>/", views_extra.sponsor_edit, name="bezoekers_sponsor_edit"),
    path("partners/<int:sponsor_id>/verwijderen/", views_extra.sponsor_delete, name="bezoekers_sponsor_delete"),
    path("partners/<int:sponsor_id>/logo-<str:image_hash>.jpg", views_extra.sponsor_logo, name="bezoekers_sponsor_logo"),
    path("teksten/routeknop/", views_extra.route_address, name="bezoekers_route"),
    path("drukte/", views_live.crowd, name="bezoekers_crowd"),
    path("drukte/<int:poi_id>/", views_live.crowd_set, name="bezoekers_crowd_set"),
    path("voorbeeld/", views.preview, name="bezoekers_preview"),
    path("voorbeeld/inhoud.json", views.preview_content, name="bezoekers_preview_content"),
    path("teksten/", views.info_list, name="bezoekers_info"),
    path("teksten/klaarzetten/", views.info_seed, name="bezoekers_info_seed"),
    path("teksten/<int:block_id>/", views.info_edit, name="bezoekers_info_edit"),
    path("teksten/<int:block_id>/verwijderen/", views.info_delete, name="bezoekers_info_delete"),
]

# De speurtocht van KOZ Kids (views_hunt.py), onder speurtocht/.
urlpatterns += urls_hunt.urlpatterns
