"""Het beheer van de speurtocht, onder /organisatie/bezoekers/speurtocht/.

Alles hoort bij de speurtocht van de huidige editie: een post of opdracht van
een andere editie bestaat hier niet (404). Wat het publiek ziet loopt via het
inhoudspakket, dus elke wijziging eindigt met ``content.changed()``.
"""

import base64
import io

import qrcode
import qrcode.image.svg
from django.conf import settings
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from festival import limits
from festival.access import org_required
from festival.models import Edition
from festival.shortcuts import no_edition
from uren.audit import record_event

from . import content, hunt as hunt_logic
from .forms_hunt import HuntForm, PostForm, RewardForm, TaskForm
from .models_hunt import Hunt, HuntPost, HuntReward, HuntTask

MAX_POSTS = 20
# Eén woord per soort, voor de regel onder een post in het overzicht.
KIND_SHORT = {
    "scan": "scannen", "doe": "doen", "getal": "getal", "keuze": "keuze", "woord": "woord",
    "puzzel": "puzzel", "memory": "memory", "vereniging": "vereniging",
}


def _hunt(request):
    edition = Edition.current()
    if edition is None:
        return None
    hunt, _ = Hunt.objects.get_or_create(edition=edition)
    return hunt


def _changed_publicly(hunt, what, target, name, fields):
    if hunt.published and fields:
        record_event(
            "bezoekers.public_changed",
            target=target,
            details={"what": what, "name": name, "fields": sorted(fields)},
        )


@org_required
def hunt_home(request):
    hunt = _hunt(request)
    if hunt is None:
        return no_edition(request)
    was_visible = hunt.published
    form = HuntForm(request.POST if request.POST.get("action") == "speurtocht" else None, instance=hunt)
    post_form = PostForm(
        request.POST if request.POST.get("action") == "post" else None, hunt=hunt, prefix="post"
    )
    if request.method == "POST" and request.POST.get("action") == "speurtocht" and form.is_valid():
        hunt = form.save(commit=False)
        hunt.updated_by = request.user
        hunt.save()
        if hunt.published != was_visible:
            record_event(
                "bezoekers.hunt_visibility",
                target=hunt,
                details={"title": hunt.title, "visible": hunt.published},
            )
        else:
            _changed_publicly(hunt, "speurtocht", hunt, hunt.title, set(form.changed_data) - {"published"})
        content.changed()
        messages.success(request, "Opgeslagen.")
        return redirect("bezoekers_hunt")
    if (
        request.method == "POST"
        and request.POST.get("action") == "post"
        and post_form.is_valid()
        and limits.room_left(request, hunt.posts.count(), MAX_POSTS, "posten")
    ):
        post = post_form.save(commit=False)
        post.hunt = hunt
        post.save()
        _changed_publicly(hunt, "post", post, post.part, {"nieuw"})
        content.changed()
        messages.success(request, f"Post {post.number} is toegevoegd. Vul nu de opdrachten in.")
        return redirect("bezoekers_hunt_post", post_id=post.pk)
    posts = list(hunt.posts.select_related("poi").prefetch_related("tasks"))
    for post in posts:
        by_level = {task.level: task for task in post.tasks.all()}
        post.summary = " · ".join(
            KIND_SHORT.get(by_level[level].kind if level in by_level else "scan", "")
            for level in hunt_logic.LEVELS
        )
    regular = [post for post in posts if post.active and not post.bonus]
    letters = "".join(
        (next((t.letter for t in post.tasks.all() if t.level == "meester"), "") or "")
        for post in regular
    ).upper()
    return render(
        request,
        "bezoekers/hunt.html",
        {
            "hunt": hunt,
            "form": form,
            "post_form": post_form,
            "open_form": request.POST.get("action") == "post",
            "posts": posts,
            "regular_count": len(regular),
            "letters": letters,
            # Zonder dit kan geen kind de code ooit kraken: dezelfde letters,
            # in welke volgorde ook.
            "letters_match": sorted(letters) == sorted(hunt.codeword.upper()),
            "rewards": hunt.rewards.count(),
            "app_open": content.is_open(),
        },
    )


@require_POST
@org_required
def hunt_seed(request):
    hunt = _hunt(request)
    if hunt is None:
        return no_edition(request)
    created = hunt_logic.seed_example(hunt)
    if created:
        record_event("bezoekers.hunt_seeded", target=hunt, details={"posts": created})
        content.changed()
        messages.success(request, f"{created} posten uit het ontwerp staan klaar. Pas ze aan waar nodig.")
    else:
        messages.info(request, "Er staan al posten; er is niets klaargezet.")
    return redirect("bezoekers_hunt")


def _post(hunt, post_id):
    return get_object_or_404(HuntPost, pk=post_id, hunt=hunt)


