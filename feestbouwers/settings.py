from pathlib import Path
import os


BASE_DIR = Path(__file__).resolve().parent.parent


def secret_value(env_name, file_env_name, default=""):
    value = os.environ.get(env_name)
    if value:
        return value
    file_name = os.environ.get(file_env_name)
    if file_name and Path(file_name).exists():
        return Path(file_name).read_text().strip()
    return default


SECRET_KEY = secret_value(
    "DJANGO_SECRET_KEY", "DJANGO_SECRET_KEY_FILE", "dev-only-change-me"
)
DEBUG = os.environ.get("DEBUG", "0") == "1"
# Op Railway zet het startscript de sleutels klaar (scripts/railway_start.sh).
# Start de container daar zonder dat script, bijvoorbeeld omdat het
# startcommando is weggevallen, dan zou de app met de bekende ontwikkelsleutel
# tegen de echte database draaien. Dan liever niet starten.
if os.environ.get("RAILWAY_ENVIRONMENT") and SECRET_KEY == "dev-only-change-me":
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured(
        "Geen DJANGO_SECRET_KEY: start de service met 'sh scripts/railway_start.sh'."
    )
# Met DEBUG aan toont elke fout de broncode, instellingen en gegevens aan wie
# hem veroorzaakt. Dat mag op de echte installatie nooit per ongeluk aan staan.
if os.environ.get("RAILWAY_ENVIRONMENT") and DEBUG:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("DEBUG staat aan op Railway. Haal de variabele DEBUG weg.")
ENABLE_DJANGO_ADMIN = os.environ.get("ENABLE_DJANGO_ADMIN", "0") == "1"
# Openbare zelfregistratie staat standaard uit. Op een van internet bereikbare
# installatie kan iedereen anders ongelimiteerd wachtende accounts aanmaken die
# een beheerder handmatig moet opruimen. Onboarding loopt via uitnodigingen.
PUBLIC_REGISTRATION = os.environ.get("PUBLIC_REGISTRATION", "0") == "1"
TRUST_PROXY_HEADERS = os.environ.get("TRUST_PROXY_HEADERS", "0") == "1"
# De kop waarin de hoster het echte adres van de bezoeker zet, bijvoorbeeld
# X-Real-IP. Alleen gebruikt als het verzoek van een vertrouwde proxy komt.
# Railway zet en overschrijft X-Real-IP zelf (nagegaan op 29 november 2026),
# dus daar is dat de standaard; elders leeg, dan telt X-Forwarded-For.
CLIENT_IP_HEADER = os.environ.get(
    "CLIENT_IP_HEADER", "X-Real-IP" if os.environ.get("RAILWAY_ENVIRONMENT") else ""
).strip()
CLIENT_IP_META = (
    "HTTP_" + CLIENT_IP_HEADER.upper().replace("-", "_") if CLIENT_IP_HEADER else ""
)
TRUSTED_PROXY_IPS = [
    value.strip()
    for value in os.environ.get("TRUSTED_PROXY_IPS", "127.0.0.1,::1").split(",")
    if value.strip()
]
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [
    u.strip() for u in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if u.strip()
]

# De hostnaam van de bezoekersapp, bijvoorbeeld app.koz-festival.nl. Op dat
# adres bestaan alleen de publieke routes (bezoekers/urls_public.py); leeg =
# de bezoekersapp is niet bereikbaar.
def _bare_host(value, name="VISITOR_HOST"):
    """Maakt van wat iemand als adres invult een kale hostnaam: zonder
    "https://", pad, poort of punt aan het eind. Met zo'n toevoeging zou de
    naam nooit overeenkomen met de Host-kop, en stond op het bezoekersdomein
    de crew-app of niets. Een fout hier mag de crew-app niet laten omvallen,
    dus er wordt hersteld in plaats van geweigerd."""
    import re
    import sys

    host = value.strip().lower()
    host = re.sub(r"^[a-z]+://", "", host).split("/", 1)[0].rsplit(":", 1)[0].rstrip(".")
    if host and not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", host):
        print(f"{name} is geen geldige hostnaam en wordt genegeerd: {value!r}", file=sys.stderr)
        return ""
    if host != value.strip():
        print(f"{name} gelezen als {host!r}; zet de kale hostnaam.", file=sys.stderr)
    return host


VISITOR_HOST = _bare_host(os.environ.get("VISITOR_HOST", ""))
if VISITOR_HOST and VISITOR_HOST not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(VISITOR_HOST)

