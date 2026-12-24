"""
User list of the dashboard (one tab per account type), paginated by the server: filters, sorting,
rows and the Excel export of the filtered list (no phone number nor e-mail).

Activity follows ``authentication.activity``: last use (dashboard or mobile app, reading included)
and last action on the issues.
"""

from io import BytesIO

from django.db.models import Count, F, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from openpyxl import Workbook
from openpyxl.styles import Font

from authentication import activity
from authentication.models import User
from dashboard.user_management.constants import (
    CASE_MANAGER_CHOICE,
    FACILITATOR_CHOICE,
    GRM_MANAGER_CHOICE,
    SUPERVISOR_CHOICE,
)
from issues.models import AdministrativeRegion
from releases import versioning
from releases.reporting import RegionTree

MOBILE_TYPES = (CASE_MANAGER_CHOICE, FACILITATOR_CHOICE)

# Filter values
VERSION_UP_TO_DATE = "up_to_date"
VERSION_OUTDATED = "outdated"
VERSION_NEVER = "never"
STATUS_ACTIVE = "active"
STATUS_DEACTIVATED = "deactivated"


def columns(user_type):
    """``(key, label, sortable)`` of the table of a tab, in display order."""
    name = ("name", _("Name"), True)
    last_seen = ("last_seen", _("Last use"), True)
    last_action = ("last_action", _("Last action"), True)
    status = ("status", _("Account"), True)
    profile = ("profile", "", False)
    if user_type == CASE_MANAGER_CHOICE:
        return [
            name,
            ("committee", _("Committee"), True),
            ("locality", _("Locality"), True),
            ("department", _("Administrative department"), False),
            last_seen,
            last_action,
            ("version", _("App version"), True),
            status,
            profile,
        ]
    if user_type == FACILITATOR_CHOICE:
        return [
            name,
            ("role", _("Role"), True),
            ("locality", _("Locality"), True),
            ("department", _("Administrative department"), False),
            ("villages", _("Covered villages"), True),
            last_seen,
            last_action,
            ("version", _("App version"), True),
            status,
            profile,
        ]
    return [name, ("email", _("E-mail"), True), last_seen, last_action, status, profile]


SORT_FIELDS = {
    "name": ("first_name", "last_name"),
    "email": ("email",),
    "committee": ("governmentworker__department__name", "first_name"),
    "locality": ("_locality", "first_name"),
    "role": ("facilitator__role", "first_name"),
    "villages": ("_villages", "first_name"),
    "last_seen": ("last_seen",),
    "last_action": ("last_activity",),
    "version": ("mobile_app_version",),
    "status": ("is_active", "first_name"),
}


def base_queryset(user_type):
    # Training accounts are managed on the "Training area" page
    qs = User.objects.filter(is_training_account=False)
    if user_type == GRM_MANAGER_CHOICE:
        return qs.filter(grm_manager=True)
    if user_type == SUPERVISOR_CHOICE:
        return qs.filter(grm_supervisor=True)
    if user_type == CASE_MANAGER_CHOICE:
        return qs.filter(governmentworker__isnull=False).select_related("governmentworker__department").annotate(
            _locality=F("governmentworker__administrative_region__name"),
            _region_id=F("governmentworker__administrative_region_id"),
        )
    if user_type == FACILITATOR_CHOICE:
        return qs.filter(facilitator__isnull=False).select_related("facilitator").annotate(
            _locality=F("facilitator__administrative_region__name"),
            _region_id=F("facilitator__administrative_region_id"),
            _villages=Count("facilitator__villages", distinct=True),
        )
    return qs.none()


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _outdated_versions(minimum):
    """Raw ``mobile_app_version`` values older than ``minimum`` (a few distinct values)."""
    values = User.objects.exclude(mobile_app_version="").values_list("mobile_app_version", flat=True).distinct()
    return [value for value in values if versioning.is_outdated(value, minimum)]


def filter_users(qs, params, user_type, now=None):
    """Filters of the list: search, activity level, account status, area, committee type, app version."""
    search = (params.get("search[value]") or params.get("q") or "").strip()
    if search:
        condition = Q()
        for word in search.split():
            word_q = (
                Q(first_name__icontains=word)
                | Q(last_name__icontains=word)
                | Q(email__icontains=word)
                | Q(phone_number__icontains=word)
            )
            if user_type in MOBILE_TYPES:
                word_q |= Q(_locality__icontains=word)
            condition &= word_q
        qs = qs.filter(condition)

    level = params.get("activity")
    now = now or timezone.now()
    if level == activity.NEVER:
        qs = qs.filter(last_seen__isnull=True)
    elif level == activity.ACTIVE:
        qs = qs.filter(last_seen__gt=now - timezone.timedelta(days=activity.ACTIVE_DAYS))
    elif level == activity.LOW:
        qs = qs.filter(
            last_seen__lte=now - timezone.timedelta(days=activity.ACTIVE_DAYS),
            last_seen__gt=now - timezone.timedelta(days=activity.INACTIVE_DAYS + 1),
        )
    elif level == activity.INACTIVE:
        qs = qs.filter(last_seen__lte=now - timezone.timedelta(days=activity.INACTIVE_DAYS + 1))

    status = params.get("status")
    if status == STATUS_ACTIVE:
        qs = qs.filter(is_active=True)
    elif status == STATUS_DEACTIVATED:
        qs = qs.filter(is_active=False)

    if user_type in MOBILE_TYPES:
        region = AdministrativeRegion.objects.filter(pk=_int(params.get("region"))).first()
        if region is not None:
            qs = qs.filter(_region_id__in=region.get_descendant_ids(include_self=True))

        version = params.get("version")
        if version == VERSION_NEVER:
            qs = qs.filter(mobile_app_version="")
        elif version in (VERSION_OUTDATED, VERSION_UP_TO_DATE):
            minimum = versioning.minimum_version_name()
            outdated = _outdated_versions(minimum) if minimum else []
            if version == VERSION_OUTDATED:
                qs = qs.filter(mobile_app_version__in=outdated)
            else:
                qs = qs.exclude(mobile_app_version="").exclude(mobile_app_version__in=outdated)

    committee = _int(params.get("committee"))
    if user_type == CASE_MANAGER_CHOICE and committee:
        qs = qs.filter(governmentworker__department_id=committee)
    role = params.get("role")
    if user_type == FACILITATOR_CHOICE and role:
        qs = qs.filter(facilitator__role=role)
    return qs


