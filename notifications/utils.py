import logging

from django.db import transaction

from .models import Notification
from .tasks import send_notification_async

logger = logging.getLogger('notifications')


def _dispatch_async(user_id, title, body):
    def _send():
        try:
            send_notification_async.delay(user_id, title, body)
        except Exception as exc:
            logger.warning('Failed to enqueue notification for user %s: %s', user_id, type(exc).__name__)

    transaction.on_commit(_send)


def notify(recipient, title, body='', notif_type='INFO', link='', task_id=None, project_id=None):
    """Create a single in-app notification and trigger async delivery after commit."""
    Notification.objects.create(
        recipient=recipient,
        title=title,
        body=body,
        type=notif_type,
        link=link or '',
        task_id=task_id,
        project_id=project_id,
    )
    _dispatch_async(recipient.id, title, body)


def notify_many(recipients, title, body='', notif_type='INFO', link=''):
    """Create the same notification for multiple users + trigger async delivery after commit."""
    recipients = list(recipients)
    Notification.objects.bulk_create([
        Notification(
            recipient=r,
            title=title,
            body=body,
            type=notif_type,
            link=link or '',
        )
        for r in recipients
    ])
    for r in recipients:
        _dispatch_async(r.id, title, body)
