"""De logo's van de sponsoren van 2027, uit de sponsormappen van 2027, 2026 en
2025 (en vijf van de website van de sponsor zelf). Eenmalig: alleen voor een
relatie met een deal in de lopende editie die nog geen logo heeft. De
bestanden in ``sponsoring/logos_2027`` zijn al verkleind zoals een upload
(``bezoekers.images.read_image``, 600 pixels).

Van dubbele relaties krijgt er één het logo, zodat een sponsor niet twee keer
op de website staat."""

import hashlib
from pathlib import Path

from django.db import migrations

FOLDER = Path(__file__).resolve().parent.parent / "logos_2027"
LOGOS = {
    "Autobedrijf de Wit": "autobedrijf-de-wit",
    "Bij Rob Menswear": "bij-rob-menswear",
    "Bukkems-Willems": "bukkems-willems",
    "Crooijmans Dakbedekkingen B.V.": "crooijmans-dakbedekkingen",
    "Crooymans Machines en Gereedschappen": "crooymans-machines",
    "De waal staal": "de-waal-staal",
    "DID Interieurmakers B.V.": "did-interieurmakers",
    "Dirks Klimmaterialen": "dirks-klimmaterialen",
    "Door Martijn B.V.": "door-martijn",
    "FHT Perslucht B.V.": "fht-perslucht",
    "Fiers Groep B.V.": "fiers-groep",
    "Flynth adviseurs en accountants B.V.": "flynth",
    "Gijsbers Bestratingen": "gijsbers-bestratingen",
    "HTB accountant": "htb",
    "Jetstone": "jetstone",
    "JPM Bakery": "jpm-bakery",
    "Knapen Trailers B.V.": "knapen-trailers",
    "Kuijpers Dak & Zon B.V.": "kuijpers-dak-en-zon",
    "Liever buiten": "liever-buiten",
    "Macs": "macs",
    "Quispel Deurne B.V.": "quispel",
    "Rejoes": "rejoes",
    "RSW Accountants": "rsw",
    "Spits online": "spits",
    "Stukadoorsbedrijf Ronald Joosten": "ronald-joosten",
    "Thijssen sport": "thijssen-sport",
    "'T Pandje Deurne": "t-pandje",
    "Van Houts": "van-houts",
    "Variant Schoonmaak Service B.V.": "variant",
    "Vd Broek service techniek": "van-den-broek",
    "v.d. Weijer": "van-de-weijer",
    "Verhees en van dijk": "verhees-en-van-dijk",
    "Wilco": "wilco",
}


def load(apps, schema_editor):
    Relation = apps.get_model("sponsoring", "Relation")
    RelationLogo = apps.get_model("sponsoring", "RelationLogo")
    Deal = apps.get_model("sponsoring", "Deal")
    edition = apps.get_model("festival", "Edition").objects.filter(is_current=True).first()
    if edition is None:
        return
    for name, file in LOGOS.items():
        # De relatie met een deal dit jaar; bij twee met dezelfde naam is
        # niet te zeggen welke, dan blijft het aan een mens.
        found = list(
            Relation.objects.filter(name=name, logo_hash="", deals__edition=edition).distinct()[:2]
        )
        if len(found) != 1:
            continue
        relation = found[0]
        data = (FOLDER / f"{file}.jpg").read_bytes()
        RelationLogo.objects.update_or_create(relation=relation, defaults={"data": data})
        relation.logo_hash = hashlib.sha256(data).hexdigest()[:16]
        relation.save(update_fields=["logo_hash"])
        Deal.objects.filter(relation=relation, edition=edition, logo_received=False).exclude(
            status="afgevallen"
        ).update(logo_received=True)


class Migration(migrations.Migration):
    dependencies = [("sponsoring", "0011_plek_op_de_website")]
    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
