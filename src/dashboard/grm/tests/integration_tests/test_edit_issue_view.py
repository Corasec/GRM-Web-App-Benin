from unittest.mock import patch

import cryptocode
from django.urls import reverse

from authentication.factories import GovernmentWorkerFactory, UserFactory
from authentication.models import Cdata
from grm.constants import ALERT_CHOICE, EMAIL_CHOICE
from grm.tests.base import DashboardTestCase
from issues.factories import (
    AdministrativeRegionFactory,
    IssueCategoryFactory,
    IssueDepartmentAdministrativeLevelFactory,
    IssueDepartmentFactory,
    IssueFactory,
    IssueStatusFactory,
)


class EditIssueViewTest(DashboardTestCase):
    """
    Integration tests for EditIssueView.
    Assignment is automatic: only the GRM owner can change it by hand.
    """

    def setUp(self):
        super().setUp()
        self.region = AdministrativeRegionFactory(parent=self.root_region)
        self.department = IssueDepartmentFactory()
        self.dep_level = IssueDepartmentAdministrativeLevelFactory(department=self.department)
        self.category = IssueCategoryFactory(assigned_department=self.dep_level)
        self.status = IssueStatusFactory()
        self.issue = IssueFactory(
            confirmed=True,
            administrative_region=self.region,
        )
        self.url = reverse("dashboard:grm:edit_issue", kwargs={"issue": self.issue.id})

    def test_post_allowed_for_grm_owner(self):
        """The GRM owner can reassign an issue by hand (200)."""
        grm_manager = UserFactory(grm_owner=True, grm_manager=True)
        # create a valid government worker to assign
        worker = GovernmentWorkerFactory(administrative_region=self.root_region).user
        data = {"assignee": str(worker.id)}
        resp = self.post(self.url, data=data, ajax=True, user=grm_manager)
        assert resp.status_code == 200
        self.issue.refresh_from_db()
        assert self.issue.assignee == worker

    def test_post_denied_for_non_privileged_user(self):
        """A no PIU staff user gets 403."""
        worker = GovernmentWorkerFactory(administrative_region=self.root_region).user
        resp = self.post(self.url, data={"assignee": str(worker.id)}, ajax=True, user=worker)
        assert resp.status_code == 403

    def test_post_updates_issue_fields(self):
        grm_manager = UserFactory(grm_owner=True, grm_manager=True)
        new_assignee = GovernmentWorkerFactory(
            administrative_region=self.root_region,
        ).user

        data = {
            "assignee": str(new_assignee.id),
        }
        resp = self.post(self.url, data=data, ajax=True, user=grm_manager)
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["administrative_level"] == new_assignee.governmentworker.administrative_region.administrative_level.name
        assert payload["department"] == new_assignee.governmentworker.department.name

        self.issue.refresh_from_db()
        assert self.issue.assignee == new_assignee

    def test_post_invalid_assignee_does_not_change_issue(self):
        grm_manager = UserFactory(grm_owner=True, grm_manager=True)
        bad_id = 999999
        data = {"assignee": str(bad_id)}
        resp = self.post(self.url, data=data, ajax=True, user=grm_manager)
        assert resp.status_code == 404
        self.issue.refresh_from_db()
        # Should remain unchanged
        assert self.issue.assignee_id != bad_id

    @patch('grm.notifications.send_mail_notification')
    def test_post_sends_notification_when_assigning_with_contact_method(self, mock_send_mail):
        """
        Posting to edit (assign) an issue should send a notification if the issue has a contact_method.
        """
        grm_manager = UserFactory(grm_owner=True, grm_manager=True)
        new_assignee = GovernmentWorkerFactory(administrative_region=self.root_region).user

        # Create issue with contact information
        issue_with_contact = IssueFactory(
            confirmed=True,
            administrative_region=self.region,
            contact_medium=ALERT_CHOICE,
            contact_method=EMAIL_CHOICE,
            contact_information="citizen@example.com",
        )

        # Encrypt and save contact information to Cdata
        encrypted_contact = cryptocode.encrypt("citizen@example.com", str(issue_with_contact.id))
        Cdata.objects.create(key=str(issue_with_contact.id), data=encrypted_contact)

        url = reverse("dashboard:grm:edit_issue", kwargs={"issue": issue_with_contact.id})
        data = {"assignee": str(new_assignee.id)}

        resp = self.post(url, data=data, ajax=True, user=grm_manager)
        assert resp.status_code == 200

        # Verify notification was sent
        mock_send_mail.assert_called_once()
        call_args = mock_send_mail.call_args
        assert "citizen@example.com" in str(call_args)
        assert "Issue Assigned" in call_args[1]['subject']


