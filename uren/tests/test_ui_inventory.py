"""Nothing the interface offers may silently disappear.

The redesign of November 2026 rebuilt navigation and screens. This test
crawls the interface per role, starting from the home page and following
every internal link, and collects what a person can do there:

* ``link:<url name>`` and ``link:<url name>?deel=<panel>`` for every page and
  panel a link leads to;
* ``form:<METHOD>:<url name>`` for every form, plus ``field:<url name>:<name>``
  for each input, and ``action:<url name>:<value>`` for the hidden
  ``action``/``actie`` switch a view dispatches on;
* ``hook:<data attribute>`` for buttons and links that JavaScript drives
  (the QR scanner, marking notifications read, the badge reader, ...).

The set recorded before the redesign is in ``ui_inventory_baseline.json``.
Every entry must still be reachable for the same role. Additions are fine.
When a feature is removed on purpose, take it out of the baseline in the same
commit and say why in the commit message.

Regenerate a baseline (only to record a deliberate change)::

    UI_INVENTORY_WRITE=1 pytest uren/tests/test_ui_inventory.py
"""
import json
import os
import re
from collections import deque
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from django.test import Client, TestCase
from django.urls import Resolver404, resolve
from django.utils import timezone

from uren.models import (
    AttendanceRound,
    Availability,
    BuildDay,
    CreditRule,
    CreditsPage,
    CreditType,
    Invitation,
    Kiosk,
    NFCTag,
    PasskeyRecovery,
    PayoutAccount,
    Shift,
    SpecialDay,
    TimeEntry,
    User,
    VolunteerBadge,
)
from uren.security import hash_token

from .factories import location, mark_recent, passkey, user

BASELINE = Path(__file__).with_name("ui_inventory_baseline.json")

# Features that moved on purpose, old -> new. The new one must be reachable.
RELOCATED = {
    # November 2026: the hours overview moved from the clock screen to its own
    # page "Mijn uren", together with its period filter.
    # 2.0: the period filter on "Mijn uren" became chips (links that apply
    # directly) instead of a form with a submit button.
    "field:dashboard:periode": "link:my_hours?periode=month",
    "form:GET:dashboard": "link:my_hours?periode=month",
    # 2.0: "Nieuw seizoen / alles op nul" moved from Crew to Tegoeden ->
    # Seizoen afsluiten, which posts to itself with actie=afsluiten.
    "form:POST:all_account_hours_reset": "action:season_close:afsluiten",
}

# Not followed: they end the session, return files, or are machine endpoints.
SKIP_FOLLOW = {
    "logout",
    "own_hours_export",
    "export_hours",
    "export_selection_download",
    "credits_export",
    "credit_payout_file",
    "android_apk",
    "service_worker",
    "manifest",
    "brand_logo",
    "brand_icon",
    "health",
    "kiosk_display",
    "kiosk_enroll",
}
# Links that only exist to switch a filter or tab on the same page. Each value
# is crawled as its own page: since 2.0 the device page shows one tab
# (``?tab=``) at a time and the hours page filters with chips (``?periode=``).
PANEL_PARAMS = ("deel", "fase", "tab", "periode")
# Pages per object whose forms depend on the object (2.0: the rights, passkey
# and reset forms per account moved from the Crew list to the account page).
PER_OBJECT_PAGES = {"account_detail"}
HOOK_PREFIXES = (
    "data-qr-",
    "data-notifications-",
    "data-badge-",
    "data-passkey-",
    "data-pair",
    "data-copy",
    "data-share",
    "data-push",
    "data-install",
    "data-print",
)


class _Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.forms = []
        self.hooks = set()
        self._form = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for name in attrs:
            if name.startswith(HOOK_PREFIXES) and tag in ("button", "a", "input", "form", "label"):
                self.hooks.add(name)
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        elif tag == "form":
            self._form = {
                "action": attrs.get("action") or "",
                "method": (attrs.get("method") or "get").upper(),
                "fields": set(),
                "actions": set(),
            }
            self.forms.append(self._form)
        elif tag in ("input", "select", "textarea", "button") and self._form is not None:
            name = attrs.get("name")
            if not name or name in ("csrfmiddlewaretoken", "idempotency_key", "next", "payload"):
                return
            self._form["fields"].add(name)
            if name in ("action", "actie") and attrs.get("value"):
                self._form["actions"].add(attrs["value"])

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None


