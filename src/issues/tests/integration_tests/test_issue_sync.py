from datetime import timedelta

import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from issues import sync
from issues.models import Comment, Issue, IssueAttachment, IssueStatus
from authentication.factories import UserFactory
from issues.factories import AdministrativeRegionFactory, IssueFactory


def _client(user):
    token, _ = Token.objects.get_or_create(user=user)
    client = APIClient(SERVER_NAME='127.0.0.1')
    client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
    return client


def _ask(client, **params):
    response = client.get(reverse('issues:sync-issues'), params)
    assert response.status_code == 200, response.content
    return response.json()


@pytest.fixture(autouse=True)
def _any_host(settings):
    settings.ALLOWED_HOSTS = ['*']
    cache.delete(sync.REFERENCES_VERSION_CACHE_KEY)


@pytest.mark.django_db
class TestIssueSync:

    def _issue(self, **kwargs):
        if not hasattr(self, '_region'):
            self._region = AdministrativeRegionFactory()
        kwargs.setdefault('administrative_region', self._region)
        kwargs.setdefault('confirmed', True)
        return IssueFactory(**kwargs)

    def test_first_call_gives_every_followed_issue_with_steps_and_files(self):
        user = UserFactory()
        other = UserFactory()
        assigned = self._issue(assignee=user)
        reported = self._issue(reporter=user)
        self._issue(assignee=other, reporter=other)  # not followed
        self._issue(assignee=user, confirmed=False)  # not confirmed
        Comment.objects.create(issue=assigned, user=other, comment='Visite')

        answer = _ask(_client(user))

        ids = {issue['id'] for issue in answer['issues']}
        assert ids == {assigned.id, reported.id}
        assert sorted(answer['issue_ids']) == sorted([assigned.id, reported.id])
        assert [c['comment'] for c in answer['children'][str(assigned.id)]['comments']] == ['Visite']
        assert answer['children'][str(reported.id)] == {'comments': [], 'attachments': []}
        assert answer['more'] is False
        assert answer['references_version']
        assert answer['next']['after_id'] == 0

    def test_nothing_changed_since_last_time_gives_an_empty_answer(self):
        user = UserFactory()
        issue = self._issue(assignee=user)
        client = _client(user)
        first = _ask(client)
        Issue.objects.filter(pk=issue.pk).update(updated_date=timezone.now() - timedelta(minutes=5))

        answer = _ask(client, since=first['server_time'])

        assert answer['issues'] == []
        assert answer['children'] == {}
        assert answer['issue_ids'] == [issue.id]

    def test_a_step_added_from_anywhere_makes_the_issue_come_back(self):
        user = UserFactory()
        issue = self._issue(assignee=user)
        Issue.objects.filter(pk=issue.pk).update(updated_date=timezone.now() - timedelta(minutes=5))
        since = (timezone.now() - timedelta(minutes=1)).isoformat()

        assert _ask(_client(user), since=since)['issues'] == []
        # Added as the dashboard does (no explicit save of the issue)
        Comment.objects.create(issue=issue, user=user, comment='Ajout depuis le dashboard')

        answer = _ask(_client(user), since=since)
        assert [i['id'] for i in answer['issues']] == [issue.id]
        assert answer['children'][str(issue.id)]['comments'][0]['comment'] == 'Ajout depuis le dashboard'

    def test_a_deleted_file_makes_the_issue_come_back(self):
        user = UserFactory()
        issue = self._issue(assignee=user)
        attachment = IssueAttachment.objects.create(issue=issue, uploaded_by=user, file='attachments/a.jpg')
        Issue.objects.filter(pk=issue.pk).update(updated_date=timezone.now() - timedelta(minutes=5))
        since = (timezone.now() - timedelta(minutes=1)).isoformat()

        attachment.delete()

        answer = _ask(_client(user), since=since)
        assert [i['id'] for i in answer['issues']] == [issue.id]
        assert answer['children'][str(issue.id)]['attachments'] == []

    def test_an_issue_escalated_elsewhere_leaves_the_followed_list(self):
        user = UserFactory()
        committee = UserFactory()
        issue = self._issue(assignee=user, reporter=committee)
        client = _client(user)
        assert _ask(client)['issue_ids'] == [issue.id]

        issue.assignee = committee
        issue.save()

        answer = _ask(client, since=(timezone.now() - timedelta(minutes=1)).isoformat())
        assert answer['issue_ids'] == []
        assert answer['issues'] == []

    def test_the_reporter_keeps_following_an_issue_escalated_to_another_committee(self):
        ccgp = UserFactory()
        clgp = UserFactory()
        issue = self._issue(reporter=ccgp, assignee=ccgp)
        client = _client(ccgp)
        _ask(client)
        since = (timezone.now() - timedelta(seconds=1)).isoformat()

        # Escalated: the CLGP is now in charge, the CCGP stays the reporter
        issue.assignee = clgp
        issue.save()
        Comment.objects.create(issue=issue, user=clgp, comment='Reçue par le CLGP')

        answer = _ask(client, since=since)
        assert answer['issue_ids'] == [issue.id]
        assert [i['id'] for i in answer['issues']] == [issue.id]
        assert answer['issues'][0]['assignee']['id'] == clgp.id
        assert answer['children'][str(issue.id)]['comments'][0]['comment'] == 'Reçue par le CLGP'

    def test_long_lists_come_in_pages_without_losing_any_issue(self, monkeypatch):
        monkeypatch.setattr(sync, 'SYNC_PAGE_SIZE', 2)
        user = UserFactory()
        issues = [self._issue(assignee=user) for _ in range(5)]
        # Same date for all (as a bulk change does): the id tells them apart
        Issue.objects.filter(pk__in=[i.pk for i in issues]).update(updated_date=timezone.now())
        client = _client(user)

        received = []
        answer = _ask(client)
        received += [i['id'] for i in answer['issues']]
        pages = 1
        while answer['more']:
            assert 'issue_ids' not in answer
            answer = _ask(client, since=answer['next']['since'], after_id=answer['next']['after_id'])
            received += [i['id'] for i in answer['issues']]
            pages += 1

        assert sorted(received) == sorted(i.id for i in issues)
        assert pages == 3
        assert sorted(answer['issue_ids']) == sorted(i.id for i in issues)

    def test_the_references_version_changes_with_the_configuration(self):
        user = UserFactory()
        before = _ask(_client(user))['references_version']
        assert _ask(_client(user))['references_version'] == before

        IssueStatus.objects.create(name='Nouveau statut', open_status=False, final_status=False)
        cache.delete(sync.REFERENCES_VERSION_CACHE_KEY)

        assert _ask(_client(user))['references_version'] != before

    def test_needs_a_token_and_checks_the_date(self):
        assert APIClient(SERVER_NAME='127.0.0.1').get(reverse('issues:sync-issues')).status_code == 401
        response = _client(UserFactory()).get(reverse('issues:sync-issues'), {'since': 'hier'})
        assert response.status_code == 400
