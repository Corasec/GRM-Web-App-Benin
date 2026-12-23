from django.conf import settings


def send_sms(to, from_=None, body=None):
    """Send one SMS through Twilio. Only called in live mode (see grm/messaging.py)."""
    from twilio.rest import Client

    if not (settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN and settings.TWILIO_FROM_NUMBER):
        raise RuntimeError("SMS provider not configured (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER)")
    client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
    client.messages.create(to=to, from_=from_ or settings.TWILIO_FROM_NUMBER, body=body)
