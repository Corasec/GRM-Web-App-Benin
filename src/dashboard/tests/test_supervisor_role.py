"""
Supervisor accounts (``grm_supervisor``): read-only follow-up of every issue, statistics, inactive
accounts, reminders; no change to an issue, no GRM set-up, no user management.
"""

import json
from unittest import mock

from django.urls import reverse

from authentication.factories import UserFactory
from authentication.models import User
from grm.tests.base import DashboardTestCase
from issues.factories import IssueFactory, IssueStatusFactory
from issues.models import Comment


class SupervisorRoleTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        self.supervisor = UserFactory(grm_supervisor=True)
        self.manager = UserFactory(grm_manager=True)
        self.initial_status = IssueStatusFactory(initial_status=True)
        IssueStatusFactory(open_status=True)
        self.issue = IssueFactory(
            confirmed=True,
            status=self.initial_status,
            assignee=UserFactory(),
            administrative_region=self.root_region,
            tracking_code="SUP1-1",
        )

    # --- reading -------------------------------------------------------------------------------

    def test_sees_every_issue_in_the_list(self):
        response = self.get(reverse("dashboard:grm:issue_list"), ajax=True, user=self.supervisor)

        assert response.status_code == 200
        assert "SUP1-1" in response.json()["html"]

    def test_opens_the_issue_detail_without_action_controls(self):
        detail = self.get(reverse("dashboard:grm:issue_detail", args=[self.issue.id]), user=self.supervisor)
        buttons = self.get(
            reverse("dashboard:grm:issue_status_buttons", args=[self.issue.id]), ajax=True, user=self.supervisor
        )
        escalate = self.get(
            reverse("dashboard:grm:issue_escalate_buttons", args=[self.issue.id]), ajax=True, user=self.supervisor
        )

        assert detail.status_code == 200
        assert b'id="id_assignee"' not in detail.content
        assert b'id="add_comment"' not in detail.content
        assert buttons.status_code == 200
        assert self.initial_status.name.encode() in buttons.content
        assert b"accept_issue" not in buttons.content
        assert b'id="escalate"' not in escalate.content

    def test_manager_keeps_the_action_controls(self):
        buttons = self.get(
            reverse("dashboard:grm:issue_status_buttons", args=[self.issue.id]), ajax=True, user=self.manager
        )

        assert b"accept_issue" in buttons.content

    # --- writing is refused --------------------------------------------------------------------

    def test_cannot_change_the_issue(self):
        writes = [
            ("dashboard:grm:submit_issue_open_status", {}),
            ("dashboard:grm:add_comment_to_issue", {"comment": "relance"}),
            ("dashboard:grm:escalate_issue", {}),
            ("dashboard:grm:de_escalate_issue", {}),
            ("dashboard:grm:edit_issue", {"assignee": self.manager.id}),
            ("dashboard:grm:submit_issue_research_result", {"research_result": "x"}),
            ("dashboard:grm:submit_issue_reject_reason", {"reject_reason": "x"}),
            ("dashboard:grm:upload_issue_attachment", {}),
        ]
        for name, data in writes:
            with self.subTest(name):
                response = self.post(reverse(name, args=[self.issue.id]), data, ajax=True, user=self.supervisor)
                assert response.status_code == 403, name

        self.issue.refresh_from_db()
        assert self.issue.status == self.initial_status
        assert not Comment.objects.filter(issue=self.issue).exists()

    def test_cannot_start_a_new_issue(self):
        response = self.post(reverse("dashboard:grm:start_new_issue"), {}, user=self.supervisor)

        assert response.status_code == 403

    def test_supervisor_flag_does_not_remove_manager_rights(self):
        both = UserFactory(grm_manager=True, grm_supervisor=True)

        response = self.post(
            reverse("dashboard:grm:submit_issue_open_status", args=[self.issue.id]), {}, ajax=True, user=both
        )

        assert response.status_code == 200

    # --- pages ---------------------------------------------------------------------------------

    def test_opens_the_supervision_dashboard_and_its_data(self):
        page = self.get(reverse("dashboard:performance_diagnostics:dashboard"), user=self.supervisor)
        inactive = self.get(
            reverse("dashboard:performance_diagnostics:api_inactive_users"),
            {"draw": 1, "start": 0, "length": 10},
            ajax=True,
            user=self.supervisor,
        )

        assert page.status_code == 200
        assert inactive.status_code == 200
        # No link to the user management profile from the inactive accounts table.
        assert b"user-management/0/" not in page.content

    def test_can_send_reminders(self):
        committee = UserFactory(phone_number="0197000000")
        self.content_type = "application/json"
        with mock.patch("dashboard.services.send_sms") as send_sms, self.settings(COUNTRY_CALLING_CODE="229"):
            response = self.client_post_json(
                reverse("dashboard:performance_diagnostics:api_send_bulk_notification"),
                {"user_ids": [committee.id], "notification_type": "sms", "message": "Plaintes en attente"},
            )

        assert response.status_code == 200
        send_sms.assert_called_once()

    def client_post_json(self, url, payload):
        self.client.force_login(self.supervisor)
        return self.client.post(
            url, json.dumps(payload), content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )

    def test_no_access_to_setup_and_user_management(self):
        pages = [
            "dashboard:user_management:home",
            "dashboard:settings:main",
            "dashboard:grm_configuration:home",
            "dashboard:mobile_app:home",
        ]
        for name in pages:
            with self.subTest(name):
                assert self.get(reverse(name), user=self.supervisor).status_code == 403, name

    def test_sidebar(self):
        content = self.get(reverse("dashboard:diagnostics:home"), user=self.supervisor).content

        assert reverse("dashboard:performance_diagnostics:dashboard").encode() in content
        assert b"enter-issue" not in content.split(b"</aside>")[0]
        assert reverse("dashboard:user_management:home").encode() not in content
        assert reverse("dashboard:grm_configuration:home").encode() not in content

    # --- creation by a manager -----------------------------------------------------------------

    def test_manager_creates_and_lists_a_supervisor(self):
        response = self.post(
            reverse("dashboard:user_management:create"),
            {
                "user_type": "supervisor",
                "first_name": "Awa",
                "last_name": "Suivi",
                "username": "awa.suivi",
                "email": "awa.suivi@example.org",
                "phone_number": "0197000001",
                "password": "Sup3rvision!2026",
                "confirm_password": "Sup3rvision!2026",
            },
            ajax=True,
            user=self.manager,
        )
        listing = self.get(
            reverse("dashboard:user_management:list_data"), {"user_type": "supervisor"}, ajax=True, user=self.manager
        )

        assert response.json()["success"] is True
        created = User.objects.get(username="awa.suivi")
        assert created.grm_supervisor and not created.grm_manager
        assert b"Awa Suivi" in listing.content
        assert self.manager.get_full_name().encode() not in listing.content
