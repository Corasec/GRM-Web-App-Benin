"""
Permission helper functions for GRM dashboard views.

This module centralizes permission checks related to Issues so views remain clean
and easier to test. If more complex permission logic is needed in the future,
consider moving to Django permissions or a dedicated policy layer.
"""


def is_supervisor(user):
    """Supervision account: follows every issue and the statistics, read-only."""
    return bool(getattr(user, "grm_supervisor", False))


def is_read_only(user):
    """
    The account may look but never change: no new issue, status, escalation, assignment,
    comment or attachment. A GRM manager flagged supervisor too keeps the manager rights.
    """
    return is_supervisor(user) and not getattr(user, "grm_manager", False)


def can_view_all_issues(user):
    """GRM managers and supervisors see every confirmed issue."""
    return bool(getattr(user, "grm_manager", False)) or is_supervisor(user)


def can_supervise(user):
    """Statistics, inactive accounts, reminders and exports: GRM managers and supervisors."""
    return can_view_all_issues(user)


def can_reassign_issue(user):
    """
    Assignment is automatic (location, category, escalation chain). Changing it by hand is an
    exception reserved to the GRM owner (and superusers).
    """
    return bool(user and user.is_authenticated and (user.is_superuser or getattr(user, "grm_owner", False)))


def user_can_access_issue(user, issue):
    """
    Check if the user can access (read) an issue.

    Rules:
    - If issue is unconfirmed (confirmed=False): Only the reporter
    - If issue is confirmed (confirmed=True):
        * GRM Manager or supervisor: Can access all issues
        * Case Manager: Can access if the user is PIU staff for the issue

    Args:
        user: User object
        issue: Issue object

    Returns:
        bool: True if the user can access the issue
    """
    if issue.confirmed:
        if can_view_all_issues(user):
            return True

        elif hasattr(user, "governmentworker"):
            return issue.is_piu_staff(user)
    else:
        return reporter_can_access_issue(user, issue)

    return False


def reporter_can_access_issue(user, issue):
    """
    Check if the user is a reporter of the issue.

    Args:
        user: User object
        issue: Issue object

    Returns:
        bool: True if the user is a reporter of the issue
    """
    return getattr(issue, "reporter_id", None) == getattr(user, "id", None)
