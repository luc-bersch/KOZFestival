"""Het podium van een optreden staat op één plek (S10, december 2026).

Bands bewaart het podium als naam (``Act.stage``); de timetable van het
publiek kiest een ``Stage``. Past iemand het podium bij Bands aan, dan volgt
de timetable hier, zodat een wijziging niet op twee plekken hoeft. Alleen een
echte wijziging van het podium telt: een andere opslag van de act (rider,
status) laat de timetable met rust.
"""

from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from festival.models import Act

from . import content
from .models import ActListing, Stage


@receiver(pre_save, sender=Act, dispatch_uid="bezoekers_remember_act_stage")
def remember_act_stage(sender, instance, raw=False, update_fields=None, **kwargs):
    instance._stage_before = None
    if raw or not instance.pk or (update_fields is not None and "stage" not in update_fields):
        return
    instance._stage_before = Act.objects.filter(pk=instance.pk).values_list("stage", flat=True).first()


@receiver(post_save, sender=Act, dispatch_uid="bezoekers_follow_act_stage")
def follow_act_stage(sender, instance, raw=False, created=False, **kwargs):
    if raw or created:
        return
    before = getattr(instance, "_stage_before", None)
    if before is None or before.strip().lower() == instance.stage.strip().lower():
        return
    listing = ActListing.objects.filter(act=instance).first()
    if listing is None:
        return
    name = instance.stage.strip()
    if name:
        stage = Stage.objects.filter(edition_id=instance.edition_id, name__iexact=name).first()
        if stage is None:
            # Een naam die de timetable niet kent: daar niets aan veranderen.
            return
        wanted = stage.pk
    else:
        wanted = None
    if listing.stage_id == wanted:
        return
    ActListing.objects.filter(pk=listing.pk).update(stage_id=wanted)
    if listing.published:
        # Zelfde spoor als een wijziging in de timetable zelf; alleen namen
        # van velden, geen tekst.
        from uren.audit import record_event

        record_event(
            "bezoekers.public_changed",
            target=listing,
            details={"what": "act", "name": instance.name, "fields": ["stage"]},
        )
        content.changed()
