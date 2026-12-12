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
    # Geen ingetypte naam in het log: daar staat soms per ongeluk een
    # wachtwoord of iemands e-mailadres. Bestaat het account, dan is dat het
    # doel van de gebeurtenis; zo blijft een aanval op één account zichtbaar.
    from django.contrib.auth import get_user_model

    typed = str(credentials.get("username", ""))[:150]
    accounts = get_user_model().objects
    # Eerst precies zoals inloggen zoekt; anders de naam zonder hoofdletters.
    account = (
        (accounts.filter(username=typed).first() or accounts.filter(username__iexact=typed).first())
        if typed
        else None
    )
    record_event(
        "authentication.failed",
        target=account,
        details={"known_account": account is not None},
    )