def order_users(qs, user_type, params):
    """Sort from the DataTables parameters (column index → key); never used first on the dates."""
    keys = [key for key, _label, _sortable in columns(user_type)]
    index = _int(params.get("order[0][column]"))
    key = keys[index] if index is not None and 0 <= index < len(keys) else "name"
    if key not in SORT_FIELDS or (key in ("locality", "villages") and user_type not in MOBILE_TYPES):
        key = "name"
    descending = params.get("order[0][dir]") == "desc"
    fields = []
    for field in SORT_FIELDS[key]:
        expression = F(field)
        fields.append(expression.desc(nulls_last=True) if descending else expression.asc(nulls_first=True))
    return qs.order_by(*fields, "id")


def _role_label(user):
    facilitator = getattr(user, "facilitator", None)
    return (facilitator.get_role_display() or _("Facilitator")) if facilitator else ""


def _date(moment):
    return timezone.localtime(moment).strftime("%d/%m/%Y %H:%M") if moment else ""


def make_row(user, user_type, tree, minimum, now=None):
    """Values of one line (strings, plus level codes for the badges)."""
    now = now or timezone.now()
    version = versioning.version_name(user.mobile_app_version)
    if not version:
        version_status = VERSION_NEVER
    elif minimum and versioning.is_outdated(version, minimum):
        version_status = VERSION_OUTDATED
    else:
        version_status = VERSION_UP_TO_DATE
    row = {
        "id": user.id,
        "name": user.name or user.email,
        "email": user.email,
        "last_seen": _date(user.last_seen),
        "last_seen_level": activity.activity_level(user.last_seen, now),
        "last_action": _date(user.last_activity),
        "status": STATUS_ACTIVE if user.is_active else STATUS_DEACTIVATED,
        "profile": reverse("dashboard:user_management:detail", kwargs={"pk": user.id}),
    }
    if user_type in MOBILE_TYPES:
        region_id = getattr(user, "_region_id", None)
        row.update(
            locality=tree.regions.get(region_id, {}).get("name", "") if region_id else "",
            department=tree.department(region_id) if region_id else "",
            version=version,
            version_status=version_status,
        )
    if user_type == CASE_MANAGER_CHOICE:
        row["committee"] = user.governmentworker.department.name if user.governmentworker.department_id else ""
    if user_type == FACILITATOR_CHOICE:
        row["role"] = _role_label(user)
        row["villages"] = getattr(user, "_villages", 0)
    return row


def rows_for(users, user_type):
    tree = RegionTree() if user_type in MOBILE_TYPES else None
    minimum = versioning.minimum_version_name()
    now = timezone.now()
    return [make_row(user, user_type, tree, minimum, now) for user in users]


# --- Excel ------------------------------------------------------------------------------------

LEVEL_LABELS = {
    activity.ACTIVE: gettext_lazy("Active"),
    activity.LOW: gettext_lazy("Low Activity"),
    activity.INACTIVE: gettext_lazy("Inactive"),
    activity.NEVER: gettext_lazy("Never"),
}
VERSION_LABELS = {
    VERSION_UP_TO_DATE: gettext_lazy("Up to date"),
    VERSION_OUTDATED: gettext_lazy("Outdated"),
    VERSION_NEVER: gettext_lazy("Never synchronised"),
}
STATUS_LABELS = {STATUS_ACTIVE: gettext_lazy("Active account"), STATUS_DEACTIVATED: gettext_lazy("Deactivated")}


def export_workbook(rows, user_type, title):
    """Excel file (bytes) of the filtered list: no phone number nor e-mail."""
    keys = [key for key, _label, _sortable in columns(user_type) if key not in ("profile", "email")]
    labels = {key: label for key, label, _sortable in columns(user_type)}
    headers = []
    for key in keys:
        headers.append(labels[key])
        if key == "last_seen":
            headers.append(_("Activity"))
        if key == "version":
            headers.append(_("App status"))

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title[:31]
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        line = []
        for key in keys:
            if key == "status":
                line.append(str(STATUS_LABELS[row["status"]]))
                continue
            line.append(row.get(key, ""))
            if key == "last_seen":
                line.append(str(LEVEL_LABELS[row["last_seen_level"]]))
            if key == "version":
                line.append(str(VERSION_LABELS[row["version_status"]]))
        sheet.append(line)
    for column in sheet.columns:
        width = max(len(str(cell.value or "")) for cell in column)
        sheet.column_dimensions[column[0].column_letter].width = min(max(width + 2, 10), 60)
    sheet.freeze_panes = "A2"

    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()