# Het eigen adres van de crew-app, bijvoorbeeld crew.koz-festival.nl, en de
# oude adressen die daarheen doorverwijzen (festival/hosts.py). Een NFC-sticker
# of kiosk-QR met het oude adres blijft zo werken. Leeg = geen doorverwijzing.
CREW_HOST = _bare_host(os.environ.get("CREW_HOST", ""), "CREW_HOST")
CREW_OLD_HOSTS = [
    host
    for host in (
        _bare_host(value, "CREW_OLD_HOSTS")
        for value in os.environ.get("CREW_OLD_HOSTS", "").split(",")
        if value.strip()
    )
    if host and host not in (CREW_HOST, VISITOR_HOST)
]
if CREW_HOST == VISITOR_HOST:
    CREW_HOST = ""
if not CREW_HOST:
    CREW_OLD_HOSTS = []
if CREW_HOST and CREW_HOST not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(CREW_HOST)

# Het adres van Backstage, bijvoorbeeld backstage.koz-festival.nl: daar staan
# de schermen van de organisatie, en op het crew-adres bestaan ze dan niet
# meer (festival/backstage.py). Kan alleen samen met CREW_HOST, want inloggen
# gebeurt daar. Leeg = alles op één adres, zoals het was.
BACKSTAGE_HOST = _bare_host(os.environ.get("BACKSTAGE_HOST", ""), "BACKSTAGE_HOST")
if not CREW_HOST or BACKSTAGE_HOST in (CREW_HOST, VISITOR_HOST) or BACKSTAGE_HOST in CREW_OLD_HOSTS:
    BACKSTAGE_HOST = ""
if BACKSTAGE_HOST and BACKSTAGE_HOST not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(BACKSTAGE_HOST)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "uren",
    # Organisatiemodules van de festival-app (taken, besluiten). Zie festival/apps.py.
    "festival",
    # De bezoekersapp en het beheer daarvan. Zie docs/BEZOEKERS.md.
    "bezoekers",
    # Sponsoring en vrijkaarten, met de koppeling naar WeFact. Zie docs/SPONSORING.md.
    "sponsoring",
]
MIDDLEWARE = [
    "uren.middleware.TrustedProxyHeadersMiddleware",
    "uren.middleware.SecurityHeadersMiddleware",
    # Oude adressen van de crew-app sturen door naar CREW_HOST, vóór de
    # controle op ALLOWED_HOSTS en vóór er een sessie wordt gelezen.
    "festival.hosts.CrewHostRedirectMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # Kiest op hostnaam tussen de crew-app en de bezoekersapp. Na de
    # beveiligingskoppen, zodat ook haar eigen antwoorden (de 405) ze krijgen;
    # vóór de verzoekgrens, zodat die de routes van het juiste adres kent.
    "bezoekers.middleware.VisitorHostMiddleware",
    "festival.middleware.RequestSizeMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Houdt de crew-app en Backstage uit elkaar (alleen met BACKSTAGE_HOST).
    "festival.backstage.BackstageMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "uren.middleware.AuditContextMiddleware",
    "uren.middleware.PayoutAccountRequiredMiddleware",
    "uren.middleware.DialogRedirectMiddleware",
    "uren.locking.DomainTransactionMiddleware",
]
ROOT_URLCONF = "feestbouwers.urls"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_redaction": {"()": "feestbouwers.request_logging.RequestLogFilter"}},
    "handlers": {"safe_console": {
        "class": "logging.StreamHandler", "filters": ["request_redaction"],
    }},
    "loggers": {"django": {"handlers": ["safe_console"], "level": "INFO", "propagate": False}},
}
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "uren.context_processors.navigation",
                "festival.context_processors.navigation",
                "festival.backstage.context",
            ],
            # Iconen en datums zijn in elke template nodig; zo hoeft niet
            # iedere template ze zelf te laden.
            "builtins": ["uren.templatetags.iconen", "uren.templatetags.datums"],
        },
    },
]
WSGI_APPLICATION = "feestbouwers.wsgi.application"
ASGI_APPLICATION = "feestbouwers.asgi.application"

if os.environ.get("DATABASE_URL"):
    from urllib.parse import unquote, urlparse

    parsed = urlparse(os.environ["DATABASE_URL"])
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": parsed.path.lstrip("/"),
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname,
            "PORT": parsed.port or 5432,
            "CONN_MAX_AGE": 60,
            # Een hergebruikte verbinding die de database intussen sloot (na een
            # herstart) gaf anders op het eerste verzoek een 500 (W-FB-18).
            "CONN_HEALTH_CHECKS": True,
        }
    }
