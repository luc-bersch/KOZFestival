import hashlib
import json
from django.core.management.base import BaseCommand, CommandError
from uren.models import AuditChainAnchor, AuditEvent


class Command(BaseCommand):
    help = "Controleert de cryptografische hashketen van het auditlog."

    def handle(self, *args, **options):
        anchor = AuditChainAnchor.objects.filter(pk=1).first()
        previous = anchor.previous_hash if anchor else ""
        count = 0
        for event in AuditEvent.objects.order_by("sequence"):
            body = json.dumps(
                {
                    "previous": previous,
                    "action": event.action,
                    "actor": event.actor_id,
                    "target_type": event.target_type,
                    "target_id": event.target_id,
                    "details": event.details,
                },
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
            expected = hashlib.sha256(body.encode()).hexdigest()
            if event.previous_hash != previous or event.event_hash != expected:
                raise CommandError(f"Auditketen ongeldig bij gebeurtenis {event.pk}.")
            previous = event.event_hash
            count += 1
        pruned_count = anchor.pruned_count if anchor else 0
        message = f"Auditketen geldig: {count} bewaarde gebeurtenis(s)"
        if pruned_count:
            message += f", {pruned_count} volgens bewaarbeleid verwijderd"
        self.stdout.write(self.style.SUCCESS(f"{message}."))
