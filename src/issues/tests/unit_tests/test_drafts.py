from datetime import timedelta

import pytest
from django.utils import timezone

from grm.tasks import purge_abandoned_drafts
from issues.drafts import abandoned_drafts, purge_abandoned_drafts as purge
from issues.factories import AdministrativeRegionFactory, CommentFactory, IssueAttachmentFactory, IssueFactory
from issues.models import Issue


@pytest.fixture
def region():
    return AdministrativeRegionFactory()


def make_issue(region, age_days, confirmed=False, **kwargs):
    issue = IssueFactory(administrative_region=region, confirmed=confirmed, **kwargs)
    when = timezone.now() - timedelta(days=age_days)
    Issue.objects.filter(id=issue.id).update(created_date=when, updated_date=when)
    return issue


@pytest.mark.django_db
class TestAbandonedDrafts:
    def test_only_old_unconfirmed_drafts_without_attachment_or_comment(self, region):
        old_draft = make_issue(region, 8, tracking_code="Cat879")
        recent_draft = make_issue(region, 2)
        old_confirmed = make_issue(region, 30, confirmed=True)
        with_comment = make_issue(region, 8)
        CommentFactory(issue=with_comment, user=with_comment.reporter)
        with_attachment = make_issue(region, 8)
        IssueAttachmentFactory(issue=with_attachment)
        Issue.objects.filter(id=with_comment.id).update(updated_date=timezone.now() - timedelta(days=8))

        assert list(abandoned_drafts()) == [old_draft]
        assert purge() == [(old_draft.id, "Cat879")]

        remaining = set(Issue.objects.values_list("id", flat=True))
        assert old_draft.id not in remaining
        assert {recent_draft.id, old_confirmed.id, with_comment.id, with_attachment.id} <= remaining

    def test_a_draft_edited_recently_is_kept(self, region):
        draft = make_issue(region, 10)
        Issue.objects.filter(id=draft.id).update(updated_date=timezone.now() - timedelta(days=1))

        assert purge() == []
        assert Issue.objects.filter(id=draft.id).exists()

    def test_task_reports_the_deleted_ids(self, region):
        draft = make_issue(region, 8)

        assert purge_abandoned_drafts() == {"deleted": [draft.id]}
        assert purge_abandoned_drafts() == {"deleted": []}
