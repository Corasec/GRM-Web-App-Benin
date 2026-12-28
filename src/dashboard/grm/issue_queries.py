"""
Issue filters shared by the dashboard pages (issue list, home overview): which issues an account
may see, and the filters of the page (period, category, type, status, assignee, area, text, overdue).
The parameters are the same everywhere, so a figure of the home page links to the matching list.
"""

from datetime import datetime

from django.contrib.postgres.search import SearchQuery, SearchVector
from django.db.models import Q

from dashboard.grm.permissions import can_view_all_issues
from grm.constants import ANONYMOUS_CHOICE
from issues.deadlines import filter_overdue
from issues.models import AdministrativeRegion, Issue
from issues.training import can_see_training_area, is_training_issue, real_issues, training_issues


def visible_issues_q(user):
    """
    Issues the user may see, in line with the issue detail rule (``user_can_access_issue``): a GRM
    manager or a supervisor sees every issue; any other account sees the issues assigned to it,
    plus, for a department head, the issues of its department's categories in its region and
    below. An account without any of these sees nothing.
    """
    if can_view_all_issues(user):
        return Q()
    visible = Q(assignee=user)
    worker = getattr(user, "governmentworker", None)
    if worker is not None and getattr(worker.department, "head_id", None) == user.id:
        visible |= Q(category__assigned_department__department=worker.department) & Q(
            administrative_region__in=worker.administrative_region.get_descendant_ids()
        )
    return visible


def assignable_workers(issue):
    """
    Committee accounts an issue can be assigned to from the dashboard: real accounts for a real
    issue, training accounts for a training issue (the two areas never mix, see issues/training.py).
    """
    from authentication.models import GovernmentWorker

    training = is_training_issue(issue)
    return GovernmentWorker.objects.filter(user__is_training_account=training)


def int_param(params, name):
    try:
        return int(params.get(name) or "")
    except ValueError:
        return None


def date_param(params, name):
    try:
        return datetime.strptime(params.get(name) or "", "%d/%m/%Y").date()
    except ValueError:
        return None


def text_search_q(text):
    """
    Text search: code, area name, and the issue summary (PostgreSQL full-text search, French
    stemming, plus plain substring). The summary of sensitive issues is never searched, so a search
    cannot reveal what they contain. Needs the ``search_vector`` annotation (see filter_issues).
    """
    content = Q(search_vector=SearchQuery(text, config="french", search_type="websearch")) | Q(
        description__icontains=text
    )
    return (
        Q(internal_code__icontains=text)
        | Q(tracking_code__icontains=text)
        | Q(administrative_region__name__icontains=text)
        | (content & ~Q(category__confidentiality_level=ANONYMOUS_CHOICE))
    )


def filter_issues(user, params, use_period=True):
    """Confirmed issues visible to ``user``, narrowed by the page parameters ``params``."""
    qs = Issue.objects.filter(confirmed=True).filter(visible_issues_q(user))
    # Training area: left out of the lists, figures and exports; an administrator may look at it alone
    if params.get("training") == "1" and can_see_training_area(user):
        qs = training_issues(qs)
    else:
        qs = real_issues(qs)

    if use_period:
        start_date = date_param(params, "start_date")
        if start_date:
            qs = qs.filter(intake_date__date__gte=start_date)
        end_date = date_param(params, "end_date")
        if end_date:
            qs = qs.filter(intake_date__date__lte=end_date)
    for field, name in (
        ("assignee_id", "assigned_to"),
        ("category_id", "category"),
        ("issue_type_id", "type"),
        ("status_id", "status"),
    ):
        value = int_param(params, name)
        if value is not None:
            qs = qs.filter(**{field: value})
    region_id = int_param(params, "region")
    if region_id is not None:
        region = AdministrativeRegion.objects.filter(id=region_id).first()
        qs = qs.filter(administrative_region__in=region.get_descendant_ids()) if region else qs.none()
    text = (params.get("q") or "").strip()[:200]
    if text:
        qs = qs.annotate(search_vector=SearchVector("description", config="french")).filter(text_search_q(text))
    if params.get("overdue"):
        qs = filter_overdue(qs)
    return qs


# Sort keys accepted from the pages (column headers); "-" prefix: descending.
SORT_FIELDS = {
    "intake_date": "intake_date",
    "code": "internal_code",
    "assignee": "assignee__first_name",
    "days_open": "created_date",
    "category": "category__name",
    "type": "issue_type__name",
    "status": "status__name",
}
DEFAULT_SORT = "-intake_date"


def order_issues(qs, sort):
    """Order by an accepted sort key (default: most recent first); returns (queryset, key used)."""
    sort = sort or DEFAULT_SORT
    if sort.lstrip("-") not in SORT_FIELDS:
        sort = DEFAULT_SORT
    descending = sort.startswith("-")
    field = SORT_FIELDS[sort.lstrip("-")]
    return qs.order_by(f"-{field}" if descending else field, "-id" if descending else "id"), sort

