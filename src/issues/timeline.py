"""
Timeline of an issue: the steps it went through and what was entered at each step.

Recording: ``Issue.save`` calls :func:`record_save_events`, so every path (dashboard, mobile app,
automatic tasks) feeds the same history. Callers say who acted and why before saving:

    issue.timeline_user = request.user
    issue.timeline_assignment = {"kind": IssueEvent.ESCALATED, "text": reason, "automatic": False}
    issue.save()

Display: :func:`build_timeline` merges these steps with the comments (steps written on the mobile
app, notes) and the attachments. Issues older than the step journal get the steps that can be
rebuilt from their status history, and are flagged as partial.
"""

from django.utils import timezone
from django.utils.translation import gettext_lazy as _


def _status(status_id):
    from issues.models import IssueStatus

    if not status_id:
        return None
    return IssueStatus.objects.filter(pk=status_id).first()


def _status_kind(old, new):
    from issues.models import IssueEvent

    if new is None:
        return IssueEvent.STATUS_CHANGED
    if new.final_status:
        return IssueEvent.RESOLVED
    if new.rejected_status:
        return IssueEvent.REJECTED
    if old is not None and (old.final_status or old.rejected_status):
        return IssueEvent.REOPENED
    if new.open_status and (old is None or old.initial_status):
        return IssueEvent.ACCEPTED
    return IssueEvent.STATUS_CHANGED


def _status_text(issue, kind):
    from issues.models import IssueEvent

    if kind == IssueEvent.RESOLVED:
        return issue.research_result or ""
    if kind == IssueEvent.REJECTED:
        return issue.reject_reason or ""
    if kind == IssueEvent.REOPENED:
        return issue.appeal_reason or ""
    return ""


def record_save_events(issue, previous):
    """
    Record the steps implied by this save of ``issue``. ``previous`` holds the values before the
    save (``None`` on creation). Drafts of the dashboard (not confirmed) get no step until they are
    confirmed: confirmation is the reception.
    """
    from issues.models import IssueEvent

    user = getattr(issue, "timeline_user", None)
    assignment = getattr(issue, "timeline_assignment", None) or {}
    issue.timeline_assignment = None
    if not issue.confirmed:
        return []

    def add(kind, **fields):
        fields.setdefault("user", user)
        return IssueEvent(issue=issue, kind=kind, **fields)

    events = []
    if previous is None or not previous["confirmed"]:
        events.append(
            add(
                IssueEvent.RECEIVED,
                user=user or issue.reporter,
                status_id=issue.status_id,
                assignee_id=issue.assignee_id,
            )
        )
        return IssueEvent.objects.bulk_create(events)

    if previous["status_id"] != issue.status_id:
        old, new = _status(previous["status_id"]), issue.status
        kind = _status_kind(old, new)
        events.append(add(kind, old_status=old, status=new, text=_status_text(issue, kind)))

    if previous["assignee_id"] != issue.assignee_id and issue.assignee_id:
        events.append(
            add(
                assignment.get("kind", IssueEvent.ASSIGNED),
                assignee_id=issue.assignee_id,
                text=assignment.get("text") or "",
                automatic=bool(assignment.get("automatic")),
            )
        )

    if not previous["appeal_status"] and issue.appeal_status:
        events.append(add(IssueEvent.APPEALED, text=issue.appeal_reason or ""))

    return IssueEvent.objects.bulk_create(events) if events else []


def link_comment(issue, comment, kind):
    """Attach the system ``comment`` written for the step ``kind`` just recorded on ``issue``."""
    for event in getattr(issue, "timeline_events", None) or []:
        if event.kind == kind and event.pk:
            type(event).objects.filter(pk=event.pk).update(comment=comment)
            event.comment = comment
            return event
    return None


# --- Display ---------------------------------------------------------------------------------

ICONS = {
    "received": ("fas fa-inbox", "primary"),
    "accepted": ("fas fa-check", "info"),
    "status_changed": ("fas fa-exchange-alt", "secondary"),
    "assigned": ("fas fa-user-tag", "secondary"),
    "escalated": ("fas fa-level-up-alt", "warning"),
    "de_escalated": ("fas fa-level-down-alt", "secondary"),
    "appealed": ("fas fa-redo", "warning"),
    "reopened": ("fas fa-redo", "warning"),
    "resolved": ("fas fa-check-double", "success"),
    "rejected": ("fas fa-times", "danger"),
    "comment": ("fas fa-comment", "light"),
    "attachment": ("fas fa-paperclip", "light"),
    "status_history": ("fas fa-exchange-alt", "secondary"),
}

TEXT_LABELS = {
    "resolved": _("Result"),
    "rejected": _("Reason for rejection"),
    "escalated": _("Reason for escalation"),
    "appealed": _("Reason for appeal"),
    "reopened": _("Reason for appeal"),
}


