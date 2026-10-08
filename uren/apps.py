from django.apps import AppConfig


class UrenConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "uren"

    def ready(self):
        from django.db.models.signals import post_migrate

        from . import checks  # noqa: F401
        from . import signals  # noqa: F401
        from .db_roles import apply_grants_after_migrate

        post_migrate.connect(apply_grants_after_migrate, sender=self)
