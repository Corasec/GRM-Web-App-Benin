"""
Follow-up of the app version installed by each mobile account (committees, FC, SC), grouped by
department of Benin, for the "Mobile app" page and its Excel export (one sheet per department).
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO

from django.utils import timezone
from django.utils.translation import gettext as _
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from authentication.models import Facilitator, GovernmentWorker
from issues.models import AdministrativeRegion
from releases import versioning

STATUS_UP_TO_DATE = "up_to_date"
STATUS_OUTDATED = "outdated"
STATUS_NEVER_SEEN = "never_seen"


@dataclass
class AccountVersion:
    name: str
    username: str
    phone: str
    account_type: str  # "CCGP TCHOUMI-TCHOUMI", "FC", "SC"…
    location: str
    department: str
    version: str
    seen_at: datetime | None
    status: str
    os_version: str = ""
    device: str = ""

    @property
    def needs_follow_up(self):
        return self.status != STATUS_UP_TO_DATE


class RegionTree:
    """All regions in memory (about a thousand): department and full name without one query per account."""

    def __init__(self):
        self.regions = {
            r["id"]: r for r in AdministrativeRegion.objects.values("id", "name", "parent_id", "hierarchical_name")
        }

    def department(self, region_id):
        """Name of the region right under the root (a department in Benin); national accounts → "National"."""
        region = self.regions.get(region_id)
        if region is None:
            return _("Unknown")
        if region["parent_id"] is None:
            return _("National")
        while region["parent_id"] is not None and self.regions[region["parent_id"]]["parent_id"] is not None:
            region = self.regions[region["parent_id"]]
        return region["name"]

    def full_name(self, region_id):
        region = self.regions.get(region_id)
        if region is None:
            return ""
        return region["hierarchical_name"] or region["name"]


def _status(version, latest):
    if not version:
        return STATUS_NEVER_SEEN
    if latest and versioning.is_outdated(version, latest):
        return STATUS_OUTDATED
    return STATUS_UP_TO_DATE


def account_versions():
    """Every active mobile account with its app version, sorted by department then name."""
    latest = versioning.latest_version_name()
    tree = RegionTree()
    rows = []

    real = {"user__is_active": True, "user__is_training_account": False}
    for worker in GovernmentWorker.objects.select_related("user", "department").filter(**real):
        user = worker.user
        region_name = tree.regions.get(worker.administrative_region_id, {}).get("name", "")
        rows.append(
            AccountVersion(
                name=user.name,
                username=user.username,
                phone=user.phone_number or "",
                account_type=f"{worker.department.name} {region_name}".strip(),
                location=tree.full_name(worker.administrative_region_id),
                department=tree.department(worker.administrative_region_id),
                version=user.mobile_app_version,
                seen_at=user.mobile_app_seen_at,
                status=_status(user.mobile_app_version, latest),
                os_version=user.mobile_os_version,
                device=user.mobile_device,
            )
        )

    for facilitator in Facilitator.objects.select_related("user").filter(**real):
        user = facilitator.user
        rows.append(
            AccountVersion(
                name=user.name,
                username=user.username,
                phone=user.phone_number or "",
                account_type=facilitator.role or _("Facilitator"),
                location=tree.full_name(facilitator.administrative_region_id),
                department=tree.department(facilitator.administrative_region_id),
                version=user.mobile_app_version,
                seen_at=user.mobile_app_seen_at,
                status=_status(user.mobile_app_version, latest),
                os_version=user.mobile_os_version,
                device=user.mobile_device,
            )
        )

    rows.sort(key=lambda r: (r.department.lower(), r.account_type.lower(), r.name.lower()))
    return rows


def version_summary(rows):
    """``(versions, departments)``: count per installed version (newest first, never seen last) and, per
    department, accounts to follow up / total."""
    versions = Counter(r.version or "" for r in rows)
    ordered_versions = sorted(
        (v for v in versions if v), key=lambda v: versioning.parse_version(v) or (0,), reverse=True
    )
    version_counts = [(v, versions[v]) for v in ordered_versions]
    if versions.get(""):
        version_counts.append(("", versions[""]))

    per_department = defaultdict(lambda: {"total": 0, "follow_up": 0})
    for r in rows:
        per_department[r.department]["total"] += 1
        per_department[r.department]["follow_up"] += int(r.needs_follow_up)
    departments = sorted(per_department.items(), key=lambda item: item[0].lower())
    return version_counts, departments


def phone_summary(rows):
    """``(android_versions, devices)``: accounts per Android version (newest first) and per phone model
    (most used first), accounts not seen with a recent app last ("")."""
    def level(label):
        digits = label.rsplit("API ", 1)[-1].rstrip(")")
        return int(digits) if digits.isdigit() else 0

    android = Counter(r.os_version or "" for r in rows)
    android_counts = sorted(((v, n) for v, n in android.items() if v), key=lambda item: level(item[0]), reverse=True)
    if android.get(""):
        android_counts.append(("", android[""]))
    devices = Counter(r.device or "" for r in rows)
    device_counts = sorted(((v, n) for v, n in devices.items() if v), key=lambda item: (-item[1], item[0].lower()))
    if devices.get(""):
        device_counts.append(("", devices[""]))
    return android_counts, device_counts


def status_label(status):
    return {
        STATUS_UP_TO_DATE: _("Up to date"),
        STATUS_OUTDATED: _("To update"),
        STATUS_NEVER_SEEN: _("Never seen"),
    }[status]


INVALID_SHEET_CHARS = str.maketrans({c: "-" for c in "[]:*?/\\"})


def _sheet_title(name, used):
    """Excel sheet names: 31 characters at most, unique, without []:*?/\\."""
    base = (name or "-").translate(INVALID_SHEET_CHARS)[:31]
    title, n = base, 2
    while title.lower() in used:
        suffix = f" ({n})"
        title, n = base[: 31 - len(suffix)] + suffix, n + 1
    used.add(title.lower())
    return title


HEADER_FONT = Font(bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="24C38B")


def _write_table(sheet, headers, rows, widths):
    """Table appended under the current content: styled header, frozen header, filters."""
    sheet.append(headers)
    header_row = sheet.max_row
    for cell in sheet[header_row]:
        cell.font, cell.fill = HEADER_FONT, HEADER_FILL
    for row in rows:
        sheet.append(row)
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = f"A{header_row + 1}"
    if rows:
        sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(headers))}{sheet.max_row}"


def build_follow_up_workbook(rows=None):
    """Excel file (bytes): a summary sheet, then one sheet per department listing the accounts that do not
    have the latest version (outdated or never seen since the tracking started)."""
    rows = account_versions() if rows is None else rows
    latest = versioning.latest_version_name() or "-"
    _versions, departments = version_summary(rows)

    workbook = Workbook()
    summary = workbook.active
    used_titles = set()
    summary.title = _sheet_title(_("Summary"), used_titles)
    summary.append([_("Latest version: %(version)s") % {"version": latest}])
    summary.append([_("Generated on %(date)s") % {"date": timezone.localtime().strftime("%d/%m/%Y %H:%M")}])
    summary["A1"].font = Font(bold=True)
    summary.append([])
    _write_table(
        summary,
        [_("Administrative department"), _("Accounts to follow up"), _("Accounts")],
        [[name, counts["follow_up"], counts["total"]] for name, counts in departments],
        [30, 22, 12],
    )
    android_counts, device_counts = phone_summary(rows)
    unknown = _("Unknown")
    summary.append([])
    _write_table(summary, [_("Android version"), _("Accounts")], [[v or unknown, n] for v, n in android_counts], [30, 22])
    summary.append([])
    _write_table(summary, [_("Phone"), _("Accounts")], [[v or unknown, n] for v, n in device_counts], [30, 22])

    headers = [
        _("Name"), _("Account"), _("Login"), _("Phone"), _("Locality"),
        _("Installed version"), _("Last seen"), _("Status"), _("Android version"), _("Phone"),
    ]
    by_department = defaultdict(list)
    for r in rows:
        if r.needs_follow_up:
            by_department[r.department].append(r)
    for department in sorted(by_department, key=str.lower):
        sheet = workbook.create_sheet(_sheet_title(department, used_titles))
        _write_table(
            sheet,
            headers,
            [
                [
                    r.name, r.account_type, r.username, r.phone, r.location,
                    r.version or "-",
                    timezone.localtime(r.seen_at).strftime("%d/%m/%Y %H:%M") if r.seen_at else "-",
                    status_label(r.status),
                    r.os_version or "-",
                    r.device or "-",
                ]
                for r in by_department[department]
            ],
            [28, 26, 22, 16, 50, 12, 18, 14, 20, 22],
        )

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
