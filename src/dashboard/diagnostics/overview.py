"""
Figures of the dashboard home page, computed directly in SQL (a dozen queries whatever the volume)
from the issues the account may see, with the same filters as the issue list.
"""

from datetime import timedelta

from django.db.models import Avg, Count, F, Q
from django.db.models.functions import Trunc
from django.utils import timezone
from django.utils.translation import gettext as _

from dashboard.grm.issue_queries import date_param, filter_issues, int_param
from issues.deadlines import add_working_days, filter_overdue, processing_deadline, working_days_between
from issues.models import AdministrativeRegion, Issue

CLOSED = Q(status__final_status=True) | Q(status__rejected_status=True)
RESOLVED = Q(status__final_status=True)
REJECTED = Q(status__rejected_status=True)

# Above this span the trend is grouped by month instead of week.
WEEKLY_MAX_DAYS = 180
OVERDUE_LIST_SIZE = 10


def _breakdown(qs, id_field, name_field, empty_label):
    rows = qs.values(id_field, name_field).annotate(count=Count("id")).order_by("-count", name_field)
    return [
        {"id": row[id_field], "name": row[name_field] or empty_label, "count": row["count"]} for row in rows
    ]


def _kpis(qs):
    figures = qs.aggregate(
        total=Count("id"),
        open=Count("id", filter=~CLOSED | Q(status__isnull=True)),
        resolved=Count("id", filter=RESOLVED),
        rejected=Count("id", filter=REJECTED),
        appeal=Count("id", filter=Q(appeal_status=True)),
        resolution_time=Avg(
            F("resolution_date") - F("intake_date"), filter=RESOLVED & Q(resolution_date__isnull=False)
        ),
    )
    duration = figures.pop("resolution_time")
    figures["average_resolution_days"] = round(duration.total_seconds() / 86400, 1) if duration else None
    figures["resolution_rate"] = round(100 * figures["resolved"] / figures["total"]) if figures["total"] else None
    return figures


def _areas(qs, region):
    """Issues per sub-area of ``region`` (country when None): one GROUP BY, rolled up in Python."""
    regions = {rid: (parent_id, name) for rid, parent_id, name in AdministrativeRegion.objects.values_list(
        "id", "parent_id", "name"
    )}
    if region is None:
        region_id = next((rid for rid, (parent_id, _name) in regions.items() if parent_id is None), None)
    else:
        region_id = region.id
    has_children = {parent_id for parent_id, _name in regions.values()}

    counts = {}
    for row in qs.values("administrative_region_id").annotate(count=Count("id")):
        current = row["administrative_region_id"]
        # Walk up to the child of the selected area (issues are usually recorded at village level).
        while current is not None and regions.get(current, (None,))[0] != region_id:
            current = regions.get(current, (None,))[0]
        if current is not None:
            counts[current] = counts.get(current, 0) + row["count"]

    rows = [
        {"id": rid, "name": regions[rid][1], "count": count, "has_children": rid in has_children}
        for rid, count in counts.items()
    ]
    rows.sort(key=lambda row: (-row["count"], row["name"]))
    path = []
    current = region_id
    while current is not None:
        path.append({"id": current, "name": regions[current][1]})
        current = regions[current][0]
    return rows, list(reversed(path))


def _trend(qs, start, end):
    """Issues received (intake date) and resolved (resolution date), per week or per month."""
    today = timezone.localdate()
    end = min(end or today, today)
    if start is None:
        first = qs.order_by("intake_date").values_list("intake_date", flat=True).first()
        start = timezone.localdate(first) if first else end
    kind = "week" if (end - start).days <= WEEKLY_MAX_DAYS else "month"
    tz = timezone.get_current_timezone()

    def series(queryset, field):
        rows = (
            queryset.annotate(period=Trunc(field, kind, tzinfo=tz))
            .values("period")
            .annotate(count=Count("id"))
        )
        # Trunc on a datetime gives an aware datetime at the start of the period (local time).
        return {row["period"].date(): row["count"] for row in rows if row["period"] is not None}

    received = series(qs, "intake_date")
    resolved = series(qs.filter(RESOLVED, resolution_date__isnull=False), "resolution_date")

    # Every period between start and end, also the empty ones.
    if kind == "week":
        current = start - timedelta(days=start.weekday())
        step = lambda d: d + timedelta(days=7)  # noqa: E731
    else:
        current = start.replace(day=1)
        step = lambda d: (d.replace(day=28) + timedelta(days=4)).replace(day=1)  # noqa: E731
    periods = []
    while current <= end:
        periods.append(current)
        current = step(current)
    return {
        "unit": kind,
        "labels": [p.isoformat() for p in periods],
        "received": [received.get(p, 0) for p in periods],
        "resolved": [resolved.get(p, 0) for p in periods],
    }


def _overdue_list(qs):
    """The most overdue issues (working days past their deadline), most late first."""
    today = timezone.localdate()
    # Deadlines differ by processing time: compute them from two light columns, then load the top.
    lateness = []
    for issue_id, days, reception in filter_overdue(qs).values_list("id", "_processing_days", "_reception"):
        deadline = add_working_days(reception, days)
        lateness.append((working_days_between(deadline, today), issue_id))
    lateness.sort(key=lambda item: (-item[0], item[1]))
    top_ids = [issue_id for _late, issue_id in lateness[:OVERDUE_LIST_SIZE]]
    issues = Issue.objects.filter(id__in=top_ids).select_related(
        "category", "status", "assignee__governmentworker__department", "administrative_region"
    )
    by_id = {issue.id: issue for issue in issues}
    rows = []
    for issue_id in top_ids:
        issue = by_id[issue_id]
        deadline = processing_deadline(issue)
        rows.append(
            {
                "id": issue.id,
                "code": issue.internal_code or issue.tracking_code,
                "category": issue.category.name if issue.category else "",
                "committee": issue.assignee.name if issue.assignee else "",
                "area": issue.administrative_region.name if issue.administrative_region else "",
                "deadline": deadline.isoformat() if deadline else None,
                "working_days_late": working_days_between(deadline, today) if deadline else None,
            }
        )
    return rows


def home_overview(user, params):
    qs = filter_issues(user, params)
    region_id = int_param(params, "region")
    region = AdministrativeRegion.objects.filter(id=region_id).first() if region_id is not None else None

    start = date_param(params, "start_date")
    end = date_param(params, "end_date")
    areas, area_path = _areas(qs, region)
    figures = _kpis(qs)
    figures["overdue"] = filter_overdue(qs).count()
    no_value = _("Not specified")
    return {
        "kpis": figures,
        "trend": _trend(qs, start, end),
        "statuses": _breakdown(qs, "status_id", "status__name", no_value),
        "categories": _breakdown(qs, "category_id", "category__name", no_value),
        "types": _breakdown(qs, "issue_type_id", "issue_type__name", no_value),
        "levels": _breakdown(
            qs,
            "assignee__governmentworker__department_id",
            "assignee__governmentworker__department__name",
            _("No committee"),
        ),
        "areas": areas,
        "area_path": area_path,
        "overdue": _overdue_list(qs),
    }
