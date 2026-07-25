from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver
from .audit import record_event


@receiver(user_logged_in)
def audit_login(sender, request, user, **kwargs):
    record_event("authentication.login", actor=user, target=user)


@receiver(user_logged_out)
def audit_logout(sender, request, user, **kwargs):
    if user:
        record_event("authentication.logout", actor=user, target=user)


@receiver(user_login_failed)
def audit_failed_login(sender, credentials, request, **kwargs):
    record_event(
        "authentication.failed",
        details={"username": str(credentials.get("username", ""))[:150]},
    )