@org_required
def post_edit(request, post_id):
    hunt = _hunt(request)
    if hunt is None:
        return no_edition(request)
    post = _post(hunt, post_id)
    tasks = {task.level: task for task in post.tasks.all()}
    data = request.POST if request.method == "POST" else None
    form = PostForm(data, instance=post, hunt=hunt)
    task_forms = [
        TaskForm(data, instance=tasks.get(level) or HuntTask(post=post, level=level), level=level)
        for level in hunt_logic.LEVELS
    ]
    if request.method == "POST" and form.is_valid() and all(f.is_valid() for f in task_forms):
        changed = set(form.changed_data)
        with transaction.atomic():
            form.save()
            for task_form in task_forms:
                if task_form.has_changed() or not task_form.instance.pk:
                    task_form.save()
                    changed |= {f"{task_form.level}.{name}" for name in task_form.changed_data}
        _changed_publicly(hunt, "post", post, post.part, changed)
        content.changed()
        messages.success(request, "Opgeslagen.")
        return redirect(reverse("bezoekers_hunt") + f"#post-{post.pk}")
    for task_form in task_forms:
        task_form.title = hunt_logic.LEVEL_NAMES[task_form.level]
        task_form.advice = hunt_logic.LEVEL_ADVICE[task_form.level]
    return render(
        request,
        "bezoekers/hunt_post.html",
        {"hunt": hunt, "post": post, "form": form, "task_forms": task_forms},
    )


@require_POST
@org_required
def post_delete(request, post_id):
    hunt = _hunt(request)
    if hunt is None:
        return no_edition(request)
    post = _post(hunt, post_id)
    record_event(
        "bezoekers.hunt_post_deleted",
        target=post,
        details={"number": post.number, "part": post.part, "visible": hunt.published},
    )
    post.delete()
    content.changed()
    messages.success(request, f"Post verwijderd: {post.part}")
    return redirect("bezoekers_hunt")


def _qr(url):
    image = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    output = io.BytesIO()
    image.save(output)
    return "data:image/svg+xml;base64," + base64.b64encode(output.getvalue()).decode()


def board_url(post):
    """Het adres in de QR-code van een bord: de app opent op die post. Met de
    code achter het hekje, zodat het ook zonder netwerk en zonder extra
    publieke route werkt."""
    host = settings.VISITOR_HOST or "app.koz-festival.nl"
    return f"https://{host}/#/robot/bord/{post.code}"


@require_GET
@org_required
def boards(request):
    """De borden om af te drukken: één per A4, met QR-code en code."""
    hunt = _hunt(request)
    if hunt is None:
        return no_edition(request)
    posts = list(hunt.posts.filter(active=True))
    for post in posts:
        post.url = board_url(post)
        post.qr = _qr(post.url)
    return render(request, "bezoekers/hunt_print.html", {"hunt": hunt, "posts": posts, "mode": "borden"})


@require_GET
@org_required
def stamp_card(request):
    """De papieren stempelkaart voor wie zonder telefoon meedoet."""
    hunt = _hunt(request)
    if hunt is None:
        return no_edition(request)
    posts = list(hunt.posts.filter(active=True, bonus=False))
    return render(
        request,
        "bezoekers/hunt_print.html",
        {"hunt": hunt, "posts": posts, "mode": "stempelkaart", "copies": range(2)},
    )


@org_required
def reward(request):
    """De infostand: een diploma afscannen of de code intypen. Een code die
    al een beloning kreeg, krijgt er geen tweede."""
    hunt = _hunt(request)
    if hunt is None:
        return no_edition(request)
    form = RewardForm(request.POST or None, initial={"code": request.GET.get("code", "")[:12]})
    result = None
    if request.method == "POST" and form.is_valid():
        code = form.cleaned_data["code"]
        existing = HuntReward.objects.filter(hunt=hunt, code=code).select_related("issued_by").first()
        if existing:
            result = {"ok": False, "reward": existing}
        else:
            try:
                with transaction.atomic():
                    issued = HuntReward.objects.create(
                        hunt=hunt, code=code, master=form.cleaned_data["master"], issued_by=request.user
                    )
            except IntegrityError:
                # Twee keer tegelijk afgescand: de ander was net eerder.
                result = {"ok": False, "reward": HuntReward.objects.get(hunt=hunt, code=code)}
            else:
                record_event(
                    "bezoekers.hunt_reward",
                    target=issued,
                    details={"code": code, "master": issued.master},
                )
                result = {"ok": True, "reward": issued}
                form = RewardForm()
    return render(
        request,
        "bezoekers/hunt_reward.html",
        {
            "hunt": hunt,
            "form": form,
            "result": result,
            "recent": hunt.rewards.select_related("issued_by")[:10],
            "total": hunt.rewards.count(),
            "masters": hunt.rewards.filter(master=True).count(),
        },
    )
