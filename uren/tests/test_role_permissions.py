"""Elke beheer- en controleroute weigert wie de rol niet heeft.

Niet per view met de hand opgesomd maar uit de URL-configuratie gelezen: een
nieuwe route onder ``beheer/`` zonder ``admin_required`` valt hier meteen om,
ook als niemand eraan dacht er een test bij te schrijven. Een weigering mag
niets wijzigen; daarom wordt ook het auditlog geteld.
"""

import re
import uuid

from django.test import Client, TestCase
from django.urls import URLPattern, URLResolver, get_resolver

from uren.models import AuditEvent, User

from .factories import passkey, user


def routes(prefix):
    """Alle (naam, pad) onder ``prefix``, met een waarde voor elke parameter."""
    samples = {"int": "1", "uuid": str(uuid.uuid4()), "str": "iets", "path": "iets", "slug": "iets"}
    found = []

    def walk(patterns, base):
        for pattern in patterns:
            if isinstance(pattern, URLResolver):
                walk(pattern.url_patterns, base + str(pattern.pattern))
            elif isinstance(pattern, URLPattern):
                route = base + str(pattern.pattern)
                if not route.startswith(prefix):
                    continue
                path = re.sub(r"<(?:(\w+):)?\w+>", lambda m: samples[m.group(1) or "str"], route)
                found.append((pattern.name, "/" + path))

    walk(get_resolver().url_patterns, "")
    return found


class RolePermissionMatrixTests(TestCase):
    def setUp(self):
        self.volunteer = user(username="vrijwilliger")
        self.controller = user(username="controleur", full_name="Cor Controle",
                               is_volunteer=False, is_controller=True)
        self.admin_only = user(username="alleenbeheer", full_name="Bea Beheer",
                               is_volunteer=False, is_admin=True)
        self.pending_admin = user(username="wachtend", full_name="Wim Wacht", is_admin=True,
                                  status=User.Status.PENDING)
        for account in (self.volunteer, self.controller, self.admin_only, self.pending_admin):
            passkey(account)

    def client_for(self, account):
        client = Client()
        if account is not None:
            client.force_login(account)
        return client

    def assert_refused(self, account, prefix, *, expected=403):
        client = self.client_for(account)
        checked = routes(prefix)
        self.assertGreaterEqual(len(checked), 5, f"geen routes gevonden onder {prefix}")
        before = AuditEvent.objects.count()
        for name, path in checked:
            with self.subTest(account=getattr(account, "username", "anoniem"), route=name):
                get = client.get(path)
                post = client.post(path, {"reason": "test", "confirm": "yes"})
                statuses = {get.status_code, post.status_code}
                # require_POST/require_GET antwoorden met 405 vóór de rolcontrole;
                # de andere methode moet dan wel weigeren.
                self.assertTrue(statuses <= {expected, 405}, f"{path}: {statuses}")
                self.assertIn(expected, statuses, f"{path}: {statuses}")
        self.assertEqual(AuditEvent.objects.count(), before, "een weigering laat niets achter")

    def test_volunteers_and_controllers_cannot_reach_any_admin_route(self):
        self.assert_refused(self.volunteer, "beheer/")
        self.assert_refused(self.controller, "beheer/")

    def test_volunteers_and_admins_without_the_role_cannot_reach_controller_routes(self):
        self.assert_refused(self.volunteer, "controle/")
        self.assert_refused(self.admin_only, "controle/")

    def test_an_admin_awaiting_activation_sees_the_waiting_page_everywhere(self):
        self.assert_refused(self.pending_admin, "beheer/")
        response = self.client_for(self.pending_admin).get("/beheer/")
        self.assertTemplateUsed(response, "uren/account_pending.html")
        api = self.client_for(self.pending_admin).get("/beheer/", HTTP_ACCEPT="application/json")
        self.assertEqual(api.json()["ok"], False)

    def test_anonymous_visitors_are_sent_to_the_login_page(self):
        client = Client()
        for name, path in routes("beheer/") + routes("controle/"):
            with self.subTest(route=name):
                response = client.get(path)
                if response.status_code == 405:
                    response = client.post(path)
                self.assertEqual(response.status_code, 302, path)
                self.assertTrue(response["Location"].startswith("/inloggen/"), response["Location"])

    def test_a_blocked_admin_session_is_no_longer_an_admin(self):
        other = user(username="tweede", full_name="Twee Beheer", is_volunteer=False, is_admin=True)
        client = self.client_for(self.admin_only)
        self.assertEqual(client.get("/beheer/").status_code, 200)
        User.objects.filter(pk=self.admin_only.pk).update(status=User.Status.BLOCKED)
        response = client.get("/beheer/")
        self.assertNotEqual(response.status_code, 200)
        self.assertEqual(self.client_for(other).get("/beheer/").status_code, 200)
