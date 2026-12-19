import datetime

from django.core.management.base import BaseCommand
from django.db import transaction

from matching.models import Skill
from plans import reference_data
from plans.models import (
    CalendarHoliday,
    ProjectDomain,
    ProjectRole,
    Risk,
    WorkCalendar,
)
from projects.models import PlanningBlock


class Command(BaseCommand):
    help = (
        "Заполняет справочники для нового развёртывания: навыки, домены, должности, "
        "риски, производственный календарь и шаблоны блоков. Не создаёт пользователей, "
        "проекты и задачи. Команда идемпотентна."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--skip-skills',
            action='store_true',
            help='Не заполнять справочник навыков',
        )
        parser.add_argument(
            '--skip-calendar',
            action='store_true',
            help='Не создавать производственный календарь и праздники',
        )
        parser.add_argument(
            '--skip-blocks',
            action='store_true',
            help='Не создавать шаблоны планировочных блоков',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Только показать, сколько записей будет добавлено, без записи в базу',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        if dry_run:
            self.stdout.write(self.style.WARNING('[DRY-RUN] Изменения в базу не записываются.'))

        with transaction.atomic():
            if not options['skip_skills']:
                created, existing = self._seed_skills(dry_run)
                self._report('Навыки', created, existing, dry_run)

            created, existing = self._seed_catalogs(dry_run)
            self._report('Домены, должности и риски', created, existing, dry_run)

            if not options['skip_calendar']:
                created, existing = self._seed_calendar(dry_run)
                self._report('Производственный календарь', created, existing, dry_run)

            if not options['skip_blocks']:
                created, existing = self._seed_planning_blocks(dry_run)
                self._report('Шаблоны блоков', created, existing, dry_run)

        if dry_run:
            self.stdout.write(self.style.SUCCESS('[DRY-RUN] Проверка завершена.'))
        else:
            self.stdout.write(self.style.SUCCESS('Справочные данные заполнены.'))

    # ── helpers ─────────────────────────────────────────────────────────

    @staticmethod
    def _ensure(model, lookup, defaults, fill_fields=(), dry_run=False):
        """Вернуть True, если запись была бы создана (или создана)."""
        obj = model.objects.filter(**lookup).first()
        if obj is None:
            if not dry_run:
                model.objects.create(**lookup, **defaults)
            return True

        if not dry_run:
            changed = [field for field in fill_fields if not getattr(obj, field)]
            if changed:
                for field in changed:
                    setattr(obj, field, defaults.get(field, ''))
                obj.save(update_fields=changed)
        return False

    def _report(self, title, created, existing, dry_run):
        prefix = '[DRY-RUN] ' if dry_run else ''
        self.stdout.write(
            f'{prefix}{title}: добавлено {created}, уже было {existing}'
        )

    # ── sections ────────────────────────────────────────────────────────

    def _seed_skills(self, dry_run):
        created = existing = 0
        for name, category in reference_data.SKILLS:
            if self._ensure(
                Skill,
                {'name': name},
                {'category': category},
                fill_fields=('category',),
                dry_run=dry_run,
            ):
                created += 1
            else:
                existing += 1
        return created, existing

    def _seed_catalogs(self, dry_run):
        created = existing = 0

        for name, description in reference_data.DOMAINS:
            if self._ensure(
                ProjectDomain,
                {'name': name},
                {'description': description},
                fill_fields=('description',),
                dry_run=dry_run,
            ):
                created += 1
            else:
                existing += 1

        for name, description in reference_data.PROJECT_ROLES:
            if self._ensure(
                ProjectRole,
                {'name': name},
                {'description': description},
                fill_fields=('description',),
                dry_run=dry_run,
            ):
                created += 1
            else:
                existing += 1

        for name, description, probability, impact in reference_data.RISKS:
            if self._ensure(
                Risk,
                {'name': name},
                {
                    'description': description,
                    'probability': probability,
                    'impact': impact,
                },
                fill_fields=('description',),
                dry_run=dry_run,
            ):
                created += 1
            else:
                existing += 1

        return created, existing

    def _seed_calendar(self, dry_run):
        calendar = WorkCalendar.objects.filter(
            name=reference_data.DEFAULT_CALENDAR_NAME
        ).first()

        if calendar is None:
            if dry_run:
                return 1 + len(reference_data.HOLIDAYS_2026), 0
            calendar = WorkCalendar.objects.create(
                name=reference_data.DEFAULT_CALENDAR_NAME,
                is_default=True,
            )
            created, existing = 1, 0
        else:
            created, existing = 0, 1
        for date_text, name in reference_data.HOLIDAYS_2026:
            day = datetime.datetime.strptime(date_text, '%Y-%m-%d').date()
            if self._ensure(
                CalendarHoliday,
                {'calendar': calendar, 'date': day},
                {'name': name},
                fill_fields=('name',),
                dry_run=dry_run,
            ):
                created += 1
            else:
                existing += 1
        return created, existing

    def _seed_planning_blocks(self, dry_run):
        created = existing = 0
        for name, domain, complexity, duration, success_rate in reference_data.PLANNING_BLOCKS:
            if self._ensure(
                PlanningBlock,
                {'name': name, 'is_template': True},
                {
                    'domain': domain,
                    'complexity': complexity,
                    'avg_duration': duration,
                    'success_rate': success_rate,
                },
                dry_run=dry_run,
            ):
                created += 1
            else:
                existing += 1
        return created, existing
