from django.apps import AppConfig


class BezoekersConfig(AppConfig):
    """De bezoekersapp: wat het publiek ziet (timetable, plattegrond,
    speurtocht) en het beheer daarvan. Zie docs/BEZOEKERS.md."""

    name = "bezoekers"
    verbose_name = "Bezoekersapp"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import signals  # noqa: F401
