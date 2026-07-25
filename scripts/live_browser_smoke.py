#!/usr/bin/env python3
"""Read-only browser smoke test for the public production surface."""

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--artifacts", default="/tmp/feestbouwers-live-smoke")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    artifacts = Path(args.artifacts)
    artifacts.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for name, viewport in (
            ("mobile", {"width": 390, "height": 844}),
            ("desktop", {"width": 1440, "height": 1000}),
        ):
            page = browser.new_page(viewport=viewport)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on(
                "console",
                lambda message: (
                    errors.append(message.text)
                    if message.type == "error"
                    else None
                ),
            )
            response = page.goto(f"{base}/inloggen/", wait_until="networkidle")
            assert response and response.ok
            assert response.headers["x-frame-options"] == "DENY"
            assert "default-src 'self'" in response.headers[
                "content-security-policy"
            ]
            page.get_by_label("Gebruikersnaam").wait_for()
            page.get_by_label("Wachtwoord").wait_for()
            assert page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth + 1"
            )

            manifest = page.evaluate(
                "async url => await (await fetch(url)).json()",
                f"{base}/manifest.webmanifest",
            )
            assert manifest["display"] == "standalone"
            assert manifest["scope"] == "/"
            worker_state = page.evaluate(
                "async () => (await navigator.serviceWorker.ready).active.state"
            )
            assert worker_state == "activated"

            page.goto(f"{base}/privacy/", wait_until="networkidle")
            page.get_by_role(
                "heading",
                name="Zo gaan we met je gegevens om.",
            ).wait_for()
            assert page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth + 1"
            )
            page.screenshot(
                path=artifacts / f"privacy-{name}.png",
                full_page=True,
            )
            assert not errors, errors
            page.close()
        browser.close()
    print("Live browsersmoke geslaagd: HTTPS, CSP, Nederlands, PWA en responsive UI.")


if __name__ == "__main__":
    main()
