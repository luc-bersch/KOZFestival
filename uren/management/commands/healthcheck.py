"""Containerhealthchecks die de applicatie echt uitoefenen.

Een kale TCP-verbinding naar Gunicorn blijft slagen wanneer de database weg is,
migraties zijn mislukt of de worker stilstaat. Deze controles raken daarom de
echte codepaden en laten de container falen wanneer dat terecht is.
"""

import json
import os
import urllib.error
import urllib.request
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

from uren.models import WorkerHeartbeat


def _health_host():
    for host in settings.ALLOWED_HOSTS:
        if host not in ("*",):
            return host
    return "127.0.0.1"


class Command(BaseCommand):
    help = "Controleert of web of worker daadwerkelijk gezond is."

    def add_arguments(self, parser):
        parser.add_argument(
            "--target",
            choices=("web", "worker", "database"),
            default="web",
        )
        parser.add_argument("--port", type=int, default=8000)
        parser.add_argument("--timeout", type=float, default=5.0)
        parser.add_argument(
            "--require-worker",
            action="store_true",
            help=(
                "Laat de webcontrole ook falen bij een verouderde workerhartslag. "
                "Standaard uit: de worker heeft een eigen healthcheck en wacht "
                "op een gezonde web-service, dus een strengere webcontrole zou "
                "beide services bij een koude start laten vastlopen."
            ),
        )

    def handle(self, *args, **options):
        target = options["target"]
        if target == "database":
            return self._check_database()
        if target == "worker":
            return self._check_worker()
        return self._check_web(
            options["port"],
            options["timeout"],
            require_worker=options["require_worker"],
        )

    def _check_database(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        self.stdout.write("database ok")

    def _check_worker(self):
        heartbeat = WorkerHeartbeat.objects.filter(name="periodic").first()
        if not heartbeat or not heartbeat.last_success_at:
            raise CommandError("De worker heeft nog geen geslaagde cyclus gemeld.")
        max_age = timedelta(seconds=settings.WORKER_HEARTBEAT_MAX_AGE_SECONDS)
        if heartbeat.last_success_at < timezone.now() - max_age:
            raise CommandError(
                "De laatste geslaagde workercyclus is te oud: "
                f"{heartbeat.last_success_at.isoformat()}."
            )
        if heartbeat.last_error:
            raise CommandError(f"De worker meldt een fout: {heartbeat.last_error}")
        self.stdout.write("worker ok")

    def _check_web(self, port, timeout, *, require_worker=False):
        url = f"http://127.0.0.1:{port}/healthz"
        request = urllib.request.Request(
            url,
            headers={
                "Host": os.environ.get("HEALTHCHECK_HOST") or _health_host(),
                # Achter een TLS-terminerende proxy denkt Django anders dat dit
                # verzoek onveilig is en antwoordt het met een redirect.
                "X-Forwarded-Proto": "https",
                "User-Agent": "feestbouwers-healthcheck/1",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = json.loads(response.read().decode() or "{}")
                status = response.status
        except urllib.error.HTTPError as exc:
            # 503 betekent "degraded": de webservice antwoordt en de database is
            # bereikbaar, maar de worker loopt achter. Dat is de zorg van de
            # workerhealthcheck, niet van deze.
            try:
                body = json.loads(exc.read().decode() or "{}")
            except (ValueError, OSError):
                body = {}
            status = exc.code
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise CommandError(f"{url} is niet bereikbaar: {exc}") from exc

        if body.get("database") != "ok":
            raise CommandError(f"Ongezonde status: HTTP {status} {body}")
        if status not in (200, 503):
            raise CommandError(f"Onverwachte status: HTTP {status} {body}")
        if require_worker and body.get("worker") != "ok":
            raise CommandError(f"De worker is niet gezond: {body}")
        self.stdout.write(f"web ok (status={body.get('status')})")
