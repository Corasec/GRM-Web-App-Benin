"""
Remove the steps saved several times by the mobile app.

Some app versions sent the same action again each time the issue changed on the phone while the
action dialog was open: the same step (same complaint, same author, same text) was recorded
several times within a few minutes, each copy with its own identifier, and so was the matching
history event. The oldest copy is kept; the files linked to a removed copy are linked to the kept
one.

Dry run by default (lists what would be removed); ``--apply`` removes it, in one transaction.
"""

from collections import defaultdict
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction

from issues.models import Comment, IssueAttachment, IssueEvent

# Events produced by the actions of the app (the others are recorded once by the server)
ACTION_EVENT_KINDS = (
    IssueEvent.ACCEPTED,
    IssueEvent.STATUS_CHANGED,
    IssueEvent.RESOLVED,
    IssueEvent.REJECTED,
)


def _duplicates(items, key, moment, window):
    """Items repeating the previous kept item of the same key within the window: [(copy, kept)]."""
    groups = defaultdict(list)
    for item in items:
        groups[key(item)].append(item)
    found = []
    for group in groups.values():
        group.sort(key=lambda item: (moment(item), item.pk))
        kept = group[0]
        for item in group[1:]:
            if moment(item) - moment(kept) <= window:
                found.append((item, kept))
            else:
                kept = item
    return found


def duplicate_steps(issues=None, minutes=10):
    window = timedelta(minutes=minutes)
    comments = Comment.objects.all()
    if issues is not None:
        comments = comments.filter(issue__in=issues)
    return _duplicates(
        list(comments.order_by("issue_id", "created_date", "id")),
        key=lambda c: (c.issue_id, c.user_id, (c.comment or "").strip()),
        moment=lambda c: c.created_date,
        window=window,
    )


def duplicate_events(issues=None, minutes=10):
    window = timedelta(minutes=minutes)
    events = IssueEvent.objects.filter(kind__in=ACTION_EVENT_KINDS)
    if issues is not None:
        events = events.filter(issue__in=issues)
    return _duplicates(
        list(events.order_by("issue_id", "created_at", "id")),
        key=lambda e: (e.issue_id, e.kind, e.user_id, e.old_status_id, e.status_id, (e.text or "").strip()),
        moment=lambda e: e.created_at,
        window=window,
    )


def remove_duplicates(issues=None, minutes=10):
    """Removes the copies; returns (steps removed, events removed, files linked again)."""
    steps = duplicate_steps(issues, minutes)
    events = duplicate_events(issues, minutes)
    files = 0
    with transaction.atomic():
        for copy, kept in steps:
            files += IssueAttachment.objects.filter(comment=copy).update(comment=kept)
            # Event written for the removed copy: now for the kept step, unless it has one already
            if not IssueEvent.objects.filter(comment=kept).exists():
                IssueEvent.objects.filter(comment=copy).update(comment=kept)
        removed_events = IssueEvent.objects.filter(pk__in=[copy.pk for copy, _ in events]).delete()[0]
        removed_steps = Comment.objects.filter(pk__in=[copy.pk for copy, _ in steps]).delete()[0]
    return removed_steps, removed_events, files


class Command(BaseCommand):
    help = "Remove the steps (and history events) saved several times by the mobile app."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Remove them (otherwise only listed).")
        parser.add_argument(
            "--minutes", type=int, default=10, help="Copies are within this many minutes of the kept one (10)."
        )
        parser.add_argument("--issue", action="append", default=[], help="Tracking code (several allowed).")

    def handle(self, *args, **options):
        from issues.models import Issue

        issues = Issue.objects.filter(tracking_code__in=options["issue"]) if options["issue"] else None
        minutes = options["minutes"]
        steps = duplicate_steps(issues, minutes)
        events = duplicate_events(issues, minutes)

        per_issue = defaultdict(lambda: [0, 0])
        for copy, _ in steps:
            per_issue[copy.issue.tracking_code][0] += 1
        for copy, _ in events:
            per_issue[copy.issue.tracking_code][1] += 1
        for code in sorted(per_issue):
            n_steps, n_events = per_issue[code]
            self.stdout.write(f"{code}: {n_steps} step copies, {n_events} history event copies")
        self.stdout.write(
            f"Total: {len(steps)} step copies, {len(events)} history event copies, {len(per_issue)} complaints"
        )

        if not options["apply"]:
            self.stdout.write("Nothing removed (dry run). Run again with --apply to remove them.")
            return
        removed_steps, removed_events, files = remove_duplicates(issues, minutes)
        self.stdout.write(
            self.style.SUCCESS(
                f"Removed {removed_steps} step copies and {removed_events} history event copies;"
                f" {files} files linked to the kept steps."
            )
        )
