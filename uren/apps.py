from django.apps import AppConfig


class UrenConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "uren"

    def ready(self):
        from . import checks  # noqa: F401
        from . import signals  # noqa: F401
