"""
Issue drafts of the dashboard.

"New issue" on the dashboard creates the issue at once (``confirmed=False``, provisional tracking code
such as "Cat879") and fills it step by step; it is confirmed at the last step. An abandoned form leaves
a draft that only its reporter can see: it is in no list, statistic, mobile sync or automatic task
(they all use confirmed issues), but nothing removed it. Issues created by the mobile app are always
confirmed (``IssueCreateSerializer``).
"""

from datetime import timedelta

from django.utils import timezone

from issues.models import Issue

# A draft untouched for this long is considered abandoned
DRAFT_MAX_AGE = timedelta(days=7)


def abandoned_drafts(now=None, max_age=DRAFT_MAX_AGE):
    """Unconfirmed issues older than ``max_age`` (by last update) without attachment nor comment."""
    limit = (now or timezone.now()) - max_age
    return Issue.objects.filter(
        confirmed=False,
        created_date__lt=limit,
        updated_date__lt=limit,
        attachments__isnull=True,
        comments__isnull=True,
    ).distinct()


def purge_abandoned_drafts(now=None, max_age=DRAFT_MAX_AGE):
    """Delete the abandoned drafts; returns their ids and provisional tracking codes."""
    drafts = list(abandoned_drafts(now, max_age).values_list("id", "tracking_code"))
    if drafts:
        Issue.objects.filter(id__in=[draft_id for draft_id, _code in drafts], confirmed=False).delete()
    return drafts
