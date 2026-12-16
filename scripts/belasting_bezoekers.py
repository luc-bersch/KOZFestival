"""Belastingsproef voor de bezoekersapp: veel telefoons die het pakket ophalen.

Gebruik: python scripts/belasting_bezoekers.py URL [gelijktijdig] [seconden] [host]
Elke 'telefoon' haalt afwisselend de app-pagina en /api/inhoud.json (met
If-None-Match, zoals de echte app). Schrijft verzoeken/seconde en p50/p95.
Elk verzoek opent een nieuwe verbinding (een echte telefoon hergebruikt
de zijne), dus tegen Railway is dit iets zwaarder dan het echt is.
Nooit tegen productie zonder afspraak: dit is bedoeld voor de proef in april.
"""

import http.client
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    base = sys.argv[1].rstrip("/")
    workers = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    seconds = float(sys.argv[3]) if len(sys.argv) > 3 else 20
    host = sys.argv[4] if len(sys.argv) > 4 else None
    stop = time.monotonic() + seconds
    times, errors, lock = [], [], threading.Lock()

    def phone():
        etag = None
        i = 0
        while time.monotonic() < stop:
            path = "/" if i % 4 == 0 else "/api/inhoud.json"
            req = urllib.request.Request(base + path)
            if host:
                req.add_header("Host", host)
            if etag and path != "/":
                req.add_header("If-None-Match", etag)
            t = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    r.read()
                    etag = r.headers.get("ETag") or etag
                    ok = True
            except urllib.error.HTTPError as exc:
                ok = exc.code == 304
                exc.close()
            except (OSError, http.client.HTTPException):
                ok = False
            with lock:
                (times if ok else errors).append(time.monotonic() - t)
            i += 1

    threads = [threading.Thread(target=phone) for _ in range(workers)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if not times:
        sys.exit(f"Geen enkel geslaagd verzoek ({len(errors)} fouten).")
    q = statistics.quantiles(times, n=20) if len(times) > 1 else times * 19
    print(
        f"{len(times) / seconds:.0f} verzoeken/s, p50 {statistics.median(times) * 1000:.0f} ms, "
        f"p95 {q[18] * 1000:.0f} ms, fouten {len(errors)}"
    )


if __name__ == "__main__":
    main()
