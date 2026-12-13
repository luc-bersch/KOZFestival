import signal
import threading
import json
from datetime import timedelta
from urllib import request as urllib_request

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand
from django.db import DatabaseError, close_old_connections, connection
from django.utils import timezone

from uren.audit import (
    AuditChainError,
    compare_with_checkpoint,
    load_checkpoint,
    verify_chain,
    write_checkpoint,
)
from uren.models import RequestRateLimit, WorkerHeartbeat
from uren.retention import enforce_retention
from uren.services import (
    auto_close_stale_entries,
    cleanup_expired_action_keys,
    cleanup_read_notifications,
    remind_long_running_entries,
)


def cleanup_expired_runtime_state():
    now = timezone.now()
    Session.objects.filter(expire_date__lt=now).delete()
    RequestRateLimit.objects.filter(updated_at__lt=now - timedelta(days=2)).delete()


def alert_worker(message):
    if not settings.ALERT_WEBHOOK_URL:
        return
    post_json(
        settings.ALERT_WEBHOOK_URL,
        {"service": "feestbouwers-worker", "message": str(message)[:1000]},
    )


def post_json(url, payload):
    outgoing = urllib_request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib_request.urlopen(outgoing, timeout=5):
        pass


def verify_audit_chain():
    """Controleer de keten en het externe ankerpunt; schuif het anker op.

    Het anker gaat alleen vooruit na een geslaagde controle. Bij een breuk
    blijft het laatste goede hoofd staan, zodat de volgende controle opnieuw
    faalt in plaats van de manipulatie als nieuw uitgangspunt te nemen.
    """
    head = verify_chain()
    compare_with_checkpoint(head, load_checkpoint())
    write_checkpoint(head)
    if settings.AUDIT_HEAD_WEBHOOK_URL:
        # Een tweede, echt externe kopie van het hoofd. Mislukt dit, dan is de
        # keten nog steeds in orde; dat hoort geen auditfout te worden.
        try:
            post_json(
                settings.AUDIT_HEAD_WEBHOOK_URL,
                {
                    "service": "feestbouwers-audit",
                    "sequence": head.sequence,
                    "hash": head.event_hash,
                    "stored": head.stored,
                    "pruned": head.pruned,
                },
            )
        except Exception:  # noqa: S110 - best effort, de controle zelf slaagde
            pass
    return head


def run_audit_check(heartbeat, now, stderr, stdout=None):
    """Eén periodieke auditcontrole; meldt een breuk één keer per toestand."""
    due = heartbeat.last_audit_check_at is None or heartbeat.last_audit_check_at <= now - timedelta(
        minutes=max(1, settings.AUDIT_VERIFY_INTERVAL_MINUTES)
    )
    if not due:
        return None
    error = ""
    head = None
    try:
        head = verify_audit_chain()
    except (AuditChainError, OSError) as exc:
        error = str(exc)[:500] or exc.__class__.__name__
    WorkerHeartbeat.objects.filter(name=heartbeat.name).update(
        last_audit_check_at=now, audit_error=error
    )
    if not error and stdout is not None and head is not None:
        # Eén regel per geslaagde controle: de worker logde bij succes niets,
        # zodat een stille worker niet van een gezonde te onderscheiden was
        # zonder in de database te kijken (W-FB-10).
        stdout.write(
            f"Auditketen gecontroleerd: {head.stored} gebeurtenis(sen), "
            f"hoofd op positie {head.sequence}."
        )
    if error:
        stderr.write(f"AUDITKETEN GEBROKEN: {error}")
        if error != heartbeat.audit_error:
            try:
                alert_worker(f"Auditketen gebroken: {error}")
            except Exception as alert_exc:
                stderr.write(f"Waarschuwing kon niet worden verstuurd: {alert_exc}")
    return error


class Command(BaseCommand):
    help = "Voert periodieke taken uit, waaronder automatische afsluiting."

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=int, default=60)
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        # Een gewone ``time.sleep`` liep na SIGTERM gewoon uit. Met een interval
        # van 60 seconden duurde het afsluiten daardoor tot een minuut, terwijl
        # Docker na tien seconden SIGKILL stuurt. Dit event wordt door de
        # signaalhandler gezet en breekt het wachten meteen af.
        stopping = threading.Event()

        def stop(*_):
            stopping.set()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        while not stopping.is_set():
            try:
                self._cycle(options)
            except DatabaseError as exc:
                # Database even weg (herstart, onderhoud): niet stoppen met exit 1
                # maar wachten en opnieuw proberen. De hartslag veroudert intussen
                # vanzelf, zodat /healthz en de containercheck het wel zien.
                self.stderr.write(self.style.ERROR(f"Database niet bereikbaar: {exc}"))
                close_old_connections()
                connection.close()
                if options["once"]:
                    raise
            if options["once"]:
                break
            stopping.wait(max(5, options["interval"]))

    def _cycle(self, options):
        """Eén ronde periodieke taken."""
        now = timezone.now()
        heartbeat, _ = WorkerHeartbeat.objects.update_or_create(
            name="periodic",
            defaults={"last_seen_at": now},
        )
        failure_was_already_reported = bool(heartbeat.last_error)
        try:
            count = auto_close_stale_entries()
            remind_long_running_entries()
            cleanup_read_notifications()
            cleanup_expired_action_keys()
            cleanup_expired_runtime_state()
            from uren.push import deliver_pending
            deliver_pending(limit=30)
            # Los gevangen: een haperende mailserver of bucket mag de rest van
            # de ronde (en de hartslag) niet tegenhouden.
            from uren.crew_messages import deliver_mail
            from uren.photos import cleanup_unfinished

            for extra in (deliver_mail, cleanup_unfinished):
                try:
                    extra()
                except Exception as extra_exc:  # noqa: BLE001
                    self.stderr.write(f"{extra.__name__} mislukt: {extra_exc.__class__.__name__}")
            update_values = {
                "last_seen_at": timezone.now(),
                "last_success_at": timezone.now(),
                "last_error": "",
            }
            retention_due = (
                heartbeat.last_retention_at is None
                or heartbeat.last_retention_at
                <= now
                - timedelta(
                    hours=max(1, settings.PRIVACY_RETENTION_INTERVAL_HOURS)
                )
            )
            if retention_due:
                enforce_retention(now=now)
                update_values["last_retention_at"] = now
            WorkerHeartbeat.objects.filter(name="periodic").update(
                **update_values,
            )
            # Los van de rest gemeld: een gebroken keten is een
            # beveiligingsincident, geen haperende worker. De hartslag blijft
            # gezond en /healthz noemt de keten apart.
            run_audit_check(heartbeat, now, self.stderr, self.stdout)
            if count:
                self.stdout.write(
                    self.style.SUCCESS(f"{count} registratie(s) afgesloten.")
                )
        except Exception as exc:
            WorkerHeartbeat.objects.filter(name="periodic").update(
                last_seen_at=timezone.now(),
                last_error=str(exc)[:500],
            )
            self.stderr.write(self.style.ERROR(f"Workerfout: {exc}"))
            if not failure_was_already_reported:
                try:
                    alert_worker(exc)
                except Exception as alert_exc:
                    self.stderr.write(
                        self.style.WARNING(
                            f"Waarschuwing kon niet worden verstuurd: {alert_exc}"
                        )
                    )
