"""Committee follow-up page: deadlines kept per commune and mobile app adoption."""

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from authentication.factories import UserFactory
from authentication.models import Facilitator, GovernmentWorker
from dashboard.performance_diagnostics.followup import commune_deadlines, mobile_adoption
from grm.tests.base import DashboardTestCase
from issues.factories import AdministrativeRegionFactory, IssueDepartmentFactory, IssueFactory, IssueStatusFactory
from issues.models import Issue
from releases.models import MobileRelease


class CommuneDeadlinesTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        Issue.objects.all().delete()
        self.manager = UserFactory(grm_manager=True)
        self.committee = UserFactory()
        GovernmentWorker.objects.create(
            user=self.committee,
            department=IssueDepartmentFactory(processing_days=3),
            administrative_region=self.root_region,
        )
        self.status = IssueStatusFactory(initial_status=True)
        department = AdministrativeRegionFactory(parent=self.root_region, name="Atacora")
        self.late_commune = AdministrativeRegionFactory(parent=department, name="Kouandé")
        self.good_commune = AdministrativeRegionFactory(parent=department, name="Natitingou")
        self.late_village = AdministrativeRegionFactory(parent=AdministrativeRegionFactory(parent=self.late_commune))
        self.good_village = AdministrativeRegionFactory(parent=self.good_commune)

    def issue(self, village, days_ago):
        issue = IssueFactory(
            confirmed=True, status=self.status, assignee=self.committee, administrative_region=village
        )
        moment = timezone.now() - timedelta(days=days_ago)
        Issue.objects.filter(id=issue.id).update(created_date=moment, intake_date=moment)

    def test_rolled_up_per_commune_most_overdue_first(self):
        self.issue(self.late_village, 30)
        self.issue(self.late_village, 30)
        self.issue(self.good_village, 0)

        rows = commune_deadlines(self.manager)

        assert [(row["name"], row["department"], row["total"], row["overdue"]) for row in rows] == [
            ("Kouandé", "Atacora", 2, 2),
            ("Natitingou", "Atacora", 1, 0),
        ]

    def test_endpoint_access(self):
        url = reverse("dashboard:performance_diagnostics:api_commune_deadlines")
        self.issue(self.good_village, 0)

        assert self.get(url, ajax=True, user=UserFactory(grm_supervisor=True)).json()["communes"][0]["total"] == 1
        assert self.get(url, ajax=True, user=self.committee).status_code == 403


class MobileAdoptionTest(DashboardTestCase):
    def test_activity_and_versions(self):
        now = timezone.now()
        region = AdministrativeRegionFactory(parent=self.root_region)
        for last_activity, version in ((now - timedelta(days=2), "2.0.3"), (now - timedelta(days=20), "2.0.1"), (None, "")):
            user = UserFactory(last_activity=last_activity, mobile_app_version=version)
            GovernmentWorker.objects.create(user=user, department=IssueDepartmentFactory(), administrative_region=region)
        facilitator = UserFactory(last_activity=now, mobile_app_version="v2.0.3 - 7")
        Facilitator.objects.create(user=facilitator, administrative_region=region)
        MobileRelease.objects.create(version_code=7, version_name="2.0.3", size=1, sha256="x", mandatory=True)

        data = mobile_adoption()
        committees, facilitators = data["accounts"]

        assert data["minimum_version"] == "2.0.3"
        assert (committees["total"], committees["active_7"], committees["active_30"], committees["never"]) == (3, 1, 2, 1)
        assert committees["outdated"] == 2  # 2.0.1 and unknown
        assert (facilitators["total"], facilitators["outdated"]) == (1, 0)
        versions = {row["name"]: row for row in data["versions"]}
        assert versions["2.0.3"]["count"] == 2 and not versions["2.0.3"]["outdated"]
        assert versions["2.0.1"]["outdated"]

    def test_page_shows_the_cards(self):
        page = self.get(
            reverse("dashboard:performance_diagnostics:dashboard"), user=UserFactory(grm_manager=True)
        ).content.decode()
        assert 'id="commune-deadlines"' in page and 'id="mobile-adoption"' in page
