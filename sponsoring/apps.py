from django.apps import AppConfig


class SponsoringConfig(AppConfig):
    """Sponsoring en vrijkaarten: pakketten per editie, relaties uit WeFact,
    deals met hun factuur en de lijst met vrijkaarten. Zie docs/SPONSORING.md."""

    name = "sponsoring"
    verbose_name = "Sponsoring en vrijkaarten"
    default_auto_field = "django.db.models.BigAutoField"
