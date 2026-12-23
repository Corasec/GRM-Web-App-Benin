"""
Access to issue attachment files.

Files are no longer served by their direct /media/attachments/ path. They are reached:

- on the dashboard, through a view that checks the issue permissions and the masking of
  sensitive issues (dashboard.grm.views.IssueAttachmentFileView);
- from the mobile app, through a signed link returned by the API to authorised accounts only
  (AttachmentFileView). The link keeps the file name as its last segment, which the installed
  app uses to name its local copy.

In production nginx sends the file itself (X-Accel-Redirect to an internal location, see
ATTACHMENTS_ACCEL_PREFIX); without that setting Django streams it.
"""

import mimetypes
import os
from urllib.parse import quote

from django.conf import settings
from django.core import signing
from django.http import FileResponse, Http404, HttpResponse
from django.urls import reverse
from django.views import View

SIGNING_SALT = "issues.attachment-file"


def attachment_filename(attachment):
    return os.path.basename(attachment.file.name) if attachment.file else ""


def signed_attachment_path(attachment):
    token = signing.Signer(salt=SIGNING_SALT).sign(str(attachment.pk))
    return reverse("attachment_file", kwargs={"token": token, "filename": attachment_filename(attachment)})


def signed_attachment_url(attachment, request=None):
    if not attachment.file:
        return None
    path = signed_attachment_path(attachment)
    return request.build_absolute_uri(path) if request is not None else path


def serve_attachment(attachment):
    if not attachment.file:
        raise Http404
    filename = attachment_filename(attachment)
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    prefix = getattr(settings, "ATTACHMENTS_ACCEL_PREFIX", "")
    if prefix:
        response = HttpResponse(content_type=content_type)
        response["X-Accel-Redirect"] = prefix.rstrip("/") + "/" + quote(attachment.file.name)
    else:
        try:
            response = FileResponse(attachment.file.open("rb"), content_type=content_type)
        except FileNotFoundError:
            raise Http404
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


class AttachmentFileView(View):
    """File of an attachment, from a signed link (mobile app). Unknown, altered or deleted: 404."""

    def get(self, request, token, filename):
        from issues.models import IssueAttachment

        try:
            pk = signing.Signer(salt=SIGNING_SALT).unsign(token)
        except signing.BadSignature:
            raise Http404
        attachment = IssueAttachment.objects.filter(pk=pk, deleted_date__isnull=True).first()
        if attachment is None or attachment_filename(attachment) != filename:
            raise Http404
        return serve_attachment(attachment)
