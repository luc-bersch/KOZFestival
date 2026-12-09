"""Routes van de festival-app in de crew-app, voor vrijwilligers (niet onder
/organisatie/). Elke route vraagt een actief vrijwilligersaccount."""

from django.urls import path

from . import views_activities

urlpatterns = [
    path("activiteiten/", views_activities.activities_list, name="activities"),
    path("activiteiten/<int:activity_id>/inschrijven/", views_activities.activity_signup, name="activity_signup"),
    path("activiteiten/<int:activity_id>/afmelden/", views_activities.activity_cancel, name="activity_cancel"),
]