def _committee(user):
    if user is None:
        return None
    worker = getattr(user, "governmentworker", None)
    level = None
    if worker is not None and worker.administrative_region_id:
        level = worker.administrative_region.administrative_level.name
    return {"name": user.name, "level": level}


def attachment_kind(attachment):
    """``image``, ``audio`` or ``file``, from the file name."""
    import mimetypes

    mime = mimetypes.guess_type(attachment.file.name or "")[0] or ""
    return mime.split("/")[0] if mime.split("/")[0] in ("image", "audio") else "file"


def _item(kind, when, **extra):
    icon, color = ICONS.get(kind, ICONS["comment"])
    return {"kind": kind, "date": when, "icon": icon, "color": color, **extra}


def build_timeline(issue):
    """
    Steps of ``issue`` in chronological order. Each item: ``kind``, ``date``, ``icon``, ``color``,
    ``title``, ``user``, ``automatic``, ``committee``, ``status``, ``old_status``, ``text``,
    ``text_label``, ``comment``, ``attachment``, ``rebuilt``. Returns ``(items, partial)``.
    """
    from issues.models import IssueEvent

    events = list(
        issue.events.select_related(
            "user",
            "status",
            "old_status",
            "assignee__governmentworker__administrative_region__administrative_level",
            "comment",
        )
    )
    linked_comments = {e.comment_id for e in events if e.comment_id}
    items = []
    # Item showing each step (comment), to put its files under it
    step_items = {}
    for event in events:
        text_label = TEXT_LABELS.get(event.kind) if event.text else None
        items.append(
            _item(
                event.kind,
                event.created_at,
                title=event.get_kind_display(),
                user=event.user,
                automatic=event.automatic,
                committee=_committee(event.assignee),
                status=event.status,
                old_status=event.old_status,
                text=event.text,
                text_label=text_label,
                comment=event.comment.comment if event.comment else "",
                rebuilt=False,
                files=[],
            )
        )
        if event.comment_id:
            step_items[event.comment_id] = items[-1]

    partial = not any(e.kind == IssueEvent.RECEIVED for e in events)
    if partial:
        items.extend(_rebuilt_steps(issue, before=events[0].created_at if events else None))

    for comment in issue.comments.select_related("user"):
        if comment.id in linked_comments:
            continue
        items.append(
            _item(
                "comment",
                comment.due_date or comment.created_date,
                title=_("Step entered") if comment.user_id else _("Note from the system"),
                user=comment.user,
                text=comment.comment,
                rebuilt=False,
                files=[],
            )
        )
        step_items[comment.id] = items[-1]

    for attachment in issue.attachments.filter(deleted_date__isnull=True).select_related("uploaded_by"):
        file_kind = attachment_kind(attachment)
        if attachment.comment_id in step_items:
            step_items[attachment.comment_id]["files"].append({"attachment": attachment, "kind": file_kind})
            continue
        items.append(
            _item(
                "attachment",
                attachment.created_date,
                title=_("Attachment added"),
                user=attachment.uploaded_by,
                text=attachment.description,
                attachment=attachment,
                file_kind=file_kind,
                before_step_links=attachment.before_step_links,
                rebuilt=False,
            )
        )
    for item in step_items.values():
        item["files"].sort(key=lambda f: f["attachment"].created_date)

    items.sort(key=lambda item: (item["date"] or timezone.now(), _ORDER.get(item["kind"], 5)))
    return items, partial


# Same moment: the step first, then its comment and files
_ORDER = {"received": 0, "status_history": 1}


def _rebuilt_steps(issue, before=None):
    """Steps of an issue older than the step journal, rebuilt from its dates and status history."""
    items = []
    received = issue.intake_date or issue.created_date
    if received:
        items.append(
            _item(
                "received",
                received,
                title=_("Complaint received"),
                user=issue.reporter,
                rebuilt=True,
            )
        )
    changes = issue.status_changes.select_related("status").order_by("entered_at")
    if before is not None:
        changes = changes.filter(entered_at__lt=before)
    for change in changes:
        items.append(
            _item(
                "status_history",
                change.entered_at,
                title=_("Status changed"),
                status=change.status,
                rebuilt=True,
            )
        )
    status = issue.status
    closed_at = issue.resolution_date
    if status and closed_at and (status.final_status or status.rejected_status) and (before is None or closed_at < before):
        kind = "resolved" if status.final_status else "rejected"
        text = issue.research_result if status.final_status else issue.reject_reason
        items.append(
            _item(
                kind,
                closed_at,
                title=_("Complaint resolved") if status.final_status else _("Complaint rejected"),
                status=status,
                text=text or "",
                text_label=TEXT_LABELS[kind] if text else None,
                rebuilt=True,
            )
        )
    return items
