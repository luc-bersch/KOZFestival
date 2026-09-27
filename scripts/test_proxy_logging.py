#!/usr/bin/env python3
"""Test de echte SWAG-snippets met synthetische TLS/upstream in eigen Docker.

Gebruik: python scripts/test_proxy_logging.py --work-dir /tmp/opencode/fix20260927-feest
Raakt geen bestaande containers, proxyconfiguratie, certificaten of databases.
"""
import argparse
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener


def run(*args):
    return subprocess.check_output(args, text=True).strip()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--image", default="nginx:alpine")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    work = Path(tempfile.mkdtemp(prefix="proxy-", dir=args.work_dir))
    for directory in ("nginx", "keys", "log/nginx"):
        (work / directory).mkdir(parents=True)
    for source in (root / "deploy/swag").glob("*.conf"):
        shutil.copyfile(source, work / "nginx" / source.name)
    (work / "nginx/proxy.conf").write_text("proxy_set_header Host $host;\n")
    (work / "nginx.conf").write_text("""
events {}
http {
    resolver 127.0.0.11 ipv6=off;
    access_log /config/log/nginx/inherited.log combined;
    error_log /config/log/nginx/inherited-error.log;
    server {
        listen 8000;
        access_log off;
        location / { return 200 'synthetic upstream'; }
        location /failure/ { return 502; }
    }
    include /config/nginx/feestbouwers.subdomain.conf;
}
""")
    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError("openssl ontbreekt")
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", str(work / "keys/cert.key"), "-out", str(work / "keys/cert.crt"),
        "-days", "1", "-subj", "/CN=feestbouwers.example"], check=True, capture_output=True)
    subprocess.run([openssl, "dhparam", "-dsaparam", "-out", str(work / "nginx/dhparams.pem"), "2048"],
        check=True, capture_output=True)
    name = f"fix-feest-{work.name}"
    network = run("docker", "network", "create", "--label", "fix.owner=fix20260927-feest", name)
    container = None
    try:
        container = run("docker", "run", "-d", "--name", name, "--network", name,
            "--network-alias", "feestbouwers", "--label", "fix.owner=fix20260927-feest",
            "--cpus", "2", "--memory", "2g", "--pids-limit", "128",
            "-p", "127.0.0.1::80", "-p", "127.0.0.1::443", "-v", f"{work}:/config",
            "--entrypoint", "nginx", args.image, "-c", "/config/nginx.conf", "-g", "daemon off;")
        ports = json.loads(run("docker", "inspect", "--format", "{{json .NetworkSettings.Ports}}", container))
        context = ssl.create_default_context(cafile=str(work / "keys/cert.crt"))
        context.check_hostname = False  # Eigen testcertificaat; verbinding via loopback.
        opener = build_opener(NoRedirect(), HTTPSHandler(context=context))
        canary = "FBSECRET_PROXY_20260927"

        def request(path, secure=True):
            port = ports["443/tcp" if secure else "80/tcp"][0]["HostPort"]
            url = f"{'https' if secure else 'http'}://127.0.0.1:{port}{path}"
            req = Request(url, headers={"Host": "feestbouwers.example",
                "Referer": f"https://feestbouwers.example/{canary}", "User-Agent": canary})
            try:
                with opener.open(req, timeout=5) as response:
                    response.read()
                    return response.status
            except HTTPError as response:
                response.read()
                return response.code

        for _ in range(100):
            try:
                assert request("/healthz") == 404
                break
            except URLError:
                time.sleep(.05)
        else:
            raise AssertionError("Testproxy niet gestart")
        run("docker", "exec", container, "nginx", "-t", "-c", "/config/nginx.conf")
        paths = [f"/wachtwoord/beheer/{canary}/", f"/uitnodiging/{canary}/",
            f"/kiosk/id/enroll/{canary}/", f"/nfc/instellen/{canary}/",
            f"/bewijs/nfc/?uid={canary}&cmac={canary}", f"/bewijs/qr/?token={canary}",
            f"/passkeys/herstel/{canary}/", f"/unknown/{canary}/?token={canary}"]
        for path in paths:
            assert request(path) == 200
            assert request(path, secure=False) == 301
        assert request(f"/failure/{canary}/") == 502
        statuses = [request(f"/wachtwoord/beheer/{canary}/") for _ in range(90)]
        assert 429 in statuses, statuses
        run("docker", "stop", container)
        logs = "\n".join(path.read_text() for path in (work / "log/nginx").glob("*.log"))
        logs += run("docker", "logs", container)
        assert canary not in logs, logs
        for expected in ("route=password status=200", "route=password status=301",
                         "route=password status=429", "route=unmatched status=502"):
            assert expected in logs, expected
        assert not (work / "log/nginx/inherited.log").read_text(), "Inherited combined access log used"
        print(f"PASS: nginx -t, TLS/HTTP, 8 tokenroutes, 200/301/404/429/502, geen tokenlek. Bewijs: {work}")
    finally:
        if container:
            run("docker", "rm", "-f", container)
        run("docker", "network", "rm", network)


if __name__ == "__main__":
    main()
