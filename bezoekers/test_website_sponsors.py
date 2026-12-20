"""De sponsoren voor koz-festival.nl (``/api/sponsoren.json``).

Eén bron: de deals van Sponsoring. Een toegezegde deal met een logo staat
vanzelf op de website, in de categorie van het pakket.
"""

import json
from urllib.parse import urlparse

import pytest
from django.urls import reverse

from bezoekers.conftest import image_upload
from bezoekers.models import PublicApp
from sponsoring import services
from sponsoring.conftest import make_deal
from sponsoring.models import Deal, DealLine, Package, Relation

pytestmark = pytest.mark.django_db
URL = "/api/sponsoren.json"


def package(edition, number, name, price, web_tier):
    return Package.objects.create(edition=edition, number=number, name=name, price=price, web_tier=web_tier)


def sponsor(name, **fields):
    return Relation.objects.create(name=name, logo_hash="abc", **fields)


def tiers(visitor):
    response = visitor.get(URL)
    assert response.status_code == 200
    return {tier["key"]: [item["name"] for item in tier["sponsors"]] for tier in json.loads(response.content)["tiers"]}


def test_a_confirmed_deal_with_a_logo_is_on_the_website(visitor, edition, settings):
    gold = package(edition, 3, "Goud", 700, "goud")
    bronze = package(edition, 1, "Brons", 300, "brons")
    bart = sponsor("Bakker Bart", website="https://bakker.example", email="bart@example.org", debtor_code="DB1")
    make_deal(edition, bart, gold, status=Deal.Status.AGREED)
    make_deal(edition, sponsor("Brons BV", website="javascript:alert(1)"), bronze, status=Deal.Status.PAID)
    proposed = make_deal(edition, sponsor("Nog niet rond"), gold)
    make_deal(edition, sponsor("Afgevallen"), gold, status=Deal.Status.LOST)
    make_deal(edition, Relation.objects.create(name="Zonder logo"), gold, status=Deal.Status.AGREED)

    response = visitor.get(URL)
    data = json.loads(response.content)
    assert set(data) == {"edition", "tiers"}
    # De koppen van de website, in die volgorde, ook als er niemand staat.
    assert [(tier["key"], tier["title"]) for tier in data["tiers"]] == [
        ("stage", "Stagepartners"), ("hoofd", "Hoofdsponsoren"),
        ("goud", "Goud"), ("zilver", "Zilver"), ("brons", "Brons"),
    ]
    assert tiers(visitor) == {"stage": [], "hoofd": [], "goud": ["Bakker Bart"], "zilver": [], "brons": ["Brons BV"]}
    item = data["tiers"][2]["sponsors"][0]
    assert set(item) == {"name", "url", "logo", "label"}
    assert item["label"] == ""
    assert item["url"] == "https://bakker.example"
    # Het eigen adres, wat het verzoek ook als Host meestuurt.
    assert item["logo"] == f"https://{settings.VISITOR_HOST}/media/partner/{bart.pk}-abc.jpg"
    assert data["tiers"][4]["sponsors"][0]["url"] is None
    # Niets over de deal: geen e-mail, bedrag of debiteur.
    body = response.content.decode()
    assert "bart@example.org" not in body and "DB1" not in body
    assert "max-age" in response["Cache-Control"]

    # Toegezegd: erbij. Afgevallen: weg.
    Deal.objects.filter(pk=proposed.pk).update(status=Deal.Status.AGREED)
    Deal.objects.filter(relation=bart).update(status=Deal.Status.LOST)
    assert tiers(visitor)["goud"] == ["Nog niet rond"]


def test_only_the_logo_may_be_shown_on_another_site(visitor, edition, settings):
    """De website staat op een ander adres: zonder dit toont de browser geen logo."""
    bart = sponsor("Bakker Bart")
    make_deal(edition, bart, package(edition, 3, "Goud", 700, "goud"), status=Deal.Status.AGREED)
    from bezoekers.images import read_image
    from sponsoring.models import RelationLogo

    RelationLogo.objects.create(relation=bart, data=read_image(image_upload(), 600)[0])
    logo = visitor.get(f"/media/partner/{bart.pk}-abc.jpg")
    assert logo.status_code == 200 and logo["Content-Type"] == "image/jpeg"
    assert logo["Cross-Origin-Resource-Policy"] == "cross-origin"
    # Een logo dat er niet is, opent niets.
    assert visitor.get(f"/media/partner/{bart.pk}-fout.jpg")["Cross-Origin-Resource-Policy"] == "same-origin"
    # De rest van de app blijft dicht.
    assert visitor.get(URL)["Cross-Origin-Resource-Policy"] == "same-origin"
    assert visitor.get("/")["Cross-Origin-Resource-Policy"] == "same-origin"


