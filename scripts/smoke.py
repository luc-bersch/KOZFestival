"""Rooktest: werkt de draaiende app, en staan de deuren dicht?

Na elke uitrol te draaien tegen het echte adres, en vóór een uitrol tegen de
proefcontainer (scripts/koz_check.ps1 doet dat). Alleen de standaardbibliotheek,
dus overal te draaien waar Python staat:

    python scripts/smoke.py https://crew.koz-festival.nl
    python scripts/smoke.py https://... --verwacht 8fb153e

Staat Backstage aan (BACKSTAGE_HOST, docs/BACKSTAGE.md), dan ziet de test dat
zelf en loopt hij ook dat adres na. Met --backstage https://... controleert hij
bovendien dat het het verwachte adres is.

Met de variabelen SMOKE_USER en SMOKE_PASSWORD logt de test ook in en loopt hij
de schermen na. Zonder die twee controleert hij alleen wat een bezoeker zonder
account ziet. De test leest alleen; hij maakt of wijzigt niets.

De uitgang is 0 als alles klopt en 1 zodra één controle faalt.
"""

import argparse
import http.cookiejar
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

PROTECTED = [
    "/",
    "/klokken/",
    "/mijn-uren/",
    "/beheer/",
    "/controle/rondes/starten/",
    "/organisatie/",
    "/organisatie/taken/",
    "/organisatie/opbouw/",
    "/organisatie/besluiten/",
    "/organisatie/inrichting/",
    "/organisatie/taken/1/",
    "/organisatie/taken/bijlage/1/",
    "/organisatie/opbouw/bijlage/1/",
    "/organisatie/bands/",
    "/organisatie/vormgeving/",
    "/organisatie/bands/1/",
    "/organisatie/bands/bijlage/1/",
    "/organisatie/inrichting/vergoedingen/",
    "/organisatie/draaiboek/",
    "/organisatie/draaiboek/1/aanpassen/",
    "/organisatie/contacten/",
    "/organisatie/contacten/1/",
    "/organisatie/contacten/importeren/",
    "/organisatie/taken/lijsten/",
    "/organisatie/bezoekers/",
    "/organisatie/bezoekers/kaart/",
    "/organisatie/bezoekers/act/1/",
    "/organisatie/bezoekers/app/",
    "/organisatie/bezoekers/teksten/",
    "/organisatie/bezoekers/voorbeeld/",
    "/organisatie/bezoekers/speurtocht/",
    "/organisatie/bezoekers/speurtocht/beloning/",
    "/organisatie/bezoekers/drukte/",
    "/organisatie/bezoekers/feedback/",
    "/organisatie/bezoekers/na-afloop/",
    "/organisatie/bezoekers/partners/",
    "/organisatie/backstage/",
    "/organisatie/sponsoring/",
    "/organisatie/sponsoring/deals/",
    "/organisatie/sponsoring/deals/1/",
    "/organisatie/sponsoring/regels/1/",
    "/organisatie/sponsoring/pakketten/",
    "/organisatie/sponsoring/pakketten/1/",
    "/organisatie/sponsoring/ticketsoorten/",
    "/organisatie/sponsoring/ticketsoorten/1/",
    "/organisatie/sponsoring/relaties/",
    "/organisatie/sponsoring/relaties/1/",
    "/organisatie/sponsoring/importeren/",
    "/organisatie/sponsoring/instellingen/",
    "/organisatie/vrijkaarten/",
    "/organisatie/vrijkaarten/1/",
    "/organisatie/activiteiten/",
    "/organisatie/activiteiten/1/",
    "/activiteiten/",
]
# Gelijk aan festival/backstage.py: wat op Backstage staat als dat aan is.
BACKSTAGE_PREFIXES = (
    "/beheer/",
    "/controle/",
    "/organisatie/backstage/",
    "/organisatie/taken/",
    "/organisatie/activiteiten/",
    "/organisatie/sponsoring/",
    "/organisatie/vrijkaarten/",
    "/organisatie/contacten/",
    "/organisatie/besluiten/",
    "/organisatie/vergaderingen/",
    "/organisatie/draaiboek/",
    "/organisatie/bands/",
    "/organisatie/vormgeving/",
    "/organisatie/bezoekers/",
    "/organisatie/inrichting/",
)
BACKSTAGE_EXACT = ("/organisatie/",)
BACKSTAGE_EXCEPTIONS = ()


def on_backstage(path):
    if path in BACKSTAGE_EXACT:
        return True
    return path.startswith(BACKSTAGE_PREFIXES) and not path.startswith(BACKSTAGE_EXCEPTIONS)


