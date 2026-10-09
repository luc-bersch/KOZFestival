"""Containerhealthchecks die de applicatie echt uitoefenen.

Een kale TCP-verbinding naar Gunicorn blijft slagen wanneer de database weg is,
migraties zijn mislukt of de worker stilstaat. Deze controles raken daarom de
echte codepaden en laten de container falen wanneer dat terecht is.
"""

import os
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

from feestbouwers.healthprobe import ProbeError, health_host, probe
from uren.models import WorkerHeartbeat


def _health_host():
    return os.environ.get("HEALTHCHECK_HOST") or health_host(settings.ALLOWED_HOSTS)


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
        # Dezelfde controle als de lichte containerhealthcheck
        # (feestbouwers.healthprobe), zodat beide nooit uiteenlopen.
        try:
            result = probe(
                port,
                timeout,
                host=_health_host(),
                require_worker=require_worker,
            )
        except ProbeError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(result)
