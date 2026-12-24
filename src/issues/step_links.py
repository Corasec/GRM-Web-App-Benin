"""
Files linked to their step (mobile app).

The app gives each step an identifier (``client_id``) when it is entered, even offline, and every
file added to that step carries it (``step_client_id``). Steps and files are synchronised
separately and in any order: the link is made by whichever arrives second.

The phone also sends when the step or the file was entered: it is kept (the history shows the
real order of the work), within bounds, since a phone clock can be wrong.
"""

from datetime import timedelta

from django.utils import timezone

# A phone a little ahead of the server is accepted as "now"
FUTURE_TOLERANCE = timedelta(minutes=10)
# Steps entered before the complaint was recorded on the server (offline intake)
PAST_TOLERANCE = timedelta(days=1)


def client_moment(value, issue, now=None):
    """Moment sent by the phone, brought back to [complaint received - 1 day, now]."""
    now = now or timezone.now()
    if value is None or value > now + FUTURE_TOLERANCE:
        return now
    if value > now:
        return now
    starts = [d for d in (issue.intake_date, issue.created_date) if d]
    if starts and value < min(starts) - PAST_TOLERANCE:
        return min(starts)
    return value


def link_waiting_files(comment):
    """Link the files of ``comment`` that arrived before it."""
    if not comment.client_id:
        return 0
    from issues.models import IssueAttachment

    return IssueAttachment.objects.filter(
        issue_id=comment.issue_id, step_client_id=comment.client_id, comment__isnull=True
    ).update(comment=comment)


def step_of(issue, step_client_id):
    """The step of ``issue`` with this identifier, if it has already arrived."""
    if not step_client_id:
        return None
    return issue.comments.filter(client_id=step_client_id).first()