PAGES_AFTER_LOGIN = [
    "/",
    "/activiteiten/",
    "/organisatie/activiteiten/",
    "/organisatie/",
    "/organisatie/taken/",
    "/organisatie/taken/lijsten/",
    "/organisatie/opbouw/",
    "/organisatie/bands/",
    "/organisatie/vormgeving/",
    "/organisatie/draaiboek/",
    "/organisatie/contacten/",
    "/organisatie/besluiten/",
    "/organisatie/bezoekers/",
    "/organisatie/bezoekers/kaart/",
    "/organisatie/bezoekers/app/",
    "/organisatie/bezoekers/teksten/",
    "/organisatie/bezoekers/voorbeeld/",
    "/organisatie/bezoekers/speurtocht/",
    "/organisatie/bezoekers/speurtocht/borden/",
    "/organisatie/bezoekers/speurtocht/stempelkaart/",
    "/organisatie/bezoekers/speurtocht/beloning/",
    "/organisatie/bezoekers/drukte/",
    "/organisatie/bezoekers/feedback/",
    "/organisatie/bezoekers/na-afloop/",
    "/organisatie/bezoekers/partners/",
    "/organisatie/backstage/",
    "/organisatie/sponsoring/",
    "/organisatie/sponsoring/deals/",
    "/organisatie/sponsoring/pakketten/",
    "/organisatie/sponsoring/ticketsoorten/",
    "/organisatie/sponsoring/relaties/",
    "/organisatie/sponsoring/importeren/",
    "/organisatie/sponsoring/instellingen/",
    "/organisatie/vrijkaarten/",
]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Check:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.https = self.base.startswith("https://")
        self.failed = 0
        self.passed = 0
        self.backstage = ""
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            NoRedirect, urllib.request.HTTPCookieProcessor(self.jar)
        )
        self.opener.addheaders = [("User-Agent", "koz-rooktest")]

    def request(self, path, data=None, headers=None, base=None):
        url = (base or self.base) + path
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        request = urllib.request.Request(url, data=body, headers=headers or {})
        try:
            response = self.opener.open(request, timeout=30)
        except urllib.error.HTTPError as error:
            response = error
        text = response.read().decode("utf-8", "replace")
        return response.status if hasattr(response, "status") else response.code, response.headers, text

    def ok(self, condition, label, detail=""):
        if condition:
            self.passed += 1
            print(f"  ok    {label}")
        else:
            self.failed += 1
            print(f"  FOUT  {label}{': ' + detail if detail else ''}")
        return condition

    # --- controles -----------------------------------------------------------

    def login_page(self):
        print("Inlogpagina")
        status, headers, text = self.request("/inloggen/")
        self.ok(status == 200, "inlogpagina geeft 200", str(status))
        self.ok("KOZ Festival" in text, "de naam KOZ Festival staat erop")
        self.ok("FeestBouwers" not in text, "de oude naam staat er niet meer")
        self.ok('name="csrfmiddlewaretoken"' in text, "het formulier heeft een CSRF-token")
        csp = headers.get("Content-Security-Policy", "")
        self.ok("script-src 'self'" in csp and "unsafe-inline" not in csp, "strikte Content-Security-Policy", csp[:80])
        self.ok(headers.get("X-Frame-Options", "").upper() == "DENY", "niet in een frame te laden")
        self.ok(headers.get("X-Content-Type-Options") == "nosniff", "nosniff staat aan")
        self.ok(bool(headers.get("Referrer-Policy")), "Referrer-Policy is gezet")
        if self.https:
            cookies = headers.get_all("Set-Cookie") or []
            self.ok(all("Secure" in cookie for cookie in cookies), "cookies alleen over https")
        assets = re.findall(r'(?:href|src)="(/static/[^"]+)"', text)
        self.ok(bool(assets), "de pagina verwijst naar stijl en scripts")
        for asset in sorted(set(assets))[:8]:
            asset_status, _, _ = self.request(asset)
            self.ok(asset_status == 200, f"bestand laadt: {asset.rsplit('/', 1)[-1]}", str(asset_status))
        return text

    def find_backstage(self, expected):
        """Staat Backstage aan? Dan stuurt het crew-adres een scherm van de
        organisatie door naar dat adres, met hetzelfde pad."""
        path = "/organisatie/sponsoring/"
        status, headers, _ = self.request(path)
        target = headers.get("Location", "")
        if status == 302 and target.startswith("https://") and target.endswith(path):
            self.backstage = target[: -len(path)]
        expected = expected.rstrip("/")
        if expected:
            print("Backstage-adres")
            self.ok(self.backstage == expected, f"Backstage staat op {expected}", self.backstage or "staat uit")

    def doors_closed(self):
        print("Zonder account")
        for path in PROTECTED:
            status, headers, _ = self.request(path)
            target = headers.get("Location", "")
            if self.backstage and on_backstage(path):
                self.ok(
                    status == 302 and target == self.backstage + path,
                    f"{path} bestaat hier niet en gaat naar Backstage",
                    f"{status} {target}",
                )
                continue
            self.ok(
                status == 302 and "/inloggen/" in target,
                f"{path} stuurt naar inloggen",
                f"{status} {target}",
            )
        status, _, _ = self.request("/organisatie/opbouw/", data={"title": "rooktest"})
        self.ok(status == 403, "een formulier zonder CSRF-token wordt geweigerd", str(status))
        status, _, _ = self.request("/django-admin/")
        self.ok(status in (302, 404), "de Django-beheerpagina ligt niet open", str(status))
        status, _, text = self.request("/bestaat-niet-rooktest/")
        self.ok(status in (302, 404) and "Traceback" not in text, "een onbekende pagina lekt geen foutdetails", str(status))

    def backstage_site(self):
        """Het adres van de organisatie: zonder sessie komt niemand binnen, en
        inloggen kan er niet; dat gaat via het crew-adres (de overstap)."""
        print(f"Backstage ({self.backstage})")
        base = self.backstage
        for path in PROTECTED:
            if not on_backstage(path):
                continue
            status, headers, _ = self.request(path, base=base)
            target = headers.get("Location", "")
            self.ok(status == 302 and target.startswith("/inloggen/"), f"{path} stuurt naar inloggen", f"{status} {target}")
        status, headers, _ = self.request("/inloggen/?next=/organisatie/sponsoring/", base=base)
        target = headers.get("Location", "")
        self.ok(
            status == 302 and target.startswith(self.base + "/overstap/?"),
            "inloggen gaat via het crew-adres",
            f"{status} {target[:80]}",
        )
        cookies = headers.get_all("Set-Cookie") or []
        self.ok(
            any(c.startswith("__Host-overstap=") and "HttpOnly" in c and "Secure" in c for c in cookies),
            "het overstapcookie is alleen van dit adres, HttpOnly en Secure",
        )
        self.ok(not any("sessionid=" in c.split(";")[0] for c in cookies), "er ontstaat geen sessie")
        csp = headers.get("Content-Security-Policy", "")
        self.ok("script-src 'self'" in csp and "unsafe-inline" not in csp, "strikte Content-Security-Policy", csp[:80])
        status, headers, _ = self.request("/inloggen/", data={"username": "rooktest", "password": "rooktest"}, base=base)
        cookies = headers.get_all("Set-Cookie") or []
        self.ok(
            status in (302, 403) and not any("sessionid=" in c.split(";")[0] for c in cookies),
            "een wachtwoord wordt hier niet aangenomen",
            str(status),
        )
        for path in ("/klokken/", "/mijn-uren/", "/passkeys/"):
            status, headers, _ = self.request(path, base=base)
            target = headers.get("Location", "")
            self.ok(status == 302 and target == self.base + path, f"{path} bestaat hier niet en gaat naar de crew-app", f"{status} {target}")
        status, _, text = self.request("/overstap/aankomst/?t=rooktest", base=base)
        self.ok(status == 403 and "Traceback" not in text, "een verzonnen kaartje wordt geweigerd", str(status))
        status, _, _ = self.request("/overstap/aankomst/", base=base)
        self.ok(status == 403, "zonder kaartje kom je niet binnen", str(status))
        status, _, _ = self.request("/organisatie/sponsoring/", data={"x": "1"}, base=base)
        self.ok(status == 403, "een formulier zonder CSRF-token wordt geweigerd", str(status))
        status, headers, _ = self.request("/", base=base)
        self.ok(status == 302 and headers.get("Location", "") == "/organisatie/sponsoring/", "de voorpagina gaat naar Sponsoring", str(status))
        # En op het crew-adres: daar wissel je geen kaartje in, en zonder
        # account krijg je er geen.
        status, _, _ = self.request("/overstap/aankomst/?t=rooktest")
        self.ok(status == 404, "het crew-adres wisselt geen kaartjes in", str(status))
        status, headers, _ = self.request("/overstap/?s=" + "a" * 64)
        target = headers.get("Location", "")
        self.ok(status == 302 and target.startswith("/inloggen/"), "zonder account geen kaartje", f"{status} {target[:60]}")

    def https_redirect(self):
        if not self.https:
            return
        print("Versleuteling")
        plain = "http://" + self.base[len("https://"):]
        try:
            status, headers, _ = self.request("/inloggen/", base=plain)
        except Exception as error:  # noqa: BLE001 - poort 80 dicht is ook goed
            self.ok(True, f"http is niet bereikbaar ({type(error).__name__})")
            return
        self.ok(
            status in (301, 302, 307, 308) and headers.get("Location", "").startswith("https://"),
            "http gaat door naar https",
            f"{status} {headers.get('Location', '')}",
        )

    def version(self, expected):
        print("Versie")
        status, _, text = self.request("/status/versie/")
        self.ok(status == 200, "versie is op te vragen", str(status))
        live = text.strip()
        if expected:
            self.ok(
                live.startswith(expected[:7]) or expected.startswith(live),
                f"de uitgerolde versie is {expected[:7]}",
                f"live staat {live}",
            )
        else:
            print(f"        live versie: {live}")

    def visitor_site(self, base):
        """Het bezoekersadres (VISITOR_HOST): openbaar, alleen lezen, en
        niets van de crew-app."""
        print("Bezoekersapp")
        base = base.rstrip("/")
        status, headers, _ = self.request("/", base=base)
        self.ok(status == 200, "de voorpagina geeft 200", str(status))
        self.ok("unsafe-inline" not in headers.get("Content-Security-Policy", "x unsafe-inline"), "strikte Content-Security-Policy")
        self.ok(not headers.get_all("Set-Cookie"), "er wordt geen cookie gezet")
        status, headers, text = self.request("/api/inhoud.json", base=base)
        self.ok(status == 200 and text.startswith("{"), "het inhoudspakket laadt", str(status))
        self.ok(headers.get("Cache-Control", "").startswith("public"), "het pakket mag gedeeld worden", headers.get("Cache-Control", ""))
        for secret in ("06-", "contact_phone", "contact_name", "rider"):
            self.ok(secret not in text, f"geen {secret} in het pakket")
        for path in ("/inloggen/", "/organisatie/", "/organisatie/bezoekers/", "/beheer/"):
            status, _, _ = self.request(path, base=base)
            self.ok(status == 404, f"{path} bestaat hier niet", str(status))
        status, _, _ = self.request("/", data={"x": "1"}, base=base)
        self.ok(status == 405, "schrijven kan niet", str(status))
        for path in ("/sw.js", "/manifest.webmanifest"):
            status, _, _ = self.request(path, base=base)
            self.ok(status == 200, f"{path} laadt", str(status))
        status, _, _ = self.request("/api/telling", base=base)
        self.ok(status == 405, "de tellingen zijn niet te lezen", str(status))

    def signed_in(self, login_html, user, password):
        print("Ingelogd")
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', login_html)
        if not self.ok(bool(token), "CSRF-token gevonden om in te loggen"):
            return
        status, headers, _ = self.request(
            "/inloggen/",
            data={"csrfmiddlewaretoken": token.group(1), "username": user, "password": password},
            headers={"Referer": self.base + "/inloggen/"},
        )
        if not self.ok(status == 302 and "/inloggen/" not in headers.get("Location", ""), "inloggen lukt", str(status)):
            return
        for path in PAGES_AFTER_LOGIN:
            if self.backstage and on_backstage(path):
                continue  # staat op Backstage; daar loopt backstage_site langs
            status, _, text = self.request(path)
            self.ok(status in (200, 403) and "Traceback" not in text, f"{path} opent zonder fout", str(status))


def main():
    parser = argparse.ArgumentParser(description="Rooktest voor de KOZ Festival-app")
    parser.add_argument("base", help="adres van de app, bijvoorbeeld https://...")
    parser.add_argument("--verwacht", default="", help="commit die live hoort te staan")
    parser.add_argument("--bezoekers", default="", help="adres van de bezoekersapp, als die aan staat")
    parser.add_argument("--backstage", default="", help="adres van Backstage dat aan hoort te staan")
    args = parser.parse_args()

    check = Check(args.base)
    try:
        html = check.login_page()
        check.find_backstage(args.backstage)
        check.doors_closed()
        if check.backstage:
            check.backstage_site()
        check.https_redirect()
        check.version(args.verwacht)
        if args.bezoekers:
            check.visitor_site(args.bezoekers)
        user, password = os.environ.get("SMOKE_USER"), os.environ.get("SMOKE_PASSWORD")
        if user and password:
            check.signed_in(html, user, password)
    except Exception as error:  # noqa: BLE001 - elke storing is een mislukte rooktest
        check.failed += 1
        print(f"  FOUT  de app is niet bereikbaar: {type(error).__name__}: {error}")

    print(f"\n{check.passed} goed, {check.failed} fout")
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