elif os.environ.get("POSTGRES_HOST"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("POSTGRES_DB", "feestbouwers"),
            "USER": os.environ.get("POSTGRES_USER", "feestbouwers"),
            "PASSWORD": secret_value(
                "POSTGRES_PASSWORD", "POSTGRES_PASSWORD_FILE"
            ),
            "HOST": os.environ["POSTGRES_HOST"],
            "PORT": int(os.environ.get("POSTGRES_PORT", "5432")),
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

# Django's eigen controles, met helpteksten in de je-vorm (uren/password_validation.py).
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "uren.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "uren.password_validation.MinimumLengthValidator",
        # Met een wachtwoord alleen kom je bij contactgegevens van derden;
        # acht tekens is daarvoor te weinig.
        "OPTIONS": {"min_length": int(os.environ.get("PASSWORD_MIN_LENGTH", "12"))},
    },
    {"NAME": "uren.password_validation.CommonPasswordValidator"},
    {"NAME": "uren.password_validation.NumericPasswordValidator"},
]
AUTH_USER_MODEL = "uren.User"
AUTHENTICATION_BACKENDS = ["uren.backends.AccountBackend"]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "start"
LOGOUT_REDIRECT_URL = "login"
LANGUAGE_CODE = "nl"
TIME_ZONE = os.environ.get("TIME_ZONE", "Europe/Amsterdam")
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
# Instelbaar, want niet elke omgeving kan in de broncodemap schrijven. De
# pytest-suite draait tegen een read-only mount van de repo, en whitenoise'
# manifest-storage wil bij het opzetten van een test naar STATIC_ROOT schrijven —
# met de default viel de hele suite om op `[Errno 30] Read-only file system:
# '/src/staticfiles'`. De default blijft ongewijzigd, dus productie en
# `collectstatic` bij het bouwen merken hier niets van.
STATIC_ROOT = Path(os.environ.get("STATIC_ROOT") or BASE_DIR / "staticfiles")
STATICFILES_DIRS = [BASE_DIR / "static"]
SEPA_SCHEMA_DIR = Path(os.environ.get("SEPA_SCHEMA_DIR", str(BASE_DIR / "uren" / "schemas")))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https") if TRUST_PROXY_HEADERS else None
)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = int(os.environ.get("SESSION_COOKIE_AGE", "43200"))
SESSION_EXPIRE_AT_BROWSER_CLOSE = (
    os.environ.get("SESSION_EXPIRE_AT_BROWSER_CLOSE", "0") == "1"
)
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = int(
    os.environ.get("DATA_UPLOAD_MAX_MEMORY_SIZE", str(1024 * 1024))
)
# Op Railway staan https en veilige cookies aan tenzij ze uitdrukkelijk zijn
# uitgezet: een vergeten of weggehaalde variabele mag de app niet stil
# onveilig maken. Lokaal (http) staan ze uit.
_SECURE_DEFAULT = "1" if os.environ.get("RAILWAY_ENVIRONMENT") else "0"
SECURE_SSL_REDIRECT = os.environ.get("SECURE_SSL_REDIRECT", _SECURE_DEFAULT) == "1"
# De containerhealthcheck praat rechtstreeks HTTP met Gunicorn. Zonder deze
# uitzondering zou zij altijd een 301 krijgen en dus nooit de echte
# database- en workercontrole bereiken.
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
SESSION_COOKIE_SECURE = os.environ.get("SECURE_COOKIES", _SECURE_DEFAULT) == "1"
# Met het voorvoegsel __Host- neemt de browser het sessiecookie alleen aan van
# dit adres zelf, over https. Een ander subdomein van koz-festival.nl (de
# publiekssite) kan er dan geen voor de crew-app of Backstage klaarzetten. Kan
# alleen met Secure, dus niet bij ontwikkelen over http.
if SESSION_COOKIE_SECURE:
    SESSION_COOKIE_NAME = "__Host-sessionid"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
# Op Railway een jaar, tenzij uitdrukkelijk anders gezet: ook dit mag niet
# stil wegvallen met een variabele.
SECURE_HSTS_SECONDS = int(
    os.environ.get("SECURE_HSTS_SECONDS", "31536000" if _SECURE_DEFAULT == "1" else "0")
)
SECURE_HSTS_INCLUDE_SUBDOMAINS = SECURE_HSTS_SECONDS > 0
SECURE_HSTS_PRELOAD = SECURE_HSTS_SECONDS > 0
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
# Zonder mailserver is de smtp-backend een belofte die niemand nakomt: elke
# verzending zou blijven hangen op een verbinding naar localhost:587. Bij een
# lege EMAIL_HOST registreert feestbouwers/urls.py de wachtwoordherstel-URL's
# toch al niet; dit trekt de rest van de app daarmee gelijk in plaats van de
# instelling te laten staan alsof er wél mail verstuurd wordt. Een bewust
# gekozen console- of locmem-backend blijft ongemoeid.
if not EMAIL_HOST and EMAIL_BACKEND.endswith("smtp.EmailBackend"):
    EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "1") == "1"
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
# Een trage of onbereikbare mailserver mag een webworker niet tot de
# gunicorn-timeout vasthouden; er zijn er maar zes.
EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT", "10"))
EMAIL_HOST_PASSWORD = secret_value(
    "EMAIL_HOST_PASSWORD",
    "EMAIL_HOST_PASSWORD_FILE",
)
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "uren@localhost")

