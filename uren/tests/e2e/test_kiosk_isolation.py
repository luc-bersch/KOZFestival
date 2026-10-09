import time

import pytest
from playwright.sync_api import sync_playwright, expect

from uren.models import Kiosk, Location
from uren.security import hash_token


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_new_badge_invalidates_previous_choice_and_callback(live_server):
    place = Location.objects.create(name="Ingang")
    kiosk = Kiosk.objects.create(name="Isolation", location=place, reads_badges=True,
                                 credential_hash=hash_token("isolated-reader"))
    chosen = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.add_init_script(f"""
            localStorage.setItem('feestbouwers-kiosk-{kiosk.pk}', 'isolated-reader');
            window.NDEFReader = class extends EventTarget {{
                constructor() {{ super(); window.testReader = this; }}
                async scan() {{}}
            }};
            window.tap = name => {{
                const event = new Event('reading');
                Object.defineProperty(event, 'message', {{value: {{records: [{{
                    recordType: 'url', data: new TextEncoder().encode(
                        'https://feestbouwers.example/bewijs/pasje/?uid='+name+'&ctr=000001&cmac=00')
                }}]}}}});
                window.testReader.dispatchEvent(event);
            }};
        """)

        def tap_response(route):
            person = route.request.post_data_json["uid"]
            route.fulfill(json={"ok": True, "needs_location": True, "name": person,
                "proof": f"proof-{person}", "locations": [{"id": place.pk, "name": "Bar"}]})

        def choice_response(route):
            chosen.append(route.request.post_data_json)
            route.fulfill(json={"ok": True, "action": "in", "name": "B", "location": "Bar", "time": "08:00"})

        page.route(f"**/api/kiosk/{kiosk.pk}/pasje/", tap_response)
        page.route(f"**/api/kiosk/{kiosk.pk}/pasje/werkplek/", choice_response)
        page.goto(f"{live_server.url}/kiosk/{kiosk.pk}/")
        page.locator("[data-badge-start]").click()
        page.evaluate("tap('A')")
        expect(page.locator("[data-badge-title]")).to_have_text("Hallo A")
        page.evaluate("window.oldButton = document.querySelector('[data-badge-choice-buttons] button')")
        page.evaluate("tap('B')")
        expect(page.locator("[data-badge-title]")).to_have_text("Hallo B")
        expect(page.locator("[data-badge-choice-buttons] button")).to_have_count(1)
        page.evaluate("oldButton.click()")
        page.locator("[data-badge-choice-buttons] button").click()
        expect(page.locator("[data-badge-title]")).to_have_text("Ingeklokt, B")
        assert chosen == [{"proof": "proof-B", "location": place.pk}]
        browser.close()


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_next_person_never_sees_previous_credit_rows(live_server):
    kiosk = Kiosk.objects.create(name="Privacy", location=Location.objects.create(name="Poort"),
                                reads_badges=True, credential_hash=hash_token("test-reader"))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.add_init_script("""
            window.NDEFReader = class extends EventTarget {
              constructor() { super(); window.reader = this; }
              async scan() {}
            };
        """ + f"localStorage.setItem('feestbouwers-kiosk-{kiosk.pk}', 'test-reader');")
        number = 0
        def response(route):
            nonlocal number
            number += 1
            route.fulfill(json={"ok": True, "action": "out", "name": str(number),
                "duration": "2 u", "period_total": "2 u", "location": "Poort", "time": "12:00",
                "credits": [{"name": f"Persoon{number}", "balance": f"{number} munten"}]})
        page.route(f"**/api/kiosk/{kiosk.pk}/pasje/", response)
        page.goto(f"{live_server.url}/kiosk/{kiosk.pk}/")
        page.locator("[data-badge-start]").click()
        for expected in (1, 2):
            page.evaluate("""() => {
                const event = new Event('reading');
                Object.defineProperty(event, 'message', {value: {records: [{recordType:'url', data:new TextEncoder().encode('https://example.org/?uid=abc&ctr=000001&cmac=00')}]}});
                reader.dispatchEvent(event);
            }""")
            expect(page.locator("[data-badge-credits]")).to_have_text(f"Persoon{expected}: {expected} munten")
            expect(page.locator("[data-badge-credits] li")).to_have_count(1)
        assert "Persoon1" not in page.locator("[data-badge-panel]").inner_text()
        browser.close()


@pytest.fixture
def reviewed_reader(live_server):
    place = Location.objects.create(name="Review ingang")
    kiosk = Kiosk.objects.create(name="Review reader", location=place, reads_badges=True,
                                credential_hash=hash_token("review-reader"))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.add_init_script(f"""
            localStorage.setItem('feestbouwers-kiosk-{kiosk.pk}', 'review-reader');
            window.NDEFReader = class extends EventTarget {{
                constructor() {{ super(); window.reader = this; }}
                async scan() {{}}
            }};
            window.tap = value => {{
                const event = new Event('reading');
                const records = value === 'unknown' ? [{{recordType:'text', data:new Uint8Array([1])}}]
                    : value === 'malformed' ? [] : [{{recordType:'url', data:new TextEncoder().encode(
                        'https://example.org/?uid='+value+'&ctr=000001&cmac=00')}}];
                Object.defineProperty(event, 'message', {{value: {{records}}}});
                reader.dispatchEvent(event);
            }};
            window.fetchCalls = [];
            window.processedResponses = [];
            const realFetch = window.fetch.bind(window);
            window.fetch = async (url, options) => {{
                if (String(url).includes('/pasje/')) fetchCalls.push(String(url));
                const response = await realFetch(url, options);
                if (String(url).includes('/pasje/')) {{
                    const realJson = response.json.bind(response);
                    response.json = async () => {{
                        const data = await realJson();
                        // The timer fires after kiosk.js has handled this result.
                        setTimeout(() => processedResponses.push(data.name || 'error'), 0);
                        return data;
                    }};
                }}
                return response;
            }};
        """)
        page.goto(f"{live_server.url}/kiosk/{kiosk.pk}/")
        page.locator("[data-badge-start]").click()
        yield page, kiosk, place
        browser.close()


