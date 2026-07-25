from django.conf import settings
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
    user = getattr(request, "user", None)
    authenticated = bool(user and user.is_authenticated)
    credits_enabled = bool(
        authenticated
        and CreditsPage.objects.filter(pk=1, enabled=True).exists()
    )
    resolver_match = getattr(request, "resolver_match", None)
    privileged_recent = bool(
        authenticated and recent_passkey(request, purpose="privileged")
    )
    privileged_valid_until = (
        int(request.session.get("passkey_verified_at", 0))
        + settings.PASSKEY_RECENT_SECONDS
        if privileged_recent
        else 0
    )
    platform = PlatformSettings.current()
    privileged_required = bool(
        authenticated and passkey_required(user, purpose="privileged")
    )
    return {
        "platform_name": platform.name,
        "platform_slogan": platform.slogan,
        "nav_is_volunteer": bool(authenticated and user.is_volunteer),
        "nav_is_controller": bool(authenticated and user.is_controller),
        "nav_is_admin": bool(authenticated and user.is_admin),
        "nav_credits_visible": bool(
            credits_enabled or (authenticated and user.is_admin)
        ),
        "privileged_action_page": bool(
            resolver_match and resolver_match.url_name in PRIVILEGED_PAGE_NAMES
        ),
        "display_time_zone": settings.TIME_ZONE,
        "password_reset_enabled": bool(settings.EMAIL_HOST),
        "has_active_passkey_global": bool(
            authenticated and user.passkeys.filter(revoked_at__isnull=True).exists()
        ),
        "platform_passkey_policy": platform.passkey_policy,
        "platform_passkeys_disabled": (
            platform.passkey_policy == PlatformSettings.PasskeyPolicy.DISABLED
        ),
        "privileged_passkey_required": privileged_required,
        "privileged_passkey_recent": privileged_recent,
        "privileged_passkey_valid_until": privileged_valid_until,
    }
