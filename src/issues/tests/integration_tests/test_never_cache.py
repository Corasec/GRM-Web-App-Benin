from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from authentication.factories import UserFactory
from issues.factories import IssueFactory


@override_settings(ALLOWED_HOSTS=["*"])
class NeverCacheTest(TestCase):
    """No list nor history kept in the phone HTTP cache: it served old ones without asking."""

    def setUp(self):
        self.user = UserFactory()
        self.client = APIClient(SERVER_NAME="127.0.0.1")
        self.client.force_authenticate(self.user)

    def assert_never_cached(self, response):
        cache_control = response.headers.get("Cache-Control", "")
        for directive in ("no-cache", "no-store", "must-revalidate", "max-age=0"):
            assert directive in cache_control, cache_control
        assert response.headers.get("Expires")

    def test_issue_lists_are_never_cached(self):
        for url in ("/issues/assignee/", "/issues/reporter/"):
            response = self.client.get(url, HTTP_APP_VERSION="2.1.0")
            assert response.status_code == 200, (url, response.status_code)
            self.assert_never_cached(response)

    def test_history_of_an_issue_is_never_cached(self):
        issue = IssueFactory(reporter=self.user)
        response = self.client.get(f"/issues/{issue.id}/comments/", HTTP_APP_VERSION="2.1.0")
        assert response.status_code == 200
        self.assert_never_cached(response)