def test_a_stage_partner_and_the_text_under_a_logo(visitor, edition):
    """Stagepartner gaat boven Hoofdsponsor, ook bij een groot bedrag; de
    tekst onder het logo is die van de categorie of de eigen tekst."""
    stage = package(edition, 1, "Stage", 6000, "stage")
    big = package(edition, 2, "Munten", 2500, "goud")
    bank = sponsor("De Bank")
    deal = make_deal(edition, bank, stage, status=Deal.Status.AGREED)
    make_deal(edition, sponsor("Groot BV"), big, status=Deal.Status.AGREED)
    make_deal(edition, sponsor("Tent BV"), stage, status=Deal.Status.AGREED)
    assert services.web_tier(deal) == "stage"

    def labels():
        data = json.loads(visitor.get(URL).content)
        return {s["name"]: (t["key"], s["label"]) for t in data["tiers"] for s in t["sponsors"]}

    assert labels() == {
        "De Bank": ("stage", "Stagepartner"), "Tent BV": ("stage", "Stagepartner"), "Groot BV": ("hoofd", "Hoofdsponsor"),
    }
    Deal.objects.filter(pk=deal.pk).update(web_label=" Mainstage-partner ")
    assert labels()["De Bank"] == ("stage", "Mainstage-partner")


def test_the_deal_screen_sets_the_text_under_the_logo(client, organiser, edition):
    client.force_login(organiser)
    deal = make_deal(edition, sponsor("De Bank"), package(edition, 1, "Stage", 6000, "stage"))
    url = reverse("sponsoring_deal", args=[deal.pk])
    assert 'name="web_label"' in client.get(url).content.decode()
    assert client.post(url, {"web_label": "x" * 41}).status_code == 200
    assert Deal.objects.get(pk=deal.pk).web_label == ""
    assert client.post(url, {"web_label": " Mainstage-partner "}).status_code == 302
    assert Deal.objects.get(pk=deal.pk).web_label == "Mainstage-partner"


def test_the_rest_of_the_logos_land_under_the_name_in_the_app(visitor, edition):
    import importlib

    from django.apps import apps

    migration = importlib.import_module("sponsoring.migrations.0014_logos_2027_vervolg")
    first = importlib.import_module("sponsoring.migrations.0012_logos_2027")
    assert set(migration.LOGOS.values()) <= set(first.LOGOS.values())
    for file in migration.LOGOS.values():
        assert (migration.FOLDER / f"{file}.jpg").is_file(), file
    gold = package(edition, 3, "Goud", 700, "goud")
    rob = Relation.objects.create(name="Robs menswear")
    make_deal(edition, rob, gold, status=Deal.Status.AGREED)
    Relation.objects.create(name="Wilco")  # geen deal dit jaar
    # Een dubbele relatie heeft het logo van Jetstone al: niet nog een keer.
    twin = Relation.objects.create(name="Jetstone")
    make_deal(edition, twin, gold, status=Deal.Status.AGREED)
    first.load(apps, None)
    jetstone = Relation.objects.create(name="Jetstone Verkoop B.V.")
    make_deal(edition, jetstone, gold, status=Deal.Status.AGREED)
    migration.load(apps, None)
    migration.load(apps, None)
    assert Relation.objects.get(pk=jetstone.pk).logo_hash == ""
    assert len(Relation.objects.get(pk=rob.pk).logo_hash) == 16
    assert Relation.objects.get(name="Wilco").logo_hash == ""
    assert tiers(visitor)["goud"] == ["Jetstone", "Robs menswear"]


def test_within_a_category_the_order_is_by_name_not_by_amount(visitor, edition):
    make_deal(edition, sponsor("Zeta"), package(edition, 4, "Goud groot", 2000, "goud"), status=Deal.Status.AGREED)
    make_deal(edition, sponsor("alfa"), package(edition, 3, "Goud", 700, "goud"), status=Deal.Status.AGREED)
    assert tiers(visitor)["goud"] == ["alfa", "Zeta"]


def test_without_an_edition_the_feed_is_empty(visitor):
    from festival.models import Edition

    Edition.objects.update(is_current=False)
    assert all(not names for names in tiers(visitor).values())
    assert visitor.get("/media/partner/1-abc.jpg").status_code == 404


