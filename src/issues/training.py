"""
Training area: a fictitious branch of the region tree, with its own committees and field staff, to
test the whole circuit on the production server and to train new users, without touching the real
committees or the statistics.

    Bénin (real root)
    └── FORMATION                 (département level)  ← national committee of the training area
        └── Commune Formation     (commune level)      ← CLGP
            └── Arrondissement Formation
                ├── Village Formation 1                 ← CCGP (one per village)
                ├── Village Formation 2
                └── Village Formation 3

Rules (enforced in issues/models.py, the account import and the dashboard):
- every region of the branch has ``is_training``; its accounts have ``User.is_training_account``;
- an issue of the branch never leaves it: its "national" committee is the one placed on the top of
  the branch (routing of sensitive categories, escalation, de-escalation);
- the real accounts never get a training location and the training accounts only get training
  locations;
- training issues and accounts are left out of every statistic, follow-up list and export, and
  their messages (SMS, e-mail) are always simulated.
"""

import secrets
import string

from django.db import transaction
from django.db.models import Q

TRAINING_TOP_NAME = "FORMATION"
TRAINING_EMAIL_DOMAIN = "mgp.bj"
DEFAULT_VILLAGES = 3


# --- Filters ---------------------------------------------------------------------------------


def real_issues(queryset):
    """Issues of ``queryset`` outside the training area."""
    return queryset.exclude(administrative_region__is_training=True)


def training_issues(queryset=None):
    from issues.models import Issue

    return (queryset if queryset is not None else Issue.objects.all()).filter(administrative_region__is_training=True)


def real_users(queryset):
    """Accounts of ``queryset`` that are not training accounts."""
    return queryset.exclude(is_training_account=True)


def can_see_training_area(user):
    """The training area page and data: GRM owner and superusers only."""
    return bool(user and user.is_authenticated and (user.is_superuser or getattr(user, "grm_owner", False)))


def real_regions(queryset):
    return queryset.exclude(is_training=True)


def regions_visible_to(user, queryset):
    """The training regions are only listed to the training accounts (mobile app)."""
    if getattr(user, "is_training_account", False):
        return queryset
    return real_regions(queryset)


def region_allowed_for(user, region):
    """A real account never uses a training location; a training account only uses training ones."""
    if region is None:
        return True
    return bool(region.is_training) == bool(getattr(user, "is_training_account", False))


def is_training_issue(issue):
    region = getattr(issue, "administrative_region", None)
    return bool(region is not None and region.is_training)


def training_top(region):
    """Top region of the training branch containing ``region`` (``None`` outside the area)."""
    if region is None or not region.is_training:
        return None
    while region.parent is not None and region.parent.is_training:
        region = region.parent
    return region


def get_training_top():
    from issues.models import AdministrativeRegion

    return (
        AdministrativeRegion.objects.filter(is_training=True)
        .filter(Q(parent__isnull=True) | Q(parent__is_training=False))
        .order_by("id")
        .first()
    )


# --- Set up ----------------------------------------------------------------------------------


def generate_password():
    """Readable password following the common rule (letters and digits, 10 characters)."""
    alphabet = "abcdefghjkmnpqrstuvwxyz"
    letters = "".join(secrets.choice(alphabet) for _ in range(6))
    digits = "".join(secrets.choice(string.digits) for _ in range(4))
    return letters.capitalize() + digits


def _level_chain():
    """Administrative levels from the root to the villages, read from the deepest real village."""
    from django.db.models.functions import Length

    from issues.models import AdministrativeRegion

    leaf = (
        AdministrativeRegion.objects.filter(children__isnull=True, is_training=False, parent__isnull=False)
        .annotate(path_length=Length("hierarchical_name"))
        .order_by("-path_length", "id")
        .first()
    )
    if leaf is None:
        raise ValueError("The region tree is empty: run the configuration wizard first.")
    chain = []
    region = leaf
    while region is not None:
        chain.append(region)
        region = region.parent
    chain.reverse()
    return [r.administrative_level for r in chain], chain[0]


def _short_level_name(level):
    return level.name.split("/")[0].strip().capitalize()


def _departments_at(level):
    from issues.models import IssueDepartmentAdministrativeLevel

    return [
        link.department
        for link in IssueDepartmentAdministrativeLevel.objects.filter(administrative_level=level).select_related(
            "department"
        )
    ]


