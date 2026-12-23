from datetime import timedelta
from io import BytesIO

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from authentication.factories import UserFactory
from authentication.models import Facilitator, GovernmentWorker
from dashboard.user_management.constants import (
    CASE_MANAGER_CHOICE,
    FACILITATOR_CHOICE,
    GRM_MANAGER_CHOICE,
)
from grm.tests.base import DashboardTestCase
from issues.factories import AdministrativeRegionFactory, IssueDepartmentFactory
from issues.models import DataExport
from releases.models import MobileRelease


class UserListViewTest(DashboardTestCase):
    """Tests for UserListView"""

    def setUp(self):
        super().setUp()
        self.manager = UserFactory(grm_manager=True)
        self.normal_user = UserFactory()
        self.department = IssueDepartmentFactory()

        # Create different types of users
        self.grm_manager_user = UserFactory(grm_manager=True)

        self.case_manager_user = UserFactory()
        GovernmentWorker.objects.create(
            user=self.case_manager_user,
            department=self.department,
            administrative_region=self.root_region,
        )

        self.facilitator_user = UserFactory()
        Facilitator.objects.create(
            user=self.facilitator_user,
            administrative_region=self.root_region,
        )

        self.url = reverse("dashboard:user_management:list")

    def test_access_denied_without_ajax(self):
        """View should return 404 without AJAX header"""
        resp = self.get(self.url, user=self.manager)
        assert resp.status_code == 404

    def test_access_denied_for_non_manager(self):
        """Non-GRM Manager cannot access even with AJAX"""
        resp = self.get(self.url, user=self.normal_user, ajax=True)
        assert resp.status_code == 403

    def data(self, user_type, **params):
        resp = self.get(
            reverse("dashboard:user_management:list_data"),
            data={"user_type": user_type, **params},
            user=self.manager,
            ajax=True,
        )
        assert resp.status_code == 200
        return resp.json()

    def ids(self, user_type, **params):
        return [row["id"] for row in self.data(user_type, **params)["data"]]

    def test_shell_has_the_columns_of_the_tab(self):
        resp = self.get(f"{self.url}?user_type={CASE_MANAGER_CHOICE}", user=self.manager, ajax=True)
        assert resp.status_code == 200
        html = resp.content.decode()
        assert 'data-key="committee"' in html and 'data-key="version"' in html
        assert 'id="user-committee"' in html

    def test_data_requires_ajax_and_manager(self):
        url = reverse("dashboard:user_management:list_data")
        assert self.get(url, user=self.manager).status_code == 404
        assert self.get(url, user=self.normal_user, ajax=True).status_code == 403

    def test_list_grm_managers(self):
        ids = self.ids(GRM_MANAGER_CHOICE)
        assert self.grm_manager_user.id in ids
        assert self.case_manager_user.id not in ids
        assert self.facilitator_user.id not in ids

    def test_list_case_managers(self):
        data = self.data(CASE_MANAGER_CHOICE)
        assert [row["id"] for row in data["data"]] == [self.case_manager_user.id]
        assert data["data"][0]["committee"] == self.department.name
        assert data["recordsTotal"] == data["recordsFiltered"] == 1

    def test_list_facilitators_with_covered_villages(self):
        facilitator = Facilitator.objects.get(user=self.facilitator_user)
        facilitator.villages.set(
            [
                AdministrativeRegionFactory(parent=self.root_region),
                AdministrativeRegionFactory(parent=self.root_region),
            ]
        )
        rows = self.data(FACILITATOR_CHOICE)["data"]
        assert [row["id"] for row in rows] == [self.facilitator_user.id]
        assert rows[0]["villages"] == 2

    def test_paginated_by_the_server(self):
        for index in range(30):
            GovernmentWorker.objects.create(
                user=UserFactory(first_name=f"Comite{index:02d}"),
                department=self.department,
                administrative_region=AdministrativeRegionFactory(parent=self.root_region),
            )
        data = self.data(CASE_MANAGER_CHOICE, start=25, length=25)
        assert data["recordsTotal"] == 31
        assert len(data["data"]) == 6

    def test_filters_activity_status_area_and_version(self):
        now = timezone.now()
        commune = AdministrativeRegionFactory(parent=self.root_region)

        def committee(**fields):
            user = UserFactory(**fields)
            village = AdministrativeRegionFactory(parent=commune)
            GovernmentWorker.objects.create(user=user, department=self.department, administrative_region=village)
            return user

        recent = committee(last_seen=now - timedelta(days=1), mobile_app_version="2.0.3")
        old = committee(last_seen=now - timedelta(days=45), mobile_app_version="2.0.1")
        gone = committee(is_active=False)
        MobileRelease.objects.create(version_name="2.0.3", version_code=3, mandatory=True, apk="apk/x.apk", size=1, sha256="0" * 64)

        assert self.ids(CASE_MANAGER_CHOICE, activity="active") == [recent.id]
        assert self.ids(CASE_MANAGER_CHOICE, activity="inactive") == [old.id]
        assert set(self.ids(CASE_MANAGER_CHOICE, activity="never")) == {gone.id, self.case_manager_user.id}
        assert self.ids(CASE_MANAGER_CHOICE, status="deactivated") == [gone.id]
        assert set(self.ids(CASE_MANAGER_CHOICE, region=commune.id)) == {recent.id, old.id, gone.id}
        assert self.ids(CASE_MANAGER_CHOICE, version="outdated") == [old.id]
        assert self.ids(CASE_MANAGER_CHOICE, version="up_to_date") == [recent.id]
        assert self.ids(CASE_MANAGER_CHOICE, q=recent.last_name) == [recent.id]

    def test_sort_by_last_use_puts_never_used_first(self):
        now = timezone.now()
        seen = UserFactory(last_seen=now)
        GovernmentWorker.objects.create(
            user=seen, department=self.department, administrative_region=AdministrativeRegionFactory(parent=self.root_region)
        )
        # column 4 = last use in the committee tab
        assert self.ids(CASE_MANAGER_CHOICE, **{"order[0][column]": 4, "order[0][dir]": "asc"}) == [
            self.case_manager_user.id,
            seen.id,
        ]

    def test_excel_export_of_the_filtered_list_without_contacts(self):
        self.case_manager_user.phone_number = "01 97 00 00 01"
        self.case_manager_user.save()
        resp = self.get(
            reverse("dashboard:user_management:list_export"),
            data={"user_type": CASE_MANAGER_CHOICE, "status": "active"},
            user=self.manager,
        )
        assert resp.status_code == 200
        sheet = load_workbook(BytesIO(resp.content)).active
        values = [[cell.value for cell in row] for row in sheet.iter_rows()]
        assert len(values) == 2
        flat = " ".join(str(v) for row in values for v in row if v)
        assert self.case_manager_user.name in flat
        assert "97 00 00 01" not in flat and self.case_manager_user.email not in flat
        export = DataExport.objects.get()
        assert (export.kind, export.rows, export.user) == (DataExport.USERS, 1, self.manager)
        assert export.filters == {"user_type": CASE_MANAGER_CHOICE, "status": "active"}

    def test_export_refused_to_non_manager(self):
        resp = self.get(
            reverse("dashboard:user_management:list_export"), data={"user_type": "grm_manager"}, user=self.normal_user
        )
        assert resp.status_code in (302, 403)
        assert not DataExport.objects.exists()

    def test_query_count_does_not_grow_with_the_rows(self):
        def add(count):
            for _ in range(count):
                facilitator = Facilitator.objects.create(
                    user=UserFactory(), administrative_region=AdministrativeRegionFactory(parent=self.root_region)
                )
                facilitator.villages.add(AdministrativeRegionFactory(parent=self.root_region))

        self.data(FACILITATOR_CHOICE)  # records the last use of the manager once
        add(2)
        with CaptureQueriesContext(connection) as few:
            self.data(FACILITATOR_CHOICE)
        add(20)
        with CaptureQueriesContext(connection) as many:
            self.data(FACILITATOR_CHOICE)
        assert len(many) == len(few)
