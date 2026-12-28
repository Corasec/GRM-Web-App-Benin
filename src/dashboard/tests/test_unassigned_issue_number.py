"""An issue not assigned yet has no number (set by the periodic assignment): the list and the detail
page say it is awaiting assignment instead of showing "None"."""

from django.urls import reverse
from django.utils import translation

from authentication.factories import UserFactory
from grm.tests.base import DashboardTestCase
from issues.factories import IssueFactory, IssueStatusFactory


class UnassignedIssueNumberTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        self.manager = UserFactory(grm_manager=True)
        status = IssueStatusFactory(initial_status=True)
        self.waiting = IssueFactory(
            confirmed=True, status=status, assignee=None, internal_code=None,
            administrative_region=self.root_region, tracking_code="WAIT1-1",
        )
        self.numbered = IssueFactory(
            confirmed=True, status=status, internal_code="DDI01-001-7",
            administrative_region=self.root_region, tracking_code="NUM1-1",
        )

    def test_list(self):
        html = self.get(reverse("dashboard:grm:issue_list"), ajax=True, user=self.manager).json()["html"]
        assert "WAIT1-1" in html and "DDI01-001-7" in html
        # Number cell of the row (the rest of the page holds random factory data)
        row = next(r for r in html.split("<tr>") if "WAIT1-1" in r)
        number_cell = row.split("</a>", 1)[0]
        assert "None" not in number_cell
        assert "Awaiting assignment" in number_cell or "En attente d" in number_cell

    def test_french_wording(self):
        with translation.override("fr"):
            assert translation.gettext("Awaiting assignment") == "En attente d'assignation"

    def test_detail(self):
        content = self.get(reverse("dashboard:grm:issue_detail", args=[self.waiting.id]), user=self.manager).content.decode()
        title = content.split("card-title", 1)[1][:300]
        assert "None" not in title
        assert "Awaiting assignment" in title or "En attente d" in title
        content = self.get(reverse("dashboard:grm:issue_detail", args=[self.numbered.id]), user=self.manager).content.decode()
        assert "DDI01-001-7" in content
