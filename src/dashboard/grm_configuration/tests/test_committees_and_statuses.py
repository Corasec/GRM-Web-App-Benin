from datetime import timedelta

from django.contrib.admin.models import LogEntry
from django.urls import reverse
from django.utils import timezone

from authentication.factories import GovernmentWorkerFactory, UserFactory
from grm.tests.base import DashboardTestCase
from issues.deadlines import committee_deadline_impact
from issues.factories import IssueCategoryFactory, IssueDepartmentFactory, IssueFactory, IssueStatusFactory
from issues.models import IssueDepartment, IssueStatus


def url(name, *args):
    return reverse(f"dashboard:grm_configuration:{name}", args=args)


class CommitteeDeadlinesAndStatusesTest(DashboardTestCase):
    """Committee processing times and statuses are edited in the GRM configuration (owner only)."""

    def setUp(self):
        super().setUp()
        self.owner = UserFactory(grm_owner=True)
        self.ccgp = IssueDepartmentFactory(name="CCGP", processing_days=10)
        self.committee = GovernmentWorkerFactory(department=self.ccgp, administrative_region=self.root_region).user
        self.open_status = IssueStatusFactory(name="Acceptée", open_status=True, threshold_days=3)
        self.resolved = IssueStatusFactory(name="Résolue", final_status=True)
        self.category = IssueCategoryFactory(processing_days=None)

    def issue(self, days_ago, **kwargs):
        kwargs.setdefault("category", self.category)
        kwargs.setdefault("status", self.open_status)
        issue = IssueFactory(
            confirmed=True, assignee=self.committee, administrative_region=self.root_region, **kwargs
        )
        type(issue).objects.filter(pk=issue.pk).update(created_date=timezone.now() - timedelta(days=days_ago))
        return issue

    def test_only_the_owner_edits(self):
        manager = UserFactory(grm_manager=True)
        assert self.get(url("committee_update", self.ccgp.pk), user=manager).status_code == 403
        assert self.get(url("status_update", self.open_status.pk), user=manager).status_code == 403
        home = self.get(url("home"), user=self.owner).content.decode()
        assert 'id="committee-deadlines"' in home and 'id="issue-statuses"' in home
        assert url("committee_update", self.ccgp.pk) in home

    def test_impact_counts_issues_in_progress_without_their_own_time(self):
        self.issue(days_ago=8)  # overdue with 3 working days, not with 10
        self.issue(days_ago=1)  # not overdue either way
        self.issue(days_ago=8, status=self.resolved)  # closed
        self.issue(days_ago=8, category=IssueCategoryFactory(processing_days=20))  # own time

        impact = committee_deadline_impact(self.ccgp, 3)

        assert impact == {"in_progress": 2, "newly_overdue": 1, "no_longer_overdue": 0}
        assert committee_deadline_impact(self.ccgp, None)["newly_overdue"] == 0

    def test_reducing_a_deadline_asks_for_confirmation_then_saves_and_traces(self):
        self.issue(days_ago=8)

        first = self.post(url("committee_update", self.ccgp.pk), {"processing_days": 3}, user=self.owner)
        assert first.status_code == 200
        assert 'id="deadline-impact"' in first.content.decode()
        assert IssueDepartment.objects.get(pk=self.ccgp.pk).processing_days == 10

        confirmed = self.post(
            url("committee_update", self.ccgp.pk), {"processing_days": 3, "confirmed": "1"}, user=self.owner
        )
        assert confirmed.status_code == 302
        assert IssueDepartment.objects.get(pk=self.ccgp.pk).processing_days == 3
        entry = LogEntry.objects.get()
        assert entry.user == self.owner and "10 → 3" in entry.change_message

    def test_increasing_a_deadline_saves_directly(self):
        self.issue(days_ago=8)
        resp = self.post(url("committee_update", self.ccgp.pk), {"processing_days": 15}, user=self.owner)
        assert resp.status_code == 302
        assert IssueDepartment.objects.get(pk=self.ccgp.pk).processing_days == 15

    def test_out_of_range_deadline_is_refused(self):
        resp = self.post(url("committee_update", self.ccgp.pk), {"processing_days": 0}, user=self.owner)
        assert resp.status_code == 200
        assert IssueDepartment.objects.get(pk=self.ccgp.pk).processing_days == 10

    def test_status_name_and_threshold(self):
        resp = self.post(
            url("status_update", self.open_status.pk), {"name": "En traitement", "threshold_days": 5}, user=self.owner
        )
        assert resp.status_code == 302
        status = IssueStatus.objects.get(pk=self.open_status.pk)
        assert (status.name, status.threshold_days) == ("En traitement", 5)
        assert "Acceptée → En traitement" in LogEntry.objects.get().change_message

        form_page = self.get(url("status_update", self.resolved.pk), user=self.owner).content.decode()
        assert 'name="threshold_days"' not in form_page  # closed statuses have no threshold

    def test_former_settings_page_redirects(self):
        resp = self.get("/settings/", user=self.owner)
        assert resp.status_code == 302 and resp.url == url("home")
