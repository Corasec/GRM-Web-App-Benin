"""
One request to synchronise the mobile app: what changed on the issues of the user since the last
time, with the steps and files of these issues, the list of the issues still followed by the
user (the others are removed from the phone) and a version of the configuration lists (the phone
downloads them again only when it changes).

GET /issues/sync/?since=<server time of the previous answer>&after_id=<id>

- First call (no "since"): every issue followed by the user (reporter or assignee).
- Long lists come in pages (SYNC_PAGE_SIZE issues, oldest change first): "more" is true and the
  next page is asked with "next.since" and "next.after_id".
- Last page: "next.since" is the server time of the request minus a small overlap (changes being
  saved at that moment are received again next time, never lost); "issue_ids" lists the issues
  still followed.
"""
import hashlib
from datetime import timedelta, timezone as dt_timezone

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_yasg import openapi
from drf_yasg.utils import swagger_auto_schema
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from issues.models import (
    CitizenAgeGroup,
    CitizenGroup,
    Comment,
    Component,
    Issue,
    IssueAttachment,
    IssueCategory,
    IssueStatus,
    IssueSubType,
    IssueType,
    SubComponent,
)
from issues.serializers import CommentSerializer, IssueAttachmentSerializer, IssueSerializer

SYNC_PAGE_SIZE = 100
# Changes saved while the answer is prepared are received again by the next synchronisation
SYNC_OVERLAP = timedelta(seconds=15)

REFERENCE_MODELS = (
    IssueStatus,
    IssueCategory,
    IssueType,
    IssueSubType,
    Component,
    SubComponent,
    CitizenAgeGroup,
    CitizenGroup,
)
REFERENCES_VERSION_CACHE_KEY = 'issues:sync:references-version'
REFERENCES_VERSION_CACHE_SECONDS = 60


def references_version():
    """
    Short fingerprint of the configuration lists the phone keeps (statuses, categories, types...):
    it changes when one of their rows is added, changed or deleted. Computed at most once a minute.
    """
    version = cache.get(REFERENCES_VERSION_CACHE_KEY)
    if version is None:
        digest = hashlib.sha1()
        for model in REFERENCE_MODELS:
            digest.update(model.__name__.encode())
            for row in model.objects.order_by('pk').values_list():
                digest.update(repr(row).encode())
        version = digest.hexdigest()[:16]
        cache.set(REFERENCES_VERSION_CACHE_KEY, version, REFERENCES_VERSION_CACHE_SECONDS)
    return version


def followed_issues(user):
    """Issues the phone of the user keeps: reported or assigned, confirmed."""
    return Issue.objects.filter(Q(reporter=user) | Q(assignee=user), confirmed=True)


def _parse_since(value):
    if not value:
        return None
    moment = parse_datetime(value)
    if moment is None:
        raise ValidationError({'since': 'Date expected (ISO 8601, e.g. 2026-12-28T09:05:00Z).'})
    if timezone.is_naive(moment):
        moment = timezone.make_aware(moment, dt_timezone.utc)
    return moment


def _parse_after_id(value):
    if value in (None, ''):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError({'after_id': 'Integer expected.'})


def _iso(moment):
    return moment.astimezone(dt_timezone.utc).isoformat().replace('+00:00', 'Z')


class IssueSyncAPIView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary='Synchronise the mobile app in one request',
        operation_description=__doc__,
        tags=['Issues'],
        security=[{'Token': []}],
        manual_parameters=[
            openapi.Parameter(
                'since', openapi.IN_QUERY, type=openapi.TYPE_STRING, format=openapi.FORMAT_DATETIME,
                description='"next.since" of the previous answer; absent: everything', required=False,
            ),
            openapi.Parameter(
                'after_id', openapi.IN_QUERY, type=openapi.TYPE_INTEGER,
                description='"next.after_id" of the previous answer (pages)', required=False,
            ),
        ],
    )
    def get(self, request, *args, **kwargs):
        # Taken first: what changes while the answer is prepared is newer than it
        now = timezone.now()
        since = _parse_since(request.query_params.get('since'))
        after_id = _parse_after_id(request.query_params.get('after_id'))
        user = request.user

        issues = followed_issues(user).select_related(
            'status',
            'category',
            'issue_type',
            'administrative_region',
            'reporter',
            'assignee__governmentworker__department',
            'citizen',
        )
        if since is not None:
            # A creation also sets updated_date: one date is enough
            issues = issues.filter(Q(updated_date__gt=since) | Q(updated_date=since, id__gt=after_id))
        page = list(issues.order_by('updated_date', 'id')[: SYNC_PAGE_SIZE + 1])
        more = len(page) > SYNC_PAGE_SIZE
        page = page[:SYNC_PAGE_SIZE]

        context = {'request': request}
        ids = [issue.id for issue in page]
        children = {str(issue_id): {'comments': [], 'attachments': []} for issue_id in ids}
        if ids:
            comments = Comment.objects.filter(issue_id__in=ids).select_related('user', 'issue')
            for comment in comments:
                children[str(comment.issue_id)]['comments'].append(CommentSerializer(comment, context=context).data)
            attachments = IssueAttachment.objects.filter(issue_id__in=ids).select_related('uploaded_by', 'issue')
            for attachment in attachments:
                children[str(attachment.issue_id)]['attachments'].append(
                    IssueAttachmentSerializer(attachment, context=context).data
                )

        answer = {
            'server_time': _iso(now),
            'more': more,
            'issues': IssueSerializer(page, many=True, context=context).data,
            'children': children,
            'references_version': references_version(),
        }
        if more:
            last = page[-1]
            answer['next'] = {'since': _iso(last.updated_date), 'after_id': last.id}
        else:
            answer['next'] = {'since': _iso(now - SYNC_OVERLAP), 'after_id': 0}
            answer['issue_ids'] = list(followed_issues(user).values_list('id', flat=True))
        return Response(answer)
