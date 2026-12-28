"""
Completion of a confirmed issue: internal code, anonymisation of the complainant, assignee.

Done as soon as the issue is received from the mobile app (the phone gets the assignee at its next
synchronisation), and by the periodic task ``grm.tasks.check_issues`` for whatever could
not be done then (no committee account yet, error).
"""

import logging

from django.utils import timezone
from django.utils.translation import gettext as _

from issues.models import Comment, Issue, IssueEvent
from issues.timeline import link_comment

logger = logging.getLogger(__name__)

ANONYMIZED_VALUE = "*"


def complete_issue(issue, result=None):
    """
    Fill what the issue still lacks and save it. Each step is isolated: a failure is logged (and
    recorded in ``result["errors"]`` when given) and never prevents the other steps.

    Returns the new assignee, or None.
    """
    result = result if result is not None else {"errors": [], "internal_code_updated": [], "anonymized_data": []}
    changed = False
    new_assignee = None

    if not issue.internal_code:
        try:
            issue.internal_code = issue.get_internal_code()
            changed = True
            result["internal_code_updated"].append(issue.id)
        except Exception:
            logger.exception("complete_issue: cannot compute internal code for issue %s", issue.id)
            result["errors"].append(f"Error trying to set internal code for issue with id {issue.id}")

    citizen = issue.citizen
    contact_information = issue.contact_information
    if (citizen and citizen.name != ANONYMIZED_VALUE) or (
        contact_information and contact_information != ANONYMIZED_VALUE
    ):
        try:
            issue.anonymize_issue_data()
            changed = True
            result["anonymized_data"].append(issue.id)
        except Exception:
            logger.exception("complete_issue: cannot anonymize issue %s", issue.id)
            result["errors"].append(f"Error trying to anonymize issue with id {issue.id}")

    if not issue.assignee_id:
        try:
            new_assignee = issue.get_assignee()
            if new_assignee:
                issue.assignee = new_assignee
                issue.timeline_assignment = {"kind": IssueEvent.ASSIGNED, "automatic": True}
                changed = True
        except Exception:
            new_assignee = None
            logger.exception("complete_issue: cannot find an assignee for issue %s", issue.id)
            result["errors"].append(f"Error trying to set assignee for issue with id {issue.id}")

    if not changed:
        return None

    try:
        issue.save()
    except Exception:
        logger.exception("complete_issue: cannot save issue %s", issue.id)
        result["errors"].append(f"Error trying to save issue with id {issue.id}")
        return None

    result["updated"] = True
    if new_assignee:
        # System comment (user=None), created only once the assignment is persisted
        comment = Comment.objects.create(
            user=None,
            comment=_("The issue has been assigned to %s.") % new_assignee.name,
            issue=issue,
        )
        link_comment(issue, comment, IssueEvent.ASSIGNED)
    return new_assignee


def mark_issue_changed(issue):
    """
    A step or a file was added: the issue counts as changed, so that the phones synchronising it
    (reporter, committee after an escalation) receive the new step. Only the date moves.
    """
    Issue.objects.filter(pk=issue.pk).update(updated_date=timezone.now())
