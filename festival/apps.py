from django.apps import AppConfig


class FestivalConfig(AppConfig):
    """De organisatiemodules van de festival-app: edities en eventdagen, taken
    en besluiten. Staat los van ``uren`` (FeestBouwers): deze app leest alleen
    het accountmodel en de huisstijl, en wijzigt daar niets aan."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "festival"
    verbose_name = "Festivalorganisatie"

    def ready(self):
        # Koppelt het opruimen bij accountverwijdering aan het accountmodel.
        from . import privacy  # noqa: F401
