"""
Excel exports of the dashboard.

An exported file leaves the platform (sent by e-mail, copied on a key): it holds less than the
screen. Rules:

- issue list: generic information only. Never the complainant's name, contact, gender or age
  (individual data, identifying when crossed with the village and the date), the access code
  (it lets anyone follow the issue in the citizen's place), comments, attachments. The summary,
  resolution and rejection reason are left out by default; a GRM manager or an administrator may
  include them, never for sensitive issues;
- statistics: aggregated figures only (the complainant profile included);
- every export is logged (DataExport), readable by the administrator only.
"""

from datetime import date
from io import BytesIO

from django.db.models import Avg, Count
from django.utils import timezone
from django.utils.translation import gettext as _
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from authentication.models import User
from dashboard.diagnostics.overview import RESOLVED, home_overview
from dashboard.grm.issue_queries import filter_issues, int_param, order_issues
from dashboard.grm.permissions import can_view_all_issues
from dashboard.performance_diagnostics.followup import commune_deadlines, mobile_adoption
from grm.constants import GENDER_CHOICES, MEDIUM_CHOICES
from issues.confidentiality import client_ip
from issues.deadlines import annotate_deadline_inputs, cached_deadline
from issues.models import AdministrativeRegion, DataExport, IssueCategory, IssueStatus, IssueType

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FILTER_LABELS = {
    "q": "Search",
    "region": "Area",
    "category": "Category",
    "type": "Type",
    "status": "Status",
    "assigned_to": "Assigned to",
    "start_date": "Start Date",
    "end_date": "End Date",
    "overdue": "Overdue only",
}
HEADER_FONT = Font(bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="1D7A4F")
DATE_FORMAT = "DD/MM/YYYY"


def can_export(user):
    """Exports are for the national team: administrators, GRM managers, supervisors."""
    return bool(user.is_authenticated and (user.is_superuser or can_view_all_issues(user)))


def can_export_summaries(user):
    """Including the summaries (non-sensitive issues): GRM managers and administrators only."""
    return bool(user.is_authenticated and (user.is_superuser or user.grm_manager))


# --- workbook helpers ------------------------------------------------------------------------------


def _header(sheet, labels):
    cells = []
    for label in labels:
        cell = WriteOnlyCell(sheet, value=str(label))
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        cells.append(cell)
    sheet.append(cells)


def _date_cell(sheet, value):
    cell = WriteOnlyCell(sheet, value=value)
    if value is not None:
        cell.number_format = DATE_FORMAT
    return cell


def _widths(sheet, widths):
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def _table(workbook, title, labels, rows, widths=None):
    sheet = workbook.create_sheet(title=title[:31])
    _widths(sheet, widths or [40] + [16] * (len(labels) - 1))
    sheet.freeze_panes = "A2"
    _header(sheet, labels)
    for row in rows:
        sheet.append(list(row))
    return sheet


def _describe_filters(params):
    """Human-readable filters, for the "Parameters" sheet and the log."""
    names = {
        "region": lambda pk: AdministrativeRegion.objects.filter(pk=pk).values_list("name", flat=True).first(),
        "category": lambda pk: IssueCategory.objects.filter(pk=pk).values_list("name", flat=True).first(),
        "type": lambda pk: IssueType.objects.filter(pk=pk).values_list("name", flat=True).first(),
        "status": lambda pk: IssueStatus.objects.filter(pk=pk).values_list("name", flat=True).first(),
        "assigned_to": lambda pk: next((str(u.name) for u in User.objects.filter(pk=pk)), None),
    }
    described = {}
    for key in FILTER_LABELS:
        value = (params.get(key) or "").strip()
        if not value:
            continue
        if key in names and int_param(params, key) is not None:
            value = names[key](int_param(params, key)) or value
        if key == "overdue":
            value = _("Yes")
        described[key] = value
    return described


