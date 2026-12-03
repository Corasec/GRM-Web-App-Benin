"""
Publish a new version of the eMGP Android app from the command line (the usual way is the dashboard
page "Mobile app"). The version is read from the APK itself.

    sudo docker compose exec django-app ./run.sh django publish_apk /tmp/eMGP-2.0.1.apk --notes "..."
"""

from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from releases.services import publish_release


class Command(BaseCommand):
    help = "Publish an APK of the eMGP app: phones with an older versionCode are offered the update."

    def add_arguments(self, parser):
        parser.add_argument("apk", help="Path of the APK inside the container")
        parser.add_argument("--notes", default="", help="What changed (shown in the app)")
        parser.add_argument(
            "--mandatory", action="store_true", help="Older versions must install it before going on"
        )

    def handle(self, *args, **options):
        path = Path(options["apk"])
        if not path.is_file():
            raise CommandError(f"File not found: {path}")
        try:
            with path.open("rb") as stream:
                release = publish_release(stream, notes=options["notes"], mandatory=options["mandatory"])
        except ValidationError as error:
            raise CommandError(" ".join(error.messages))
        self.stdout.write(
            self.style.SUCCESS(
                f"Published {release} — {release.size / (1024 * 1024):.1f} MB, "
                f"{'mandatory' if release.mandatory else 'optional'} update, file {release.apk.url}"
            )
        )
