import json
from django.conf import settings
from django.core.management.base import BaseCommand
from django_celery_beat.models import PeriodicTask, CrontabSchedule


class Command(BaseCommand):
    help = "Настройка периодической задачи Celery Beat для автоматического переобучения модели подбора персонала."

    def handle(self, *args, **options):
        tz_name = getattr(settings, 'TIME_ZONE', 'UTC')
        schedule, _ = CrontabSchedule.objects.get_or_create(
            minute='0',
            hour='3',
            day_of_week='*',
            day_of_month='*',
            month_of_year='*',
            timezone=tz_name,
        )

        task, created = PeriodicTask.objects.update_or_create(
            name='staffing-auto-retrain',
            defaults={
                'crontab': schedule,
                'task': 'matching.tasks.auto_retrain_staffing',
                'args': json.dumps([]),
                'kwargs': json.dumps({}),
                'enabled': True,
                'description': 'Ежедневное плановое переобучение ML-модели подбора персонала при накоплении новых результатов',
            }
        )

        action = "создана" if created else "обновлена"
        self.stdout.write(self.style.SUCCESS(f"Периодическая задача 'staffing-auto-retrain' успешно {action} (ID={task.id})."))
