from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = (
        "Устаревшее имя команды seed_reference. Оставлено для совместимости: "
        "заполняет те же справочники и не создаёт пользователей, проекты и задачи."
    )

    def add_arguments(self, parser):
        parser.add_argument('--skip-skills', action='store_true', help='Не заполнять навыки')
        parser.add_argument('--skip-calendar', action='store_true', help='Не создавать календарь')
        parser.add_argument('--skip-blocks', action='store_true', help='Не создавать шаблоны блоков')
        parser.add_argument('--dry-run', action='store_true', help='Только показать план изменений')

    def handle(self, *args, **options):
        self.stdout.write(self.style.WARNING(
            'Команда seed_enterprise_data устарела. Используйте seed_reference.'
        ))
        call_command(
            'seed_reference',
            skip_skills=options['skip_skills'],
            skip_calendar=options['skip_calendar'],
            skip_blocks=options['skip_blocks'],
            dry_run=options['dry_run'],
        )
