"""Waar "naar het begin" heen gaat.

In de festival-app is dat het startscherm (``start``), waar iedereen
binnenkomt en de modules van zijn account ziet. De urenmodule kan ook zonder
die app draaien, bijvoorbeeld in de tests met een eigen URL-configuratie; dan
is het klokscherm het begin.
"""

from django.urls import NoReverseMatch, reverse


def home_url():
    try:
        return reverse("start")
    except NoReverseMatch:
        return reverse("dashboard")
