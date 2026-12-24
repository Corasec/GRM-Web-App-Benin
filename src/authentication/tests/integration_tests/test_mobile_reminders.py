"""Reminders from "Committee follow-up" shown in the mobile app, and deadlines sent to the app."""

from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token

from authentication.factories import GovernmentWorkerFactory, UserFactory
from authentication.models import MobileReminder
from grm.tests.base import DashboardTestCase
from issues.deadlines import add_working_days, touch_issues_in_progress
from issues.factories import IssueCategoryFactory, IssueDepartmentFactory, IssueFactory, IssueStatusFactory
from issues.models import Issue


class MobileRemindersTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        self.manager = UserFactory(grm_manager=True, first_name="Awa", last_name="Gestion")
        self.department = IssueDepartmentFactory(name="CCGP", processing_days=3)
        self.committee = UserFactory(phone_number="97000001")
        GovernmentWorkerFactory(user=self.committee, department=self.department, administrative_region=self.root_region)
        self.token = Token.objects.create(user=self.committee).key

    def api(self, method, data=None, token=None):
        return getattr(self.client, method)(
            reverse("authentication:mobile-reminders"),
            data,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Token {token or self.token}",
        )

    @override_settings(MESSAGING_MODE="simulation")
    def test_bulk_reminder_is_left_in_the_app(self):
        url = reverse("dashboard:performance_diagnostics:api_send_bulk_notification")
        self.content_type = "application/json"
        data = {"user_ids": [self.committee.id], "notification_type": "sms", "message": "Merci de traiter vos plaintes"}
        resp = self.post(url, data=data, user=self.manager, ajax=True)

        assert resp.status_code == 200
        reminder = MobileReminder.objects.get()
        assert (reminder.recipient, reminder.sent_by, reminder.message) == (
            self.committee,
            self.manager,
            "Merci de traiter vos plaintes",
        )
        assert "mobile app" in resp.json()["msg"]

    def test_the_app_gets_its_reminders_and_marks_them_read(self):
        mine = MobileReminder.objects.create(recipient=self.committee, sent_by=self.manager, message="Relance")
        MobileReminder.objects.create(recipient=UserFactory(), sent_by=self.manager, message="Pas pour moi")
        old = MobileReminder.objects.create(
            recipient=self.committee, message="Ancienne", read_at=timezone.now() - timedelta(days=40)
        )
        MobileReminder.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=40))

        results = self.api("get").json()["results"]
        assert [r["id"] for r in results] == [mine.id]
        assert results[0]["sent_by"] == "Awa Gestion (GRM manager)" and results[0]["read_at"] is None

        assert self.api("post", {"ids": [mine.id, old.id]}).json() == {"read": 1}
        assert MobileReminder.objects.get(pk=mine.pk).read_at is not None

    def test_reminders_need_a_token(self):
        assert self.client.get(reverse("authentication:mobile-reminders")).status_code == 401

    def test_issue_api_sends_the_deadline(self):
        status = IssueStatusFactory(name="Acceptée", open_status=True)
        issue = IssueFactory(
            assignee=self.committee,
            status=status,
            confirmed=True,
            category=IssueCategoryFactory(processing_days=None),
            administrative_region=self.root_region,
        )
        resp = self.client.get(reverse("issues:list-assigned-issues"), HTTP_AUTHORIZATION=f"Token {self.token}")

        item = next(i for i in resp.json()["results"] if i["id"] == issue.id)
        expected = add_working_days(timezone.localdate(issue.created_date), 3)
        assert item["deadline"] == expected.isoformat()

    def test_changing_a_processing_time_resends_the_issues_in_progress(self):
        status = IssueStatusFactory(name="Acceptée", open_status=True)
        issue = IssueFactory(
            assignee=self.committee,
            status=status,
            confirmed=True,
            category=IssueCategoryFactory(processing_days=None),
            administrative_region=self.root_region,
        )
        Issue.objects.filter(pk=issue.pk).update(updated_date=timezone.now() - timedelta(days=5))

        assert touch_issues_in_progress(department=self.department) == 1
        assert Issue.objects.get(pk=issue.pk).updated_date > timezone.now() - timedelta(minutes=1)
