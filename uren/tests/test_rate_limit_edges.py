"""De gedeelde teller achter elke rate limit: vensters, identiteiten en races."""

from unittest.mock import patch

from django.db import IntegrityError
from django.db.models import QuerySet
from django.test import RequestFactory, TestCase, override_settings

from uren.models import RequestRateLimit
from uren.rate_limits import EXPORT, account_identity, clear, hit, status, user_identity

from .factories import user


@override_settings(RATE_LIMIT_EXPORT=2, RATE_LIMIT_ENABLED=True)
class RateLimitWindowTests(TestCase):
    def test_the_limit_holds_within_a_window_and_resets_in_the_next(self):
        start = EXPORT.window_seconds * 1000 + 10
        self.assertEqual(hit(EXPORT, "user:1", now=start), (True, 0))
        self.assertEqual(hit(EXPORT, "user:1", now=start + 1), (True, 0))
        allowed, retry_after = hit(EXPORT, "user:1", now=start + 5)
        self.assertFalse(allowed)
        self.assertEqual(retry_after, EXPORT.window_seconds - 15)
        self.assertEqual(status(EXPORT, "user:1", now=start + 5), (True, EXPORT.window_seconds - 15))
        # Een ander account deelt de emmer niet.
        self.assertTrue(hit(EXPORT, "user:2", now=start + 5)[0])
        # Het volgende venster begint weer bij nul.
        self.assertTrue(hit(EXPORT, "user:1", now=start + EXPORT.window_seconds)[0])

    def test_a_refused_attempt_does_not_count(self):
        start = EXPORT.window_seconds * 2000
        for _ in range(5):
            hit(EXPORT, "user:1", now=start)
        self.assertEqual(RequestRateLimit.objects.get().count, 2)

    def test_clearing_resets_the_current_window(self):
        hit(EXPORT, "user:1")
        hit(EXPORT, "user:1")
        self.assertFalse(hit(EXPORT, "user:1")[0])
        clear(EXPORT, "user:1")
        self.assertTrue(hit(EXPORT, "user:1")[0])

    def test_the_identity_is_stored_as_a_keyed_hash(self):
        hit(EXPORT, account_identity("  Vera.Vrijwilliger "))
        hit(EXPORT, account_identity("vera.vrijwilliger"))
        row = RequestRateLimit.objects.get()
        self.assertEqual(row.count, 2)
        self.assertNotIn("vera", row.identity_hash)
        self.assertEqual(len(row.identity_hash), 64)

    def test_anonymous_and_logged_in_visitors_are_counted_separately(self):
        request = RequestFactory().get("/", REMOTE_ADDR="198.51.100.7")
        from django.contrib.auth.models import AnonymousUser

        request.user = AnonymousUser()
        self.assertEqual(user_identity(request), "ip:198.51.100.7")
        request.user = user()
        self.assertEqual(user_identity(request), f"user:{request.user.pk}")

    def test_a_lost_race_on_a_new_window_is_retried_once(self):
        original = QuerySet.get_or_create
        calls = []

        def racing(self, *args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                # Een gelijktijdig verzoek maakte dezelfde rij net eerder aan.
                raise IntegrityError("duplicate key")
            return original(self, *args, **kwargs)

        with patch.object(QuerySet, "get_or_create", racing):
            self.assertEqual(hit(EXPORT, "user:1"), (True, 0))
        self.assertEqual(len(calls), 2)
        self.assertEqual(RequestRateLimit.objects.get().count, 1)

    def test_a_second_lost_race_is_not_hidden(self):
        with patch.object(QuerySet, "get_or_create", side_effect=IntegrityError("duplicate key")), \
                self.assertRaises(IntegrityError):
            hit(EXPORT, "user:1")


@override_settings(RATE_LIMIT_ENABLED=False, RATE_LIMIT_EXPORT=1)
class RateLimitSwitchedOffTests(TestCase):
    def test_nothing_is_counted_or_refused(self):
        for _ in range(3):
            self.assertEqual(hit(EXPORT, "user:1"), (True, 0))
        self.assertEqual(status(EXPORT, "user:1"), (False, 0))
        clear(EXPORT, "user:1")
        self.assertFalse(RequestRateLimit.objects.exists())