def test_the_category_follows_the_package_the_amount_and_the_deal(visitor, edition):
    silver = package(edition, 2, "Zilver", 475, "zilver")
    shirt = package(edition, 6, "Crewshirt voorkant", 650, "goud")
    none = package(edition, 30, "Alleen vrijkaarten", 100, "nee")
    both = make_deal(edition, sponsor("Twee pakketten"), silver, status=Deal.Status.AGREED)
    DealLine.objects.create(deal=both, package=shirt, description="Crewshirt", unit_price=650)
    assert services.web_tier(both) == "goud"
    # Vanaf 2.500 euro (zonder tickets) is het een hoofdsponsor.
    big = make_deal(edition, sponsor("Groot"), silver, status=Deal.Status.AGREED)
    DealLine.objects.create(deal=big, kind=DealLine.Kind.CUSTOM, description="Maatwerk", unit_price=2025)
    almost = make_deal(edition, sponsor("Bijna"), silver, status=Deal.Status.AGREED)
    DealLine.objects.create(deal=almost, kind=DealLine.Kind.CUSTOM, description="Maatwerk", unit_price="2024.99")
    tickets = make_deal(edition, sponsor("Veel tickets"), silver, status=Deal.Status.AGREED)
    DealLine.objects.create(deal=tickets, kind=DealLine.Kind.TICKETS, description="Tickets", unit_price=32, quantity=100)
    make_deal(edition, sponsor("Nergens"), none, status=Deal.Status.AGREED)
    assert tiers(visitor) == {
        "stage": [], "hoofd": ["Groot"], "goud": ["Twee pakketten"], "zilver": ["Bijna", "Veel tickets"], "brons": [],
    }
    # Per deal afwijken kan beide kanten op.
    Deal.objects.filter(pk=big.pk).update(web_tier="nee")
    Deal.objects.filter(relation__name="Nergens").update(web_tier="brons")
    assert tiers(visitor) == {
        "stage": [], "hoofd": [], "goud": ["Twee pakketten"], "zilver": ["Bijna", "Veel tickets"], "brons": ["Nergens"],
    }


def test_the_website_does_not_need_the_visitor_app(visitor, client, organiser, edition):
    bart = Relation.objects.create(name="Bart")
    deal = make_deal(edition, bart, package(edition, 3, "Goud", 700, "goud"), status=Deal.Status.AGREED)
    client.post(
        reverse("sponsoring_relation_edit", args=[bart.pk]),
        {"name": "Bart", "picture": image_upload("logo.png", size=(300, 100))},
    )
    PublicApp.objects.filter(edition=edition).update(is_open=False)
    logo = json.loads(visitor.get(URL).content)["tiers"][2]["sponsors"][0]["logo"]
    assert visitor.get(logo).status_code == 200
    # Een logo van wie niet (meer) op de website staat, bestaat buiten niet.
    Deal.objects.filter(pk=deal.pk).update(status=Deal.Status.PROPOSED)
    assert visitor.get(logo).status_code == 404
    assert tiers(visitor)["goud"] == []


def test_the_feed_only_reads(visitor):
    assert visitor.post(URL, {}).status_code in (403, 405)


def test_the_screens_show_and_set_the_place_on_the_website(client, organiser, edition):
    gold = package(edition, 3, "Goud", 700, "goud")
    relation = Relation.objects.create(name="Bart")
    deal = make_deal(edition, relation, gold)
    url = reverse("sponsoring_deal", args=[deal.pk])
    html = client.get(url).content.decode()
    assert "Na toezegging op de website: Goud" in html and 'name="web_tier"' in html
    Deal.objects.filter(pk=deal.pk).update(status=Deal.Status.AGREED)
    assert "Upload het logo voor de website" in client.get(url).content.decode()
    Relation.objects.filter(pk=relation.pk).update(logo_hash="abc")
    assert "Op de website: Goud" in client.get(url).content.decode()
    assert "website: Goud" in client.get(reverse("sponsoring_packages")).content.decode()

    # Per deal afwijken, en weer terug naar wat de pakketten zeggen.
    client.post(url, {"web_tier": "brons"})
    deal.refresh_from_db()
    assert deal.web_tier == "brons" and "Op de website: Brons" in client.get(url).content.decode()
    client.post(url, {"web_tier": ""})
    deal.refresh_from_db()
    assert deal.web_tier == "" and services.web_tier(deal) == "goud"

    # Het pakket: kiezen, en een formulier zonder het veld wordt "niet".
    edit_url = reverse("sponsoring_package_edit", args=[gold.pk])
    assert 'name="web_tier"' in client.get(edit_url).content.decode()
    fields = {"number": 3, "name": "Goud", "price": "700", "free_tickets": 0}
    client.post(edit_url, {**fields, "web_tier": "zilver"})
    gold.refresh_from_db()
    assert gold.web_tier == "zilver"
    client.post(edit_url, fields)
    gold.refresh_from_db()
    assert gold.web_tier == "nee"