def _normalise(feature):
    """Field names with a database id (``account-3-...``) depend on test order."""
    return re.sub(r"-\d+-", "-N-", feature)


def _url_name(path):
    try:
        return resolve(path).url_name
    except Resolver404:
        return None


def crawl(client):
    features = set()
    seen = set()
    queue = deque(["/"])
    while queue and len(seen) < 400:
        url = queue.popleft()
        parts = urlsplit(url)
        name = _url_name(parts.path)
        if not name:
            continue
        query = parse_qs(parts.query)
        key = (
            parts.path if name in PER_OBJECT_PAGES else name,
            tuple((p, query.get(p, [""])[0]) for p in PANEL_PARAMS),
        )
        if key in seen:
            continue
        seen.add(key)
        response = client.get(url, follow=True)
        if response.status_code != 200 or "html" not in response.get("Content-Type", ""):
            continue
        page_name = _url_name(response.request["PATH_INFO"]) or name
        collector = _Collector()
        collector.feed(response.content.decode("utf-8", "replace"))
        features.update(f"hook:{hook}" for hook in collector.hooks)
        for href in collector.links:
            target = urlsplit(href)
            if target.scheme or target.netloc or not (target.path or target.query):
                continue
            path = target.path or response.request["PATH_INFO"]
            target_name = _url_name(path)
            if not target_name:
                continue
            target_query = parse_qs(target.query)
            features.add(f"link:{target_name}")
            for param in PANEL_PARAMS:
                if param in target_query:
                    features.add(f"link:{target_name}?{param}={target_query[param][0]}")
            if target_name not in SKIP_FOLLOW:
                queue.append(path + ("?" + target.query if target.query else ""))
        for form in collector.forms:
            action_path = urlsplit(form["action"]).path or response.request["PATH_INFO"]
            action_name = _url_name(action_path) or page_name
            features.add(f"form:{form['method']}:{action_name}")
            features.update(f"field:{action_name}:{field}" for field in form["fields"])
            features.update(f"action:{action_name}:{value}" for value in form["actions"])
    return features


