from django.conf import settings
from django.utils.functional import SimpleLazyObject

from .models import CreditsPage, PlatformSettings
from .security import passkey_required, recent_passkey


PRIVILEGED_PAGE_NAMES = {
    "admin_dashboard",
    "admin_accounts",
    "admin_devices",
    "location_edit",
    "kiosk_edit",
    "tag_edit",
    "admin_entry_edit",
    "credits_edit",
    "platform_settings_edit",
    "passkey_policy_settings",
    "round_start",
    "round_detail",
}


def navigation(request):
    """Navigatiecontext voor iedere pagina.

    Deze processor draait op elk verzoek, inclusief de live-fragmenten die de
    browser elke vijf seconden ophaalt. Alles wat niet door base.html wordt
    gelezen, is daarom lui: de bijbehorende query draait pas als een template de
    waarde echt opvraagt.

    ``PlatformSettings`` wordt bewust niet gecachet. Het bevat ``passkey_policy``
    en een verouderde kopie zou betekenen dat het in- of uitschakelen van de
    noodstand pas na de cachetermijn overal geldt. Het is één opzoeking op
    primaire sleutel.
    """

    user = getattr(request, "user", None)
    authenticated = bool(user and user.is_authenticated)
    resolver_match = getattr(request, "resolver_match", None)
    platform = PlatformSettings.current()

    def credits_visible():
        if not authenticated:
            return False
        if user.is_admin:
            return True
        return CreditsPage.objects.filter(pk=1, enabled=True).exists()

    def privileged_recent():
        return bool(authenticated and recent_passkey(request, purpose="privileged"))

    def privileged_valid_until():
        if not privileged_recent():
            return 0
        return (
            int(request.session.get("passkey_verified_at", 0))
            + settings.PASSKEY_RECENT_SECONDS
        )

    def has_active_passkey():
        return bool(
            authenticated
            and user.passkeys.filter(revoked_at__isnull=True).exists()
        )

    return {
        "platform_name": platform.name,
        "platform_slogan": platform.slogan,
        "nav_is_volunteer": bool(authenticated and user.is_volunteer),
        "nav_is_controller": bool(authenticated and user.is_controller),
        "nav_is_admin": bool(authenticated and user.is_admin),
        "nav_credits_visible": SimpleLazyObject(credits_visible),
        "privileged_action_page": bool(
            resolver_match and resolver_match.url_name in PRIVILEGED_PAGE_NAMES
        ),
        "display_time_zone": settings.TIME_ZONE,
        "password_reset_enabled": bool(settings.EMAIL_HOST),
        "public_registration_enabled": bool(settings.PUBLIC_REGISTRATION),
        "has_active_passkey_global": SimpleLazyObject(has_active_passkey),
        "platform_passkey_policy": platform.passkey_policy,
        "platform_passkeys_disabled": (
            platform.passkey_policy == PlatformSettings.PasskeyPolicy.DISABLED
        ),
        "privileged_passkey_required": SimpleLazyObject(
            lambda: bool(authenticated and passkey_required(user, purpose="privileged"))
        ),
        "privileged_passkey_recent": SimpleLazyObject(privileged_recent),
        "privileged_passkey_valid_until": SimpleLazyObject(privileged_valid_until),
    }
