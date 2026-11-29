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
    path("sw.js", views_public.service_worker, name="pub_sw"),
    path("manifest.webmanifest", views_public.manifest, name="pub_manifest"),
    path("media/kaart-<str:image_hash>.jpg", views_public.map_image, name="pub_map_image"),
    path(
        "media/act/<int:act_id>-<str:image_hash>.jpg",
        views_public.act_image,
        name="pub_act_image",
    ),
]
