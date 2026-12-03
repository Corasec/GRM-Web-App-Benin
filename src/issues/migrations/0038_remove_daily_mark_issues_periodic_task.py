from django.db import migrations

# mark_issues_to_be_escalated now runs every 5 minutes under a new name (grm/tasks.py). Celery beat
# (DatabaseScheduler) only upserts schedules by name, so delete the old daily entry, otherwise it
# would keep running alongside the new one.
OLD_NAME = "mark issues to be escalated every day"


def remove_daily_schedule(apps, schema_editor):
    try:
        PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    except LookupError:
        return
    PeriodicTask.objects.filter(name=OLD_NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("issues", "0037_committee_processing_days"),
        ("django_celery_beat", "0018_improve_crontab_helptext"),
    ]

    operations = [migrations.RunPython(remove_daily_schedule, migrations.RunPython.noop)]