NFC_MASTER_KEY_FILE = os.environ.get("NFC_MASTER_KEY_FILE", "/run/secrets/nfc_master_key")
NFC_MASTER_KEY = os.environ.get("NFC_MASTER_KEY", "")
AUTO_CLOSE_HOURS = int(os.environ.get("AUTO_CLOSE_HOURS", "16"))
MANUAL_ENTRY_MAX_HOURS = float(os.environ.get("MANUAL_ENTRY_MAX_HOURS", "24"))
# Vanaf hoeveel uur een zelf ingevoerde registratie eerst om bevestiging vraagt
# ("Klopt 20 uur?"). Geen blokkade: na bevestigen gaat hij gewoon naar
# beoordeling.
MANUAL_ENTRY_WARN_HOURS = float(os.environ.get("MANUAL_ENTRY_WARN_HOURS", "12"))
# Een bewezen registratie die langer duurt dan dit keurt niet vanzelf goed maar
# krijgt het aandachtspunt "langer dan een normale dienst".
AUTO_APPROVE_MAX_HOURS = float(os.environ.get("AUTO_APPROVE_MAX_HOURS", "12"))
# Uitzonderingen bij één-tik-klokken (services.manual_clock_approval): wie met
# de grote knop klokt, keurt vanzelf goed, behalve wie duidelijk uit de pas
# loopt met de rest van de crew. Vergeleken wordt alleen met minstens
# PEER_MIN_PEOPLE anderen; daaronder zegt een gemiddelde niets en blijft alles
# staan voor beoordeling. Een uitschieter ligt boven factor × de mediaan én
# boven de mediaan plus de marge, zodat een paar uur extra op een rustige dag
# geen alarm geeft.
RISK_PEER_MIN_PEOPLE = int(os.environ.get("RISK_PEER_MIN_PEOPLE", "5"))
RISK_PEER_DAY_FACTOR = float(os.environ.get("RISK_PEER_DAY_FACTOR", "2"))
RISK_PEER_DAY_MARGIN_HOURS = float(os.environ.get("RISK_PEER_DAY_MARGIN_HOURS", "3"))
RISK_PEER_WEEK_FACTOR = float(os.environ.get("RISK_PEER_WEEK_FACTOR", "2"))
RISK_PEER_WEEK_MARGIN_HOURS = float(os.environ.get("RISK_PEER_WEEK_MARGIN_HOURS", "12"))
# Wie in deze periode een afgewezen registratie had, krijgt geen automatische
# goedkeuring op de knop.
RISK_REJECTED_LOOKBACK_DAYS = int(os.environ.get("RISK_REJECTED_LOOKBACK_DAYS", "30"))
# Een uitklokscan binnen zoveel seconden na het inklokken is een dubbele scan:
# de registratie blijft lopen in plaats van als 0 minuten te eindigen.
DOUBLE_SCAN_SECONDS = int(os.environ.get("DOUBLE_SCAN_SECONDS", "60"))
# Bovengrens voor een geplande dienst; vangt typefouten in het rooster af.
SHIFT_MAX_HOURS = int(os.environ.get("SHIFT_MAX_HOURS", "16"))

# Risicosignalering. Deze drempels bepalen alleen wat een beheerder te zien
# krijgt; er wordt nooit automatisch een registratie op grond hiervan
# aangepast.
RISK_LOOKBACK_DAYS = int(os.environ.get("RISK_LOOKBACK_DAYS", "30"))
# Vanaf hoeveel verschillende accounts op hetzelfde QR-venster van twintig
# seconden dat als aanwijzing voor een doorgestuurde code geldt.
RISK_SHARED_QR_ACCOUNTS = int(os.environ.get("RISK_SHARED_QR_ACCOUNTS", "3"))
# Hoeveel vensters vóór en na een verdacht venster tellen als "drukte"
# (W-FB-09), en vanaf hoeveel accounts in één venster het fysiek niet meer kan.
RISK_SHARED_QR_NEIGHBOUR_WINDOWS = int(os.environ.get("RISK_SHARED_QR_NEIGHBOUR_WINDOWS", "3"))
RISK_SHARED_QR_MAX_PLAUSIBLE = int(os.environ.get("RISK_SHARED_QR_MAX_PLAUSIBLE", "10"))
RISK_MAX_DAILY_HOURS = int(os.environ.get("RISK_MAX_DAILY_HOURS", "16"))
RISK_IDENTICAL_DURATION_COUNT = int(
    os.environ.get("RISK_IDENTICAL_DURATION_COUNT", "4")
)
# Hoe kort vóór een uitbetaalronde een gewijzigd rekeningnummer opvalt.
RISK_PAYOUT_CHANGE_DAYS = int(os.environ.get("RISK_PAYOUT_CHANGE_DAYS", "7"))
# Hoe kort na elkaar twee pasjestaps op verschillende werkplekken
# onmogelijk zijn. Niemand loopt binnen deze tijd van de ene naar de
# andere kant van het terrein.
RISK_BADGE_JUMP_MINUTES = int(os.environ.get("RISK_BADGE_JUMP_MINUTES", "5"))
# Een SUN-URL van een NFC-sticker is niet aan een tijdstip gebonden: wie de
# sticker uitleest zonder de URL te openen, kan hem later of door een ander
# laten gebruiken, tot iemand anders de sticker opnieuw tapt (FB-004). Lag de
# sticker vóór een tap langer stil dan dit, dan kan de URL zo oud zijn; die
# registratie wordt dan niet automatisch goedgekeurd. 0 schakelt dit uit.
NFC_TAP_FRESH_MINUTES = int(os.environ.get("NFC_TAP_FRESH_MINUTES", "120"))
# Twee accounts die binnen zoveel seconden opeenvolgende tellerstanden van één
# sticker gebruiken: dat is sneller dan twee mensen na elkaar kunnen tappen en
# hun telefoon laten openen.
RISK_NFC_RAPID_SECONDS = int(os.environ.get("RISK_NFC_RAPID_SECONDS", "10"))

