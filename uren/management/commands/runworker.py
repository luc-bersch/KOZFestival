import signal
import threading
import json
from datetime import timedelta
from urllib import request as urllib_request

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand
from django.utils import timezone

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
    payload = json.dumps(
        {"service": "feestbouwers-worker", "message": str(message)[:1000]}
    ).encode()
    outgoing = urllib_request.Request(
        settings.ALERT_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib_request.urlopen(outgoing, timeout=5):
        pass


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
                deliver_pending(limit=10)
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
            if options["once"]:
                break
            stopping.wait(max(5, options["interval"]))
