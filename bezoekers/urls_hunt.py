"""Het beheer van de speurtocht, onder /organisatie/bezoekers/speurtocht/.
bezoekers/urls.py voegt deze routes toe aan de zijne (geen include, zodat
de toegangstests in test_beheer.py ze vanzelf meenemen)."""

from django.urls import path

from . import views_hunt

urlpatterns = [
    path("speurtocht/", views_hunt.hunt_home, name="bezoekers_hunt"),
    path("speurtocht/voorbeeld-klaarzetten/", views_hunt.hunt_seed, name="bezoekers_hunt_seed"),
    path("speurtocht/post/<int:post_id>/", views_hunt.post_edit, name="bezoekers_hunt_post"),
    path("speurtocht/post/<int:post_id>/verwijderen/", views_hunt.post_delete, name="bezoekers_hunt_post_delete"),
    path("speurtocht/borden/", views_hunt.boards, name="bezoekers_hunt_boards"),
    path("speurtocht/stempelkaart/", views_hunt.stamp_card, name="bezoekers_hunt_stamps"),
    path("speurtocht/beloning/", views_hunt.reward, name="bezoekers_hunt_reward"),
]
