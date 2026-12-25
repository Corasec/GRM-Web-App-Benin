"""'Training area' page: access, set up, accounts, issues, purge (issues/training.py)."""

import pytest
from django.contrib.admin.models import LogEntry
from django.urls import reverse, reverse_lazy

from authentication.models import User
from issues.models import AdministrativeRegion, Issue
from issues.tests.unit_tests.test_training_area import TrainingAreaTest

HOME = reverse_lazy("dashboard:training_area:home")


@pytest.mark.django_db
class TrainingAreaPageTest(TrainingAreaTest):
    def setUp(self):
        super().setUp()
        from wizard.constants import COMPLETED_CHOICE
        from wizard.models import WizardSection

        WizardSection.objects.update(status=COMPLETED_CHOICE)
        self.owner = User.objects.create_user("owner", "owner@example.com", "x", grm_owner=True)
        self.client.force_login(self.owner)

    def test_only_owner_and_superusers(self):
        self.client.force_login(self.real_national)
        assert self.client.get(HOME).status_code == 403
        self.client.force_login(self.owner)
        response = self.client.get(HOME)
        assert response.status_code == 200
        assert b"formation.fc@mgp.bj" in response.content

    def test_new_password_shown_once(self):
        trainee = self.account("formation.sc@mgp.bj")
        url = reverse("dashboard:training_area:account", args=[trainee.pk, "password"])
        assert self.client.post(url).status_code == 302
        first = self.client.get(HOME)
        password = dict(first.context["passwords"])["formation.sc@mgp.bj"]
        trainee.refresh_from_db()
        assert trainee.check_password(password)
        assert self.client.get(HOME).context["passwords"] == []
        assert LogEntry.objects.filter(object_id=str(trainee.pk)).exists()

    def test_real_accounts_are_out_of_reach(self):
        url = reverse("dashboard:training_area:account", args=[self.real_ccgp.pk, "active"])
        assert self.client.post(url).status_code == 404
        self.real_ccgp.refresh_from_db()
        assert self.real_ccgp.is_active

    def test_toggle_active(self):
        trainee = self.account("formation.fc@mgp.bj")
        self.client.post(reverse("dashboard:training_area:account", args=[trainee.pk, "active"]))
        trainee.refresh_from_db()
        assert not trainee.is_active

    def test_add_village(self):
        self.client.post(reverse("dashboard:training_area:setup"), {"action": "village"})
        assert AdministrativeRegion.objects.filter(is_training=True, children__isnull=True).count() == 4
        assert "formation.ccgp4@mgp.bj" in dict(self.client.get(HOME).context["passwords"])

    def test_delete_issue_only_in_training_area(self):
        real = self.issue(self.normal, self.village)
        trainee_issue = self.issue(self.normal)
        assert self.client.post(reverse("dashboard:training_area:issue-delete", args=[real.pk])).status_code == 404
        self.client.post(reverse("dashboard:training_area:issue-delete", args=[trainee_issue.pk]))
        assert list(Issue.objects.all()) == [real]

    def test_purge_needs_the_typed_word(self):
        self.issue(self.normal)
        self.client.post(reverse("dashboard:training_area:purge"), {"scope": "all", "confirmation": "oui"})
        assert Issue.objects.count() == 1
        self.client.post(reverse("dashboard:training_area:purge"), {"scope": "all", "confirmation": "formation"})
        assert Issue.objects.count() == 0
        assert not AdministrativeRegion.objects.filter(is_training=True).exists()
        response = self.client.get(HOME)
        assert response.context["top"] is None

    def test_create_from_the_page(self):
        self.client.post(reverse("dashboard:training_area:purge"), {"scope": "all", "confirmation": "FORMATION"})
        self.client.post(reverse("dashboard:training_area:setup"))
        assert len(self.client.get(HOME).context["passwords"]) == 7


# Not collected twice: the parent class runs in its own module
del TrainingAreaTest


@pytest.mark.django_db
class TrainingCommonPasswordTest(TrainingAreaPageTest):
    URL = reverse_lazy("dashboard:training_area:common-password")

    def test_common_password_for_every_training_account_only(self):
        self.client.post(self.URL, {"password": "Formation2027"})
        for user in User.objects.filter(is_training_account=True):
            assert user.check_password("Formation2027")
        self.real_ccgp.refresh_from_db()
        assert not self.real_ccgp.check_password("Formation2027")
        assert self.client.get(HOME).context["common_password"] is True
        assert LogEntry.objects.filter(change_message="Training area: common password applied").exists()

    def test_weak_password_refused(self):
        before = self.account("formation.fc@mgp.bj").password
        for weak in ("", "court1", "sanschiffre", "12345678"):
            self.client.post(self.URL, {"password": weak})
        assert self.account("formation.fc@mgp.bj").password == before

    def test_accounts_added_later_take_the_common_password(self):
        self.client.post(self.URL, {"password": "Formation2027"})
        self.client.post(reverse("dashboard:training_area:setup"), {"action": "village"})
        assert self.account("formation.ccgp4@mgp.bj").check_password("Formation2027")
        assert self.client.get(HOME).context["passwords"] == []  # nothing new to show

    def test_without_common_password_new_accounts_get_their_own(self):
        self.client.post(reverse("dashboard:training_area:setup"), {"action": "village"})
        shown = dict(self.client.get(HOME).context["passwords"])
        assert self.account("formation.ccgp4@mgp.bj").check_password(shown["formation.ccgp4@mgp.bj"])

    def test_only_owner_and_superusers(self):
        self.client.force_login(self.real_national)
        assert self.client.post(self.URL, {"password": "Formation2027"}).status_code == 403