def _parameters_sheet(workbook, user, filters, rows, extra=()):
    sheet = workbook.create_sheet(title=_("Parameters")[:31])
    _widths(sheet, [34, 70])
    lines = [
        (_("Exported on"), timezone.localtime().strftime("%d/%m/%Y %H:%M")),
        (_("Exported by"), user.name if hasattr(user, "name") else str(user)),
        (_("Rows"), rows),
        *extra,
    ]
    for key, value in filters.items():
        lines.append((_(FILTER_LABELS[key]), value))
    if not filters:
        lines.append((_("Filters"), _("None (all the issues the account may see)")))
    lines.append(
        (
            _("Excluded data"),
            _(
                "Complainant name, contact, gender and age, access code, comments and attachments are never "
                "exported. Sensitive issues only show their generic information."
            ),
        )
    )
    for key, value in lines:
        sheet.append([str(key), value if isinstance(value, int) else str(value)])
    return sheet


def _save(workbook):
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def _log(request, kind, filters, rows, with_summaries=False):
    DataExport.objects.create(
        user=request.user,
        kind=kind,
        filters=filters,
        rows=rows,
        with_summaries=with_summaries,
        ip_address=client_ip(request),
    )


def _region_tree():
    return {rid: (parent_id, name) for rid, parent_id, name in AdministrativeRegion.objects.values_list(
        "id", "parent_id", "name"
    )}


def _ancestors(regions, region_id):
    """Area names from the country down to ``region_id``."""
    chain = []
    current = region_id
    while current is not None and current in regions:
        chain.append(regions[current][1])
        current = regions[current][0]
    return list(reversed(chain))


# --- issue list ------------------------------------------------------------------------------------


def export_issues(request, params, with_summaries=False):
    """Workbook of the filtered issue list; returns (bytes, number of rows)."""
    user = request.user
    with_summaries = with_summaries and can_export_summaries(user)
    qs, _sort = order_issues(filter_issues(user, params), params.get("sort"))
    qs = annotate_deadline_inputs(qs).select_related(
        "category", "issue_type", "status", "assignee__governmentworker__department"
    )

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(title=_("Issue list")[:31])
    labels = [
        _("ID Number"),
        _("Received on"),
        _("Category"),
        _("Type"),
        _("Status"),
        _("Department"),
        _("Commune"),
        _("Area"),
        _("Assigned to"),
        _("Level"),
        _("Days open"),
        _("Deadline"),
        _("Overdue"),
        _("Escalated"),
        _("Appeal"),
        _("Closed on"),
    ]
    widths = [16, 13, 40, 18, 14, 16, 18, 22, 28, 16, 10, 13, 10, 10, 10, 13]
    if with_summaries:
        labels += [_("Summary"), _("Resolution"), _("Rejection reason")]
        widths += [60, 60, 40]
    _widths(sheet, widths)
    sheet.freeze_panes = "A2"
    _header(sheet, labels)

    regions = _region_tree()
    today = timezone.localdate()
    yes, no = _("Yes"), _("No")
    confidential = _("Confidential content")
    count = 0
    for issue in qs.iterator(chunk_size=2000):
        count += 1
        received = timezone.localdate(issue.intake_date) if issue.intake_date else None
        closed = bool(issue.status and (issue.status.final_status or issue.status.rejected_status))
        closed_on = timezone.localdate(issue.resolution_date) if closed and issue.resolution_date else None
        deadline = (
            cached_deadline(issue._reception, issue._processing_days)
            if issue._processing_days and issue._reception and not closed
            else None
        )
        if received is None:
            days_open = None
        else:
            days_open = ((closed_on or today) - received).days
        areas = _ancestors(regions, issue.administrative_region_id)
        worker = getattr(issue.assignee, "governmentworker", None) if issue.assignee_id else None
        row = [
            issue.internal_code or "",
            _date_cell(sheet, received),
            issue.category.name if issue.category else "",
            issue.issue_type.name if issue.issue_type else "",
            issue.status.name if issue.status else "",
            areas[1] if len(areas) > 1 else "",
            areas[2] if len(areas) > 2 else "",
            areas[-1] if len(areas) > 3 else "",
            issue.assignee.name if issue.assignee else "",
            worker.department.name if worker else "",
            days_open,
            _date_cell(sheet, deadline),
            yes if deadline is not None and today > deadline else no,
            yes if issue.escalated_date else no,
            yes if issue.appeal_status else no,
            _date_cell(sheet, closed_on),
        ]
        if with_summaries:
            if issue.is_sensitive:
                row += [confidential, confidential, confidential]
            else:
                row += [issue.description or "", issue.research_result or "", issue.reject_reason or ""]
        sheet.append(row)

    filters = _describe_filters(params)
    _parameters_sheet(
        workbook,
        user,
        filters,
        count,
        extra=[(_("Summaries included"), yes if with_summaries else no)],
    )
    _log(request, DataExport.ISSUES, filters, count, with_summaries)
    return _save(workbook), count


