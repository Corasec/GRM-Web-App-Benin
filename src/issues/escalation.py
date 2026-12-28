"""
Escalation of an issue along the committee chain: CCGP (village) -> CLGP (commune) -> national
committee. Used by the dashboard buttons, the automatic escalation task and the mobile API, so that
every escalation reassigns the issue, leaves a trace in the history and notifies the citizen the
same way.
"""

import logging

from django.utils import timezone
from django.utils.translation import gettext as _

from grm.notifications import send_issue_notification
from issues.models import Comment, IssueEvent
from issues.timeline import link_comment

logger = logging.getLogger(__name__)


def can_be_escalated(issue):
    """Resolved and rejected issues are closed: they are neither escalated nor de-escalated."""
    status = issue.status
    return not (status and (status.final_status or status.rejected_status))


def status_step_allowed(current, new):
    """
    The status steps of an issue, the same on the dashboard and the mobile app: a received issue
    is accepted or rejected; it is resolved once accepted. So never back to "received", no
    rejection once accepted, no resolution before acceptance.
    """
    received = current.initial_status and not current.open_status
    if new.initial_status:
        return False
    if new.rejected_status:
        return not current.open_status
    if new.final_status:
        return not received
    return True


def escalate_issue(issue, user=None, reason="", automatic=False):
    """
    Reassign ``issue`` to the next committee up and return the new assignee (``None`` when the
    issue is closed or already handled by the top committee).

    - ``user``: who escalated (``None`` for the system).
    - ``reason``: why (required on the mobile app, stored in ``escalation_reason``).
    - ``automatic``: escalation triggered because the processing time was exceeded.
    """
    if not can_be_escalated(issue):
        return None
    target = issue.get_assignee_to_escalate()
    if target is None:
        return None

    issue.assignee = target
    issue.escalate_flag = False
    issue.escalated_date = timezone.now()
    if reason:
        issue.escalation_reason = reason
    if user is not None:
        user.update_last_activity()
    issue.timeline_user = user
    issue.timeline_assignment = {"kind": IssueEvent.ESCALATED, "text": reason or "", "automatic": automatic}
    issue.save()

    if automatic:
        text = _(
            "The complaint has been escalated automatically to %(committee)s because the processing time has passed."
        )
    elif reason:
        text = _("The complaint has been escalated to %(committee)s. Reason: %(reason)s")
    else:
        text = _("The complaint has been escalated to %(committee)s.")
    comment = Comment.objects.create(
        user=user, issue=issue, comment=text % {"committee": target.name, "reason": reason}
    )
    link_comment(issue, comment, IssueEvent.ESCALATED)

    try:
        send_issue_notification(issue, "escalated")
    except Exception:
        logger.exception("Failed to send escalation notification for issue %s", issue.id)
    return target


def de_escalate_issue(issue, user=None):
    """
    Reassign ``issue`` to the next committee down towards the issue location and return the new
    assignee (``None`` when closed or already at its lowest committee). The citizen is not notified.
    """
    if not can_be_escalated(issue):
        return None
    target = issue.get_assignee_to_de_escalate()
    if target is None:
        return None

    issue.assignee = target
    issue.escalate_flag = False
    # Received now by this committee: its processing time starts (otherwise an issue escalated
    # long ago arrives overdue and is escalated again by the task within minutes)
    issue.escalated_date = timezone.now()
    if user is not None:
        user.update_last_activity()
    issue.timeline_user = user
    issue.timeline_assignment = {"kind": IssueEvent.DE_ESCALATED}
    issue.save()
    comment = Comment.objects.create(
        user=user,
        issue=issue,
        comment=_("The complaint has been sent back to %(committee)s.") % {"committee": target.name},
    )
    link_comment(issue, comment, IssueEvent.DE_ESCALATED)
    return target
