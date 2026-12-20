"""Zes logo's die in 0012 niet landden omdat de relatie anders heet dan in
de sponsormap (Robs menswear, Garage van de Weijer, ...). Dezelfde regels:
alleen een relatie met een deal dit jaar die nog geen logo heeft."""

import hashlib
from pathlib import Path

from django.db import migrations

FOLDER = Path(__file__).resolve().parent.parent / "logos_2027"
LOGOS = {
    "Garage van de Weijer": "van-de-weijer",
    "Hoveniersbedrijf Niels van Houts": "van-houts",
    "Jetstone Verkoop B.V.": "jetstone",
    "Robs menswear": "bij-rob-menswear",
    "Spits": "spits",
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
        found = list(
            Relation.objects.filter(name=name, logo_hash="", deals__edition=edition).distinct()[:2]
        )
        if len(found) != 1:
            continue
        relation = found[0]
        data = (FOLDER / f"{file}.jpg").read_bytes()
        image_hash = hashlib.sha256(data).hexdigest()[:16]
        # Heeft een dubbele relatie dit logo al, dan stond de sponsor anders
        # twee keer op de website.
        if Relation.objects.filter(logo_hash=image_hash).exists():
            continue
        RelationLogo.objects.update_or_create(relation=relation, defaults={"data": data})
        relation.logo_hash = image_hash
        relation.save(update_fields=["logo_hash"])
        Deal.objects.filter(relation=relation, edition=edition, logo_received=False).exclude(
            status="afgevallen"
        ).update(logo_received=True)


class Migration(migrations.Migration):
    dependencies = [("sponsoring", "0013_stagepartner_en_label")]
    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
