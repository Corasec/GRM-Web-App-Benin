from datetime import timedelta

import pytest
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from authentication.activity import (
    ACTIVE,
    INACTIVE,
    LOW,
    NEVER,
    SEEN_REFRESH,
    activity_level,
    mark_seen,
)
from authentication.factories import GovernmentWorkerFactory, UserFactory
from authentication.models import User
from grm.utils import reset_sequences
from wizard.constants import COMPLETED_CHOICE
from wizard.models import WizardSection


@pytest.mark.django_db
@override_settings(LANGUAGE_CODE="en-us")
class AccountActivityTest(TestCase):
    """Last use (dashboard or mobile app, reading included) vs last action on the issues."""

    def setUp(self):
        reset_sequences()
        WizardSection.objects.update(status=COMPLETED_CHOICE)

    def test_levels(self):
        now = timezone.now()
        assert activity_level(None, now) == NEVER
        assert activity_level(now - timedelta(days=6), now) == ACTIVE
        assert activity_level(now - timedelta(days=7), now) == LOW
        assert activity_level(now - timedelta(days=30), now) == LOW
        assert activity_level(now - timedelta(days=31), now) == INACTIVE

    def test_use_is_written_at_most_every_ten_minutes(self):
        user = UserFactory()
        now = timezone.now()
        assert mark_seen(user, now)
        assert not mark_seen(user, now + SEEN_REFRESH - timedelta(seconds=1))
        assert mark_seen(user, now + SEEN_REFRESH)
        user.refresh_from_db()
        assert user.last_seen == now + SEEN_REFRESH
        assert user.last_activity is None  # a use is not an action

    def test_dashboard_page_is_a_use(self):
        manager = UserFactory(grm_manager=True)
        self.client.force_login(manager)
        self.client.get(reverse("dashboard:diagnostics:home"))
        manager.refresh_from_db()
        assert manager.last_seen is not None
        assert manager.last_activity is None

    def test_mobile_app_reading_its_issues_is_a_use(self):
        committee = GovernmentWorkerFactory().user
        client = APIClient()
        client.credentials(
            HTTP_AUTHORIZATION=f"Token {Token.objects.create(user=committee).key}", HTTP_APP_VERSION="2.0.3"
        )
        client.get(reverse("issues:list-assigned-issues"))
        committee.refresh_from_db()
        assert committee.last_seen is not None
        assert committee.last_activity is None

    def test_action_is_also_a_use(self):
        user = UserFactory()
        user.update_last_activity()
        user = User.objects.get(pk=user.pk)
        assert user.last_activity is not None
        assert user.last_seen == user.last_activity
