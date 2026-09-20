from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import (
    AttendanceObservation,
    AttendanceProof,
    AttendanceRound,
    AuditEvent,
    Invitation,
    Kiosk,
    Location,
    NFCTag,
    Passkey,
    PasskeyRecovery,
    TimeEntry,
    TimeEntryRevision,
    User,
)


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ("Profiel en rollen", {"fields": ("full_name", "status", "is_volunteer", "is_controller", "is_admin")}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("Profiel en rollen", {"fields": ("full_name", "email", "status", "is_volunteer", "is_controller", "is_admin")}),
    )
    list_display = ("username", "full_name", "status", "is_volunteer", "is_controller", "is_admin")

    def has_delete_permission(self, request, obj=None):
        # Accounts worden geblokkeerd in plaats van verwijderd. Zo kan ook de
        # laatste actieve admin niet via de generieke Django-admin verdwijnen.
        return False


admin.site.register(Location)
admin.site.register(NFCTag)
admin.site.register(Kiosk)
admin.site.register(Invitation)
admin.site.register(Passkey)
admin.site.register(PasskeyRecovery)
admin.site.register(AttendanceProof)
@admin.register(TimeEntry)
class TimeEntryAdmin(admin.ModelAdmin):
    """Business edits use the application workflow, including valuation deltas."""

    list_display = ("volunteer", "started_at", "ended_at", "status")
    readonly_fields = [field.name for field in TimeEntry._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(TimeEntryRevision)
admin.site.register(AttendanceRound)
admin.site.register(AttendanceObservation)


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ("occurred_at", "action", "actor", "target_type", "target_id")
    readonly_fields = [field.name for field in AuditEvent._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
