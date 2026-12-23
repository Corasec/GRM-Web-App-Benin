"""
Sensitive issues (category marked "Sensitive") on the dashboard: generic information only for every
account; superusers and the national committee reveal the content with their password, for a
limited time, and every reveal is logged (read by the administrator only).
"""

from django.urls import reverse

from authentication.factories import UserFactory
from authentication.models import GovernmentWorker
from grm.constants import ANONYMOUS_CHOICE
from grm.tests.base import DashboardTestCase
from issues.confidentiality import REVEAL_SESSION_KEY
from issues.factories import (
    CommentFactory,
    IssueAttachmentFactory,
    IssueCategoryFactory,
    IssueDepartmentFactory,
    IssueFactory,
    IssueStatusFactory,
)
from issues.models import SensitiveDataAccess

PASSWORD = "Reveal-2026!"


class SensitiveIssueMaskingTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        self.national = UserFactory()
        self.national.set_password(PASSWORD)
        self.national.save()
        GovernmentWorker.objects.create(
            user=self.national, department=IssueDepartmentFactory(), administrative_region=self.root_region
        )
        self.admin = UserFactory(grm_manager=True, is_superuser=True, is_staff=True)
        self.admin.set_password(PASSWORD)
        self.admin.save()
        self.manager = UserFactory(grm_manager=True)
        self.manager.set_password(PASSWORD)
        self.manager.save()
        self.supervisor = UserFactory(grm_supervisor=True)
        self.supervisor.set_password(PASSWORD)
        self.supervisor.save()

        status = IssueStatusFactory(initial_status=True)
        self.sensitive = IssueFactory(
            confirmed=True,
            status=status,
            category=IssueCategoryFactory(confidentiality_level=ANONYMOUS_CHOICE, name="Type 4.2 VBG"),
            assignee=self.national,
            administrative_region=self.root_region,
            tracking_code="VBG1-1",
            description="SECRET-DESCRIPTION",
            research_result="SECRET-RESULT",
        )
        CommentFactory(issue=self.sensitive, comment="SECRET-COMMENT", user=self.national)
        IssueAttachmentFactory(issue=self.sensitive, description="SECRET-ATTACHMENT")
        self.ordinary = IssueFactory(
            confirmed=True,
            status=status,
            assignee=self.national,
            administrative_region=self.root_region,
            tracking_code="ORD1-1",
            description="ORDINARY-DESCRIPTION",
        )

    def detail(self, user, issue=None):
        return self.get(reverse("dashboard:grm:issue_detail", args=[(issue or self.sensitive).id]), user=user)

    def reveal(self, user, password=PASSWORD, issue=None):
        self.client.force_login(user)
        return self.client.post(
            reverse("dashboard:grm:reveal_sensitive_issue_content", args=[(issue or self.sensitive).id]),
            {"password": password},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

    # --- masked by default ---------------------------------------------------------------------

    def test_list_shows_the_issue_but_not_its_content(self):
        html = self.get(reverse("dashboard:grm:issue_list"), ajax=True, user=self.manager).json()["html"]

        assert "VBG1-1" in html and "Type 4.2 VBG" in html
        assert "SECRET-DESCRIPTION" not in html
        assert "ORDINARY-DESCRIPTION" in html

    def test_detail_masks_the_content_for_every_account(self):
        for user in (self.manager, self.supervisor, self.admin, self.national):
            with self.subTest(user=user.id):
                content = self.detail(user).content.decode()
                assert "Type 4.2 VBG" in content
                for secret in ("SECRET-DESCRIPTION", "SECRET-RESULT", "SECRET-COMMENT"):
                    assert secret not in content

    def test_comments_and_attachments_are_masked(self):
        comments = self.get(
            reverse("dashboard:grm:issue_comments", args=[self.sensitive.id]), ajax=True, user=self.manager
        ).content.decode()
        attachments = self.get(
            reverse("dashboard:grm:issue_attachments", args=[self.sensitive.id]), ajax=True, user=self.manager
        ).content.decode()

        assert "SECRET-COMMENT" not in comments
        assert "SECRET-ATTACHMENT" not in attachments
        assert "test" not in attachments  # file name and link hidden too

    def test_ordinary_issue_is_not_masked(self):
        content = self.detail(self.manager, issue=self.ordinary).content.decode()

        assert "ORDINARY-DESCRIPTION" in content
        assert 'id="sensitive-banner"' not in content

    def test_reveal_button_only_for_admin_and_national_committee(self):
        assert 'id="reveal-content"' in self.detail(self.admin).content.decode()
        assert 'id="reveal-content"' in self.detail(self.national).content.decode()
        assert 'id="reveal-content"' not in self.detail(self.manager).content.decode()
        assert 'id="reveal-content"' not in self.detail(self.supervisor).content.decode()

    # --- reveal --------------------------------------------------------------------------------

    def test_supervisor_and_plain_manager_cannot_reveal(self):
        assert self.reveal(self.supervisor).status_code == 403
        assert self.reveal(self.manager).status_code == 403
        assert not SensitiveDataAccess.objects.exists()

    def test_wrong_password_reveals_nothing(self):
        response = self.reveal(self.admin, password="wrong-password")

        assert response.json()["success"] is False
        assert not SensitiveDataAccess.objects.exists()
        assert "SECRET-DESCRIPTION" not in self.detail(self.admin).content.decode()

    def test_reveal_shows_the_content_and_is_logged(self):
        for user in (self.admin, self.national):
            with self.subTest(user=user.id):
                response = self.reveal(user)

                assert response.json()["success"] is True
                content = self.detail(user).content.decode()
                assert "SECRET-DESCRIPTION" in content and "SECRET-RESULT" in content
                assert "SECRET-COMMENT" in content
                access = SensitiveDataAccess.objects.filter(user=user, issue=self.sensitive).get()
                assert access.kind == SensitiveDataAccess.CONTENT

    def test_reveal_expires(self):
        self.reveal(self.admin)
        session = self.client.session
        revealed = session[REVEAL_SESSION_KEY]
        revealed[str(self.sensitive.id)] -= 16 * 60
        session[REVEAL_SESSION_KEY] = revealed
        session.save()

        content = self.client.get(reverse("dashboard:grm:issue_detail", args=[self.sensitive.id])).content
        assert b"SECRET-DESCRIPTION" not in content

    def test_reveal_refused_on_an_ordinary_issue(self):
        assert self.reveal(self.admin, issue=self.ordinary).status_code == 403

    def test_complainant_reveal_is_logged(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("dashboard:grm:get_sensitive_issue_data"),
            {"password": PASSWORD, "id": self.ordinary.id},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        assert response.status_code == 200
        access = SensitiveDataAccess.objects.get()
        assert (access.user, access.issue, access.kind) == (self.admin, self.ordinary, SensitiveDataAccess.COMPLAINANT)

    # --- log readable by the administrator only ------------------------------------------------

    def test_access_log_is_admin_only(self):
        self.reveal(self.admin)
        url = reverse("admin:issues_sensitivedataaccess_changelist")

        self.client.force_login(self.admin)
        assert self.client.get(url).status_code == 200

        staff_manager = UserFactory(grm_manager=True, is_staff=True)
        self.client.force_login(staff_manager)
        assert self.client.get(url).status_code == 403
