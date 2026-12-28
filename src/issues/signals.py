"""
A step or a file added to an issue, or deleted, whatever the way (mobile app, dashboard,
escalation, assignment...): the issue counts as changed, so that the phones synchronising it
receive the change (they ask what changed since their last synchronisation).
"""
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone

from issues.models import Comment, Issue, IssueAttachment


def _touch_issue(issue_id):
    if issue_id:
        Issue.objects.filter(pk=issue_id).update(updated_date=timezone.now())


@receiver(post_save, sender=Comment, dispatch_uid='issues_touch_on_comment_save')
@receiver(post_delete, sender=Comment, dispatch_uid='issues_touch_on_comment_delete')
@receiver(post_save, sender=IssueAttachment, dispatch_uid='issues_touch_on_attachment_save')
@receiver(post_delete, sender=IssueAttachment, dispatch_uid='issues_touch_on_attachment_delete')
def touch_issue_of_step_or_file(sender, instance, **kwargs):
    if kwargs.get('raw'):
        # Fixtures loading: nothing to tell the phones
        return
    _touch_issue(getattr(instance, 'issue_id', None))
