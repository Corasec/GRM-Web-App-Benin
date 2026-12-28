from unittest.mock import patch

import pytest
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from authentication.factories import UserFactory
from grm.constants import (
    ALERT_CHOICE,
    CONTACT_INFO_EMAIL_ERROR_MESSAGE,
    CONTACT_INFO_NO_EMAIL_ERROR_MESSAGE,
    CONTACT_MEDIUM_ERROR_MESSAGE,
    EMAIL_CHOICE,
    FACILITATOR_CHOICE,
    ISSUE_CREATE_ERROR_MESSAGE,
    ISSUE_CREATE_SUCCESS_MESSAGE,
    PHONE_CHOICE,
)
from grm.utils import reset_sequences
from issues.factories import (
    AdministrativeLevelFactory,
    AdministrativeRegionFactory,
    CitizenAgeGroupFactory,
    CitizenFactory,
    CitizenGroupFactory,
    ComponentFactory,
    IssueCategoryFactory,
    IssueDepartmentAdministrativeLevelFactory,
    IssueDepartmentFactory,
    IssueStatusFactory,
    IssueSubTypeFactory,
    IssueTypeFactory,
    SubComponentFactory,
)
from issues.models import Issue, IssueStatus, IssueStatusChange


@pytest.mark.django_db
@override_settings(LANGUAGE_CODE='en-us')
class IssueCreateAPIViewTest(APITestCase):
    """
    Tests for the IssueCreateAPIView.
    """

    def setUp(self):
        reset_sequences()
        self.url = reverse("issues:create-issue")
        self.administrative_level = AdministrativeLevelFactory(name="Country")
        self.root_region = AdministrativeRegionFactory(
            name="Root Region",
            administrative_level=self.administrative_level,
            parent=None,
        )
        self.child_region = AdministrativeRegionFactory(
            name="Child Region",
            administrative_level=self.administrative_level,
            parent=self.root_region,
        )
        self.reporter_user = UserFactory()
        self.assignee_user = UserFactory()
        self.department = IssueDepartmentFactory(name="Test Department")
        self.department_admin_level = IssueDepartmentAdministrativeLevelFactory(
            department=self.department, administrative_level=self.administrative_level
        )
        self.issue_category = IssueCategoryFactory(
            name="Test Category",
            assigned_department=self.department_admin_level,
            assigned_appeal_department=self.department_admin_level,
            assigned_escalation_department=self.department_admin_level,
        )
        self.issue_type = IssueTypeFactory(name="Test Issue Type")
        self.issue_sub_type = IssueSubTypeFactory(name="Test Issue SubType")

        self.initial_status = IssueStatusFactory()
        self.component = ComponentFactory()
        self.sub_component = SubComponentFactory()
        self.age_group = CitizenAgeGroupFactory()
        self.group_one = CitizenGroupFactory()
        self.group_two = CitizenGroupFactory()
        self.citizen = CitizenFactory(age_group=self.age_group, group=self.group_one, group_2=self.group_two)

    def test_create_issue_with_valid_data(self):
        before = timezone.now()
        self.client.force_authenticate(user=self.reporter_user)

        data = self.__get_valid_data()

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['message'], ISSUE_CREATE_SUCCESS_MESSAGE)
        self.assertEqual(Issue.objects.count(), 1)
        created_issue = Issue.objects.get()
        self.assertEqual(created_issue.description, "This is a test issue.")
        self.assertEqual(created_issue.reporter, self.reporter_user)
        self.assertEqual(created_issue.administrative_region, self.child_region)

        # Check last_activity was updated
        self.reporter_user.refresh_from_db()
        assert self.reporter_user.last_activity >= before

    def test_create_issue_without_authentication(self):
        """
        Tests that an issue cannot be created without authentication.
        """
        data = {
            "description": "This is a test issue.",
            "intake_date": "2023-01-01T10:00:00Z",
            "contact_medium": ALERT_CHOICE,
            "issue_type": self.issue_type.pk,
            "category": self.issue_category.pk,
            "administrative_region": self.child_region.pk,
        }

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(Issue.objects.count(), 0)

    def test_create_issue_with_missing_required_field(self):
        self.client.force_authenticate(user=self.reporter_user)

        # contact_medium and intake_date may be left out (see the tests at the end)
        test_cases = [
            {"expected_error_field": "issue_type"},
            {"expected_error_field": "issue_sub_type"},
            {"expected_error_field": "tracking_code"},
        ]

        for case in test_cases:
            data = self.__get_valid_data()
            del data[case["expected_error_field"]]

            with self.subTest(msg=f"Testing missing field: {case['expected_error_field']}"):
                response = self.client.post(self.url, data=data, format="json")

                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn(case["expected_error_field"], response.data['errors'])
                self.assertEqual(Issue.objects.count(), 0)

    def test_validation_contact_medium_channel_alert_requires_contact_method(self):
        """Test that contact_medium 'channel-alert' requires contact_method."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data['contact_medium'] = ALERT_CHOICE

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        error = {"contact_method": [CONTACT_MEDIUM_ERROR_MESSAGE]}
        self.assertEqual(response.data['errors'], error)
        self.assertEqual(Issue.objects.count(), 0)

    def test_validation_contact_medium_channel_alert_with_contact_method_success(self):
        """Test that contact_medium 'channel-alert' with contact_method passes validation."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data['contact_medium'] = ALERT_CHOICE
        data['contact_method'] = 'email'
        data['contact_information'] = 'test@example.com'

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Issue.objects.count(), 1)
        created_issue = Issue.objects.get()
        self.assertEqual(created_issue.description, "This is a test issue.")

    def test_validation_email_contact_method_with_valid_email(self):
        """Test that email contact_method with valid email passes validation."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data['contact_method'] = 'email'
        data['contact_information'] = 'valid.email@example.com'

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Issue.objects.count(), 1)
        created_issue = Issue.objects.get()
        self.assertEqual(created_issue.description, "This is a test issue.")

    def test_validation_email_contact_method_with_invalid_email(self):
        """Test that email contact_method with invalid email fails validation."""

        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data['contact_method'] = 'email'
        data['contact_information'] = 'invalid-email'

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(str(response.data['errors']['contact_information'][0]), CONTACT_INFO_EMAIL_ERROR_MESSAGE)
        self.assertEqual(Issue.objects.count(), 0)

    def test_validation_no_email_contact_method_with_email_fails(self):
        """Test that phone contact_method with email format fails validation."""

        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data['contact_method'] = 'phone_number'
        data['contact_information'] = 'test@example.com'

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(str(response.data['errors']['contact_information'][0]), CONTACT_INFO_NO_EMAIL_ERROR_MESSAGE)
        self.assertEqual(Issue.objects.count(), 0)

    def test_validation_no_email_contact_method_with_valid_phone(self):
        """Test that whatsapp contact_method with valid phone number passes."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data['contact_method'] = 'whatsapp'
        data['contact_information'] = '+1234567890'  # Non-email format

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Issue.objects.count(), 1)
        created_issue = Issue.objects.get()
        self.assertEqual(created_issue.description, "This is a test issue.")

    def test_validation_no_contact_method_no_validation_required(self):
        """Test that when contact_method is not set, contact validation is skipped."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data['contact_information'] = 'any-string-here'
        # contact_method is not set

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Issue.objects.count(), 1)
        created_issue = Issue.objects.get()
        self.assertEqual(created_issue.description, "This is a test issue.")

    def test_empty_field_validation(self):
        """Test registration with empty fields."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        expected_fields = [
            'category',
            'issue_type',
            'administrative_region',
            'reporter',
            'citizen',
            'contact_medium',
            'ongoing_issue',
            'tracking_code',
            'intake_date',
            'issue_sub_type',
        ]
        for field in expected_fields:
            data[field] = ''

        response = self.client.post(self.url, data, format='json')

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'errors' in response.data

        # All fields should have validation errors
        for field in expected_fields:
            assert field in response.data['errors']

    def test_internal_server_error(self):
        """Test internal server error response."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        with patch("issues.views.IssueCreateAPIView.get_serializer", side_effect=RuntimeError("boom")):
            response = self.client.post(self.url, data, format='json')
        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        assert response.data['message'] == ISSUE_CREATE_ERROR_MESSAGE

    def __get_valid_data(self):
        return {
            "description": "This is a test issue.",
            "status": self.initial_status.pk,
            "category": self.issue_category.pk,
            "issue_type": self.issue_type.pk,
            "issue_sub_type": self.issue_sub_type.pk,
            "intake_date": "2011-10-05T14:48:00.000Z",
            "administrative_region": self.child_region.pk,
            "reporter": self.reporter_user.pk,
            "assignee": self.assignee_user.pk,
            "citizen": {
                "name": "Test Citizen",
                "type": "organization_behalf_someone",
                "age_group": self.age_group.pk,
                "group": self.group_one.pk,
                "group_2": self.group_two.pk,
            },
            "component": self.component.pk,
            "sub_component": self.sub_component.pk,
            "contact_medium": FACILITATOR_CHOICE,
            "contact_method": None,
            "contact_information": "123456",
            "ongoing_issue": True,
            "tracking_code": "TRACK123",
            "location_description": "This is a test location.",
        }

    def test_create_issue_creates_issue_status_change(self):
        """Creating an issue via the API with a non-terminal status should create an open IssueStatusChange."""
        self.client.force_authenticate(user=self.reporter_user)

        # Ensure we have a non-terminal status
        non_terminal_status = IssueStatusFactory(final_status=False, rejected_status=False, threshold_days=1)

        data = self.__get_valid_data()
        data['status'] = non_terminal_status.pk

        response = self.client.post(self.url, data=data, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Verify issue created
        self.assertEqual(Issue.objects.count(), 1)
        created_issue = Issue.objects.get()

        # Verify an open IssueStatusChange was created for the issue and status
        isc = (
            IssueStatusChange.objects.filter(issue=created_issue, status=non_terminal_status)
            .order_by('-entered_at')
            .first()
        )
        self.assertIsNotNone(isc)
        self.assertIsNone(isc.exited_at)

    def test_create_issue_with_terminal_status_does_not_create_isc_and_sets_resolution(self):
        """Creating an issue via the API with a terminal status should set resolution_date and not create an ISC."""
        self.client.force_authenticate(user=self.reporter_user)

        # Terminal status (final) must satisfy DB constraint threshold_days > 0
        terminal_status = IssueStatusFactory(final_status=True, rejected_status=False, threshold_days=1)

        data = self.__get_valid_data()
        data['status'] = terminal_status.pk

        response = self.client.post(self.url, data=data, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Verify issue created and resolution_date set
        self.assertEqual(Issue.objects.count(), 1)
        created_issue = Issue.objects.get()
        created_issue.refresh_from_db()
        self.assertIsNotNone(created_issue.resolution_date)

        # No IssueStatusChange rows should exist for terminal statuses on create
        self.assertFalse(IssueStatusChange.objects.filter(issue=created_issue).exists())

    @patch('grm.notifications.send_mail_notification')
    def test_create_issue_sends_notification_when_contact_method_exists(self, mock_send_mail):
        """
        Creating an issue via API should send a notification if contact_method is provided.
        """
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data.update(
            {
                'contact_medium': ALERT_CHOICE,
                'contact_method': EMAIL_CHOICE,
                'contact_information': 'citizen@example.com',
            }
        )

        response = self.client.post(self.url, data, format='json')
        assert response.status_code == 201

        # Verify notification was sent
        mock_send_mail.assert_called_once()
        call_args = mock_send_mail.call_args
        assert "citizen@example.com" in str(call_args)
        assert "Issue Created" in call_args[1]['subject']

    def test_create_issue_stores_citizen_gender(self):
        """Regression: the gender entered on the mobile app was not saved."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data["citizen"]["gender"] = "female"

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Issue.objects.get().citizen.gender, "female")

    def test_create_issue_without_gender(self):
        """Gender is optional."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data["citizen"].pop("gender", None)

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(Issue.objects.get().citizen.gender)

    def test_create_issue_without_status_starts_in_initial_status(self):
        """An issue created without status must be accepted or rejected by the committee first."""
        initial = IssueStatus.objects.filter(initial_status=True).first() or IssueStatusFactory(initial_status=True)
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data.pop("status", None)

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Issue.objects.get().status, initial)

    def test_create_issue_without_description_and_complainant_name(self):
        """Only the categorisation is mandatory: the complainant may stay anonymous, without description."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data.pop("description")
        data["citizen"]["name"] = ""

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        issue = Issue.objects.get()
        self.assertIn(issue.description, (None, ""))

    def test_contact_is_never_stored_in_clear(self):
        """Regression: the anonymised contact was not saved, it stayed in clear until check_issues ran."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data.update(
            {"contact_medium": ALERT_CHOICE, "contact_method": PHONE_CHOICE, "contact_information": "0197000000"}
        )

        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        issue = Issue.objects.select_related("citizen").get()
        self.assertEqual(issue.contact_information, "*")
        self.assertEqual(issue.citizen.name, "*")

    def test_duplicate_tracking_code_is_refused(self):
        """The tracking code identifies the complaint for the complainant: it must be unique (the same
        reporter sending it again gets the existing issue, see below)."""
        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        first = self.client.post(self.url, data=data, format="json")

        self.client.force_authenticate(user=self.other_reporter())
        second = self.client.post(self.url, data=self.__get_valid_data(), format="json")

        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("tracking_code", second.data["errors"])
        self.assertEqual(Issue.objects.count(), 1)

    # --- immediate completion (issues/assignment.complete_issue) ---------------------------------

    def test_issue_is_assigned_and_numbered_on_reception(self):
        """No wait for the periodic task: assignee and number set as soon as the issue is received."""
        from issues.models import Comment, IssueEvent

        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data.pop("assignee")  # the mobile app never sends one
        with patch.object(Issue, "get_assignee", return_value=self.assignee_user):
            response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        issue = Issue.objects.get()
        self.assertEqual(issue.assignee, self.assignee_user)
        self.assertTrue(issue.internal_code)
        # The history shows the automatic assignment once, made by the system
        comments = Comment.objects.filter(issue=issue)
        self.assertEqual(comments.count(), 1)
        self.assertIsNone(comments.get().user)
        self.assertTrue(IssueEvent.objects.filter(issue=issue, kind=IssueEvent.ASSIGNED).exists())

    def test_without_committee_the_periodic_task_assigns_later(self):
        from grm.tasks import check_issues

        self.client.force_authenticate(user=self.reporter_user)
        data = self.__get_valid_data()
        data.pop("assignee")
        with patch.object(Issue, "get_assignee", return_value=None):
            response = self.client.post(self.url, data=data, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(Issue.objects.get().assignee)

        with patch.object(Issue, "get_assignee", return_value=self.assignee_user):
            result = check_issues()
        self.assertEqual(Issue.objects.get().assignee, self.assignee_user)
        self.assertEqual(result["assignee_updated"], [Issue.objects.get().id])

    def test_a_completion_error_never_refuses_the_issue(self):
        self.client.force_authenticate(user=self.reporter_user)
        with patch("issues.views.complete_issue", side_effect=RuntimeError("boom")):
            response = self.client.post(self.url, data=self.__get_valid_data(), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Issue.objects.count(), 1)

    def other_reporter(self):
        return UserFactory()

    # --- issue sent again by the phone (answer lost, sync retried) ------------------------------

    def test_same_issue_sent_again_by_its_reporter_is_not_duplicated(self):
        self.client.force_authenticate(user=self.reporter_user)
        data = {**self.__get_valid_data(), "return_existing": True}
        first = self.client.post(self.url, data=data, format="json")
        again = self.client.post(self.url, data=data, format="json")

        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(again.status_code, status.HTTP_200_OK)
        self.assertEqual(Issue.objects.count(), 1)
        self.assertEqual(again.data["data"]["id"], first.data["data"]["id"])

    def test_without_return_existing_a_second_send_is_still_refused(self):
        """Older apps try a creation before every save and need the refusal to send their update."""
        self.client.force_authenticate(user=self.reporter_user)
        self.client.post(self.url, data=self.__get_valid_data(), format="json")
        again = self.client.post(self.url, data=self.__get_valid_data(), format="json")

        self.assertEqual(again.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Issue.objects.count(), 1)

    def test_code_of_another_account_stays_refused(self):
        self.client.force_authenticate(user=self.reporter_user)
        self.client.post(self.url, data=self.__get_valid_data(), format="json")
        self.client.force_authenticate(user=self.assignee_user)
        data = {**self.__get_valid_data(), "return_existing": True}
        data["reporter"] = self.assignee_user.pk
        response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Issue.objects.count(), 1)

    # --- citizen told at once (contact kept encrypted before the message) -----------------------

    def test_citizen_who_asked_for_alerts_gets_the_creation_message(self):
        from grm.constants import PHONE_CHOICE

        self.client.force_authenticate(user=self.reporter_user)
        data = {**self.__get_valid_data(), "contact_medium": ALERT_CHOICE, "contact_method": PHONE_CHOICE, "contact_information": "+22990000000"}
        data.pop("assignee")
        with patch("grm.notifications._send_sms_notification", return_value=True) as sms:
            response = self.client.post(self.url, data=data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        sms.assert_called_once()
        self.assertEqual(sms.call_args.args[1], "+22990000000")
        issue = Issue.objects.get()
        self.assertEqual(issue.contact_information, "*")

    # --- fields the app may leave empty (an issue refused for good blocked the phone) -----------

    def test_issue_without_intake_date_is_received_today(self):
        self.client.force_authenticate(user=self.reporter_user)
        for value in (None, "absent"):
            data = {**self.__get_valid_data(), "tracking_code": f"NODATE-{value}"}
            data.pop("assignee")
            if value == "absent":
                data.pop("intake_date")
            else:
                data["intake_date"] = None
            before = timezone.now()
            response = self.client.post(self.url, data=data, format="json")
            self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
            self.assertGreaterEqual(Issue.objects.get(tracking_code=f"NODATE-{value}").intake_date, before)

    def test_issue_without_contact_is_accepted(self):
        from grm.constants import ANONYMOUS_CHOICE

        self.client.force_authenticate(user=self.reporter_user)
        data = {**self.__get_valid_data(), "tracking_code": "NOCONTACT"}
        data.pop("assignee")
        data.pop("contact_information")
        data["contact_medium"] = None
        response = self.client.post(self.url, data=data, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(Issue.objects.get(tracking_code="NOCONTACT").contact_medium, ANONYMOUS_CHOICE)

    def test_location_details_are_kept_and_given_back_to_the_phones(self):
        self.client.force_authenticate(user=self.reporter_user)
        data = {**self.__get_valid_data(), "tracking_code": "LIEU1", "location_description": "Près du marché"}
        data.pop("assignee")
        response = self.client.post(self.url, data=data, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(Issue.objects.get(tracking_code="LIEU1").location_description, "Près du marché")

        listed = self.client.get(reverse("issues:list-reported-issues"))
        self.assertEqual(listed.data["results"][0]["location_description"], "Près du marché")
