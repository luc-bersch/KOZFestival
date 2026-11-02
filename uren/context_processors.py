from django.conf import settings
from django.utils.functional import SimpleLazyObject

from .models import CreditsPage, PlatformSettings, WorkerHeartbeat
from .security import passkey_required, recent_passkey


# Welke navigatie-ingang bij welke pagina hoort. Zonder dit kon een gebruiker
# nergens zien in welk onderdeel hij zat.
NAV_SECTIONS = {
    "dashboard": "dashboard",
    "my_hours": "my_hours",
    "welcome": "passkey_manage",
    "manual_entry": "manual_entry",
    "manual_entry_edit": "manual_entry",
    "round_start": "round_start",
    "round_detail": "round_start",
    "credits": "credits",
    "passkey_manage": "passkey_manage",
    "passkey_pairing_create": "passkey_manage",
    "passkey_pairing_finish": "passkey_manage",
}

PRIVILEGED_PAGE_NAMES = {
    "admin_dashboard",
    "admin_accounts",
    "admin_devices",
    "admin_badges",
    "location_edit",
    "kiosk_edit",
    "tag_edit",
    "admin_entry_edit",
    "credits_edit",
    "credit_types",
    "credit_type_edit",
    "credit_rules",
    "credit_rule_edit",
    "special_days",
    "credit_balances",
    "credit_balance_detail",
    "credit_payouts",
    "credit_payout_detail",
    "special_day_edit",
    "platform_settings_edit",
    "break_settings_edit",
    "admin_shifts",
    "shift_edit",
    "roster_import",
    "passkey_policy_settings",
    "round_start",
    "round_detail",
}


def _active_section(resolver_match):
    if not resolver_match:
        return ""
    name = resolver_match.url_name or ""
    if name in NAV_SECTIONS:
        return NAV_SECTIONS[name]
    if name.startswith("admin_") or name in PRIVILEGED_PAGE_NAMES:
        return "admin_dashboard"
    return ""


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

    def unread_notifications():
        if not authenticated:
            return []
        return list(user.notifications.filter(read_at__isnull=True)[:5])

    def audit_chain_error():
        if not (authenticated and user.is_admin):
            return ""
        return (
            WorkerHeartbeat.objects.filter(name="periodic")
            .values_list("audit_error", flat=True)
            .first()
            or ""
        )

    def has_active_passkey():
        return bool(
            authenticated
            and user.passkeys.filter(revoked_at__isnull=True).exists()
        )

    return {
        "platform_name": platform.name,
        "practice_active": platform.practice_active,
        "brand_has_logo": SimpleLazyObject(lambda: platform.has_logo),
        "brand_version": platform.branding_version,
        "platform_slogan": platform.slogan,
        "nav_is_volunteer": bool(authenticated and user.is_volunteer),
        "nav_is_controller": bool(authenticated and user.is_controller),
        "nav_is_admin": bool(authenticated and user.is_admin),
        "nav_credits_visible": SimpleLazyObject(credits_visible),
        "nav_active": _active_section(resolver_match),
        "unread_notifications": SimpleLazyObject(unread_notifications),
        "privileged_action_page": bool(
            resolver_match and resolver_match.url_name in PRIVILEGED_PAGE_NAMES
        ),
        "display_time_zone": settings.TIME_ZONE,
        "password_reset_enabled": bool(settings.EMAIL_HOST),
        "public_registration_enabled": bool(settings.PUBLIC_REGISTRATION),
        "has_active_passkey_global": SimpleLazyObject(has_active_passkey),
        "audit_chain_error": SimpleLazyObject(audit_chain_error),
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
