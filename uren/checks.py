from django.conf import settings
from django.core.checks import Error, register


@register()
def privacy_retention_settings(app_configs, **kwargs):
    errors = []
    for name in (
        "PRIVACY_HOURS_RETENTION_YEARS",
        "PRIVACY_AUDIT_RETENTION_YEARS",
        "PRIVACY_RETENTION_INTERVAL_HOURS",
    ):
        value = getattr(settings, name, 0)
        if not isinstance(value, int) or value < 1:
            errors.append(
                Error(
                    f"{name} moet een positief geheel getal zijn.",
                    id="uren.E001",
                )
            )
    return errors
