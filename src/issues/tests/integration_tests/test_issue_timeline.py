from datetime import timedelta

import pytest
from django.test import TestCase, override_settings
from django.urls import reverse as django_reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.reverse import reverse
from rest_framework.test import APIClient

from authentication.factories import UserFactory
from grm.constants import ANONYMOUS_CHOICE
from issues.escalation import de_escalate_issue, escalate_issue
from issues.factories import CommentFactory, IssueStatusFactory
from issues.models import Comment, IssueEvent, IssueStatusChange
from issues.tests.integration_tests import test_issue_escalation as escalation_tests
from issues.timeline import build_timeline
from wizard.constants import COMPLETED_CHOICE
from wizard.models import WizardSection


@pytest.mark.django_db
@override_settings(LANGUAGE_CODE="en-us", CELERY_TASK_ALWAYS_EAGER=True)
class IssueTimelineTest(TestCase):
    """Every step of an issue is kept, with who did it and the text entered at that moment."""

    def setUp(self):
        escalation_tests.CommitteeEscalationTest.setUp(self)
        self.initial_status = IssueStatusFactory(initial_status=True)
        self.rejected_status = IssueStatusFactory(rejected_status=True)

    _issue = escalation_tests.CommitteeEscalationTest._issue

    def kinds(self, issue):
        return list(issue.events.values_list("kind", flat=True))

    # --- recording -----------------------------------------------------------------------------

    def test_reception_is_recorded_once_with_the_committee(self):
        issue = self._issue(self.ccgp, status=self.initial_status)
        issue.save()

        event = issue.events.get()
        assert event.kind == IssueEvent.RECEIVED
        assert event.user == issue.reporter
        assert event.assignee == self.ccgp
        assert event.status == self.initial_status

    def test_dashboard_draft_has_no_step_until_confirmed(self):
        manager = UserFactory(grm_manager=True)
        issue = self._issue(self.ccgp, confirmed=False, status=self.initial_status)
        assert not issue.events.exists()

        issue.confirmed = True
        issue.timeline_user = manager
        issue.save()

        assert self.kinds(issue) == [IssueEvent.RECEIVED]
        assert issue.events.get().user == manager

    def test_status_steps_keep_each_text(self):
        issue = self._issue(self.ccgp, status=self.initial_status)

        issue.status = self.open_status
        issue.timeline_user = self.ccgp
        issue.save()
        issue.status, issue.research_result = self.resolved_status, "Borne réparée"
        issue.save()
        issue.status, issue.research_result = self.open_status, ""
        issue.save()
        issue.status, issue.reject_reason = self.rejected_status, "Hors projet"
        issue.save()

        steps = list(issue.events.exclude(kind=IssueEvent.RECEIVED))
        assert [e.kind for e in steps] == [
            IssueEvent.ACCEPTED,
            IssueEvent.RESOLVED,
            IssueEvent.REOPENED,
            IssueEvent.REJECTED,
        ]
        assert steps[1].text == "Borne réparée" and steps[1].old_status == self.open_status
        assert steps[3].text == "Hors projet"
        assert all(e.user == self.ccgp for e in steps)

    def test_each_escalation_keeps_its_reason_and_its_comment(self):
        issue = self._issue(self.ccgp)

        escalate_issue(issue, user=self.ccgp, reason="Hors compétence")
        escalate_issue(issue, automatic=True)
        de_escalate_issue(issue, user=self.national)

        first, second, back = issue.events.exclude(kind=IssueEvent.RECEIVED)
        self.ccgp.refresh_from_db()
        assert self.ccgp.last_activity is not None  # escalating is an action of the committee
        assert (first.kind, first.text, first.assignee, first.user) == (
            IssueEvent.ESCALATED,
            "Hors compétence",
            self.clgp,
            self.ccgp,
        )
        assert (second.kind, second.automatic, second.assignee, second.user) == (
            IssueEvent.ESCALATED,
            True,
            self.national,
            None,
        )
        assert back.kind == IssueEvent.DE_ESCALATED and back.assignee == self.clgp
        assert first.comment.comment.endswith("Reason: Hors compétence")
        assert {e.comment_id for e in (first, second, back)} == set(Comment.objects.values_list("id", flat=True))

        # The system comment of a step is shown with the step, not twice
        items, partial = build_timeline(issue)
        assert not partial
        assert [i["kind"] for i in items] == ["received", "escalated", "escalated", "de_escalated"]

    def test_assignment_change_and_appeal(self):
        issue = self._issue(self.ccgp)
        issue.assignee = self.ccgp_other
        issue.save()
        issue.appeal_status, issue.appeal_reason = True, "Pas d'accord"
        issue.save()

        assert self.kinds(issue)[1:] == [IssueEvent.ASSIGNED, IssueEvent.APPEALED]
        assert issue.events.last().text == "Pas d'accord"

    def test_mobile_update_records_the_committee_account(self):
        issue = self._issue(self.ccgp, status=self.initial_status)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.create(user=self.ccgp).key}")

        response = client.patch(
            reverse("issues:update-issue", kwargs={"id": issue.id}), {"status": self.open_status.id}, format="json"
        )

        assert response.status_code == 200, response.content
        event = issue.events.get(kind=IssueEvent.ACCEPTED)
        assert event.user == self.ccgp

    # --- display -------------------------------------------------------------------------------

    def test_timeline_merges_steps_comments_and_attachments_in_order(self):
        issue = self._issue(self.ccgp)
        CommentFactory(issue=issue, user=self.ccgp, comment="Rencontre avec le chef", due_date=timezone.now())
        issue.status, issue.research_result = self.resolved_status, "Accord trouvé"
        issue.save()

        items, partial = build_timeline(issue)

        assert not partial
        assert [i["kind"] for i in items] == ["received", "comment", "resolved"]
        assert items[1]["text"] == "Rencontre avec le chef"
        assert items[2]["text"] == "Accord trouvé"

    def test_issue_older_than_the_journal_is_rebuilt_and_flagged(self):
        issue = self._issue(self.ccgp, intake_date=timezone.now() - timedelta(days=4))
        issue.status, issue.research_result = self.resolved_status, "Ancien résultat"
        issue.save()
        IssueEvent.objects.filter(issue=issue).delete()
        IssueStatusChange.objects.filter(issue=issue).update(entered_at=timezone.now() - timedelta(days=3))
        issue.refresh_from_db()

        items, partial = build_timeline(issue)

        assert partial
        assert [i["kind"] for i in items] == ["received", "status_history", "resolved"]
        assert all(i["rebuilt"] for i in items)
        assert items[-1]["text"] == "Ancien résultat"


