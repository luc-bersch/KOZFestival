"""De lijst "Na het festival" wordt de fase Na afloop.

Tot nu toe was "na afloop" een gewone takenlijst met die naam. Taken hebben
nu een fase (vooraf of na afloop); wat in die lijst stond, verhuist daarheen
en komt elk jaar terug. De lijst zelf is daarna overbodig.
"""

from django.db import migrations

LIST_NAME = "Na het festival"


def forwards(apps, schema_editor):
    TaskList = apps.get_model("festival", "TaskList")
    Task = apps.get_model("festival", "Task")
    for task_list in TaskList.objects.filter(name__iexact=LIST_NAME):
        Task.objects.filter(task_list=task_list).update(
            phase="na", task_list=None, category=None, yearly=True
        )
        task_list.delete()


class Migration(migrations.Migration):
    dependencies = [("festival", "0016_fases")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
