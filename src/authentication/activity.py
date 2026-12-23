"""
Activity of the accounts, the same way on every screen (follow-up of committees, user management,
statistics, performance by region).

Two dates per account:

- ``last_activity`` — **last action** on the issues: create or edit an issue, comment, attachment,
  accept / resolve / reject, escalate, reassign, reveal, export, reminder.
- ``last_seen`` — **last use**: any page of the dashboard, any call of the mobile app (synchronisation,
  reading its issues), login, or an action. Opening the app and reading one's issues is an activity.

Levels (from the last use): active under ``ACTIVE_DAYS`` days, low activity up to ``INACTIVE_DAYS``,
inactive beyond, or never.
"""

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

ACTIVE_DAYS = 7
INACTIVE_DAYS = 30
# A use is written at most every SEEN_REFRESH (one write per user and per 10 minutes)
SEEN_REFRESH = timedelta(minutes=10)

ACTIVE = "active"
LOW = "low"
INACTIVE = "inactive"
NEVER = "never"


def mark_seen(user, now=None, force=False):
    """Record a use of ``user`` (throttled). Returns whether it was written."""
    from authentication.models import User

    if user is None or not user.pk:
        return False
    now = now or timezone.now()
    if not force and user.last_seen and now - user.last_seen < SEEN_REFRESH:
        return False
    User.objects.filter(pk=user.pk).update(last_seen=now)
    user.last_seen = now
    return True


def days_since(moment, now=None):
    if moment is None:
        return None
    return max(((now or timezone.now()) - moment).days, 0)


def activity_level(last_seen, now=None):
    days = days_since(last_seen, now)
    if days is None:
        return NEVER
    if days < ACTIVE_DAYS:
        return ACTIVE
    if days <= INACTIVE_DAYS:
        return LOW
    return INACTIVE


def not_seen_since_q(days, now=None):
    """Accounts without any use for ``days`` days (or never)."""
    cutoff = (now or timezone.now()) - timedelta(days=days)
    return Q(last_seen__lt=cutoff) | Q(last_seen__isnull=True)


def seen_between_q(start, end):
    return Q(last_seen__gte=start, last_seen__lte=end)
