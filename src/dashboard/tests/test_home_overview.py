"""
Home overview: key figures, breakdowns, area drill-down, trend and overdue issues, computed in SQL
for the issues the account may see, with the filters of the issue list.
"""

from datetime import timedelta

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from authentication.factories import UserFactory
from authentication.models import GovernmentWorker
from dashboard.diagnostics.overview import home_overview
from grm.tests.base import DashboardTestCase
from issues.factories import (
    AdministrativeRegionFactory,
    IssueCategoryFactory,
    IssueDepartmentFactory,
    IssueFactory,
    IssueStatusFactory,
)
from issues.models import Issue


class HomeOverviewTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        Issue.objects.all().delete()
        self.manager = UserFactory(grm_manager=True)
        self.open = IssueStatusFactory(initial_status=True, name="Enregistrée")
        self.resolved = IssueStatusFactory(final_status=True, name="Résolue")
        self.rejected = IssueStatusFactory(rejected_status=True, name="Rejetée")
        self.committee = UserFactory()
        GovernmentWorker.objects.create(
            user=self.committee,
            department=IssueDepartmentFactory(name="CCGP", processing_days=3),
            administrative_region=self.root_region,
        )
        self.department = AdministrativeRegionFactory(parent=self.root_region, name="Atacora")
        self.commune = AdministrativeRegionFactory(parent=self.department, name="Kouandé")
        self.village = AdministrativeRegionFactory(parent=self.commune, name="Guilmaro")
        self.other_department = AdministrativeRegionFactory(parent=self.root_region, name="Borgou")

    def issue(self, status=None, region=None, created_days_ago=0, resolved_after_days=None, **kwargs):
        kwargs.setdefault("assignee", self.committee)
        issue = IssueFactory(
            confirmed=True,
            status=status or self.open,
            administrative_region=region or self.village,
            **kwargs,
        )
        moment = timezone.now() - timedelta(days=created_days_ago)
        update = {"created_date": moment, "intake_date": moment}
        if resolved_after_days is not None:
            update["resolution_date"] = moment + timedelta(days=resolved_after_days)
        Issue.objects.filter(id=issue.id).update(**update)
        return issue

    def test_key_figures(self):
        self.issue(created_days_ago=20)  # open and overdue (3 working days)
        self.issue()  # open, on time
        self.issue(status=self.resolved, created_days_ago=10, resolved_after_days=4)
        self.issue(status=self.resolved, created_days_ago=10, resolved_after_days=2)
        self.issue(status=self.rejected, created_days_ago=10, resolved_after_days=1)

        kpis = home_overview(self.manager, {})["kpis"]

        assert (kpis["total"], kpis["open"], kpis["resolved"], kpis["rejected"], kpis["overdue"]) == (5, 2, 2, 1, 1)
        assert kpis["average_resolution_days"] == 3.0  # resolved only, rejected not counted
        assert kpis["resolution_rate"] == 40

    def test_breakdowns_sorted_by_volume_and_filtered(self):
        roads = IssueCategoryFactory(name="Routes")
        water = IssueCategoryFactory(name="Eau")
        for _ in range(3):
            self.issue(category=water)
        self.issue(category=roads)

        data = home_overview(self.manager, {})
        assert [(row["name"], row["count"]) for row in data["categories"]] == [("Eau", 3), ("Routes", 1)]
        assert data["levels"] == [{"id": self.committee.governmentworker.department_id, "name": "CCGP", "count": 4}]

        filtered = home_overview(self.manager, {"category": str(roads.id)})
        assert filtered["kpis"]["total"] == 1

    def test_area_roll_up_and_drill_down(self):
        self.issue(region=self.village)
        self.issue(region=self.village)
        self.issue(region=self.other_department)

        country = home_overview(self.manager, {})
        assert [(row["name"], row["count"], row["has_children"]) for row in country["areas"]] == [
            ("Atacora", 2, True),
            ("Borgou", 1, False),
        ]
        assert [step["id"] for step in country["area_path"]] == [self.root_region.id]

        department = home_overview(self.manager, {"region": str(self.department.id)})
        assert [(row["name"], row["count"]) for row in department["areas"]] == [("Kouandé", 2)]
        assert department["kpis"]["total"] == 2
        assert [step["name"] for step in department["area_path"]][1:] == ["Atacora"]

    def test_trend_counts_every_received_issue(self):
        for days in (1, 8, 15, 40):
            self.issue(created_days_ago=days)
        self.issue(status=self.resolved, created_days_ago=20, resolved_after_days=5)

        trend = home_overview(self.manager, {})["trend"]
        assert trend["unit"] == "week"
        assert sum(trend["received"]) == 5 and sum(trend["resolved"]) == 1
        assert len(trend["labels"]) == len(trend["received"]) == len(trend["resolved"])

        self.issue(created_days_ago=400)
        assert home_overview(self.manager, {})["trend"]["unit"] == "month"

    def test_overdue_list_most_late_first(self):
        late = self.issue(created_days_ago=30)
        later = self.issue(created_days_ago=60)
        self.issue()

        rows = home_overview(self.manager, {})["overdue"]

        assert [row["id"] for row in rows] == [later.id, late.id]
        assert rows[0]["working_days_late"] > rows[1]["working_days_late"] > 0
        assert "description" not in rows[0]  # generic information only

    def test_overdue_list_accounts_for_category_deadlines(self):
        # Same reception date, but a category with a longer processing time is less late.
        slow = IssueCategoryFactory(processing_days=15)
        long_deadline = self.issue(created_days_ago=30, category=slow)
        short_deadline = self.issue(created_days_ago=30)

        rows = home_overview(self.manager, {})["overdue"]

        assert [row["id"] for row in rows] == [short_deadline.id, long_deadline.id]

    def test_age_of_the_issues_in_progress(self):
        self.issue()  # 0-3 days, on time
        self.issue(created_days_ago=20)  # 11-30 days, overdue
        self.issue(created_days_ago=45)  # more than 30 days, overdue
        self.issue(status=self.resolved, created_days_ago=45, resolved_after_days=1)  # closed: not counted

        aging = home_overview(self.manager, {})["aging"]

        assert [(row["on_time"], row["late"]) for row in aging] == [(1, 0), (0, 0), (0, 1), (0, 1)]

    def test_deadlines_kept_per_level(self):
        national = UserFactory()
        GovernmentWorker.objects.create(
            user=national,
            department=IssueDepartmentFactory(name="Comité national", processing_days=5),
            administrative_region=self.root_region,
        )
        self.issue(status=self.resolved, created_days_ago=20, resolved_after_days=1)  # on time (3 days)
        self.issue(status=self.resolved, created_days_ago=20, resolved_after_days=15)  # late
        self.issue(created_days_ago=20)  # open, overdue
        self.issue(assignee=national, status=self.rejected, created_days_ago=3, resolved_after_days=1)

        rows = {row["name"]: row for row in home_overview(self.manager, {})["deadlines_by_level"]}

        assert (rows["CCGP"]["closed"], rows["CCGP"]["closed_on_time"], rows["CCGP"]["on_time_rate"]) == (2, 1, 50)
        assert (rows["CCGP"]["open"], rows["CCGP"]["overdue"]) == (1, 1)
        assert rows["Comité national"]["on_time_rate"] == 100

    def test_escalations_and_appeals(self):
        clgp = UserFactory()
        GovernmentWorker.objects.create(
            user=clgp, department=IssueDepartmentFactory(name="CLGP"), administrative_region=self.root_region
        )
        escalated = self.issue(assignee=clgp)
        Issue.objects.filter(id=escalated.id).update(escalated_date=timezone.now())
        self.issue(appeal_status=True)
        self.issue()

        data = home_overview(self.manager, {})["escalations"]

        assert (data["escalated"], data["appeals"]) == (1, 1)
        assert [(row["name"], row["count"]) for row in data["now_at"]] == [("CLGP", 1)]

    def test_committee_account_sees_only_its_issues(self):
        self.issue()
        self.issue(assignee=UserFactory())

        assert home_overview(self.committee, {})["kpis"]["total"] == 1
        assert home_overview(UserFactory(), {})["kpis"]["total"] == 0

    def test_query_count_does_not_grow_with_the_data(self):
        self.issue(created_days_ago=30)  # one overdue issue, as below
        with CaptureQueriesContext(connection) as few:
            home_overview(self.manager, {})
        for n in range(15):
            self.issue(
                category=IssueCategoryFactory(),
                region=AdministrativeRegionFactory(parent=self.commune),
                created_days_ago=n * 3,
            )
        with CaptureQueriesContext(connection) as many:
            home_overview(self.manager, {})

        assert len(many) == len(few)

    def test_endpoint(self):
        url = reverse("dashboard:diagnostics:home_statistics")
        self.issue()

        assert self.get(url, ajax=True, authorized=False).status_code != 200
        supervisor = UserFactory(grm_supervisor=True)
        data = self.get(url, ajax=True, user=supervisor).json()
        assert data["kpis"]["total"] == 1

        page = self.get(reverse("dashboard:diagnostics:home"), user=self.manager).content.decode()
        assert 'id="kpi-total"' in page and "mapbox" not in page.lower()
