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
        _labels_without_colon()


def _labels_without_colon():
    """Labels zonder dubbele punt ("Werkplek", niet "Werkplek:").

    Django zet standaard een dubbele punt achter elk label. In deze huisstijl
    staat het label boven het veld en is die punt ruis (screenshotaudit
    2 november 2026). Eén plek in plaats van label_suffix in elk formulier.
    """
    from django.forms import BaseForm

    if getattr(BaseForm, "_uren_no_colon", False):
        return
    original = BaseForm.__init__

    # ``label_suffix`` is the seventh positional parameter; BaseModelForm
    # passes it positionally, everything else by keyword.
    def __init__(self, *args, **kwargs):
        if len(args) >= 7:
            if args[6] is None:
                args = (*args[:6], "", *args[7:])
        elif kwargs.get("label_suffix") is None:
            kwargs["label_suffix"] = ""
        original(self, *args, **kwargs)

    BaseForm.__init__ = __init__
    BaseForm._uren_no_colon = True