def _region(name, level, parent):
    from issues.models import AdministrativeRegion

    region = AdministrativeRegion.objects.filter(name=name, parent=parent).first()
    if region is None:
        region = AdministrativeRegion(name=name, administrative_level=level, parent=parent, is_training=True)
        region.save()
    elif not region.is_training:
        region.is_training = True
        region.save(update_fields=["is_training"])
    return region


def common_password_hash():
    """
    Hash shared by every training account when a common password was applied (see
    ``set_common_training_password``), else ``None``. New accounts take it, so the password
    given to the trainees keeps working; the password itself is never stored.
    """
    from authentication.models import User

    hashes = set(User.objects.filter(is_training_account=True).values_list("password", flat=True)[:500])
    return hashes.pop() if len(hashes) == 1 else None


def _account(email, first_name, last_name, created, shared_hash=None):
    from authentication.models import User

    user = User.objects.filter(email=email).first()
    if user is not None:
        if not user.is_training_account:
            user.is_training_account = True
            user.save(update_fields=["is_training_account"])
        return user, False
    user = User(
        username=email,
        email=email,
        first_name=first_name,
        last_name=last_name,
        is_training_account=True,
    )
    if shared_hash:
        user.password = shared_hash
        created[email] = None  # common password: nothing new to show
    else:
        password = generate_password()
        user.set_password(password)
        created[email] = password
    user.save()
    return user, True


def _committee(email, first_name, last_name, department, region, created, shared_hash=None):
    from authentication.models import GovernmentWorker

    worker = GovernmentWorker.objects.filter(department=department, administrative_region=region).first()
    if worker is not None:
        return worker.user
    user, _ = _account(email, first_name, last_name, created, shared_hash)
    GovernmentWorker.objects.get_or_create(user=user, defaults={"department": department, "administrative_region": region})
    return user


@transaction.atomic
def setup_training_area(villages=DEFAULT_VILLAGES):
    """
    Create (or complete) the training area: branch, committees, field staff. Can be run again:
    what exists is kept. Returns ``{email: password}`` for the accounts created now (passwords are
    not stored anywhere else: give them to the trainees, or reset them later). When a common
    password is in place, the new accounts take it and their value is ``None``.
    """
    from authentication.models import Facilitator

    levels, root = _level_chain()
    if len(levels) < 3:
        raise ValueError("The region tree needs at least three levels to host a training area.")
    created = {}
    shared_hash = common_password_hash()

    # Branch: one region per intermediate level, then the villages
    parent = root
    branch = []
    for depth, level in enumerate(levels[1:-1], start=1):
        name = TRAINING_TOP_NAME if depth == 1 else f"{_short_level_name(level)} Formation"
        parent = _region(name, level, parent)
        branch.append(parent)
    village_level = levels[-1]
    leaf_parent = branch[-1]
    village_word = _short_level_name(village_level)
    village_regions = [_region(f"{village_word} Formation {i}", village_level, leaf_parent) for i in range(1, villages + 1)]
    top = branch[0]

    # Committees: national one on the top of the branch, then one per level hosting committees
    for department in _departments_at(levels[0]):
        _committee(
            f"formation.national@{TRAINING_EMAIL_DOMAIN}", department.name, "Formation", department, top, created, shared_hash
        )
    for region in branch:
        for department in _departments_at(region.administrative_level):
            slug = department.name.lower().replace(" ", "")
            _committee(
                f"formation.{slug}@{TRAINING_EMAIL_DOMAIN}", department.name, region.name, department, region, created, shared_hash
            )
    for index, village in enumerate(village_regions, start=1):
        for department in _departments_at(village_level):
            slug = department.name.lower().replace(" ", "")
            _committee(
                f"formation.{slug}{index}@{TRAINING_EMAIL_DOMAIN}", department.name, village.name, department, village, created, shared_hash
            )

    # Field staff: a community facilitator covering the villages, a communal supervisor
    commune = next((r for r in branch if _departments_at(r.administrative_level)), branch[-1])
    fc_user, _ = _account(f"formation.fc@{TRAINING_EMAIL_DOMAIN}", "FC", "Formation", created, shared_hash)
    fc, _ = Facilitator.objects.get_or_create(
        user=fc_user, defaults={"administrative_region": leaf_parent, "role": Facilitator.ROLE_COMMUNITY_FACILITATOR}
    )
    fc.villages.add(*village_regions)
    sc_user, _ = _account(f"formation.sc@{TRAINING_EMAIL_DOMAIN}", "SC", "Formation", created, shared_hash)
    sc, _ = Facilitator.objects.get_or_create(
        user=sc_user, defaults={"administrative_region": commune, "role": Facilitator.ROLE_COMMUNAL_SUPERVISOR}
    )
    sc.villages.add(*village_regions)
    return created


