from django.urls import reverse

from dashboard.diagnostics.views import HomeFormView
from grm.tests.base import DashboardTestCase


class HomeFormViewTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("dashboard:diagnostics:home")

    def test_auth_permission(self):
        response = self.get(self.url, authorized=False)

        assert response.status_code == 302

    def test_context_data(self):
        response = self.get(self.url)
        context_data = response.context_data

        assert response.status_code == 200
        assert context_data["title"] == HomeFormView.title == "Diagnostics"
        assert context_data["active_level1"] == HomeFormView.active_level1 == "diagnostics"
        assert context_data["active_level2"] == HomeFormView.active_level2 is None
        assert context_data["breadcrumb"] == HomeFormView.breadcrumb is None
        assert isinstance(context_data["view"], HomeFormView)

    def test_no_legacy_couchdb_update_button(self):
        # The "Update data" button ran the CouchDB ETL (etl_fetch_issue_data), which can create or
        # overwrite issues, users and levels from the deprecated CouchDB database.
        from django.urls import NoReverseMatch

        response = self.get(self.url)

        assert response.status_code == 200
        assert b"update_issue_data" not in response.content
        try:
            reverse("dashboard:diagnostics:update_issues_data")
        except NoReverseMatch:
            pass
        else:
            raise AssertionError("the update-issues-data URL must not exist anymore")
