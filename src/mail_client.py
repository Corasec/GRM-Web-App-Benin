from django.conf import settings
from django.core.mail import send_mail


def send_mail_notification(subject, message, recipient):
    """Send one e-mail through the SMTP server. Only called in live mode (see grm/messaging.py)."""
    send_mail(
        subject=subject,
        message=message,
        from_email=settings.EMAIL_HOST_USER or None,
        recipient_list=[recipient],
    )
