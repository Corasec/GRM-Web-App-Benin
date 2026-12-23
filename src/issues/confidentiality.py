"""
Who can see the complainant's name and contact (COSO rules).

- Mobile app: the committee handling the issue (assignee) and the reporter (e.g. the facilitator
  who registered it) see the name and the contact directly.
- Dashboard: nobody sees them, except superusers and the national committee account, which can
  reveal them on any issue after re-entering its password.

The name and the contact are stored encrypted (Pdata / Cdata, see Issue.anonymize_issue_data);
the issue itself only keeps "*".
"""

import cryptocode

from authentication.models import Cdata, Pdata

ANONYMIZED_VALUE = "*"


def _decrypt(model, issue):
    key = str(issue.id)
    row = model.objects.filter(key=key).first()
    if not row or not row.data:
        return None
    return cryptocode.decrypt(row.data, key) or None


def get_citizen_name(issue):
    """Real name of the complainant ('' when anonymous)."""
    citizen = issue.citizen
    if citizen is None:
        return ""
    if citizen.name != ANONYMIZED_VALUE:
        return citizen.name or ""
    return _decrypt(Pdata, issue) or ""


def get_contact_information(issue):
    """Real contact (phone / email) of the complainant, or '' when none was given."""
    contact = issue.contact_information
    if contact and contact != ANONYMIZED_VALUE:
        return contact
    if contact == ANONYMIZED_VALUE:
        return _decrypt(Cdata, issue) or ""
    return ""


def can_see_complainant_in_app(user, issue):
    """The committee in charge and the reporter see the complainant's name and contact in the app."""
    return bool(user and user.is_authenticated and user.id in (issue.assignee_id, issue.reporter_id))


def is_national_committee(user):
    worker = getattr(user, "governmentworker", None)
    return worker is not None and worker.administrative_region.parent_id is None


def can_reveal_in_dashboard(user):
    """Dashboard: only superusers and the national committee can reveal (with their password)."""
    return bool(user and user.is_authenticated and (user.is_superuser or is_national_committee(user)))


# --- Content of sensitive issues on the dashboard ---------------------------------------------
#
# A sensitive issue (category marked "Sensitive") shows only its generic information to every
# dashboard account: code, category, type, status, area, committee, dates. Superusers and the
# national committee reveal its content (summary, resolution, rejection reason, comments,
# attachments) after re-entering their password; the reveal lasts REVEAL_MINUTES for that browser
# session and is logged (SensitiveDataAccess). Supervisors and the other accounts never reveal.

REVEAL_SESSION_KEY = "revealed_sensitive_issues"
REVEAL_MINUTES = 15


def _now_ts():
    from django.utils import timezone

    return timezone.now().timestamp()


def grant_content_reveal(request, issue):
    revealed = dict(request.session.get(REVEAL_SESSION_KEY, {}))
    now = _now_ts()
    # Drop expired grants so the session does not grow.
    revealed = {key: ts for key, ts in revealed.items() if now - ts < REVEAL_MINUTES * 60}
    revealed[str(issue.id)] = now
    request.session[REVEAL_SESSION_KEY] = revealed


def has_content_reveal(request, issue):
    if not can_reveal_in_dashboard(request.user):
        return False
    ts = request.session.get(REVEAL_SESSION_KEY, {}).get(str(issue.id))
    return ts is not None and _now_ts() - ts < REVEAL_MINUTES * 60


def is_content_hidden(request, issue):
    """The content of this issue is masked for this request (sensitive and not revealed)."""
    return bool(issue.is_sensitive) and not has_content_reveal(request, issue)


def client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR")) or None


def log_sensitive_access(request, issue, kind):
    from issues.models import SensitiveDataAccess

    request.user.update_last_activity()
    return SensitiveDataAccess.objects.create(user=request.user, issue=issue, kind=kind, ip_address=client_ip(request))
