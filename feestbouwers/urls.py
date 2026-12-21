from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.conf import settings
from django.urls import include, path
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from festival.views_start import start as festival_start, version as festival_version
from festival import backstage
from festival import views_agenda as festival_agenda
from festival import contact_api as festival_contact_api
from festival import sharing as festival_sharing
from uren.auth_views import RateLimitedLoginView, RateLimitedPasswordResetView, RevokingPasswordResetConfirmView


# Toont de huisstijl wanneer dat kan en valt terug op de statische pagina
# wanneer bijvoorbeeld de database onbereikbaar is. Zie uren/error_views.py.
handler500 = "uren.error_views.server_error"

urlpatterns = [
    path(
        "inloggen/",
        RateLimitedLoginView.as_view(),
        name="login",
    ),
    path("uitloggen/", auth_views.LogoutView.as_view(), name="logout"),
    path("", festival_start, name="start"),
    path("status/versie/", festival_version, name="version"),
    path("overstap/", backstage.handoff, name="backstage_handoff"),
    path("overstap/aankomst/", backstage.arrive, name="backstage_arrive"),
    # Open adres: het token in het pad is het slot (festival/agenda.py). Staat
    # bewust niet in festival/urls*.py, waar elke route een login vraagt.
    path("agenda/<str:token>.ics", festival_agenda.calendar_feed, name="calendar_feed"),
    # Geen login maar een eigen sleutel (festival/contact_api.py): het verwerken
    # van offertes en facturen op de pc zet hier een leverancier bij Contacten.
    # Geen login: het token in het adres is het slot (festival/sharing.py).
    path("delen/<str:token>/", festival_sharing.shared, name="shared_days"),
    path("koppeling/contacten/", festival_contact_api.contact_push, name="contact_push"),
    path("organisatie/bezoekers/", include("bezoekers.urls")),
    path("organisatie/", include("sponsoring.urls")),
    path("organisatie/", include("festival.urls")),
    path("", include("festival.urls_crew")),
    path("", include("uren.urls")),
]

if settings.ENABLE_DJANGO_ADMIN:
    urlpatterns += [path("django-admin/", admin.site.urls)]

if settings.EMAIL_HOST:
    urlpatterns += [
        path(
            "wachtwoord/herstellen/",
            RateLimitedPasswordResetView.as_view(
                template_name="registration/password_reset_form.html",
                email_template_name="registration/password_reset_email.txt",
                success_url="/wachtwoord/verzonden/",
            ),
            name="password_reset",
        ),
        path(
            "wachtwoord/verzonden/",
            auth_views.PasswordResetDoneView.as_view(
                template_name="registration/password_reset_done.html"
            ),
            name="password_reset_done",
        ),
        path(
            "wachtwoord/nieuw/<uidb64>/<token>/",
            RevokingPasswordResetConfirmView.as_view(
                template_name="registration/password_reset_confirm.html",
                success_url="/inloggen/",
            ),
            name="password_reset_confirm",
        ),
    ]

if settings.DEBUG:
    urlpatterns += staticfiles_urlpatterns()