# --- statistics ------------------------------------------------------------------------------------


def complainant_profile(qs):
    """Aggregated profile of the complainants: gender, age group, anonymity (no individual data)."""
    gender_labels = {key: str(label) for key, label in GENDER_CHOICES if key}
    not_specified = _("Not specified")
    genders = [
        (gender_labels.get(row["citizen__gender"], not_specified), row["count"])
        for row in qs.values("citizen__gender").annotate(count=Count("id")).order_by("-count")
    ]
    ages = [
        (row["citizen__age_group__name"] or not_specified, row["count"])
        for row in qs.values("citizen__age_group__name").annotate(count=Count("id")).order_by("-count")
    ]
    medium_labels = {key: str(label) for key, label in MEDIUM_CHOICES}
    contacts = [
        (medium_labels.get(row["contact_medium"], not_specified), row["count"])
        for row in qs.values("contact_medium").annotate(count=Count("id")).order_by("-count")
    ]
    return {"genders": _merge(genders), "ages": _merge(ages), "contacts": _merge(contacts)}


def _merge(rows):
    merged = {}
    for label, count in rows:
        merged[label] = merged.get(label, 0) + count
    return sorted(merged.items(), key=lambda item: -item[1])


def satisfaction(qs):
    """Ratings (1 to 5) given on resolved issues."""
    resolved = qs.filter(RESOLVED)
    counts = {row["rating"]: row["count"] for row in resolved.values("rating").annotate(count=Count("id"))}
    rated = resolved.filter(rating__gte=1, rating__lte=5)
    average = rated.aggregate(value=Avg("rating"))["value"]
    return {
        "ratings": [(score, counts.get(score, 0)) for score in range(5, 0, -1)],
        "not_rated": sum(count for score, count in counts.items() if not 1 <= (score or 0) <= 5),
        "average": round(average, 2) if average is not None else None,
    }


def _share(part, total):
    return round(100 * part / total, 1) if total else None


