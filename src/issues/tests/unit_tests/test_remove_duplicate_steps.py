from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from authentication.factories import UserFactory
from issues.factories import CommentFactory, IssueAttachmentFactory, IssueFactory
from issues.models import AdministrativeRegion, Comment, IssueAttachment, IssueEvent, IssueStatus
from wizard.importer import import_configuration
from wizard.tests.unit_tests.test_configuration_import import build_workbook

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@pytest.mark.django_db
@override_settings(STORAGES=STORAGES)
class RemoveDuplicateStepsTest(TestCase):
    """Steps saved several times by the mobile app: the copies go, the first one and its files stay."""

    def setUp(self):
        import_configuration(build_workbook())
        village = AdministrativeRegion.objects.filter(children=None).first()
        self.issue = IssueFactory(administrative_region=village)
        self.other_issue = IssueFactory(administrative_region=village)
        self.agent = UserFactory()
        self.t0 = timezone.now() - timedelta(hours=2)

    def step(self, text, minutes=0, issue=None, user=None, client_id=None):
        return CommentFactory(
            issue=issue or self.issue,
            user=user or self.agent,
            comment=text,
            created_date=self.t0 + timedelta(minutes=minutes),
            client_id=client_id,
        )

    def run_command(self, *args):
        out = StringIO()
        call_command("remove_duplicate_steps", *args, stdout=out)
        return out.getvalue()

    def test_copies_are_listed_but_nothing_removed_without_apply(self):
        self.step("Etape1", client_id="a")
        self.step("Etape1", minutes=1, client_id="b")

        output = self.run_command()

        assert "1 step copies" in output
        assert Comment.objects.filter(issue=self.issue).count() == 2

    def test_copies_removed_first_kept_files_linked_to_it(self):
        first = self.step("Etape1", client_id="a")
        copy = self.step("Etape1", minutes=1, client_id="b")
        self.step("Etape1", minutes=2, client_id="c")
        accepted_first = self.step("La plainte a été acceptée", minutes=0)
        self.step("La plainte a été acceptée", minutes=0)
        attachment = IssueAttachmentFactory(issue=self.issue, comment=copy)

        self.run_command("--apply")

        steps = Comment.objects.filter(issue=self.issue)
        assert set(steps.values_list("pk", flat=True)) == {first.pk, accepted_first.pk}
        assert IssueAttachment.objects.get(pk=attachment.pk).comment_id == first.pk

    def test_same_text_kept_when_far_apart_other_author_or_other_issue(self):
        self.step("Visite")
        self.step("Visite", minutes=60)  # entered again later: a real new step
        self.step("Visite", minutes=1, user=UserFactory())
        self.step("Visite", minutes=1, issue=self.other_issue)

        self.run_command("--apply")

        assert Comment.objects.count() == 4

    def test_history_event_copies_removed(self):
        opened = IssueStatus.objects.filter(open_status=True).first()
        initial = IssueStatus.objects.filter(initial_status=True).first()
        for minutes in (0, 1, 2):
            IssueEvent.objects.create(
                issue=self.issue,
                kind=IssueEvent.ACCEPTED,
                user=self.agent,
                old_status=initial,
                status=opened,
                created_at=self.t0 + timedelta(minutes=minutes),
            )
        IssueEvent.objects.create(issue=self.issue, kind=IssueEvent.RECEIVED, created_at=self.t0)
        IssueEvent.objects.create(issue=self.issue, kind=IssueEvent.RECEIVED, created_at=self.t0)

        self.run_command("--apply")

        assert IssueEvent.objects.filter(issue=self.issue, kind=IssueEvent.ACCEPTED).count() == 1
        # Events not produced by the app actions are left alone
        assert IssueEvent.objects.filter(issue=self.issue, kind=IssueEvent.RECEIVED).count() == 2

    def test_only_the_complaints_asked(self):
        self.step("Etape1")
        self.step("Etape1", minutes=1)
        self.step("Etape1", issue=self.other_issue)
        self.step("Etape1", minutes=1, issue=self.other_issue)

        self.run_command("--apply", "--issue", self.issue.tracking_code)

        assert Comment.objects.filter(issue=self.issue).count() == 1
        assert Comment.objects.filter(issue=self.other_issue).count() == 2