def add_training_village():
    """One more village (with its committee) in the training area; the field staff cover it."""
    from issues.models import AdministrativeRegion

    top = get_training_top()
    if top is None:
        raise ValueError("Create the training area first.")
    existing = AdministrativeRegion.objects.filter(
        id__in=top.get_descendant_ids(), children__isnull=True, is_training=True
    ).count()
    return setup_training_area(villages=existing + 1)


def training_accounts():
    from authentication.models import User

    return (
        User.objects.filter(is_training_account=True)
        .select_related("governmentworker__department", "governmentworker__administrative_region", "facilitator")
        .order_by("email")
    )


def set_common_training_password(password):
    """Same password for every training account (training sessions); returns the number of accounts."""
    from authentication.passwords import PASSWORD_RULE_MESSAGE, is_valid_password

    if not is_valid_password(password):
        raise ValueError(str(PASSWORD_RULE_MESSAGE))
    users = list(training_accounts())
    if not users:
        raise ValueError("Create the training area first.")
    users[0].set_password(password)
    hashed = users[0].password
    from authentication.models import User

    return User.objects.filter(is_training_account=True).update(password=hashed)


def reset_training_password(user):
    if not user.is_training_account:
        raise ValueError("Only training accounts can be reset here.")
    password = generate_password()
    user.set_password(password)
    user.save(update_fields=["password"])
    return password


# --- Purge -----------------------------------------------------------------------------------


def training_data_counts():
    from authentication.models import MobileReminder
    from issues.models import Comment, IssueAttachment

    issues = training_issues()
    return {
        "issues": issues.count(),
        "comments": Comment.objects.filter(issue__in=issues).count(),
        "attachments": IssueAttachment.objects.filter(issue__in=issues).count(),
        "reminders": MobileReminder.objects.filter(recipient__is_training_account=True).count(),
        "accounts": training_accounts().count(),
    }


def delete_issue_files(attachments):
    removed = 0
    for attachment in attachments:
        if not attachment.file:
            continue
        try:
            attachment.file.storage.delete(attachment.file.name)
            removed += 1
        except Exception:  # a missing file must not stop the purge
            pass
    return removed


@transaction.atomic
def purge_training_issues(issues):
    """Delete training issues with everything attached to them (files on disk included)."""
    from authentication.models import Cdata, Pdata
    from integrations.models import NotificationLog
    from issues.models import Citizen, IssueAttachment, OutgoingMessage

    issues = training_issues(issues)
    ids = list(issues.values_list("id", flat=True))
    if not ids:
        return 0
    attachments = list(IssueAttachment.objects.filter(issue_id__in=ids))
    citizen_ids = list(
        Citizen.objects.filter(citizen_issues__id__in=ids, user_citizen__isnull=True)
        .exclude(citizen_issues__administrative_region__is_training=False)
        .values_list("id", flat=True)
        .distinct()
    )
    NotificationLog.objects.filter(issue_id__in=ids).delete()
    OutgoingMessage.objects.filter(issue_id__in=ids).delete()
    keys = [str(i) for i in ids]
    Pdata.objects.filter(key__in=keys).delete()
    Cdata.objects.filter(key__in=keys).delete()
    from issues.models import Issue

    Issue.objects.filter(id__in=ids).delete()  # cascades to comments, events, attachments, status changes
    Citizen.objects.filter(id__in=citizen_ids).delete()
    transaction.on_commit(lambda: delete_issue_files(attachments))
    return len(ids)


@transaction.atomic
def purge_training_data(delete_accounts=False):
    """
    Empty the training area: issues and everything attached, reminders of the training accounts.
    With ``delete_accounts``, the accounts and the branch are removed too.
    """
    from authentication.models import Facilitator, GovernmentWorker, MobileReminder, User
    from issues.models import AdministrativeRegion

    deleted = purge_training_issues(training_issues())
    MobileReminder.objects.filter(recipient__is_training_account=True).delete()
    if delete_accounts:
        users = User.objects.filter(is_training_account=True)
        GovernmentWorker.objects.filter(user__in=users).delete()
        Facilitator.objects.filter(user__in=users).delete()
        users.delete()
        top = get_training_top()
        while top is not None:
            AdministrativeRegion.objects.filter(id=top.id).delete()  # cascades to the branch
            top = get_training_top()
    return deleted


