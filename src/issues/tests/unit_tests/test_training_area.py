"""Training area: fictitious branch whose issues never reach a real committee (issues/training.py)."""

import pytest
from django.test import TestCase

from authentication.factories import GovernmentWorkerFactory
from authentication.models import Facilitator, GovernmentWorker, User
from grm.utils import reset_sequences
from issues.escalation import escalate_issue
from issues.factories import (
    AdministrativeLevelFactory,
    AdministrativeRegionFactory,
    IssueCategoryFactory,
    IssueDepartmentAdministrativeLevelFactory,
    IssueDepartmentFactory,
    IssueFactory,
    IssueStatusFactory,
)
from issues.models import AdministrativeRegion
from issues.training import (
    add_training_village,
    get_training_top,
    purge_training_data,
    real_issues,
    region_allowed_for,
    regions_visible_to,
    reset_training_password,
    setup_training_area,
    training_accounts,
)


@pytest.mark.django_db
class TrainingAreaTest(TestCase):
    def setUp(self):
        reset_sequences()
        lvl = {n: AdministrativeLevelFactory(name=n) for n in ("pays", "departement", "commune", "arrondissement", "village")}
        self.country = AdministrativeRegionFactory(name="Bénin", administrative_level=lvl["pays"], parent=None)
        dept = AdministrativeRegionFactory(name="Alibori", administrative_level=lvl["departement"], parent=self.country)
        self.commune = AdministrativeRegionFactory(name="Malanville", administrative_level=lvl["commune"], parent=dept)
        arr = AdministrativeRegionFactory(name="Guéné", administrative_level=lvl["arrondissement"], parent=self.commune)
        self.village = AdministrativeRegionFactory(name="Village A", administrative_level=lvl["village"], parent=arr)

        self.ccgp = IssueDepartmentFactory(name="CCGP")
        self.clgp = IssueDepartmentFactory(name="CLGP")
        self.national = IssueDepartmentFactory(name="Comité national")
        at_village = IssueDepartmentAdministrativeLevelFactory(department=self.ccgp, administrative_level=lvl["village"])
        IssueDepartmentAdministrativeLevelFactory(department=self.clgp, administrative_level=lvl["commune"])
        at_country = IssueDepartmentAdministrativeLevelFactory(department=self.national, administrative_level=lvl["pays"])
        self.normal = IssueCategoryFactory(assigned_department=at_village)
        self.sensitive = IssueCategoryFactory(assigned_department=at_country)

        # Real committees
        self.real_ccgp = GovernmentWorkerFactory(department=self.ccgp, administrative_region=self.village).user
        self.real_clgp = GovernmentWorkerFactory(department=self.clgp, administrative_region=self.commune).user
        self.real_national = GovernmentWorkerFactory(department=self.national, administrative_region=self.country).user

        self.status = IssueStatusFactory(name="Acceptée", open_status=True)
        self.passwords = setup_training_area()
        self.top = get_training_top()
        self.villages = list(
            AdministrativeRegion.objects.filter(is_training=True, children__isnull=True).order_by("name")
        )

    def account(self, email):
        return User.objects.get(email=email)

    def issue(self, category, village=None):
        return IssueFactory(
            category=category,
            administrative_region=village or self.villages[0],
            assignee=None,
            status=self.status,
        )

    def test_branch_and_accounts(self):
        assert self.top.name == "FORMATION" and self.top.parent == self.country
        assert [v.name for v in self.villages] == ["Village Formation 1", "Village Formation 2", "Village Formation 3"]
        assert all(r.is_training for r in AdministrativeRegion.objects.filter(id__in=self.top.get_descendant_ids()))
        emails = sorted(self.passwords)
        assert emails == sorted(
            [
                "formation.national@mgp.bj",
                "formation.clgp@mgp.bj",
                "formation.ccgp1@mgp.bj",
                "formation.ccgp2@mgp.bj",
                "formation.ccgp3@mgp.bj",
                "formation.fc@mgp.bj",
                "formation.sc@mgp.bj",
            ]
        )
        assert all(u.is_training_account for u in training_accounts())
        assert GovernmentWorker.objects.get(user__email="formation.national@mgp.bj").administrative_region == self.top
        fc = Facilitator.objects.get(user__email="formation.fc@mgp.bj")
        assert fc.role == "FC" and set(fc.villages.all()) == set(self.villages)
        assert self.account("formation.ccgp1@mgp.bj").check_password(self.passwords["formation.ccgp1@mgp.bj"])

    def test_setup_can_run_again(self):
        assert setup_training_area() == {}
        assert training_accounts().count() == 7
        add_training_village()
        assert AdministrativeRegion.objects.filter(is_training=True, children__isnull=True).count() == 4
        assert self.account("formation.ccgp4@mgp.bj").is_training_account

    def test_normal_issue_goes_to_the_training_village_committee(self):
        assert self.issue(self.normal).get_assignee() == self.account("formation.ccgp1@mgp.bj")

    def test_sensitive_issue_goes_to_the_training_national_committee(self):
        assert self.issue(self.sensitive).get_assignee() == self.account("formation.national@mgp.bj")

    def test_escalation_stays_in_the_training_area(self):
        issue = self.issue(self.normal)
        issue.assignee = issue.get_assignee()
        issue.save()
        assert escalate_issue(issue) == self.account("formation.clgp@mgp.bj")
        assert escalate_issue(issue) == self.account("formation.national@mgp.bj")
        assert escalate_issue(issue) is None  # top of the area: never the real national committee
        assert issue.assignee == self.account("formation.national@mgp.bj")

    def test_no_training_committee_never_falls_back_to_a_real_one(self):
        GovernmentWorker.objects.filter(user__is_training_account=True).delete()
        assert self.issue(self.normal).get_assignee() is None
        assert self.issue(self.sensitive).get_assignee() is None

    def test_real_routing_unchanged(self):
        assert self.issue(self.normal, self.village).get_assignee() == self.real_ccgp
        assert self.issue(self.sensitive, self.village).get_assignee() == self.real_national

    def test_locations_never_mix(self):
        trainee = self.account("formation.fc@mgp.bj")
        assert region_allowed_for(trainee, self.villages[0]) and not region_allowed_for(trainee, self.village)
        assert region_allowed_for(self.real_ccgp, self.village) and not region_allowed_for(self.real_ccgp, self.villages[0])
        assert not regions_visible_to(self.real_national, AdministrativeRegion.objects.all()).filter(is_training=True).exists()
        assert regions_visible_to(trainee, AdministrativeRegion.objects.all()).filter(is_training=True).exists()

    def test_real_issues_filter(self):
        real = self.issue(self.normal, self.village)
        self.issue(self.normal)
        from issues.models import Issue

        assert list(real_issues(Issue.objects.all())) == [real]

    def test_reset_password_only_for_training_accounts(self):
        trainee = self.account("formation.sc@mgp.bj")
        password = reset_training_password(trainee)
        trainee.refresh_from_db()
        assert trainee.check_password(password)
        with pytest.raises(ValueError):
            reset_training_password(self.real_ccgp)

    def test_purge_keeps_the_real_data(self):
        real = self.issue(self.normal, self.village)
        self.issue(self.normal)
        assert purge_training_data() == 1
        from issues.models import Issue

        assert list(Issue.objects.all()) == [real]
        assert training_accounts().count() == 7

        purge_training_data(delete_accounts=True)
        assert training_accounts().count() == 0
        assert not AdministrativeRegion.objects.filter(is_training=True).exists()
        assert Issue.objects.filter(pk=real.pk).exists() and User.objects.filter(pk=self.real_ccgp.pk).exists()


