import logging

from django.db.models import Q
from django.utils.translation import gettext as _

from authentication.models import MobileReminder, User
from grm import messaging
from grm.utils import normalize_phone_number
from issues.models import OutgoingMessage
from sms_client import send_sms

logger = logging.getLogger(__name__)


class NotificationService:
    """
    Reminders to committee and facilitator accounts, by SMS only: the committees have no real
    mailbox. In simulation mode (see grm/messaging.py) nothing is sent; every reminder is logged.
    """

    SMS_MAX_LENGTH = 160

    @staticmethod
    def send_bulk_notifications(user_ids, message, sent_by=None):
        """
        Send (or simulate) a reminder SMS to each selected account.

        Returns:
            dict: total, sent, simulated, skipped (no phone), failed, errors, mode
        """
        results = {
            'total': len(user_ids),
            'sent': 0,
            'simulated': 0,
            'failed': 0,
            'skipped': 0,
            'errors': [],
            'mode': messaging.mode(),
            # Reminders left in the mobile app (shown at its next synchronisation)
            'in_app': 0,
        }

        if not user_ids:
            return results

        users = User.objects.filter(id__in=user_ids).only('id', 'first_name', 'last_name', 'email', 'phone_number')
        body = message[: NotificationService.SMS_MAX_LENGTH]

        MobileReminder.objects.bulk_create(
            [MobileReminder(recipient=user, sent_by=sent_by, message=message[:500]) for user in users]
        )
        results['in_app'] = len(users)

        for user in users:
            log = {"kind": OutgoingMessage.COMMITTEE_REMINDER, "recipient_user": user, "sent_by": sent_by}
            if not user.phone_number:
                messaging.log_skipped(OutgoingMessage.SMS, body=body, **log)
                results['skipped'] += 1
                continue
            try:
                entry = messaging.deliver_sms(send_sms, normalize_phone_number(user.phone_number), body, **log)
            except Exception as e:
                results['failed'] += 1
                results['errors'].append(f"{user.name}: {str(e)}")
                logger.error(f"Failed to send the reminder to user {user.id}: {str(e)}")
                continue
            results['simulated' if entry.status == OutgoingMessage.SIMULATED else 'sent'] += 1

        return results

    @staticmethod
    def get_users_info(user_ids):
        """
        Get user information for display in modal.

        Only returns users that have either a Facilitator or GovernmentWorker relation.

        Args:
            user_ids (list): List of user IDs

        Returns:
            list: List of dicts with user info ordered by name
        """
        if not user_ids:
            return []

        users = (
            User.objects.filter(
                Q(facilitator__isnull=False) | Q(governmentworker__isnull=False),
                id__in=user_ids,
                is_training_account=False,
            )
            .only('id', 'first_name', 'last_name', 'email', 'phone_number')
            .order_by('first_name', 'last_name')
            .distinct()
        )

        return [
            {
                'id': user.id,
                'name': user.name,
                'email': user.email or _('No email'),
                'phone': user.phone_number or _('No phone'),
                'has_email': bool(user.email),
                'has_phone': bool(user.phone_number),
            }
            for user in users
        ]
