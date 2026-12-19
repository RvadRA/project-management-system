from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from .models import Notification
from .tasks import get_task_progress, send_notification_async
from .utils import notify

User = get_user_model()


class NotificationTasksTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='notif_user', email='user@example.com', password='Password123!', role='EMPLOYEE',
        )
        self.profile = self.user.profile
        self.profile.telegram_chat_id = '123456'
        self.profile.notify_telegram = False
        self.profile.save()

    def test_get_task_progress_ignores_string_checklist_items(self):
        task = SimpleNamespace(status='IN_PROGRESS', checklist=['raw text', {'is_done': True}, {'is_done': False}])
        self.assertEqual(get_task_progress(task), 33)

    @override_settings(TELEGRAM_BOT_TOKEN='fake-token', SLACK_WEBHOOK_URL='https://hooks.example.test/slack')
    @mock.patch('notifications.tasks.requests.post')
    def test_disabled_telegram_does_not_block_other_channels(self, post):
        send_notification_async(self.user.id, 'Title <1>', 'Body & 2', channels=('telegram', 'slack'))
        self.assertEqual(post.call_count, 1)
        self.assertIn('hooks.example.test', post.call_args.args[0])

    @override_settings(TELEGRAM_BOT_TOKEN='fake-token')
    @mock.patch('notifications.tasks.requests.post')
    def test_telegram_escapes_html_characters(self, post):
        self.profile.notify_telegram = True
        self.profile.save(update_fields=['notify_telegram'])
        send_notification_async(self.user.id, 'A < B', 'C & D > E', channels=('telegram',))
        text = post.call_args.kwargs['json']['text']
        self.assertIn('&lt;', text)
        self.assertIn('&amp;', text)
        self.assertIn('&gt;', text)

    def test_notify_survives_broker_failure(self):
        with self.captureOnCommitCallbacks(execute=True):
            with mock.patch('notifications.utils.send_notification_async.delay', side_effect=RuntimeError('redis down')):
                notify(self.user, 'Hello', 'World')
        self.assertEqual(Notification.objects.filter(recipient=self.user).count(), 1)
