"""SMTP-routes zijn in deze tests ook zonder echte mailconfiguratie beschikbaar."""
from django.urls import path

from feestbouwers.urls import urlpatterns as app_patterns
from uren.auth_views import RevokingPasswordResetConfirmView

urlpatterns = [
    path("wachtwoord/nieuw/<uidb64>/<token>/", RevokingPasswordResetConfirmView.as_view(
        template_name="registration/password_reset_confirm.html", success_url="/inloggen/",
    ), name="password_reset_confirm"),
    *app_patterns,
]
