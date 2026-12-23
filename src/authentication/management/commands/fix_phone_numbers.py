from collections import Counter

from django.core.management.base import BaseCommand
from django.db import transaction

from authentication.models import User
from grm.messaging import mask_phone
from grm.utils import clean_phone_number


class Command(BaseCommand):
    help = (
        "Correct the phone numbers of the accounts: one number per account (the first one when "
        "several are given), national format with the 01 prefix of the 2024 Benin numbering. "
        "Dry run by default: nothing is written without --apply."
    )

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the corrections to the database")

    def handle(self, *args, apply=False, **options):
        stats = Counter()
        changes = []
        to_check = []
        for user_id, email, phone in User.objects.order_by("id").values_list("id", "email", "phone_number"):
            if not (phone or "").strip():
                stats["no number"] += 1
                continue
            cleaned = clean_phone_number(phone)
            if cleaned == phone:
                stats["already correct" if cleaned.startswith(("01 ", "+")) else "to check by hand"] += 1
                if not cleaned.startswith(("01 ", "+")):
                    to_check.append((email, phone))
                continue
            if not cleaned.startswith(("01 ", "+")):
                stats["to check by hand"] += 1
                to_check.append((email, phone))
                continue
            several = sum(ch.isdigit() for ch in phone) > 15
            stats["several numbers, first kept" if several else "corrected"] += 1
            changes.append((user_id, cleaned))

        if apply and changes:
            with transaction.atomic():
                for user_id, cleaned in changes:
                    # update(): no save() side effects (photo, last activity) on the other fields
                    User.objects.filter(id=user_id).update(phone_number=cleaned)

        self.stdout.write(f"Accounts: {sum(stats.values())}")
        for label in ("corrected", "several numbers, first kept", "already correct", "no number", "to check by hand"):
            self.stdout.write(f"  {label}: {stats[label]}")
        for email, phone in to_check:
            self.stdout.write(f"  to check: {email} ({mask_phone(phone)})")
        if changes and not apply:
            self.stdout.write(self.style.WARNING(f"Dry run: {len(changes)} account(s) would change. Run with --apply."))
        elif changes:
            self.stdout.write(self.style.SUCCESS(f"{len(changes)} account(s) corrected."))
        else:
            self.stdout.write("Nothing to correct.")
