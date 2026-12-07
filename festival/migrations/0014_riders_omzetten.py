"""De riderregels omzetten naar taken (zie 0013). Een eigen stap: Postgres
verandert geen tabel waar in dezelfde transactie net rijen in zijn gezet."""

from django.db import migrations


def to_tasks(apps, schema_editor):
    RiderItem = apps.get_model("festival", "RiderItem")
    Task = apps.get_model("festival", "Task")
    Category = apps.get_model("festival", "Category")
    items = list(RiderItem.objects.select_related("act").order_by("act_id", "position", "pk"))
    if not items:
        return
    category, _ = Category.objects.get_or_create(name="Riders", task_list=None)
    for item in items:
        title = item.text.strip()
        if item.amount.strip():
            title = f"{title[: 157 - len(item.amount.strip())]} · {item.amount.strip()}"
        status = "klaar" if item.ready else "bezig" if item.arranged else "open"
        Task.objects.create(
            edition_id=item.act.edition_id,
            title=title[:160],
            description=item.note,
            category=category,
            event_day_id=item.act.event_day_id,
            act_id=item.act_id,
            rider_kind=item.kind,
            status=status,
            completed_by_id=item.ready_by_id if item.ready else None,
            completed_at=item.ready_at if item.ready else None,
        )


class Migration(migrations.Migration):
    dependencies = [("festival", "0013_riders_als_taken")]

    operations = [migrations.RunPython(to_tasks, migrations.RunPython.noop)]
