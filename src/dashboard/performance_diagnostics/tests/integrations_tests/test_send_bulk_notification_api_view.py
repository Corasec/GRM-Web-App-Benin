from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse

from authentication.factories import (
    FacilitatorFactory,
    GovernmentWorkerFactory,
    UserFactory,
)
from grm.tests.base import DashboardTestCase
from issues.models import OutgoingMessage


class SendBulkNotificationAPIViewTest(DashboardTestCase):
    """Reminders to inactive accounts: by SMS only, simulated unless MESSAGING_MODE is live, logged."""

    def setUp(self):
        super().setUp()
        self.manager = UserFactory(grm_manager=True)
        self.normal_user = UserFactory()
        self.url = reverse("dashboard:performance_diagnostics:api_send_bulk_notification")
        self.content_type = "application/json"

        self.committee = UserFactory(phone_number="97000001")
        GovernmentWorkerFactory(user=self.committee, administrative_region=self.root_region)
        self.facilitator = UserFactory(phone_number="0197000002")
        FacilitatorFactory(user=self.facilitator, administrative_region=self.root_region)
        self.no_phone = UserFactory(phone_number="")
        GovernmentWorkerFactory(user=self.no_phone, administrative_region=self.root_region)

    def send(self, user_ids, message="Please check your assigned issues.", user=None, **extra):
        data = {"user_ids": user_ids, "notification_type": "sms", "message": message, **extra}
        return self.post(self.url, data=data, user=user or self.manager, ajax=True)

    @patch("dashboard.services.send_sms")
    def test_sms_sent_and_logged(self, mock_send_sms):
        resp = self.send([self.committee.id, self.facilitator.id])

        assert resp.status_code == 200
        assert mock_send_sms.call_count == 2
        logs = OutgoingMessage.objects.filter(kind=OutgoingMessage.COMMITTEE_REMINDER)
        assert sorted(logs.values_list("status", flat=True)) == ["sent", "sent"]
        assert set(logs.values_list("sent_by", flat=True)) == {self.manager.id}
        assert "sent successfully" in resp.json()["msg"]

    @override_settings(MESSAGING_MODE="simulation")
    @patch("dashboard.services.send_sms")
    def test_simulation_sends_nothing_and_says_so(self, mock_send_sms):
        resp = self.send([self.committee.id, self.facilitator.id, self.no_phone.id])

        assert resp.status_code == 200
        mock_send_sms.assert_not_called()
        msg = resp.json()["msg"]
        assert "Simulation mode: no SMS was sent" in msg and "2 reminder(s)" in msg and "1 user(s) skipped" in msg
        statuses = sorted(OutgoingMessage.objects.values_list("status", flat=True))
        assert statuses == ["simulated", "simulated", "skipped"]

    @patch("dashboard.services.send_sms")
    def test_account_without_phone_skipped(self, mock_send_sms):
        resp = self.send([self.committee.id, self.no_phone.id])

        assert resp.status_code == 200
        assert mock_send_sms.call_count == 1
        assert OutgoingMessage.objects.get(recipient_user=self.no_phone).status == OutgoingMessage.SKIPPED

    @patch("dashboard.services.send_sms")
    def test_all_accounts_without_phone(self, mock_send_sms):
        resp = self.send([self.no_phone.id])

        assert resp.status_code == 400
        mock_send_sms.assert_not_called()

    @patch("dashboard.services.send_sms")
    def test_provider_failure_logged(self, mock_send_sms):
        mock_send_sms.side_effect = Exception("Twilio API error")

        resp = self.send([self.committee.id])

        assert resp.status_code == 400
        log = OutgoingMessage.objects.get()
        assert log.status == OutgoingMessage.FAILED and "Twilio API error" in log.error

    @patch("dashboard.services.send_sms")
    def test_partial_failure(self, mock_send_sms):
        mock_send_sms.side_effect = [None, Exception("SMS failed")]

        resp = self.send([self.committee.id, self.facilitator.id])

        assert resp.status_code == 200
        assert "1 notification(s) failed" in resp.json()["msg"]

    @patch("dashboard.services.send_sms")
    def test_message_limited_to_one_sms(self, mock_send_sms):
        self.send([self.committee.id], message="A" * 300)

        assert len(mock_send_sms.call_args.kwargs["body"]) == 160

    @patch("dashboard.services.send_sms")
    def test_number_in_international_format(self, mock_send_sms):
        self.send([self.committee.id])

        assert mock_send_sms.call_args.kwargs["to"].startswith("+229")

    @patch("dashboard.services.send_sms")
    def test_email_no_longer_offered(self, mock_send_sms):
        for channel in ("email", "email_and_sms", "invalid_type"):
            resp = self.send([self.committee.id], notification_type=channel)
            assert resp.status_code == 400
        mock_send_sms.assert_not_called()

    def test_empty_user_ids_returns_error(self):
        assert self.send([]).status_code == 400

    def test_empty_message_returns_error(self):
        assert self.send([self.committee.id], message="").status_code == 400
        assert self.send([self.committee.id], message="   \n\t   ").status_code == 400

    def test_invalid_json_returns_error(self):
        self.client.force_login(self.manager)
        resp = self.client.post(
            self.url, data="invalid json{", content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        assert resp.status_code == 400

    @patch("dashboard.services.send_sms")
    def test_non_existent_user_ids_ignored(self, mock_send_sms):
        resp = self.send([self.committee.id, 99999])

        assert resp.status_code == 200
        assert mock_send_sms.call_count == 1

    @patch("dashboard.services.send_sms")
    def test_special_characters_in_message(self, mock_send_sms):
        message = "Bonjour ! Vérifiez vos plaintes : @#$%^&*()"
        self.send([self.committee.id], message=message)

        assert mock_send_sms.call_args.kwargs["body"] == message

    def test_access_denied_for_non_manager(self):
        assert self.send([self.committee.id], user=self.normal_user).status_code == 403

    def test_non_ajax_request_returns_404(self):
        data = {"user_ids": [self.committee.id], "notification_type": "sms", "message": "Test"}
        assert self.post(self.url, data=data, user=self.manager, ajax=False).status_code == 404

    def test_post_forbidden_for_unauthenticated(self):
        data = {"user_ids": [self.committee.id], "notification_type": "sms", "message": "Test"}
        assert self.post(self.url, data=data, authorized=False, ajax=True).status_code == 404
