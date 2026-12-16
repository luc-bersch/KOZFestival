"""Belastingsproef zoals echte bezoekers: eerste bezoek plus gebruik.

Gebruik: python scripts/belasting_bezoekers_echt.py URL [gelijktijdig] [seconden]

Elke 'telefoon' doet eerst wat een nieuwe bezoeker doet: de pagina, alles uit
de service worker (stijlen, scripts, lettertypes, iconen), het pakket, de
plattegrond en foto's, de meldingen en acht ingesproken zinnen van de
speurtocht. Daarna
gebruikt hij de app zonder pauze: meestal het pakket verversen (met ETag),
soms de meldingen, soms een zin van de speurtocht. Zonder pauze is dit veel
zwaarder dan echte mensen; het meet wat de server aankan.

Schrijft per soort verzoek het aantal, p50/p95 en fouten, en het totaal in
geslaagde verzoeken en megabytes per seconde over de echte duur. De bytes
zijn onverpakt (geen gzip): een bovengrens voor het dataverkeer. Alleen lezen: er wordt niets opgeslagen.
Nooit tegen productie zonder afspraak.
"""

import http.client
import json
import random
import re
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict


def fetch(url, etag=None):
    req = urllib.request.Request(url, headers={"Accept-Encoding": "identity"})
    if etag:
        req.add_header("If-None-Match", etag)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read()
            return True, len(body), r.headers.get("ETag"), body
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code == 304, 0, etag, b""
    except (OSError, http.client.HTTPException):
        return False, 0, None, b""


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    base = sys.argv[1].rstrip("/")
    workers = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    seconds = float(sys.argv[3]) if len(sys.argv) > 3 else 30

    # Wat een nieuwe bezoeker ophaalt: de lijst uit de service worker.
    ok, _n, _e, sw = fetch(base + "/sw.js")
    assets = sorted(set(re.findall(r'"(/(?:static|manifest)[^"]*[^/"])"', sw.decode())))
    if not ok or not assets:
        sys.exit("De service worker (/sw.js) is niet op te halen.")
    ok, _n, _e, pack = fetch(base + "/api/inhoud.json")
    if not ok or not pack:
        sys.exit("Het pakket (/api/inhoud.json) is niet op te halen.")
    data = json.loads(pack)
    images = sorted(set(re.findall(r'"(/media/[^"]+\.jpg)"', pack.decode())))
    voice = sorted(set((data.get("hunt") or {}).get("voice", {}).values()))
    voice = [v if v.startswith("/") else "/static/bezoekers/stem/" + v for v in voice]
    print(
        f"Eerste bezoek: {len(assets)} bestanden, {len(images)} afbeeldingen, "
        f"pakket {len(pack) // 1024} kB, {len(voice)} zinnen speurtocht."
    )

    started_at = time.monotonic()
    stop = started_at + seconds
    stats = defaultdict(list)
    errors = defaultdict(int)
    sizes = [0]
    lock = threading.Lock()

    def record(kind, started, ok, size):
        with lock:
            if ok:
                stats[kind].append(time.monotonic() - started)
                sizes[0] += size
            else:
                errors[kind] += 1

    def phone():
        try:
            use_app()
        except Exception:  # noqa: BLE001 - telt als fout, de proef gaat door
            with lock:
                errors["telefoon gestopt"] += 1

    def use_app():
        first = (
            [("pagina", "/")]
            + [("bestand", a) for a in assets]
            + [("afbeelding", i) for i in images]
            + [("meldingen", "/api/meldingen.json")]
            + [("speurtocht", v) for v in random.sample(voice, min(8, len(voice)))]
        )
        etag = None
        for kind, path in first:
            if time.monotonic() >= stop:
                return
            t = time.monotonic()
            ok, size, _e, _b = fetch(base + path)
            record(kind, t, ok, size)
        t = time.monotonic()
        ok, size, etag, _b = fetch(base + "/api/inhoud.json")
        record("pakket", t, ok, size)
        while time.monotonic() < stop:
            roll = random.random()  # noqa: S311 - geen beveiliging, alleen een mix
            t = time.monotonic()
            if roll < 0.7:
                ok, size, etag, _b = fetch(base + "/api/inhoud.json", etag)
                record("pakket", t, ok, size)
            elif roll < 0.9 or not voice:
                ok, size, _e, _b = fetch(base + "/api/meldingen.json")
                record("meldingen", t, ok, size)
            else:
                ok, size, _e, _b = fetch(base + random.choice(voice))  # noqa: S311
                record("speurtocht", t, ok, size)

    threads = [threading.Thread(target=phone) for _ in range(workers)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    elapsed = time.monotonic() - started_at
    total = sum(len(v) for v in stats.values())
    for kind in sorted(set(stats) | set(errors)):
        values = stats.get(kind, [])
        if values:
            q = statistics.quantiles(values, n=20) if len(values) > 1 else values * 19
            line = f"p50 {statistics.median(values) * 1000:.0f} ms, p95 {q[18] * 1000:.0f} ms"
        else:
            line = "-"
        print(f"  {kind:<11} {len(values):>6}  {line}, fouten {errors.get(kind, 0)}")
    print(
        f"Totaal over {elapsed:.0f} s: {total / elapsed:.0f} geslaagde verzoeken/s, "
        f"{sizes[0] / elapsed / 1e6:.1f} MB/s onverpakt, fouten {sum(errors.values())}"
    )


if __name__ == "__main__":
    main()
