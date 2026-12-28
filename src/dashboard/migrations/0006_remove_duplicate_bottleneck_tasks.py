"""
The periodic tasks "update status bottlenecks 7d/30d shard N" all computed the same global
snapshot. They are replaced by one task per period (grm/tasks.py): the scheduler keeps its tasks in
the database and never removes those no longer declared, so they are deleted here.
"""

from django.db import migrations

OBSOLETE = r"^update status bottlenecks (7d|30d) shard [0-9]+$"


def remove_duplicate_tasks(apps, schema_editor):
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTask.objects.filter(name__regex=OBSOLETE).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("dashboard", "0005_regionperformancemetrics_and_more"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [migrations.RunPython(remove_duplicate_tasks, migrations.RunPython.noop)]