# Web push. Zonder VAPID-sleutel blijft de functie volledig uit; meldingen zijn
# dan alleen in de app zichtbaar. Maak een sleutel met:
#   python manage.py generate_vapid_key
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "")
VAPID_PRIVATE_KEY_FILE = os.environ.get(
    "VAPID_PRIVATE_KEY_FILE", "/run/secrets/vapid_private_key"
)
# Verplicht door de pushdiensten: een contactadres bij problemen.
# Verplicht voor pushdiensten: een mailto- of https-adres waar ze de afzender
# kunnen bereiken. Zonder eigen waarde het adres van de crew-app.
# Pushmeldingen naar de apps in de App Store en Play Store (uren/push_native.py,
# docs/APPS.md): de JSON van een Firebase-serviceaccount. Een geheim.
FCM_SERVICE_ACCOUNT = os.environ.get("FCM_SERVICE_ACCOUNT", "")
VAPID_CONTACT = os.environ.get("VAPID_CONTACT", "") or (f"https://{CREW_HOST}" if CREW_HOST else "")
PUSH_TTL_SECONDS = int(os.environ.get("PUSH_TTL_SECONDS", "3600"))
# Na hoeveel uur een nog lopende registratie een herinnering krijgt. De
# automatische afsluiting staat op AUTO_CLOSE_HOURS; deze herinnering is
# bedoeld om die te voorkomen. 0 schakelt de herinnering uit.
CLOCK_REMINDER_HOURS = int(os.environ.get("CLOCK_REMINDER_HOURS", "8"))
# Meldingen zijn een hulpmiddel, geen administratie; zonder opruiming groeit
# die tabel oneindig. 0 schakelt het opruimen uit.
NOTIFICATION_RETENTION_DAYS = int(
    os.environ.get("NOTIFICATION_RETENTION_DAYS", "60")
)
MANUAL_ENTRY_FUTURE_TOLERANCE_MINUTES = int(
    os.environ.get("MANUAL_ENTRY_FUTURE_TOLERANCE_MINUTES", "5")
)
PASSKEY_RP_ID = os.environ.get("PASSKEY_RP_ID", "localhost")
PASSKEY_RP_NAME = os.environ.get("PASSKEY_RP_NAME", "FeestBouwers")
PASSKEY_ORIGIN = os.environ.get("PASSKEY_ORIGIN", "http://localhost:8000")
# De adressen waarop een passkey gebruikt mag worden: het crew-adres en, met
# Backstage, ook dat (beheer staat daar). Dat werkt alleen als PASSKEY_RP_ID
# het gedeelde domein is (koz-festival.nl), niet een van de twee adressen.
PASSKEY_ORIGINS = [origin.strip() for origin in PASSKEY_ORIGIN.split(",") if origin.strip()]
if BACKSTAGE_HOST and f"https://{BACKSTAGE_HOST}" not in PASSKEY_ORIGINS:
    PASSKEY_ORIGINS.append(f"https://{BACKSTAGE_HOST}")
