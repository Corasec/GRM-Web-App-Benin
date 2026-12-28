from django.apps import AppConfig


class IssuesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "issues"

    def ready(self):
        # Steps and files mark their issue as changed (see issues/signals.py)
        from issues import signals  # noqa: F401
