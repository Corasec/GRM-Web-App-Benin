"""
Excel exports: generic information only (no complainant data, no access code), summaries only on
request by a GRM manager / administrator and never for sensitive issues, aggregated statistics,
national team only, every export logged.
"""

from datetime import timedelta
from io import BytesIO

from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from authentication.factories import UserFactory
from authentication.models import GovernmentWorker
from grm.constants import ANONYMOUS_CHOICE, FACILITATOR_CHOICE, FEMALE_CHOICE, MALE_CHOICE
from grm.tests.base import DashboardTestCase
from issues.factories import (
    AdministrativeRegionFactory,
    CitizenAgeGroupFactory,
    CitizenFactory,
    IssueCategoryFactory,
    IssueDepartmentFactory,
    IssueFactory,
    IssueStatusFactory,
)
from issues.models import DataExport, Issue


class ExcelExportTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        Issue.objects.all().delete()
        self.manager = UserFactory(grm_manager=True)
        self.supervisor = UserFactory(grm_supervisor=True)
        self.committee = UserFactory(first_name="CCGP", last_name="Guilmaro")
        GovernmentWorker.objects.create(
            user=self.committee,
            department=IssueDepartmentFactory(name="CCGP", processing_days=3),
            administrative_region=self.root_region,
        )
        self.open = IssueStatusFactory(initial_status=True, name="Enregistrée")
        self.resolved = IssueStatusFactory(final_status=True, name="Résolue")
        department = AdministrativeRegionFactory(parent=self.root_region, name="Atacora")
        commune = AdministrativeRegionFactory(parent=department, name="Kouandé")
        arrondissement = AdministrativeRegionFactory(parent=commune, name="Guilmaro-arr")
        self.village = AdministrativeRegionFactory(parent=arrondissement, name="Guilmaro")
        self.water = IssueCategoryFactory(name="Eau")
        self.gbv = IssueCategoryFactory(name="VBG", confidentiality_level=ANONYMOUS_CHOICE)

        self.ordinary = self.issue(
            category=self.water, internal_code="ATA-1", tracking_code="SECRET-TRACK-1",
            description="Forage en panne depuis un mois", contact_information="97000000",
        )
        self.sensitive = self.issue(category=self.gbv, internal_code="ATA-2", description="SECRET-GBV-CONTENT")
        self.closed = self.issue(
            category=self.water, internal_code="ATA-3", status=self.resolved, rating=4, created_days_ago=10,
            resolved_after_days=4,
        )

    def issue(self, status=None, created_days_ago=0, resolved_after_days=None, **kwargs):
        kwargs.setdefault("citizen", CitizenFactory(name="SECRET-NAME", gender=FEMALE_CHOICE))
        kwargs.setdefault("contact_medium", FACILITATOR_CHOICE)
        issue = IssueFactory(
            confirmed=True,
            status=status or self.open,
            assignee=self.committee,
            administrative_region=self.village,
            **kwargs,
        )
        moment = timezone.now() - timedelta(days=created_days_ago)
        update = {"created_date": moment, "intake_date": moment}
        if resolved_after_days is not None:
            update["resolution_date"] = moment + timedelta(days=resolved_after_days)
        Issue.objects.filter(id=issue.id).update(**update)
        return issue

    def download(self, url_name, user, query=""):
        self.client.force_login(user)
        response = self.client.get(reverse(url_name) + query)
        return response

    def workbook(self, response):
        assert response.status_code == 200
        assert response["Content-Type"].startswith("application/vnd.openxmlformats")
        return load_workbook(BytesIO(response.content), read_only=True)

    @staticmethod
    def rows(sheet):
        return [list(row) for row in sheet.iter_rows(values_only=True)]

    def all_text(self, workbook):
        return " ".join(
            str(value) for sheet in workbook.worksheets for row in sheet.iter_rows(values_only=True) for value in row
        )

    # --- issue list -------------------------------------------------------------------------------

    def test_issue_list_generic_columns_only(self):
        workbook = self.workbook(self.download("dashboard:grm:export_issues", self.manager))
        header, *rows = self.rows(workbook["Issue list"])

        assert len(rows) == 3
        assert "Summary" not in header and "Access Code" not in header
        line = dict(zip(header, next(row for row in rows if row[0] == "ATA-1")))
        assert (line["Category"], line["Department"], line["Commune"], line["Area"]) == (
            "Eau", "Atacora", "Kouandé", "Guilmaro"
        )
        assert line["Assigned to"] == "CCGP Guilmaro" and line["Level"] == "CCGP"
        text = self.all_text(workbook)
        for secret in ("SECRET-TRACK", "SECRET-NAME", "97000000", "SECRET-GBV-CONTENT", "Forage en panne"):
            assert secret not in text

    def test_days_open_stop_at_closing(self):
        header, *rows = self.rows(self.workbook(self.download("dashboard:grm:export_issues", self.manager))["Issue list"])
        line = dict(zip(header, next(row for row in rows if row[0] == "ATA-3")))

        assert line["Days open"] == 4
        assert line["Closed on"] is not None and line["Deadline"] is None

    def test_filters_and_parameters_sheet(self):
        workbook = self.workbook(
            self.download("dashboard:grm:export_issues", self.manager, f"?category={self.water.id}")
        )
        _header, *rows = self.rows(workbook["Issue list"])
        parameters = dict(self.rows(workbook["Parameters"]))

        assert sorted(row[0] for row in rows) == ["ATA-1", "ATA-3"]
        assert parameters["Category"] == "Eau" and parameters["Rows"] == 2
        log = DataExport.objects.get()
        assert (log.user, log.kind, log.rows, log.filters, log.with_summaries) == (
            self.manager, DataExport.ISSUES, 2, {"category": "Eau"}, False
        )

    def test_summaries_on_request_never_for_sensitive_issues(self):
        workbook = self.workbook(self.download("dashboard:grm:export_issues", self.manager, "?summaries=1"))
        header, *rows = self.rows(workbook["Issue list"])
        by_code = {row[0]: dict(zip(header, row)) for row in rows}

        assert by_code["ATA-1"]["Summary"] == "Forage en panne depuis un mois"
        assert by_code["ATA-2"]["Summary"] == "Confidential content"
        assert "SECRET-GBV-CONTENT" not in self.all_text(workbook)
        assert DataExport.objects.get().with_summaries is True

    def test_supervisor_exports_without_summaries(self):
        workbook = self.workbook(self.download("dashboard:grm:export_issues", self.supervisor, "?summaries=1"))
        header = self.rows(workbook["Issue list"])[0]

        assert "Summary" not in header
        assert DataExport.objects.get().with_summaries is False

    def test_committee_and_plain_accounts_cannot_export(self):
        for user in (self.committee, UserFactory()):
            assert self.download("dashboard:grm:export_issues", user).status_code == 403
            assert self.download("dashboard:diagnostics:export_statistics", user).status_code == 403
        assert not DataExport.objects.exists()

    # --- statistics -------------------------------------------------------------------------------

    def test_statistics_workbook(self):
        young = CitizenAgeGroupFactory(name="18-35")
        self.issue(citizen=CitizenFactory(gender=MALE_CHOICE, age_group=young), contact_medium=ANONYMOUS_CHOICE)
        self.issue(status=self.resolved, rating=5, created_days_ago=3, resolved_after_days=1)
        self.issue(status=self.resolved, rating=0, created_days_ago=3, resolved_after_days=1)

        workbook = self.workbook(self.download("dashboard:diagnostics:export_statistics", self.supervisor))

        names = workbook.sheetnames
        for sheet in ("Key figures", "Trend", "By category", "Deadlines per commune", "Complainants",
                      "Satisfaction", "Mobile app", "Parameters"):
            assert sheet in names
        key_figures = dict(self.rows(workbook["Key figures"])[1:])
        assert key_figures["Issues received"] == 6
        complainants = {(row[0], row[1]): row[2] for row in self.rows(workbook["Complainants"])[1:]}
        assert complainants[("Complainant gender", "Female")] == 5 and complainants[("Complainant gender", "Male")] == 1
        assert complainants[("Age group", "18-35")] == 1
        assert complainants[("Follow-up chosen", "Remain anonymous")] == 1
        assert complainants[("Follow-up chosen", "Receive updates from facilitator")] == 5
        satisfaction = {row[0]: row[1] for row in self.rows(workbook["Satisfaction"])[1:]}
        assert satisfaction["5 / 5"] == 1 and satisfaction["4 / 5"] == 1 and satisfaction["Not rated"] == 1
        assert satisfaction["Average rating"] == 4.5
        assert "SECRET-NAME" not in self.all_text(workbook)
        assert DataExport.objects.get().kind == DataExport.STATISTICS

    def test_buttons(self):
        manager_list = self.get(reverse("dashboard:grm:review_issues"), user=self.manager).content.decode()
        supervisor_list = self.get(reverse("dashboard:grm:review_issues"), user=self.supervisor).content.decode()
        home = self.get(reverse("dashboard:diagnostics:home"), user=self.supervisor).content.decode()

        assert 'id="export-issues"' in manager_list and 'id="export-summaries"' in manager_list
        assert 'id="export-issues"' in supervisor_list and 'id="export-summaries"' not in supervisor_list
        assert 'id="export-statistics"' in home