PASSKEY_RECENT_SECONDS = int(os.environ.get("PASSKEY_RECENT_SECONDS", "900"))
QR_WINDOW_SECONDS = 20
# Seconds a code stays valid after its window closes, for scans that left the
# phone in time but crossed slow wifi. Must stay well below QR_WINDOW_SECONDS.
QR_GRACE_SECONDS = max(0, min(int(os.environ.get("QR_GRACE_SECONDS", "3")), 10))
PROOF_TTL_SECONDS = 120
WEBAUTHN_CHALLENGE_SECONDS = int(
    os.environ.get("WEBAUTHN_CHALLENGE_SECONDS", "300")
)
ANDROID_APK_PATH = os.environ.get("ANDROID_APK_PATH", "")
ANDROID_APP_PACKAGE = os.environ.get("ANDROID_APP_PACKAGE", "nl.feestbouwers.nfc")
# SHA-256-vingerafdrukken van het ondertekeningscertificaat van de release-APK,
# komma-gescheiden. Zolang deze leeg is kan Android de App Link niet verifiëren
# en blijft de instellink het custom scheme gebruiken, dat door een andere app
# op het toestel kan worden onderschept.
ANDROID_APP_FINGERPRINTS = [
    value.strip().upper()
    for value in os.environ.get("ANDROID_APP_FINGERPRINTS", "").split(",")
    if value.strip()
]
# App Links kennen een verplichte uitrolvolgorde: eerst assetlinks.json
# publiceren, dan een app uitrollen die de intentfilter declareert, en pas
# daarna de server https-links laten sturen. Zou de server meteen omschakelen,
# dan krijgt elk toestel met de oude app een link die het niet kan openen.
# Vandaar twee schakelaars in plaats van één.
ANDROID_APP_LINK_ENABLED = os.environ.get("ANDROID_APP_LINK_ENABLED", "0") == "1"
# De crew-app uit de Play Store en de App Store (apps/crew, docs/APPS.md). Met
# deze waarden mag de app de passkeys en wachtwoorden van dit domein gebruiken.
CREW_APP_ANDROID_PACKAGE = os.environ.get("CREW_APP_ANDROID_PACKAGE", "nl.kozfestival.crew")
CREW_APP_ANDROID_FINGERPRINTS = [
    value.strip().upper()
    for value in os.environ.get("CREW_APP_ANDROID_FINGERPRINTS", "").split(",")
    if value.strip()
]
# Teamcode van Apple en bundel, als "ABCDE12345.nl.kozfestival.crew".
CREW_APP_IOS_IDS = [
    value.strip() for value in os.environ.get("CREW_APP_IOS_IDS", "").split(",") if value.strip()
]

RATE_LIMIT_ENABLED = os.environ.get("RATE_LIMIT_ENABLED", "1") == "1"
RATE_LIMIT_LOGIN_IP = int(os.environ.get("RATE_LIMIT_LOGIN_IP", "300"))
RATE_LIMIT_LOGIN_ACCOUNT = int(
    os.environ.get("RATE_LIMIT_LOGIN_ACCOUNT", "10")
)
# Vangnet tegen raden vanaf veel adressen: alle mislukte pogingen voor één
# account samen. RATE_LIMIT_LOGIN_ACCOUNT telt per account en IP-adres (S-13).
RATE_LIMIT_LOGIN_ACCOUNT_TOTAL = int(
    os.environ.get("RATE_LIMIT_LOGIN_ACCOUNT_TOTAL", "50")
)
RATE_LIMIT_PUBLIC_FORM = int(os.environ.get("RATE_LIMIT_PUBLIC_FORM", "150"))
# Tellingen uit de bezoekersapp, per IP-adres per uur. Ruim: op 4G/5G delen veel
# telefoons één adres. Een telling is één keer per toestel.
RATE_LIMIT_VISITOR_COUNT = int(os.environ.get("RATE_LIMIT_VISITOR_COUNT", "300"))
RATE_LIMIT_VISITOR_USAGE = int(os.environ.get("RATE_LIMIT_VISITOR_USAGE", "20000"))
# Aan- en afmelden voor pushmeldingen; ook bij elke wijziging van favorieten.
RATE_LIMIT_VISITOR_PUSH = int(os.environ.get("RATE_LIMIT_VISITOR_PUSH", "1200"))
# Nieuwe telefoons voor pushmeldingen: per adres per uur, en alle adressen samen.
RATE_LIMIT_VISITOR_PUSH_NEW = int(os.environ.get("RATE_LIMIT_VISITOR_PUSH_NEW", "100"))
RATE_LIMIT_VISITOR_PUSH_NEW_TOTAL = int(os.environ.get("RATE_LIMIT_VISITOR_PUSH_NEW_TOTAL", "3000"))
# Feedback na een dag: één keer per toestel per dag, maar een festivalnetwerk
# deelt adressen.
RATE_LIMIT_VISITOR_FEEDBACK = int(os.environ.get("RATE_LIMIT_VISITOR_FEEDBACK", "300"))
RATE_LIMIT_VISITOR_SURVEY = int(os.environ.get("RATE_LIMIT_VISITOR_SURVEY", "300"))
RATE_LIMIT_VISITOR_LOST = int(os.environ.get("RATE_LIMIT_VISITOR_LOST", "100"))
RATE_LIMIT_PROOF_SCAN = int(os.environ.get("RATE_LIMIT_PROOF_SCAN", "600"))
RATE_LIMIT_PROOF_SCAN_ACCOUNT = int(
    os.environ.get("RATE_LIMIT_PROOF_SCAN_ACCOUNT", "30")
)
RATE_LIMIT_KIOSK_REFRESH = int(
    os.environ.get("RATE_LIMIT_KIOSK_REFRESH", "90")
)
RATE_LIMIT_BADGE_TAP = int(os.environ.get("RATE_LIMIT_BADGE_TAP", "120"))
# Hoe ver vooruit het leesstation een geplande dienst gebruikt om de
# werkplek te bepalen. Mensen komen vroeger dan hun dienst begint.
BADGE_SHIFT_LOOKAHEAD_MINUTES = int(
    os.environ.get("BADGE_SHIFT_LOOKAHEAD_MINUTES", "60")
)
# Een NFC-lezer vuurt bij één kaart vaak twee keer. Binnen dit venster
# telt een tweede tap als dezelfde handeling in plaats van als het
# omgekeerde.
BADGE_TAP_COOLDOWN_SECONDS = int(
    os.environ.get("BADGE_TAP_COOLDOWN_SECONDS", "30")
)
RATE_LIMIT_PASSKEY_API = int(os.environ.get("RATE_LIMIT_PASSKEY_API", "120"))
RATE_LIMIT_EXPORT = int(os.environ.get("RATE_LIMIT_EXPORT", "12"))
# Verzoeken aan de AI-dienst per account per uur: elk verzoek kost geld.
RATE_LIMIT_AI_CALL = int(os.environ.get("RATE_LIMIT_AI_CALL", "20"))
RATE_LIMIT_MEDIA_UPLOAD = int(os.environ.get("RATE_LIMIT_MEDIA_UPLOAD", "120"))
# Festival-app: uploads en schrijfacties per account per vijf minuten.
RATE_LIMIT_FESTIVAL_UPLOAD = int(os.environ.get("RATE_LIMIT_FESTIVAL_UPLOAD", "40"))
RATE_LIMIT_FESTIVAL_WRITE = int(os.environ.get("RATE_LIMIT_FESTIVAL_WRITE", "300"))
# De agendalink: ophalen per IP-adres per uur.
RATE_LIMIT_FESTIVAL_AGENDA = int(os.environ.get("RATE_LIMIT_FESTIVAL_AGENDA", "120"))
RATE_LIMIT_FESTIVAL_SHARED = int(os.environ.get("RATE_LIMIT_FESTIVAL_SHARED", "3000"))

