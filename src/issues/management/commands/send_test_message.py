from django.core.management.base import BaseCommand, CommandError

from grm import messaging
from grm.utils import normalize_phone_number
from issues.models import OutgoingMessage
from mail_client import send_mail_notification
from sms_client import send_sms


class Command(BaseCommand):
    help = (
        "Check the SMS / e-mail configuration: send one test message to a phone number or an e-mail "
        "address. In simulation mode (MESSAGING_MODE unset) nothing is sent, the message is only logged."
    )

    def add_arguments(self, parser):
        parser.add_argument("recipient", help="Phone number (e.g. 0197000000) or e-mail address")
        parser.add_argument("--message", default="Test eMGP : la configuration des SMS fonctionne.")

    def handle(self, *args, recipient, message, **options):
        self.stdout.write(f"Messaging mode: {messaging.mode()}")
        try:
            if "@" in recipient:
                entry = messaging.deliver_email(
                    send_mail_notification, recipient, "Test eMGP", message, kind=OutgoingMessage.TEST
                )
            else:
                entry = messaging.deliver_sms(
                    send_sms, normalize_phone_number(recipient), message[:160], kind=OutgoingMessage.TEST
                )
        except Exception as error:
            raise CommandError(f"Sending failed: {error}")
        self.stdout.write(self.style.SUCCESS(f"{entry.get_channel_display()} {entry.status} ({entry.recipient})"))
        if entry.status == OutgoingMessage.SIMULATED:
            self.stdout.write("Nothing was sent: set MESSAGING_MODE=live to send for real (see docs/notifications.md).")
