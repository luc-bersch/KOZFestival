"""Het beheer van de bezoekersapp, onder /organisatie/bezoekers/ op het
crew-adres. De publieke routes staan in ``urls_public.py``."""

from django.urls import path

from . import views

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
]
