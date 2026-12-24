"""Files linked to their step: identifiers sent by the mobile app, in any order of arrival."""

from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.reverse import reverse
from rest_framework.test import APITestCase

from authentication.factories import UserFactory
from grm.test_storage import IN_MEMORY_STORAGES
from issues.factories import IssueFactory
from issues.models import Comment, IssueAttachment
from issues.step_links import client_moment
from issues.timeline import build_timeline

STEP = "8f14e45f-ceea-467f-a0e6-1c2a3b4c5d6e"


@pytest.mark.django_db
@override_settings(STORAGES=IN_MEMORY_STORAGES, LANGUAGE_CODE="en-us")
class StepAttachmentsTest(APITestCase):
    def setUp(self):
        self.committee = UserFactory()
        self.issue = IssueFactory(assignee=self.committee, reporter=UserFactory())
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.create(user=self.committee).key}")

    def add_step(self, client_id=STEP, **extra):
        url = reverse("issues:add-issue-comment", kwargs={"id": self.issue.id})
        return self.client.post(url, {"comment": "Réunion avec le chef de village", "client_id": client_id, **extra})

    def add_file(self, step_client_id=STEP, name="photo.jpg", **extra):
        url = reverse("issues:add-issue-attachment", kwargs={"id": self.issue.id})
        data = {
            "file": SimpleUploadedFile(name, b"data", content_type="image/jpeg"),
            "description": "Étape : réunion",
            "step_client_id": step_client_id,
            **extra,
        }
        return self.client.post(url, data, format="multipart")

    def test_file_after_its_step_is_linked(self):
        step = Comment.objects.get(pk=self.add_step().data["data"]["id"])
        resp = self.add_file()

        assert resp.status_code == 201
        assert resp.data["data"]["comment"] == step.id
        assert IssueAttachment.objects.get().comment == step

    def test_file_before_its_step_is_linked_when_the_step_arrives(self):
        self.add_file()
        assert IssueAttachment.objects.get().comment is None

        step_id = self.add_step().data["data"]["id"]

        assert IssueAttachment.objects.get().comment_id == step_id

    def test_step_sent_twice_is_created_once(self):
        first = self.add_step()
        again = self.add_step()

        assert first.status_code == 201 and again.status_code == 200
        assert again.data["data"]["id"] == first.data["data"]["id"]
        assert Comment.objects.filter(client_id=STEP).count() == 1

    def test_identifier_of_another_complaint_is_refused(self):
        other = IssueFactory(assignee=self.committee, administrative_region=self.issue.administrative_region)
        Comment.objects.create(issue=other, comment="x", client_id=STEP)

        assert self.add_step().status_code == 400

    def test_phone_moments_are_kept_within_bounds(self):
        entered = timezone.now() - timedelta(hours=5)
        step = self.add_step(created_date=entered.isoformat()).data["data"]
        assert abs(timezone.datetime.fromisoformat(step["created_date"]) - entered) < timedelta(seconds=1)

        now = timezone.now()
        assert client_moment(now + timedelta(days=3), self.issue, now=now) == now
        assert client_moment(None, self.issue, now=now) == now
        start = min(self.issue.intake_date or now, self.issue.created_date)
        assert client_moment(start - timedelta(days=30), self.issue, now=now) == start

    def test_old_steps_and_files_still_work(self):
        url = reverse("issues:add-issue-comment", kwargs={"id": self.issue.id})
        assert self.client.post(url, {"comment": "Étape sans identifiant"}).status_code == 201
        resp = self.add_file(step_client_id="")
        assert resp.status_code == 201 and resp.data["data"]["comment"] is None

    def test_timeline_shows_files_under_their_step(self):
        self.add_step()
        self.add_file()
        self.add_file(name="note.m4a")
        IssueAttachment.objects.create(
            issue=self.issue, file=SimpleUploadedFile("old.jpg", b"x"), before_step_links=True
        )

        items, _partial = build_timeline(self.issue)

        step = next(i for i in items if i["kind"] == "comment")
        assert [f["kind"] for f in step["files"]] == ["image", "audio"]
        standalone = [i for i in items if i["kind"] == "attachment"]
        assert len(standalone) == 1 and standalone[0]["before_step_links"] is True