def test_the_existing_packages_get_a_place_as_in_the_brochure(edition):
    import importlib

    from django.apps import apps

    rows = [("Sponsorpakket Brons", 300, "brons"), ("Zilver", 475, "zilver"), ("Goud", 700, "goud"),
            ("Crewshirt mouw", 400, "goud"), ("Munten", 2500, "hoofd")]
    Package.objects.filter(edition=edition).delete()
    for number, (name, price, _tier) in enumerate(rows, start=1):
        Package.objects.create(edition=edition, number=number, name=name, price=price)
    importlib.import_module("sponsoring.migrations.0011_plek_op_de_website").propose(apps, None)
    assert [p.web_tier for p in Package.objects.filter(edition=edition).order_by("number")] == [r[2] for r in rows]


def test_the_logos_of_2027_land_on_the_right_relation_once(visitor, edition):
    import importlib

    from django.apps import apps

    from sponsoring.models import RelationLogo

    migration = importlib.import_module("sponsoring.migrations.0012_logos_2027")
    # Elk bestand bestaat en is een JPEG zoals een upload die oplevert.
    for file in migration.LOGOS.values():
        assert (migration.FOLDER / f"{file}.jpg").read_bytes()[:3] == b"\xff\xd8\xff", file
    gold = package(edition, 3, "Goud", 700, "goud")
    rob = Relation.objects.create(name="Bij Rob Menswear")
    deal = make_deal(edition, rob, gold, status=Deal.Status.AGREED)
    own = Relation.objects.create(name="Jetstone", logo_hash="eigen")
    make_deal(edition, own, gold, status=Deal.Status.AGREED)
    Relation.objects.create(name="Wilco")  # geen deal dit jaar
    make_deal(edition, Relation.objects.create(name="Macs", debtor_code="A"), gold)
    make_deal(edition, Relation.objects.create(name="Macs", debtor_code="B"), gold)

    migration.load(apps, None)
    migration.load(apps, None)
    rob.refresh_from_db()
    deal.refresh_from_db()
    assert len(rob.logo_hash) == 16 and deal.logo_received and RelationLogo.objects.count() == 1
    assert Relation.objects.get(pk=own.pk).logo_hash == "eigen"
    assert not Relation.objects.filter(name__in=["Wilco", "Macs"]).exclude(logo_hash="").exists()
    # En het staat meteen op de website, met een logo dat te openen is.
    item = json.loads(visitor.get(URL).content)["tiers"][2]["sponsors"]
    assert [row["name"] for row in item] == ["Bij Rob Menswear", "Jetstone"]
    assert visitor.get(urlparse(item[0]["logo"]).path).status_code == 200


def test_the_packages_screen_names_who_has_each_package(client, organiser, edition):
    client.force_login(organiser)
    gold = package(edition, 3, "Goud", 700, "goud")
    Package.objects.filter(pk=gold.pk).update(benefits="Logo op de website")
    package(edition, 4, "Zilver", 475, "zilver")
    package(edition, 30, "Alleen kaarten", 100, "nee")
    sure = make_deal(edition, Relation.objects.create(name="Bakker Bart"), gold, status=Deal.Status.AGREED)
    maybe = make_deal(edition, Relation.objects.create(name="Autobedrijf Aad"), gold)
    html = client.get(reverse("sponsoring_packages")).content.decode()
    block = html.split('class="package-holders"', 1)[1].split("</details>", 1)[0]
    assert "2 sponsoren en details" in block
    assert "Op de website: Goud" in block and "Wat de sponsor krijgt" in block and "Logo op de website" in block
    assert block.index("Autobedrijf Aad") < block.index("Bakker Bart")
    assert reverse("sponsoring_deal", args=[sure.pk]) in block and reverse("sponsoring_deal", args=[maybe.pk]) in block
    assert block.count("In voorstel") == 1
    # Een pakket dat niemand heeft, toont alleen de details; zonder details niets.
    assert html.count('class="package-holders"') == 2
    silver = html.split('class="package-holders"', 2)[2].split("</details>", 1)[0]
    assert "Details" in silver and "sponsor" not in silver.split("</summary>", 1)[0]
    assert "Op de website: Zilver" in silver

