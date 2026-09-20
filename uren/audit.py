import hashlib
import json
from django.db import connection, transaction
from django.conf import settings
from .middleware import current_request, request_ip
from .models import AuditChainAnchor, AuditEvent
from .locking import serialised


@serialised
def record_event(action, *, actor=None, target=None, details=None):
    request = current_request.get()
    if actor is None and request is not None:
        request_user = getattr(request, "user", None)
        actor = request_user if getattr(request_user, "is_authenticated", False) else None
    ip_address = None
    user_agent = ""
    if request is not None:
        if settings.AUDIT_STORE_IP:
            ip_address = request_ip(request)
        if settings.AUDIT_STORE_USER_AGENT:
            user_agent = request.META.get("HTTP_USER_AGENT", "")[:300]
    target_type = target._meta.label_lower if target is not None else ""
    target_id = str(target.pk) if target is not None else ""
    payload = details or {}
    with transaction.atomic():
        if connection.vendor == "postgresql":
            # Serialise the hash-chain head, including the empty-table case.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [734822])
        previous = (
            AuditEvent.objects.select_for_update()
            .order_by("-sequence")
            .first()
        )
        if previous:
            previous_hash = previous.event_hash
            sequence = previous.sequence + 1
        else:
            anchor = AuditChainAnchor.objects.select_for_update().filter(pk=1).first()
            previous_hash = anchor.previous_hash if anchor else ""
            sequence = (anchor.last_sequence if anchor else 0) + 1
        body = json.dumps(
            {
                "previous": previous_hash,
                "action": action,
                "actor": getattr(actor, "pk", None),
                "target_type": target_type,
                "target_id": target_id,
                "details": payload,
            },
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        event_hash = hashlib.sha256(body.encode()).hexdigest()
        return AuditEvent.objects.create(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            ip_address=ip_address,
            user_agent=user_agent,
            details=payload,
            event_hash=event_hash,
            previous_hash=previous_hash,
            sequence=sequence,
        )