WORKER_HEARTBEAT_MAX_AGE_SECONDS = int(
    os.environ.get("WORKER_HEARTBEAT_MAX_AGE_SECONDS", "180")
)
ALERT_WEBHOOK_URL = os.environ.get("ALERT_WEBHOOK_URL", "")
# Extern ankerpunt van de auditketen (FB-003). De worker legt na elke geslaagde
# controle het ketenhoofd (positie en hash) vast in dit bestand, op een mount
# die alleen de worker ziet. Een volgende controle die een korter of ander
# hoofd vindt, slaat alarm via ALERT_WEBHOOK_URL. Leeg = uit.
AUDIT_CHECKPOINT_PATH = os.environ.get("AUDIT_CHECKPOINT_PATH", "")
AUDIT_VERIFY_INTERVAL_MINUTES = int(os.environ.get("AUDIT_VERIFY_INTERVAL_MINUTES", "60"))
# Optioneel: stuur het ketenhoofd na elke geslaagde controle ook naar een
# externe ontvanger, zodat er een kopie buiten deze host bestaat.
AUDIT_HEAD_WEBHOOK_URL = os.environ.get("AUDIT_HEAD_WEBHOOK_URL", "")
# De niet-superuser-rol waarmee web en worker verbinden. Als deze is gezet,
# geeft `migrate` (dat als eigenaar draait) die rol na afloop precies de
# rechten die de app nodig heeft; zie uren/db_roles.py.
DATABASE_APP_ROLE = os.environ.get("DATABASE_APP_ROLE", "")
# Alleen in de migrate-service: daarmee maakt die de rol aan of zet hij het
# wachtwoord gelijk (uren.db_roles.ensure_app_role).
DATABASE_APP_PASSWORD_FILE = os.environ.get("DATABASE_APP_PASSWORD_FILE", "")
AUDIT_STORE_IP = os.environ.get("AUDIT_STORE_IP", "0") == "1"
AUDIT_STORE_USER_AGENT = (
    os.environ.get("AUDIT_STORE_USER_AGENT", "0") == "1"
)
PRIVACY_CONTACT_NAME = os.environ.get("PRIVACY_CONTACT_NAME", "")
PRIVACY_CONTACT_EMAIL = os.environ.get("PRIVACY_CONTACT_EMAIL", "")
PRIVACY_HOURS_RETENTION_YEARS = int(
    os.environ.get("PRIVACY_HOURS_RETENTION_YEARS", "7")
)
# Contacten, artiestengegevens, notulen, reacties en bijlagen: zoveel jaar na
# de laatste editie waarin ze gebruikt zijn (eigenaar, december 2026).
PRIVACY_ORG_RETENTION_YEARS = int(os.environ.get("PRIVACY_ORG_RETENTION_YEARS", "2"))
PRIVACY_AUDIT_RETENTION_YEARS = int(
    os.environ.get(
        "PRIVACY_AUDIT_RETENTION_YEARS",
        str(PRIVACY_HOURS_RETENTION_YEARS),
    )
)
PRIVACY_RETENTION_INTERVAL_HOURS = int(
    os.environ.get("PRIVACY_RETENTION_INTERVAL_HOURS", "24")
)
CONTENT_SECURITY_POLICY = os.environ.get(
    "CONTENT_SECURITY_POLICY",
    (
        "default-src 'self'; base-uri 'self'; object-src 'none'; "
        "frame-ancestors 'none'; form-action 'self'; "
        "script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; font-src 'self' data:; "
        "connect-src 'self'; manifest-src 'self'; worker-src 'self'"
    ),
)
# Inloggen en afmelden zijn formulieren die doorverwijzen naar het andere adres
# (de overstap, festival/backstage.py). Chrome toetst die doorverwijzing aan
# form-action, dus daar staan met Backstage precies onze twee adressen in.
if BACKSTAGE_HOST:
    CONTENT_SECURITY_POLICY = CONTENT_SECURITY_POLICY.replace(
        "form-action 'self';", f"form-action 'self' https://{CREW_HOST} https://{BACKSTAGE_HOST};"
    )

