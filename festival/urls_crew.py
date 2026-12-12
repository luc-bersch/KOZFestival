"""Routes van de festival-app in de crew-app, voor vrijwilligers (niet onder
/organisatie/). Elke route vraagt een actief vrijwilligersaccount."""

from django.urls import path

from . import views_activities, views_agenda

urlpatterns = [
    path("agendalink/maken/", views_agenda.calendar_feed_create, name="calendar_feed_create"),
    path("agendalink/vernieuwen/", views_agenda.calendar_feed_renew, name="calendar_feed_renew"),
    path("agendalink/ontkoppelen/", views_agenda.calendar_feed_remove, name="calendar_feed_remove"),
    path("activiteiten/", views_activities.activities_list, name="activities"),
    path("activiteiten/<int:activity_id>/inschrijven/", views_activities.activity_signup, name="activity_signup"),
    path("activiteiten/<int:activity_id>/afmelden/", views_activities.activity_cancel, name="activity_cancel"),
]