@pytest.mark.django_db
class TrainingAreaIntegrationTest(TrainingAreaTest):
    """Profile, messages and dashboard figures (same fixture)."""

    def test_mobile_profile_flags_training_accounts(self):
        from authentication.mobile import build_mobile_profile as mobile_profile

        trainee = mobile_profile(self.account("formation.ccgp1@mgp.bj"))
        assert trainee["training"] is True
        assert [r["id"] for r in trainee["location"]["regions"]] == [self.villages[0].id]
        national = mobile_profile(self.account("formation.national@mgp.bj"))
        assert {r["id"] for r in national["location"]["regions"]} >= {v.id for v in self.villages}
        assert mobile_profile(self.real_ccgp)["training"] is False

    def test_messages_of_training_issues_are_always_simulated(self):
        from unittest import mock

        from django.test import override_settings

        from grm import messaging
        from issues.models import OutgoingMessage

        send = mock.Mock()
        with override_settings(MESSAGING_MODE="live"):
            entry = messaging.deliver_sms(send, "+22900000000", "x", kind=OutgoingMessage.CITIZEN_NOTIFICATION,
                                          issue=self.issue(self.normal))
            assert entry.status == OutgoingMessage.SIMULATED
            entry = messaging.deliver_sms(send, "+22900000000", "x", kind=OutgoingMessage.CITIZEN_NOTIFICATION,
                                          recipient_user=self.account("formation.fc@mgp.bj"))
            assert entry.status == OutgoingMessage.SIMULATED
        send.assert_not_called()

    def test_dashboard_lists_leave_training_issues_out(self):
        from dashboard.grm.issue_queries import filter_issues

        real = self.issue(self.normal, self.village)
        trainee_issue = self.issue(self.normal)
        admin = User.objects.create_superuser("root", "root@example.com", "x", grm_manager=True)
        from issues.models import Issue

        Issue.objects.update(confirmed=True)
        assert real in filter_issues(admin, {}) and trainee_issue not in filter_issues(admin, {})
        only_training = filter_issues(admin, {"training": "1"})
        assert trainee_issue in only_training and real not in only_training
        manager = User.objects.create_user("manager", "manager@example.com", "x", grm_manager=True)
        assert list(filter_issues(manager, {"training": "1"})) == [real]  # not an administrator: ignored


@pytest.mark.django_db
class TrainingSamplesTest(TrainingAreaTest):
    def setUp(self):
        super().setUp()
        self.resolved = IssueStatusFactory(name="Résolue", final_status=True)
        self.rejected = IssueStatusFactory(name="Rejetée", rejected_status=True)
        self.status.initial_status = True
        self.status.save()
        self.accepted = IssueStatusFactory(name="En cours", open_status=True)
        from issues.factories import IssueSubTypeFactory

        IssueSubTypeFactory()
        self.ccgp.processing_days = 5  # deadline of the village committees
        self.ccgp.save()

    def test_one_example_per_step_inside_the_area(self):
        from issues.deadlines import is_overdue
        from issues.training import generate_training_samples

        issues = generate_training_samples()
        assert len(issues) == 7
        assert all(i.administrative_region.is_training and i.description.startswith("[Exemple]") for i in issues)
        assignees = {i.assignee.email for i in issues}
        assert assignees <= {u.email for u in training_accounts()}
        assert "formation.clgp@mgp.bj" in assignees and "formation.national@mgp.bj" in assignees
        statuses = [i.status for i in issues]
        assert self.resolved in statuses and self.rejected in statuses
        assert any(is_overdue(i) for i in issues)
        from issues.models import Issue

        assert not real_issues(Issue.objects.all()).exists()
