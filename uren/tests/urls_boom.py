"""URL-configuratie die uitsluitend in tests wordt gebruikt om een echte
serverfout door de volledige middleware- en handlerketen te laten lopen."""

from django.urls import include, path


def boom(request):
    raise RuntimeError("opzettelijke fout voor de test")


handler500 = "uren.error_views.server_error"

urlpatterns = [
    path("knal/", boom, name="boom"),
    path("", include("uren.urls")),
]
