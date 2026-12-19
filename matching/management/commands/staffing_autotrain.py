import sys
import logging
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection

from matching.ml_trainer import StaffingMLTrainer

logger = logging.getLogger('ai')


class Command(BaseCommand):
    help = "Автоматический запуск адаптивного переобучения модели подбора при накоплении новых результатов."

    def add_arguments(self, parser):
        parser.add_argument(
            '--min-new',
            type=int,
            default=getattr(settings, 'STAFFING_AUTO_TRAIN_MIN_NEW_OUTCOMES', 20),
            help='Минимальное число новых завершённых задач для запуска обучения',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Принудительный запуск обучения даже при недостаточном числе новых задач (при соблюдении мин. выборки)',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Режим имитации: оценить готовность выборки без выполнения обучения',
        )

    def handle(self, *args, **options):
        min_new = options['min_new']
        force = options['force']
        dry_run = options['dry_run']

        lock_acquired = False
        try:
            # 1. Advisory-lock
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_lock(hashtext('staffing_auto_retrain'));")
                lock_acquired = cursor.fetchone()[0]

            if not lock_acquired:
                self.stdout.write(self.style.WARNING("skipped: locked (другой процесс уже выполняет переобучение)"))
                return

            # 2. Оценка готовности данных
            ready, diag = StaffingMLTrainer.is_ready_to_train(min_new=min_new)

            if dry_run:
                self.stdout.write(self.style.NOTICE(f"[DRY-RUN] Готовность: {ready}, Диагностика: {diag}"))
                return

            if not ready and not force:
                self.stdout.write(self.style.NOTICE(f"skipped: not_enough_data. {diag}"))
                return

            # 3. Обучение
            self.stdout.write(f"Запуск переобучения модели (force={force})...")
            result = StaffingMLTrainer.train_new_version(auto_activate=True, actor="auto_scheduler")

            gate_passed = result.get("gate_passed", False)
            status_text = "trained" if gate_passed else "blocked"
            out_msg = (
                f"{status_text}: версия {result.get('version_label')} "
                f"(Gate passed: {gate_passed}, sample_size={result.get('sample_size')}). "
                f"Метрики: {result.get('metrics')}"
            )
            if gate_passed:
                self.stdout.write(self.style.SUCCESS(out_msg))
            else:
                self.stdout.write(self.style.WARNING(out_msg))

        except Exception as exc:
            logger.exception("staffing_autotrain failed: %s", exc)
            self.stderr.write(self.style.ERROR(f"Ошибка переобучения: {exc}"))
            sys.exit(1)
        finally:
            if lock_acquired:
                try:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_advisory_unlock(hashtext('staffing_auto_retrain'));")
                except Exception as unlock_err:
                    logger.error("Failed to release advisory lock: %s", unlock_err)