# --- Sample issues ---------------------------------------------------------------------------

SAMPLE_PREFIX = "[Exemple]"


def _status(**flags):
    from issues.models import IssueStatus

    return IssueStatus.objects.filter(**flags).order_by("id").first()


def _sample_tracking_code():
    from issues.models import Issue

    while True:
        code = "FORM" + "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
        if not Issue.objects.filter(tracking_code=code).exists():
            return code


@transaction.atomic
def generate_training_samples():
    """
    Create a set of example issues in the training area, one per step of the circuit, to practise
    on the app (committee and field staff accounts) and to show the dashboard during a training.
    Returns the issues created.
    """
    from datetime import timedelta

    from django.utils import timezone

    from authentication.models import User
    from issues.escalation import escalate_issue
    from issues.models import AdministrativeRegion, Comment, Issue, IssueCategory, IssueSubType

    top = get_training_top()
    if top is None:
        raise ValueError("Create the training area first.")
    villages = list(
        AdministrativeRegion.objects.filter(id__in=top.get_descendant_ids(), children__isnull=True, is_training=True)
        .order_by("name")
    )
    reporter = User.objects.filter(is_training_account=True, facilitator__isnull=False).order_by("email").first()
    root_level = AdministrativeRegion.objects.filter(parent__isnull=True).values_list(
        "administrative_level_id", flat=True
    ).first()
    village_level = villages[0].administrative_level_id
    normal = (
        IssueCategory.objects.filter(assigned_department__administrative_level_id=village_level).order_by("id").first()
    )
    sensitive = IssueCategory.objects.filter(assigned_department__administrative_level_id=root_level).order_by("id").first()
    sub_type = IssueSubType.objects.select_related("parent").order_by("id").first()
    registered, accepted = _status(initial_status=True), _status(open_status=True)
    resolved, rejected = _status(final_status=True), _status(rejected_status=True)
    if not (reporter and normal and sub_type and registered and accepted):
        raise ValueError("Categories, types and statuses must be configured first (configuration wizard).")

    def village(i):
        return villages[i % len(villages)]

    def create(text, region, category=None, status=None, days_ago=0):
        issue = Issue(
            description=f"{SAMPLE_PREFIX} {text}",
            administrative_region=region,
            category=category or normal,
            issue_type=sub_type.parent,
            issue_sub_type=sub_type,
            status=registered,
            reporter=reporter,
            tracking_code=_sample_tracking_code(),
            contact_medium="facilitator",
            contact_information="",
            location_description=region.name,
            intake_date=timezone.now(),
            confirmed=True,
        )
        issue.save()
        issue.internal_code = issue.get_internal_code()
        issue.assignee = issue.get_assignee()
        issue.save()
        if status is not None and status != registered:
            issue.status = status
            issue.save()
        if days_ago:
            moment = timezone.now() - timedelta(days=days_ago)
            Issue.objects.filter(pk=issue.pk).update(intake_date=moment, created_date=moment)
            issue.refresh_from_db()
        return issue

    def note(issue, text):
        Comment.objects.create(issue=issue, user=issue.assignee, comment=text)

    created = [
        create("Puits du quartier en panne depuis une semaine (à accepter).", village(0)),
        create("Clôture du chantier posée sur un passage (acceptée, en cours).", village(1), status=accepted),
        create("Indemnisation d'une parcelle toujours pas versée (en retard).", village(2), status=accepted, days_ago=30),
    ]
    note(created[1], "Visite du site prévue avec le chef de village.")
    escalated = create("Litige sur la liste des bénéficiaires (escaladée au CLGP).", village(0), status=accepted)
    escalate_issue(escalated, user=escalated.assignee, reason="Hors de portée du comité de village.")
    created.append(escalated)
    if sensitive is not None:
        created.append(create("Signalement sensible (traité par le comité national).", village(1), category=sensitive))
    if resolved is not None:
        done = create("Route d'accès abîmée par les camions (résolue).", village(2), status=accepted)
        note(done, "Les ornières ont été comblées par l'entreprise.")
        done.status = resolved
        done.save()
        created.append(done)
    if rejected is not None:
        created.append(create("Demande hors du champ du projet (rejetée).", village(0), status=rejected))
    return created
