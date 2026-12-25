"""
Committee follow-up figures: deadlines kept per commune (to know which committees to remind) and
adoption of the mobile app by the field accounts (activity, installed version).
"""

from datetime import timedelta

from django.utils import timezone
from django.utils.translation import gettext as _

from authentication.models import User
from dashboard.diagnostics.overview import DeadlineTally, deadline_rows
from dashboard.grm.issue_queries import filter_issues
from issues.models import AdministrativeRegion
from releases.versioning import is_outdated, minimum_version_name, version_name

# Depth of the communes in the area tree: country (0) > department (1) > commune (2).
COMMUNE_DEPTH = 2


def _ancestor_at_depth(regions, region_id, depth):
    chain = []
    current = region_id
    while current is not None:
        chain.append(current)
        current = regions.get(current, (None, None))[0]
    chain.reverse()  # country first
    return chain[depth] if len(chain) > depth else None


def commune_deadlines(user, params=None):
    """Per commune: issues, in progress, overdue, closed on time; most overdue first."""
    regions = {
        rid: (parent_id, name)
        for rid, parent_id, name in AdministrativeRegion.objects.values_list("id", "parent_id", "name")
    }
    today = timezone.localdate()
    tallies = {}
    ancestors = {}
    for region_id, days, reception, resolution, final, rejected in deadline_rows(
        filter_issues(user, params or {}), "administrative_region_id"
    ):
        if region_id not in ancestors:
            ancestors[region_id] = _ancestor_at_depth(regions, region_id, COMMUNE_DEPTH)
        commune = ancestors[region_id]
        if commune is None:
            continue
        tallies.setdefault(commune, DeadlineTally()).add(days, reception, resolution, final or rejected, today)

    rows = []
    for commune, tally in tallies.items():
        department = regions[commune][0]
        rows.append(
            {
                "id": commune,
                "name": regions[commune][1],
                "department": regions[department][1] if department in regions else "",
                **tally.as_dict(),
            }
        )
    rows.sort(key=lambda row: (-row["overdue"], row["on_time_rate"] if row["on_time_rate"] is not None else 101,
                               row["name"]))
    return rows


def mobile_adoption():
    """Field accounts (committees, facilitators): activity in the mobile app and installed version."""
    now = timezone.now()
    minimum = minimum_version_name()
    groups = {
        "committees": {"label": _("Committee accounts"), "filter": {"governmentworker__isnull": False}},
        "facilitators": {"label": _("Facilitator accounts"), "filter": {"facilitator__isnull": False}},
    }
    accounts = []
    versions = {}
    for key, group in groups.items():
        # Last use: opening the app and reading one's issues counts (``authentication.activity``)
        rows = User.objects.filter(is_active=True, is_training_account=False, **group["filter"]).values_list(
            "last_seen", "mobile_app_version"
        )
        figures = {"key": key, "label": group["label"], "total": 0, "active_7": 0, "active_30": 0, "never": 0,
                   "outdated": 0}
        for last_activity, version in rows:
            figures["total"] += 1
            if last_activity is None:
                figures["never"] += 1
            else:
                if last_activity >= now - timedelta(days=7):
                    figures["active_7"] += 1
                if last_activity >= now - timedelta(days=30):
                    figures["active_30"] += 1
            name = version_name(version)
            if minimum and is_outdated(name, minimum):
                figures["outdated"] += 1
            versions[name] = versions.get(name, 0) + 1
        accounts.append(figures)

    version_rows = [
        {
            "name": name or _("Unknown (never synchronised)"),
            "count": count,
            "outdated": bool(minimum) and is_outdated(name, minimum),
        }
        for name, count in versions.items()
    ]
    version_rows.sort(key=lambda row: (-row["count"], row["name"]))
    return {"minimum_version": minimum, "accounts": accounts, "versions": version_rows}