def export_statistics(request, params):
    """Workbook of the dashboard figures (aggregated only); returns (bytes, number of sheets)."""
    user = request.user
    data = home_overview(user, params)
    qs = filter_issues(user, params)
    profile = complainant_profile(qs)
    ratings = satisfaction(qs)
    communes = commune_deadlines(user, params)
    adoption = mobile_adoption()
    k = data["kpis"]

    workbook = Workbook(write_only=True)
    count_label, share_label = _("Number of issues"), _("Share (%)")

    _table(
        workbook,
        _("Key figures"),
        [_("Indicator"), _("Value")],
        [
            (_("Issues received"), k["total"]),
            (_("Issues in progress"), k["open"]),
            (_("Overdue issues"), k["overdue"]),
            (_("Resolved issues"), k["resolved"]),
            (_("Rejected issues"), k["rejected"]),
            (_("Resolution rate (%)"), k["resolution_rate"]),
            (_("Average resolution time (days)"), k["average_resolution_days"]),
            (_("Escalated issues"), data["escalations"]["escalated"]),
            (_("Appeals"), data["escalations"]["appeals"]),
        ],
    )
    trend = data["trend"]
    _table(
        workbook,
        _("Trend"),
        [_("Week") if trend["unit"] == "week" else _("Month"), _("Received"), _("Resolved issues")],
        [
            (_date_value(label), received, resolved)
            for label, received, resolved in zip(trend["labels"], trend["received"], trend["resolved"])
        ],
        widths=[16, 14, 14],
    )
    for title, rows in (
        (_("By category"), data["categories"]),
        (_("By area"), data["areas"]),
        (_("By status"), data["statuses"]),
        (_("By type"), data["types"]),
        (_("By processing level"), data["levels"]),
    ):
        total = sum(row["count"] for row in rows)
        _table(
            workbook,
            title,
            [_("Name"), count_label, share_label],
            [(row["name"], row["count"], _share(row["count"], total)) for row in rows],
        )
    _table(
        workbook,
        _("Age in progress"),
        [_("Age"), _("Within the deadline"), _("Overdue issues")],
        [(row["label"], row["on_time"], row["late"]) for row in data["aging"]],
    )
    _table(
        workbook,
        _("Deadlines per level"),
        [_("Level"), _("Closed"), _("Closed on time"), _("Closed on time (%)"), _("Issues in progress"),
         _("Overdue issues")],
        [
            (row["name"], row["closed"], row["closed_on_time"], row["on_time_rate"], row["open"], row["overdue"])
            for row in data["deadlines_by_level"]
        ],
    )
    _table(
        workbook,
        _("Deadlines per commune"),
        [_("Commune"), _("Department"), _("Issues received"), _("Issues in progress"), _("Overdue issues"),
         _("Closed"), _("Closed on time (%)")],
        [
            (row["name"], row["department"], row["total"], row["open"], row["overdue"], row["closed"],
             row["on_time_rate"])
            for row in communes
        ],
        widths=[26, 18, 14, 14, 14, 12, 16],
    )
    total = k["total"]
    profile_rows = [(_("Complainant gender"), label, count, _share(count, total)) for label, count in profile["genders"]]
    profile_rows += [(_("Age group"), label, count, _share(count, total)) for label, count in profile["ages"]]
    profile_rows += [(_("Follow-up chosen"), label, count, _share(count, total)) for label, count in profile["contacts"]]
    _table(workbook, _("Complainants"), [_("Criterion"), _("Value"), count_label, share_label], profile_rows,
           widths=[16, 30, 12, 12])
    rated_total = sum(count for _score, count in ratings["ratings"])
    satisfaction_rows = [
        (_("%(score)s / 5") % {"score": score}, count, _share(count, rated_total)) for score, count in ratings["ratings"]
    ]
    satisfaction_rows += [
        (_("Not rated"), ratings["not_rated"], None),
        (_("Average rating"), ratings["average"], None),
    ]
    _table(workbook, _("Satisfaction"), [_("Rating (resolved issues)"), count_label, share_label],
           satisfaction_rows, widths=[28, 12, 12])
    adoption_rows = [
        (
            group["label"], group["total"], group["active_7"], group["active_30"], group["never"], group["outdated"]
        )
        for group in adoption["accounts"]
    ]
    _table(
        workbook,
        _("Mobile app"),
        [_("Accounts"), _("Total"), _("Active in the last 7 days"), _("Active in the last 30 days"),
         _("Never synchronised"), _("Version older than the required one")],
        adoption_rows,
        widths=[26, 10, 18, 18, 18, 22],
    )

    filters = _describe_filters(params)
    period = params.get("start_date") or params.get("end_date")
    _parameters_sheet(
        workbook,
        user,
        filters,
        total,
        extra=[(_("Period"), _("Since the start") if not period else _("See the dates below"))],
    )
    _log(request, DataExport.STATISTICS, filters, total)
    return _save(workbook)


def _date_value(text):
    return date.fromisoformat(text)


def filename(prefix):
    return f"{prefix}-{timezone.localtime():%Y-%m-%d-%H%M}.xlsx"
