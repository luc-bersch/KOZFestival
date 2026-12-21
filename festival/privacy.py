"""Wat de festival-app doet als een account wordt verwijderd.

De urenmodule anonimiseert het account zelf (naam wordt "Verwijderd account
N", status ``deleted``), maar kent de tabellen van de festival-app niet.
Zonder dit bestand zou zo iemand zijn modules houden, verantwoordelijke
blijven van open taken, en met zijn echte naam in het logboek van taken
blijven staan ("Toegewezen aan Jan Jansen").

Wat iemand zelf heeft gedaan (aangemaakt, afgevinkt, gereageerd) blijft staan
onder de geanonimiseerde naam: dat volgt vanzelf uit de koppeling met het
account.
"""

import re

from django.contrib.auth import get_user_model
from django.db.models.signals import pre_save
from django.dispatch import receiver

FORGOTTEN = "een verwijderd account"


def forget_account(user, old_name=""):
    """Haalt een verwijderd account uit alles wat nog loopt."""
    from .models import Act, BuildList, CalendarFeed, Contact, ModuleAccess, RunItem, Task, TaskEvent

    ModuleAccess.objects.filter(user=user).delete()
    CalendarFeed.objects.filter(user=user).delete()
    Task.objects.filter(assignee=user).exclude(status=Task.Status.DONE).update(assignee=None)
    BuildList.objects.filter(lead=user).update(lead=None)
    Act.objects.filter(host=user).update(host=None)
    RunItem.objects.filter(owner=user).update(owner=None)
    RunItem.objects.filter(photographer=user).update(photographer=None)
    Contact.objects.filter(owner=user).update(owner=None)

    # De naam uit logboekregels zoals "Toegewezen aan <naam>". Reacties zijn
    # tekst van anderen en blijven zoals ze geschreven zijn.
    old_name = (old_name or "").strip()
    if len(old_name) >= 3:
        events = TaskEvent.objects.filter(
            kind=TaskEvent.Kind.CHANGE, text__contains=old_name
        )
        # Alleen de naam als geheel: "Jan" mag niet ook uit "Janssen" van een
        # ander verdwijnen.
        whole = re.compile(rf"(?<!\w){re.escape(old_name)}(?!\w)")
        for event in events:
            text = whole.sub(FORGOTTEN, event.text)
            if text != event.text:
                event.text = text
                event.save(update_fields=["text"])


@receiver(pre_save, sender=get_user_model(), dispatch_uid="festival_forget_deleted_account")
def _on_account_saved(sender, instance, **kwargs):
    if not instance.pk or instance.status != sender.Status.DELETED:
        return
    before = sender.objects.filter(pk=instance.pk).values("status", "full_name").first()
    if before and before["status"] != sender.Status.DELETED:
        forget_account(instance, before["full_name"])