@pytest.mark.django_db
@override_settings(LANGUAGE_CODE="en-us")
class IssueTimelinePageTest(TestCase):
    def setUp(self):
        escalation_tests.CommitteeEscalationTest.setUp(self)
        WizardSection.objects.update(status=COMPLETED_CHOICE)
        self.manager = UserFactory(grm_manager=True)
        self.client.force_login(self.manager)

    _issue = escalation_tests.CommitteeEscalationTest._issue

    def test_detail_page_shows_the_timeline_deadline_and_dashboard_result(self):
        issue = self._issue(self.ccgp)
        url = django_reverse("dashboard:grm:submit_issue_research_result", kwargs={"issue": issue.id})
        response = self.client.post(
            url, {"research_result": "Clôture amiable"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        assert response.status_code == 200

        event = issue.events.get(kind=IssueEvent.RESOLVED)
        assert event.user == self.manager and event.text == "Clôture amiable"
        assert event.comment.comment == "The complaint has been resolved: Clôture amiable"

        page = self.client.get(django_reverse("dashboard:grm:issue_detail", kwargs={"issue": issue.id}))
        html = page.content.decode()
        assert 'id="issue-timeline"' in html
        assert "Clôture amiable" in html
        assert "The complaint has been resolved: Clôture amiable" not in html  # system comment merged into the step
        assert 'id="issue-deadline"' in html

    def test_sensitive_issue_shows_steps_but_hides_texts(self):
        self.category.confidentiality_level = ANONYMOUS_CHOICE
        self.category.save()
        issue = self._issue(self.ccgp)
        issue.status, issue.research_result = self.resolved_status, "Résultat confidentiel"
        issue.save()
        CommentFactory(issue=issue, user=self.ccgp, comment="Détail confidentiel")

        page = self.client.get(django_reverse("dashboard:grm:issue_detail", kwargs={"issue": issue.id}))
        html = page.content.decode()
        assert 'data-kind="comment"' in html
        assert 'data-kind="resolved"' in html
        assert "Détail confidentiel" not in html
        assert "Résultat confidentiel" not in html
