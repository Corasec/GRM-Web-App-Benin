"""
Single path for the SMS and e-mails of the platform (citizen notifications, committee reminders).

MESSAGING_MODE (environment):
- "simulation" (default): nothing leaves the server; each message is logged as simulated;
- "live": messages go to the provider (SMS: Twilio, e-mail: SMTP), see docs/notifications.md.

Every message, simulated or not, is written to issues.OutgoingMessage (administrator only).
The callers pass the low-level sender (``send_sms`` / ``send_mail_notification``) so that it can
be replaced in the tests.
"""

import logging
import re

from django.conf import settings

from issues.models import OutgoingMessage

logger = logging.getLogger(__name__)

SIMULATION = "simulation"
LIVE = "live"


def mode():
    return LIVE if getattr(settings, "MESSAGING_MODE", SIMULATION) == LIVE else SIMULATION


def is_live():
    return mode() == LIVE


def mask_phone(phone):
    """+229 01 •• •• •• 34: country code, first two and last two digits."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 6:
        return "••"
    head = digits[:5] if (phone or "").startswith("+") else digits[:2]
    hidden = len(digits) - len(head) - 2
    return ("+" if (phone or "").startswith("+") else "") + head + "•" * hidden + digits[-2:]


def mask_email(email):
    name, _sep, domain = (email or "").partition("@")
    return f"{name[:1]}•••@{domain}" if domain else "••"


def _is_training(log):
    """Messages about the training area are never sent (see issues/training.py)."""
    issue = log.get("issue")
    region = getattr(issue, "administrative_region", None) if issue is not None else None
    if region is not None and region.is_training:
        return True
    return bool(getattr(log.get("recipient_user"), "is_training_account", False))


def _deliver(channel, send, recipient, shown, body, subject="", **log):
    entry = OutgoingMessage(channel=channel, recipient=shown, body=body, subject=subject, **log)
    if not is_live() or _is_training(log):
        entry.status = OutgoingMessage.SIMULATED
        entry.save()
        logger.info("Messaging simulation: %s %s not sent (%s)", channel, log.get("kind"), shown)
        return entry
    try:
        if channel == OutgoingMessage.SMS:
            send(to=recipient, body=body)
        else:
            send(subject=subject, message=body, recipient=recipient)
    except Exception as error:  # the provider refused or is unreachable
        entry.status = OutgoingMessage.FAILED
        entry.error = str(error)[:2000]
        entry.save()
        raise
    entry.status = OutgoingMessage.SENT
    entry.save()
    return entry


def deliver_sms(send, phone, body, *, kind, mask=False, **log):
    """Send (or simulate) an SMS; returns the OutgoingMessage. Raises if the provider fails."""
    shown = mask_phone(phone) if mask else phone
    return _deliver(OutgoingMessage.SMS, send, phone, shown, body, kind=kind, **log)


def deliver_email(send, email, subject, body, *, kind, mask=False, **log):
    """Send (or simulate) an e-mail; returns the OutgoingMessage. Raises if the server fails."""
    shown = mask_email(email) if mask else email
    return _deliver(OutgoingMessage.EMAIL, send, email, shown, body, subject=subject, kind=kind, **log)


def log_skipped(channel, *, kind, **log):
    """A message that could not be sent for lack of a contact."""
    return OutgoingMessage.objects.create(channel=channel, status=OutgoingMessage.SKIPPED, kind=kind, **log)