class UIInventoryTests(TestCase):
    maxDiff = None

    @classmethod
    def setUpTestData(cls):
        now = timezone.now()
        cls.place = location("Bar")
        cls.volunteer = user(username="vera", full_name="Vera Vrijwilliger", email="vera@example.org")
        cls.controller = user(
            username="cor", full_name="Cor Controleur", is_controller=True, email="cor@example.org"
        )
        cls.admin = user(
            username="ada", full_name="Ada Admin", is_admin=True, is_controller=True, email="ada@example.org"
        )
        cls.pending = user(username="piet", full_name="Piet Wacht", status=User.Status.PENDING)
        # 2.0 shows the per-person passkey policy form only where it can take
        # effect: in the "exceptions" policy or for an account that deviates
        # from the platform policy. This account deviates, so the form stays
        # in the inventory under the default (strict) policy.
        cls.always_key = user(
            username="ria",
            full_name="Ria Regel",
            passkey_requirement=User.PasskeyRequirement.REQUIRED,
        )
        for person in (cls.volunteer, cls.controller, cls.admin):
            passkey(person)
        CreditsPage.objects.update_or_create(pk=1, defaults={"enabled": True})
        PayoutAccount.objects.create(
            user=cls.volunteer, holder_name="Vera Vrijwilliger", iban="NL91ABNA0417164300"
        )
        Kiosk.objects.create(
            name="Ingang", location=cls.place, credential_hash=hash_token("x"), reads_badges=True
        )
        NFCTag.objects.create(name="Sticker bar", location=cls.place)
        VolunteerBadge.objects.create(user=cls.volunteer, label="Pasje 1", created_by=cls.admin)
        # December 2026: the shift planner is gone (owner decision); old shifts
        # stay as history for the risk signals. Build days with "who comes and
        # who eats along" replace it.
        shift_start = now + timedelta(hours=1)
        Shift.objects.create(
            volunteer=cls.volunteer,
            location=cls.place,
            starts_at=shift_start,
            ends_at=shift_start + timedelta(hours=4),
            created_by=cls.admin,
        )
        build_day = BuildDay.objects.create(
            date=timezone.localdate() + timedelta(days=1), label="Decor", dinner=True
        )
        Availability.objects.create(
            volunteer=cls.volunteer, build_day=build_day, morning=True, lunch=True
        )
        for person in (cls.volunteer, cls.admin):
            TimeEntry.objects.create(
                volunteer=person,
                started_at=now - timedelta(days=1, hours=4),
                ended_at=now - timedelta(days=1),
                source=TimeEntry.Source.MANUAL,
                status=TimeEntry.Status.PENDING,
            )
            TimeEntry.objects.create(
                volunteer=person,
                started_at=now - timedelta(days=2, hours=3),
                ended_at=now - timedelta(days=2),
                source=TimeEntry.Source.QR,
                status=TimeEntry.Status.APPROVED,
            )
        TimeEntry.objects.create(
            volunteer=cls.controller,
            started_at=now - timedelta(hours=1),
            source=TimeEntry.Source.QR,
            start_location=cls.place,
        )
        AttendanceRound.objects.create(controller=cls.controller, location=cls.place)
        AttendanceRound.objects.create(controller=cls.admin, location=cls.place)
        SpecialDay.objects.create(
            key="opbouwdag",
            name="Opbouwdag",
            starts_at=now + timedelta(days=3),
            ends_at=now + timedelta(days=3, hours=12),
            created_by=cls.admin,
        )
        CreditRule.objects.create(
            credit_type=CreditType.objects.order_by("pk").first(),
            name="Per uur",
            payout_kind=CreditRule.Payout.choices[0][0],
            amount=1,
            created_by=cls.admin,
        )
        # 2.0 shows the "new payout round" form only when someone can be paid
        # (otherwise an empty state). A payable rule gives Vera a balance, so
        # the form stays in the inventory.
        CreditRule.objects.create(
            credit_type=CreditType.objects.get(key="uitbetaling"),
            name="Vergoeding per uur",
            payout_kind=CreditRule.Payout.PER_HOUR,
            amount=1,
            created_by=cls.admin,
        )
        PasskeyRecovery.objects.create(user=cls.volunteer)
        Invitation.objects.create(
            token_hash=hash_token("uitnodiging"),
            label="Crew 2027",
            multi_use=True,
            max_uses=50,
            expires_at=now + timedelta(days=10),
            created_by=cls.admin,
        )

    def _features(self, person):
        client = Client()
        client.force_login(person)
        mark_recent(client, person.passkeys.first())
        return sorted({_normalise(feature) for feature in crawl(client)})

    def test_every_feature_of_the_baseline_is_still_reachable(self):
        current = {
            "volunteer": self._features(self.volunteer),
            "controller": self._features(self.controller),
            "admin": self._features(self.admin),
        }
        if os.environ.get("UI_INVENTORY_WRITE"):
            BASELINE.write_text(json.dumps(current, indent=1, ensure_ascii=False) + "\n")
            self.skipTest("Baseline written")
        baseline = {
            role: sorted({_normalise(feature) for feature in features})
            for role, features in json.loads(BASELINE.read_text()).items()
        }
        missing = {
            role: sorted(
                feature
                for feature in set(baseline[role]) - set(current[role])
                if RELOCATED.get(feature) not in current[role]
            )
            for role in baseline
        }
        missing = {role: items for role, items in missing.items() if items}
        self.assertEqual(missing, {}, "Features that are no longer reachable")
