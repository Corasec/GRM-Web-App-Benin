"""
Create (or complete) the training area: fictitious département, commune, arrondissement and
villages with their committees and field staff (see issues/training.py). Can be run again.

    python manage.py setup_training_area [--villages 3]

The passwords of the accounts created now are printed once: give them to the trainees (they can
be reset later from the dashboard, page "Training area").
"""

from django.core.management.base import BaseCommand, CommandError

from issues.training import DEFAULT_VILLAGES, setup_training_area, training_accounts


class Command(BaseCommand):
    help = "Create or complete the training area (fictitious branch, committees and field staff)."

    def add_arguments(self, parser):
        parser.add_argument("--villages", type=int, default=DEFAULT_VILLAGES, help="Number of training villages.")

    def handle(self, *args, **options):
        try:
            created = setup_training_area(villages=max(1, options["villages"]))
        except ValueError as error:
            raise CommandError(str(error))
        self.stdout.write(f"Training area ready: {training_accounts().count()} account(s).")
        if created:
            self.stdout.write("Accounts created now (password shown once):")
            for email, password in created.items():
                self.stdout.write(f"  {email}  {password}")
        else:
            self.stdout.write("No new account (existing passwords unchanged).")