def review_payload(kind, place):
    if kind == "choice":
        return {"ok": True, "needs_location": True, "name": "Alice",
                "proof": "alice-proof", "locations": [{"id": place.pk, "name": "Alice-werkplek"}]}
    return {"ok": True, "action": "out", "name": "Alice", "duration": "8 u",
            "period_total": "80 u", "credits": [{"name": "Alice-saldo", "balance": "500 euro"}]}


def wait_until(page, expression, timeout=5.0):
    """Poll vanuit Python in plaats van met `page.wait_for_function`.

    Een string-predicaat in `wait_for_function` wordt bij pollen met
    `new Function` geëvalueerd, en de CSP (`script-src 'self'`) blokkeert dat.
    Of de test dan slaagt hing af van de timing: was de waarde er bij de eerste
    controle al, dan was er geen polling nodig (FB-009). `page.evaluate` loopt
    via het DevTools-protocol en valt niet onder de CSP.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if page.evaluate(expression):
            return
        page.wait_for_timeout(25)
    raise AssertionError(f"{expression} werd niet waar binnen {timeout} s")


def assert_no_previous_person(page):
    text = page.locator("[data-badge-panel]").text_content()
    assert "Alice" not in text
    assert "500 euro" not in text
    assert "80 u" not in text
    expect(page.locator("[data-badge-choice-buttons] button")).to_have_count(0)
    expect(page.locator("[data-badge-credits] li")).to_have_count(0)


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["choice", "credits"])
@pytest.mark.parametrize("presentation", ["busy_card", "reading_error", "unknown"])
def test_presentation_during_fetch_suppresses_the_previous_response(reviewed_reader, kind, presentation):
    page, kiosk, place = reviewed_reader
    pending = []
    page.route(f"**/api/kiosk/{kiosk.pk}/pasje/", lambda route: pending.append(route))
    with page.expect_request(f"**/api/kiosk/{kiosk.pk}/pasje/"):
        page.evaluate("tap('Alice')")
    # Process the paused route callback without allowing A's request to finish.
    expect(page.locator("[data-badge-panel]")).to_be_hidden()
    assert len(pending) == 1
    if presentation == "reading_error":
        page.evaluate("reader.dispatchEvent(new Event('readingerror'))")
    else:
        page.evaluate("tap('unknown')" if presentation == "unknown" else "tap('Bob')")
    assert_no_previous_person(page)
    pending[0].fulfill(json=review_payload(kind, place))
    wait_until(page, "processedResponses.includes('Alice')")
    assert_no_previous_person(page)
    # B was not queued as an unnoticed clock action while A was still running.
    assert page.evaluate("fetchCalls.filter(url => url.endsWith('/pasje/')).length") == 1


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["choice", "credits"])
@pytest.mark.parametrize("presentation", ["reading_error", "unknown", "malformed"])
def test_unreadable_presentation_wipes_content_and_invalidates_old_callbacks(reviewed_reader, kind, presentation):
    page, kiosk, place = reviewed_reader
    page.route(f"**/api/kiosk/{kiosk.pk}/pasje/", lambda route: route.fulfill(json=review_payload(kind, place)))
    page.route(f"**/api/kiosk/{kiosk.pk}/pasje/werkplek/", lambda route: route.fulfill(json={"ok": False, "error": "Old callback"}))
    page.evaluate("tap('Alice')")
    wait_until(page, "processedResponses.includes('Alice')")
    assert "Alice" in page.locator("[data-badge-panel]").text_content()
    page.evaluate("window.oldChoice = document.querySelector('[data-badge-choice-buttons] button')")
    if presentation == "reading_error":
        page.evaluate("reader.dispatchEvent(new Event('readingerror'))")
    else:
        page.evaluate("value => tap(value)", presentation)
    assert_no_previous_person(page)
    page.evaluate("if (oldChoice) oldChoice.click()")
    assert page.evaluate("fetchCalls.filter(url => url.endsWith('/werkplek/')).length") == 0


@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_a_slow_kiosk_hides_a_code_that_cannot_be_scanned_in_time(live_server):
    """W-FB-06: op trage wifi stond een (bijna) verlopen code in beeld.

    Met 1,5 s rondreistijd verdwijnt de code zodra er minder dan die tijd over
    is; een scan die dan vertrekt, haalt de deadline toch niet.
    """
    kiosk = Kiosk.objects.create(name="Traag", location=Location.objects.create(name="Poort"),
                                 credential_hash=hash_token("slow-reader"))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.add_init_script(f"localStorage.setItem('feestbouwers-kiosk-{kiosk.pk}', 'slow-reader');")

        def slow(route):
            time.sleep(1.5)
            route.continue_()

        page.route(f"**/api/kiosk/{kiosk.pk}/qr/", slow)
        page.goto(f"{live_server.url}/kiosk/{kiosk.pk}/")
        expect(page.locator(".qr-stage img")).to_be_visible(timeout=10000)
        # Wacht tot het einde van het venster: de code moet verdwijnen terwijl
        # de teller nog op 1 of meer staat.
        page.wait_for_function(
            """() => {
              const img = document.querySelector('.qr-stage img');
              const left = Number(document.querySelector('[data-countdown]').textContent);
              return img.hidden && left >= 1;
            }""",
            timeout=30000,
        )
        browser.close()
