from django.utils import timezone
from uren.models import Location, Passkey, User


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