# De koppeling met WeFact (boekhouding) voor sponsoring: relaties ophalen en
# facturen maken. Zonder sleutel werkt sponsoring gewoon, alleen zonder
# koppeling. De sleutel is geheim en staat alleen in de omgeving. De btw-codes
# zijn die uit WeFact: hoog voor pakketten en maatwerk, laag voor bijgekochte
# tickets. Zie docs/SPONSORING.md.
# De koppeling met Claude (festival/ai.py): riders uitlezen en bedrijfsgegevens
# opzoeken. Zonder sleutel staat dat uit.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-opus-5-5").strip()
WEFACT_API_KEY = os.environ.get("WEFACT_API_KEY", "").strip()
# De sleutel waarmee het verwerken van offertes en facturen op de pc van de
# organisatie een leverancier bij Contacten zet (festival/contact_api.py).
# Zonder sleutel van minstens 32 tekens bestaat dat adres niet.
CONTACTEN_API_KEY = os.environ.get("CONTACTEN_API_KEY", "").strip()
RATE_LIMIT_CONTACT_API = int(os.environ.get("RATE_LIMIT_CONTACT_API", "120"))
# Hoogstens zoveel nieuwe contacten per dag via die sleutel.
RATE_LIMIT_CONTACT_API_NEW = int(os.environ.get("RATE_LIMIT_CONTACT_API_NEW", "60"))
# De uitschrijfdienst voor opnames van vergaderingen (festival/transcribe.py),
# standaard het Europese adres. Zonder sleutel is er geen opnameknop. De
# sleutel is geheim en staat alleen in de omgeving.
ASSEMBLYAI_API_KEY = os.environ.get("ASSEMBLYAI_API_KEY", "").strip()
ASSEMBLYAI_API_URL = os.environ.get("ASSEMBLYAI_API_URL", "https://api.eu.assemblyai.com").strip().rstrip("/")
WEFACT_API_URL = os.environ.get("WEFACT_API_URL", "https://api.mijnwefact.nl/v2/").strip()
WEFACT_TAX_HIGH = os.environ.get("WEFACT_TAX_HIGH", "V21").strip()
WEFACT_TAX_LOW = os.environ.get("WEFACT_TAX_LOW", "V9").strip()


# C12: foto's en video's van de opbouw in een S3-compatibele bucket
# (uren/media_store.py). Leeg: het onderdeel staat uit.
MEDIA_BUCKET = os.environ.get("MEDIA_BUCKET", "")
MEDIA_ENDPOINT = os.environ.get("MEDIA_ENDPOINT", "")
MEDIA_REGION = os.environ.get("MEDIA_REGION", "auto")
MEDIA_ACCESS_KEY_ID = os.environ.get("MEDIA_ACCESS_KEY_ID", "")
MEDIA_SECRET_ACCESS_KEY = secret_value("MEDIA_SECRET_ACCESS_KEY", "MEDIA_SECRET_ACCESS_KEY_FILE")
MEDIA_PATH_STYLE = os.environ.get("MEDIA_PATH_STYLE", "0") == "1"