class AssigneeChoicesTest(DashboardTestCase):
    """The dashboard lists and accepts only the accounts an issue can go to."""

    def setUp(self):
        super().setUp()
        self.manager = UserFactory(grm_owner=True, grm_manager=True)
        self.real_worker = GovernmentWorkerFactory(administrative_region=self.root_region).user
        self.other_worker = GovernmentWorkerFactory(administrative_region=self.root_region).user
        self.training_worker = GovernmentWorkerFactory(administrative_region=self.root_region).user
        self.training_worker.is_training_account = True
        self.training_worker.save()
        self.issue = IssueFactory(confirmed=True, administrative_region=self.root_region, assignee=self.real_worker)

    def test_an_assigned_issue_can_be_given_to_another_committee(self):
        from dashboard.grm.forms import IssueDetailsForm

        ids = [choice[0] for choice in IssueDetailsForm(obj=self.issue).fields["assignee"].widget.choices]
        assert self.real_worker.id in ids
        assert self.other_worker.id in ids

    def test_a_real_issue_never_goes_to_a_training_account(self):
        from dashboard.grm.forms import IssueDetailsForm

        ids = [choice[0] for choice in IssueDetailsForm(obj=self.issue).fields["assignee"].widget.choices]
        assert self.training_worker.id not in ids

        url = reverse("dashboard:grm:edit_issue", kwargs={"issue": self.issue.id})
        resp = self.post(url, data={"assignee": str(self.training_worker.id)}, ajax=True, user=self.manager)
        assert resp.status_code == 404
        self.issue.refresh_from_db()
        assert self.issue.assignee == self.real_worker

    def test_no_assignee_given_is_refused_cleanly(self):
        url = reverse("dashboard:grm:edit_issue", kwargs={"issue": self.issue.id})
        resp = self.post(url, data={}, ajax=True, user=self.manager)
        assert resp.status_code == 404


class ReassignmentReservedToOwnerTest(DashboardTestCase):
    """Assignment is automatic: a GRM manager sees the assignee but cannot change it."""

    def setUp(self):
        super().setUp()
        self.worker = GovernmentWorkerFactory(administrative_region=self.root_region).user
        self.other = GovernmentWorkerFactory(administrative_region=self.root_region).user
        self.issue = IssueFactory(confirmed=True, administrative_region=self.root_region, assignee=self.worker)

    def test_grm_manager_cannot_reassign(self):
        manager = UserFactory(grm_manager=True)
        url = reverse("dashboard:grm:edit_issue", kwargs={"issue": self.issue.id})
        resp = self.post(url, data={"assignee": str(self.other.id)}, ajax=True, user=manager)
        assert resp.status_code == 403
        self.issue.refresh_from_db()
        assert self.issue.assignee == self.worker

    def test_grm_manager_sees_the_assignee_without_the_list(self):
        manager = UserFactory(grm_manager=True)
        self.client.force_login(manager)
        html = self.client.get(reverse("dashboard:grm:issue_detail", kwargs={"issue": self.issue.id})).content.decode()
        assert 'id="id_assignee"' not in html
        assert self.worker.name in html

    def test_owner_gets_the_list(self):
        owner = UserFactory(grm_owner=True, grm_manager=True)
        self.client.force_login(owner)
        html = self.client.get(reverse("dashboard:grm:issue_detail", kwargs={"issue": self.issue.id})).content.decode()
        assert 'id="id_assignee"' in html


class LocationDetailsShownTest(DashboardTestCase):
    """The location details typed when the issue was recorded are shown on the issue page."""

    def test_location_details_on_the_issue_page(self):
        manager = UserFactory(grm_manager=True)
        issue = IssueFactory(confirmed=True, administrative_region=self.root_region, location_description="Près du puits")
        self.client.force_login(manager)
        html = self.client.get(reverse("dashboard:grm:issue_detail", kwargs={"issue": issue.id})).content.decode()
        assert 'id="location-details"' in html
        assert "Près du puits" in html
