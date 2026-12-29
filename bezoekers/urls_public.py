"""De routes van het bezoekersadres (zie ``bezoekers/middleware.py``).

Alles wat hier staat is voor iedereen op internet bereikbaar. Een route
toevoegen betekent ook een regel in ``bezoekers/test_publiek.py``.
"""

from django.urls import path

from . import views_public

# Eigen foutpagina's: die van de crew-app verwijzen naar routes die hier niet
# bestaan en zouden zelf een serverfout geven.
handler400 = "bezoekers.views_public.bad_request"
handler403 = "bezoekers.views_public.forbidden"
handler404 = "bezoekers.views_public.not_found"
handler500 = "bezoekers.views_public.server_error"

urlpatterns = [
    path("", views_public.index, name="pub_index"),
    path("api/inhoud.json", views_public.content_json, name="pub_content"),
    # De enige route die iets opslaat: tellingen van de eerste start. De
    # middleware laat hier, en alleen hier, een POST door.
    path("api/telling", views_public.count, name="pub_count"),
    # Het anonieme gebruik: alleen optellingen (bezoekers/usage.py).
    path("api/gebruik", views_public.usage_report, name="pub_usage"),
    # Pushmeldingen: aan- en afmelden (POST) en de berichten zelf.
    path("api/push", views_public.push_subscribe, name="pub_push"),
    path("api/push/stop", views_public.push_unsubscribe, name="pub_push_stop"),
    path("api/meldingen.json", views_public.push_feed, name="pub_push_feed"),
    # Na een dag: een cijfer en twee korte teksten, anoniem (bezoekers/feedback.py).
    path("api/feedback", views_public.feedback_submit, name="pub_feedback"),
    # Na het festival: een cijfer en keuzes, anoniem (bezoekers/survey.py).
    path("api/enquete", views_public.survey_submit, name="pub_survey"),
    # Iets verloren of gevonden: een melding voor de organisatie (bezoekers/lost.py).
    # De enige route die gegevens van een persoon aanneemt; niets ervan komt terug.
    path("api/gevonden", views_public.lost_submit, name="pub_lost"),
    # Voor koz-festival.nl: de sponsoren per categorie, met hun logo.
    path("api/sponsoren.json", views_public.sponsors_json, name="pub_website_sponsors"),
    path("sw.js", views_public.service_worker, name="pub_sw"),
    path("manifest.webmanifest", views_public.manifest, name="pub_manifest"),
    path("media/kaart-<str:image_hash>.jpg", views_public.map_image, name="pub_map_image"),
    path("media/bedankt-<str:image_hash>.jpg", views_public.farewell_image, name="pub_farewell_image"),
    path(
        "media/partner/<int:sponsor_id>-<str:image_hash>.jpg",
        views_public.sponsor_image,
        name="pub_sponsor_image",
    ),
    path("media/dag/<int:day_id>-<str:image_hash>.jpg", views_public.day_image, name="pub_day_image"),
    path(
        "media/act/<int:act_id>-<str:image_hash>.jpg",
        views_public.act_image,
        name="pub_act_image",
    ),
]
