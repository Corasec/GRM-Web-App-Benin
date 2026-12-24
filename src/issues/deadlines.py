"""
Processing deadlines of the committees (COSO: CCGP 3, CLGP 3, national 5 working days).

- The deadline is the committee's ``IssueDepartment.processing_days``, or the category's
  ``IssueCategory.processing_days`` when set (e.g. GBV / SEA / SH cases).
- It is counted in working days (Monday to Friday, public holidays are not handled) from the
  reception by the committee: the issue creation, or its last escalation.
- An open issue past its deadline is escalated to the next committee; at the top (national
  committee) it is only marked as overdue.
"""

from datetime import date, timedelta
from functools import lru_cache

from django.utils import timezone

SATURDAY = 5


def add_working_days(start: date, days: int) -> date:
    """Date ``days`` working days after ``start`` (weekends skipped)."""
    current = start
    remaining = days
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < SATURDAY:
            remaining -= 1
    return current


def working_days_between(start: date, end: date) -> int:
    """Working days after ``start`` up to ``end`` included (0 when ``end`` <= ``start``)."""
    if end <= start:
        return 0
    days = 0
    current = start
    while current < end:
        current += timedelta(days=1)
        if current.weekday() < SATURDAY:
            days += 1
    return days


def processing_days(issue):
    """Processing time of the committee in charge, in working days (None: no deadline)."""
    category = issue.category
    if category is not None and category.processing_days:
        return category.processing_days
    worker = getattr(issue.assignee, "governmentworker", None) if issue.assignee_id else None
    if worker is None:
        return None
    return worker.department.processing_days or None


def reception_date(issue):
    """When the committee in charge received the issue: creation or last escalation (local date)."""
    moments = [m for m in (issue.created_date, issue.escalated_date) if m]
    if not moments:
        return None
    return timezone.localdate(max(moments))


def is_closed(issue):
    status = issue.status
    return bool(status and (status.final_status or status.rejected_status))


def processing_deadline(issue):
    days = processing_days(issue)
    start = reception_date(issue)
    if not days or start is None or is_closed(issue):
        return None
    return add_working_days(start, days)


def is_overdue(issue, today=None):
    deadline = processing_deadline(issue)
    if deadline is None:
        return False
    return (today or timezone.localdate()) > deadline


def _latest_overdue_reception(days: int, today: date) -> date:
    """Latest reception date whose deadline (``days`` working days later) is before ``today``."""
    reception = today - timedelta(days=1)
    while add_working_days(reception, days) >= today:
        reception -= timedelta(days=1)
    return reception


def annotate_deadline_inputs(queryset):
    """
    Add ``_processing_days`` (category, else the committee department of the assignee) and
    ``_reception`` (local date of the creation or of the last escalation) to the issues.
    """
    from django.db.models import Case, F, When
    from django.db.models.functions import Coalesce, Greatest, TruncDate

    return queryset.annotate(
        _processing_days=Case(
            When(category__processing_days__gt=0, then=F("category__processing_days")),
            default=F("assignee__governmentworker__department__processing_days"),
        ),
        _reception=TruncDate(
            Greatest("created_date", Coalesce("escalated_date", "created_date")),
            tzinfo=timezone.get_current_timezone(),
        ),
    )


@lru_cache(maxsize=4096)
def cached_deadline(reception: date, days: int) -> date:
    return add_working_days(reception, days)


def filter_overdue(queryset, today=None):
    """
    Issues of ``queryset`` that are overdue, computed in SQL with the same rule as ``is_overdue``:
    open, with a processing time (category, else the department of the assignee's committee), and
    whose deadline counted from the reception (creation or last escalation) is past.
    """
    from django.db.models import Q

    from issues.models import IssueCategory, IssueDepartment

    today = today or timezone.localdate()
    durations = set(IssueCategory.objects.filter(processing_days__gt=0).values_list("processing_days", flat=True))
    durations |= set(IssueDepartment.objects.filter(processing_days__gt=0).values_list("processing_days", flat=True))
    if not durations:
        return queryset.none()

    queryset = annotate_deadline_inputs(queryset)
    late = Q()
    for days in sorted(durations):
        late |= Q(_processing_days=days, _reception__lte=_latest_overdue_reception(days, today))
    return queryset.filter(late).exclude(status__final_status=True).exclude(status__rejected_status=True)


def committee_deadline_impact(department, new_days, today=None):
    """
    Effect of changing the processing time of ``department`` (a committee type) on the issues in
    progress it handles (those without a category-specific time): how many become overdue now — they
    are escalated automatically within minutes — and how many are no longer overdue.
    """
    from django.db.models import Q

    from issues.models import Issue

    today = today or timezone.localdate()
    old_days = department.processing_days
    rows = (
        Issue.objects.filter(confirmed=True, assignee__governmentworker__department=department)
        .exclude(Q(status__final_status=True) | Q(status__rejected_status=True))
        .filter(Q(category__isnull=True) | Q(category__processing_days__isnull=True) | Q(category__processing_days=0))
        .values_list("created_date", "escalated_date")
    )

    def overdue(reception, days):
        return bool(days) and reception is not None and today > add_working_days(reception, days)

    impact = {"in_progress": 0, "newly_overdue": 0, "no_longer_overdue": 0}
    for created, escalated in rows:
        moments = [m for m in (created, escalated) if m]
        reception = timezone.localdate(max(moments)) if moments else None
        before, after = overdue(reception, old_days), overdue(reception, new_days)
        impact["in_progress"] += 1
        impact["newly_overdue"] += int(after and not before)
        impact["no_longer_overdue"] += int(before and not after)
    return impact


def touch_issues_in_progress(department=None, category=None):
    """
    Mark the issues in progress whose deadline follows ``department`` (committee type, issues
    without their own category time) or ``category`` as changed: the mobile app, which syncs what
    changed since its last sync, gets their new deadline.
    """
    from django.db.models import Q

    from issues.models import Issue

    issues = Issue.objects.filter(confirmed=True).exclude(Q(status__final_status=True) | Q(status__rejected_status=True))
    if category is not None:
        issues = issues.filter(category=category)
    elif department is not None:
        issues = issues.filter(assignee__governmentworker__department=department).filter(
            Q(category__isnull=True) | Q(category__processing_days__isnull=True) | Q(category__processing_days=0)
        )
    else:
        return 0
    return issues.update(updated_date=timezone.now())
