#!/usr/bin/env python3
"""Run only against a disposable database whose name ends in `_loadtest`."""

import argparse
import hashlib
import http.client
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlencode, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "feestbouwers.settings")

import django

django.setup()

from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from django.middleware.csrf import _get_new_csrf_string
from django.utils import timezone

from uren.models import (
    AttendanceProof,
    AuditEvent,
    ClockMode,
    Kiosk,
    Location,
    Passkey,
    TimeEntry,
    User,
)
from uren.security import hash_token


def percentile(values, percentage):
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(len(ordered) * percentage) - 1))
    return ordered[index]


def prepare_users(count):
    location = Location.objects.create(name="Piekproef")
    kiosk = Kiosk.objects.create(
        name="Piekproef QR",
        location=location,
        credential_hash=hash_token("load-test"),
        enrolled_at=timezone.now(),
    )
    prepared = []
    expires_at = timezone.now() + timezone.timedelta(minutes=10)
    for number in range(count):
        account = User.objects.create_user(
            username=f"loadtest-{number:04d}",
            full_name=f"Piekproef {number:04d}",
            status=User.Status.ACTIVE,
            is_volunteer=True,
        )
        key = Passkey.objects.create(
            user=account,
            name="Piekproef",
            credential_id=f"load-credential-{number}".encode(),
            public_key=b"load-test-public-key",
        )
        proof_binding = f"load-binding-{number}"
        proof = AttendanceProof.objects.create(
            source=AttendanceProof.Source.QR,
            session_key_hash=hashlib.sha256(
                (settings.SECRET_KEY + proof_binding).encode()
            ).hexdigest(),
            location=location,
            clock_mode=ClockMode.TOGGLE,
            kiosk=kiosk,
            window=number,
            nonce=f"load-{number}",
            user=account,
            expires_at=expires_at,
        )
        session = SessionStore()
        session[SESSION_KEY] = str(account.pk)
        session[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
        session[HASH_SESSION_KEY] = account.get_session_auth_hash()
        session["proof_binding"] = proof_binding
        session["pending_proof"] = str(proof.pk)
        session["passkey_verified_at"] = int(time.time())
        session["passkey_id"] = key.pk
        session["passkey_purpose"] = f"clock:{proof.pk}"
        session.save()
        prepared.append(
            {
                "session": session.session_key,
                "csrf": _get_new_csrf_string(),
                "proof": str(proof.pk),
                "idempotency": f"load-action-{number}",
            }
        )
    return prepared


def send_clock_request(base_url, item):
    parsed = urlparse(base_url)
    connection_class = (
        http.client.HTTPSConnection
        if parsed.scheme == "https"
        else http.client.HTTPConnection
    )
    connection = connection_class(parsed.hostname, parsed.port, timeout=30)
    body = urlencode(
        {
            "csrfmiddlewaretoken": item["csrf"],
            "proof_id": item["proof"],
            "idempotency_key": item["idempotency"],
        }
    )
    started = time.perf_counter()
    try:
        connection.request(
            "POST",
            "/klokken/uitvoeren/",
            body=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Cookie": (
                    f"{settings.SESSION_COOKIE_NAME}={item['session']}; "
                    f"{settings.CSRF_COOKIE_NAME}={item['csrf']}"
                ),
                "Host": parsed.netloc,
            },
        )
        response = connection.getresponse()
        response.read()
        return response.status, time.perf_counter() - started
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=30)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    database_name = settings.DATABASES["default"]["NAME"]
    if not str(database_name).endswith("_loadtest"):
        print(
            "Afgebroken: gebruik uitsluitend een database die eindigt op _loadtest.",
            file=sys.stderr,
        )
        return 2
    prepared = prepare_users(args.users)
    started = time.perf_counter()
    results = []
    with ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        futures = [
            executor.submit(send_clock_request, args.url, item)
            for item in prepared
        ]
        for future in as_completed(futures):
            results.append(future.result())
    elapsed = time.perf_counter() - started
    statuses = {}
    for status, _duration in results:
        statuses[status] = statuses.get(status, 0) + 1
    durations = [duration for _status, duration in results]
    created = TimeEntry.objects.filter(
        volunteer__username__startswith="loadtest-",
        ended_at__isnull=True,
    ).count()
    clock_events = AuditEvent.objects.filter(action="clock.in").count()
    print(f"verzoeken={len(results)} statussen={statuses}")
    print(
        "duur={:.2f}s throughput={:.1f}/s p50={:.3f}s p95={:.3f}s max={:.3f}s".format(
            elapsed,
            len(results) / elapsed,
            statistics.median(durations),
            percentile(durations, 0.95),
            max(durations),
        )
    )
    print(f"registraties={created} auditregels_clock_in={clock_events}")
    return 0 if statuses == {302: args.users} and created == args.users else 1


if __name__ == "__main__":
    raise SystemExit(main())
