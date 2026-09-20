import secrets

from django.core.exceptions import ValidationError

from .models import TagKeyTransition, TagProvisioningToken, VolunteerBadge
from .security import decrypt_tag_key, encrypt_tag_key


def transition_for(token, chip, uid):
    target = {"badge": chip} if isinstance(chip, VolunteerBadge) else {"tag": chip}
    transition = token.transition or TagKeyTransition.objects.select_for_update().filter(
        **target, completed_at__isnull=True,
    ).first()
    if transition:
        if transition.uid != uid:
            raise ValidationError("Hervat deze instelsessie met de oorspronkelijke fysieke chip.")
    else:
        if TagKeyTransition.objects.filter(uid=uid, completed_at__isnull=True).exists():
            raise ValidationError("Deze chip heeft al een onafgemaakte instelling.")
        # Preserve a transition started by the previous release, including an
        # expired authorisation. Do not replace a key already written to silicon.
        legacy = TagProvisioningToken.objects.filter(
            **target, used_at__isnull=False, claimed_uid=uid,
        ).exclude(encrypted_new_key=b"").order_by("-pk").first()
        pending = bytes(legacy.encrypted_new_key) if legacy else b""
        if pending == bytes(chip.encrypted_key):
            pending = b""
        old = decrypt_tag_key(chip.encrypted_key, uid=chip.uid) if chip.uid and chip.encrypted_key else bytes(16)
        transition = TagKeyTransition.objects.create(
            **target, uid=uid, encrypted_old_key=encrypt_tag_key(old, uid=uid),
            encrypted_new_key=pending or encrypt_tag_key(secrets.token_bytes(16), uid=uid),
            factory_keys=not bool(chip.uid and chip.encrypted_key and chip.configured_at),
            key_version=(chip.key_version + 1) % 256,
            key_generation=chip.key_generation + 1,
        )
    token.transition = transition
    token.save(update_fields=("transition",))
    return transition
