"""
Attachment files are reached only through permission-checked views: the dashboard view (issue
access + sensitive masking) and the signed link given by the API to the mobile app.
"""

from django.test import override_settings
from django.urls import reverse

from authentication.factories import UserFactory
from grm.constants import ANONYMOUS_CHOICE
from grm.tests.base import DashboardTestCase
from issues.attachment_access import signed_attachment_path
from issues.factories import IssueAttachmentFactory, IssueCategoryFactory, IssueFactory, IssueStatusFactory
from issues.serializers import IssueAttachmentSerializer


class AttachmentAccessTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        self.manager = UserFactory(grm_manager=True)
        self.outsider = UserFactory()
        status = IssueStatusFactory(initial_status=True)
        self.issue = IssueFactory(
            confirmed=True, status=status, assignee=self.manager, administrative_region=self.root_region
        )
        self.attachment = IssueAttachmentFactory(issue=self.issue)
        self.sensitive = IssueFactory(
            confirmed=True,
            status=status,
            assignee=self.manager,
            administrative_region=self.root_region,
            category=IssueCategoryFactory(confidentiality_level=ANONYMOUS_CHOICE),
        )
        self.sensitive_attachment = IssueAttachmentFactory(issue=self.sensitive)

    def dashboard_url(self, attachment):
        return reverse("dashboard:grm:issue_attachment_file", args=[attachment.issue_id, attachment.id])

    # --- dashboard ----------------------------------------------------------------------------

    def test_dashboard_serves_the_file_to_an_authorised_account(self):
        self.client.force_login(self.manager)
        response = self.client.get(self.dashboard_url(self.attachment))

        # (the test storage returns empty files: the headers tell which file is sent)
        assert response.status_code == 200
        assert response["Content-Type"] == "text/plain"
        assert self.attachment.file.name.split("/")[-1] in response["Content-Disposition"]
        assert response["Cache-Control"] == "private, no-store"

    def test_dashboard_refuses_anonymous_and_unrelated_accounts(self):
        assert self.client.get(self.dashboard_url(self.attachment)).status_code == 302  # to login
        self.client.force_login(self.outsider)
        assert self.client.get(self.dashboard_url(self.attachment)).status_code == 403

    def test_dashboard_refuses_a_masked_sensitive_attachment(self):
        self.client.force_login(self.manager)
        assert self.client.get(self.dashboard_url(self.sensitive_attachment)).status_code == 403

    def test_dashboard_refuses_an_attachment_of_another_issue(self):
        self.client.force_login(self.manager)
        url = reverse("dashboard:grm:issue_attachment_file", args=[self.issue.id, self.sensitive_attachment.id])
        assert self.client.get(url).status_code == 404

    def test_detail_links_to_the_protected_view(self):
        html = self.get(
            reverse("dashboard:grm:issue_attachments", args=[self.issue.id]), ajax=True, user=self.manager
        ).content.decode()

        assert self.dashboard_url(self.attachment) in html
        assert "/media/attachments/" not in html

    @override_settings(ATTACHMENTS_ACCEL_PREFIX="/protected-media/")
    def test_behind_nginx_the_file_is_handed_over(self):
        self.client.force_login(self.manager)
        response = self.client.get(self.dashboard_url(self.attachment))

        assert response.status_code == 200
        assert response["X-Accel-Redirect"] == "/protected-media/" + self.attachment.file.name
        assert response.content == b""

    # --- mobile app (signed link) -------------------------------------------------------------

    def test_api_returns_signed_links_ending_with_the_file_name(self):
        data = IssueAttachmentSerializer(self.attachment).data
        name = self.attachment.file.name.split("/")[-1]

        assert data["file"] == data["url"] == signed_attachment_path(self.attachment)
        assert data["file"].endswith("/" + name)
        assert "/media/" not in data["file"]

    def test_signed_link_serves_without_session(self):
        response = self.client.get(signed_attachment_path(self.attachment))

        assert response.status_code == 200
        assert self.attachment.file.name.split("/")[-1] in response["Content-Disposition"]

    def test_altered_or_deleted_signed_link_is_refused(self):
        path = signed_attachment_path(self.attachment)
        token = path.split("/")[2]
        other = signed_attachment_path(self.sensitive_attachment)

        # signature of one attachment with the id of another
        forged = path.replace(token, str(self.sensitive_attachment.id) + token[token.index(":"):])
        assert self.client.get(forged).status_code == 404
        # right token, wrong file name
        assert self.client.get(path.rsplit("/", 1)[0] + "/" + other.rsplit("/", 1)[1]).status_code == 404

        from django.utils import timezone

        self.attachment.deleted_date = timezone.now()
        self.attachment.save()
        assert self.client.get(path).status_code == 404
