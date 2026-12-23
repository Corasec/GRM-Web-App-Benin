"""
Issue list: page pagination with total, sort, page size, area / overdue filters, PostgreSQL text
search (never on the content of sensitive issues) and a constant number of SQL queries.
"""

from datetime import date, datetime, timedelta

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from authentication.factories import UserFactory
from authentication.models import GovernmentWorker
from grm.constants import ANONYMOUS_CHOICE
from grm.tests.base import DashboardTestCase
from issues.deadlines import filter_overdue, is_overdue
from issues.factories import (
    AdministrativeRegionFactory,
    IssueCategoryFactory,
    IssueDepartmentFactory,
    IssueFactory,
    IssueStatusFactory,
)
from issues.models import Issue


class IssueListTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        Issue.objects.all().delete()
        self.url = reverse("dashboard:grm:issue_list")
        self.manager = UserFactory(grm_manager=True)
        self.status = IssueStatusFactory(initial_status=True)

    def issue(self, **kwargs):
        kwargs.setdefault("confirmed", True)
        kwargs.setdefault("status", self.status)
        kwargs.setdefault("administrative_region", self.root_region)
        return IssueFactory(**kwargs)

    def fetch(self, query=""):
        return self.get(f"{self.url}?{query}", ajax=True, user=self.manager).json()

    # --- pagination and sort ----------------------------------------------------------------------

    def test_page_size_and_out_of_range_page(self):
        for _ in range(30):
            self.issue()

        assert self.fetch()["page_size"] == 25  # default
        data = self.fetch("page_size=50")
        assert (data["page_size"], data["num_pages"], data["end"]) == (50, 1, 30)
        assert self.fetch("page_size=7")["page_size"] == 25  # not offered: default
        assert self.fetch("page_size=10&page=99")["page"] == 3  # last page
        assert self.fetch("page=abc")["page"] == 1

    def test_sort_by_category_both_ways(self):
        self.issue(category=IssueCategoryFactory(name="Zinc"), tracking_code="ZZ-1")
        self.issue(category=IssueCategoryFactory(name="Acier"), tracking_code="AA-1")

        ascending = self.fetch("sort=category")["html"]
        descending = self.fetch("sort=-category")["html"]

        assert ascending.index("AA-1") < ascending.index("ZZ-1")
        assert descending.index("ZZ-1") < descending.index("AA-1")
        assert self.fetch("sort=password")["sort"] == "-intake_date"  # unknown key: default

    def test_query_count_does_not_grow_with_the_rows(self):
        worker = UserFactory()
        GovernmentWorker.objects.create(
            user=worker, department=IssueDepartmentFactory(), administrative_region=self.root_region
        )
        for _ in range(3):
            self.issue(assignee=worker)
        self.client.force_login(self.manager)
        self.client.get(self.url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")  # records the last use once
        with CaptureQueriesContext(connection) as few:
            self.client.get(self.url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        for _ in range(20):
            self.issue(assignee=worker, category=IssueCategoryFactory())
        with CaptureQueriesContext(connection) as many:
            self.client.get(self.url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")

        assert len(many) == len(few)

    # --- filters ----------------------------------------------------------------------------------

    def test_area_filter_includes_the_sub_areas(self):
        department = AdministrativeRegionFactory(parent=self.root_region)
        village = AdministrativeRegionFactory(parent=department)
        elsewhere = AdministrativeRegionFactory(parent=self.root_region)
        self.issue(administrative_region=village, tracking_code="IN-1")
        self.issue(administrative_region=elsewhere, tracking_code="OUT-1")

        html = self.fetch(f"region={department.id}")["html"]

        assert "IN-1" in html and "OUT-1" not in html
        assert self.fetch("region=999999")["total"] == 0

    def test_overdue_filter(self):
        worker = UserFactory()
        GovernmentWorker.objects.create(
            user=worker,
            department=IssueDepartmentFactory(processing_days=3),
            administrative_region=self.root_region,
        )
        late = self.issue(assignee=worker, tracking_code="LATE-1")
        recent = self.issue(assignee=worker, tracking_code="RECENT-1")
        Issue.objects.filter(id=late.id).update(created_date=timezone.now() - timedelta(days=30))

        html = self.fetch("overdue=1")["html"]

        assert "LATE-1" in html and "RECENT-1" not in html
        assert Issue.objects.get(id=late.id).is_overdue and not Issue.objects.get(id=recent.id).is_overdue

    # --- text search ------------------------------------------------------------------------------

    def test_text_search_on_summary_code_and_area(self):
        village = AdministrativeRegionFactory(parent=self.root_region, name="Gbégamey")
        self.issue(description="Les indemnisations du projet ne sont pas versées", tracking_code="T-1")
        self.issue(description="Forage en panne", tracking_code="T-2", administrative_region=village)
        self.issue(description="Autre sujet", tracking_code="T-3")

        assert "T-1" in self.fetch("q=indemnisation")["html"]  # French stemming
        assert "T-1" in self.fetch("q=versées")["html"]
        found = self.fetch("q=Gbégamey")["html"]
        assert "T-2" in found and "T-3" not in found
        assert self.fetch("q=T-3")["total"] == 1

    def test_text_search_never_reads_sensitive_content(self):
        sensitive = IssueCategoryFactory(confidentiality_level=ANONYMOUS_CHOICE)
        self.issue(category=sensitive, description="harcèlement par un agent", tracking_code="VBG-1")
        self.issue(description="harcèlement sur le chantier", tracking_code="ORD-1")

        html = self.fetch("q=harcèlement")["html"]

        assert "ORD-1" in html and "VBG-1" not in html
        assert "VBG-1" in self.fetch("q=VBG-1")["html"]  # still found by its code


class FilterOverdueTest(DashboardTestCase):
    """The SQL filter gives exactly the issues the Python rule (is_overdue) marks as overdue."""

    def test_same_result_as_the_python_rule(self):
        Issue.objects.all().delete()
        open_status = IssueStatusFactory(initial_status=True)
        closed = IssueStatusFactory(final_status=True)
        rejected = IssueStatusFactory(rejected_status=True)
        committees = []
        for days in (3, 5, 0):
            user = UserFactory()
            GovernmentWorker.objects.create(
                user=user,
                department=IssueDepartmentFactory(processing_days=days),
                administrative_region=self.root_region,
            )
            committees.append(user)
        categories = [IssueCategoryFactory(), IssueCategoryFactory(processing_days=10)]
        no_committee = UserFactory()

        now = timezone.now()
        for n, ago in enumerate(range(0, 40, 2)):
            for assignee in committees + [no_committee]:
                for category in categories:
                    for status in (open_status, closed, rejected):
                        issue = IssueFactory(
                            confirmed=True,
                            assignee=assignee,
                            category=category,
                            status=status,
                            administrative_region=self.root_region,
                        )
                        created = now - timedelta(days=ago, hours=n)
                        escalated = created + timedelta(days=ago // 2) if n % 3 == 0 else None
                        Issue.objects.filter(id=issue.id).update(created_date=created, escalated_date=escalated)

        issues = list(Issue.objects.select_related("category", "status", "assignee__governmentworker__department"))
        for today in [timezone.localdate() + timedelta(days=k) for k in range(0, 8)] + [date(2026, 1, 5)]:
            with self.subTest(today=today):
                expected = {i.id for i in issues if is_overdue(i, today=today)}
                got = set(filter_overdue(Issue.objects.all(), today=today).values_list("id", flat=True))
                assert got == expected
        assert any(is_overdue(i) for i in issues)
