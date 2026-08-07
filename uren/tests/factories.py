from django.utils import timezone
from uren.models import AuditEvent, Location, Passkey, User


def next_audit_sequence():
    """De eerstvolgende vrije ketenpositie in het auditlog.

    Een test die zelf gebeurtenissen aanmaakt begint niet op een lege tabel:
    ``force_login`` en de factories hierboven schrijven er al in. Vanaf 1 gaan
    tellen botst daarom met de unieke constraint op ``sequence``. Deze helper
    sluit aan op wat er staat, zodat de test blijft testen wat hij bedoelt in
    plaats van de vergrendeling van de keten opnieuw te ontdekken.
    """
    highest = (
        AuditEvent.objects.order_by("-sequence")
        .values_list("sequence", flat=True)
        .first()
    )
    return (highest or 0) + 1


def user(**overrides):
    defaults = {
        "username": "vrijwilliger",
        "full_name": "Vera Vrijwilliger",
        "status": User.Status.ACTIVE,
        "is_volunteer": True,
    }
    defaults.update(overrides)
    return User.objects.create_user(password="een-veilig-testwachtwoord", **defaults)


def location(name="Hoofdpodium"):
    return Location.objects.create(name=name)


def passkey(owner):
    return Passkey.objects.create(
        user=owner,
        name="Testtelefoon",
        credential_id=f"credential-{owner.pk}".encode(),
        public_key=b"test-public-key",
    )


def mark_recent(client, key, purpose="privileged"):
    session = client.session
    session["passkey_verified_at"] = int(timezone.now().timestamp())
    session["passkey_id"] = key.pk
    session["passkey_purpose"] = purpose
    session.save()
