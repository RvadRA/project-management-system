from pathlib import Path
from django.core.management.base import BaseCommand
from django.db import connection, transaction


class Command(BaseCommand):
    help = "Инициализация аналитической схемы ai_staffing и сидирование экспертной модели."

    def add_arguments(self, parser):
        parser.add_argument(
            '--seed-expert',
            action='store_true',
            dest='seed_expert',
            help='Создать и активировать базовую экспертную модель staffing_recommendation_model',
        )

    def handle(self, *args, **options):
        seed_expert = options.get('seed_expert', False)

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT 1 
                FROM information_schema.schemata 
                WHERE schema_name = 'ai_staffing';
            """)
            schema_exists = cursor.fetchone() is not None

        if schema_exists:
            self.stdout.write(self.style.SUCCESS("already_initialized: Схема ai_staffing уже существует."))
        else:
            sql_file = Path(__file__).resolve().parent.parent.parent / 'sql' / 'ai_staffing_schema.sql'
            if not sql_file.exists():
                self.stderr.write(self.style.ERROR(f"SQL-файл схемы не найден: {sql_file}"))
                return

            self.stdout.write(f"Выполнение DDL из {sql_file}...")
            sql_content = sql_file.read_text(encoding='utf-8')
            # Фильтруем строки с мета-командами psql, начинающимися с \
            filtered_lines = [
                line for line in sql_content.splitlines()
                if not line.strip().startswith('\\')
            ]
            clean_sql = '\n'.join(filtered_lines)

            with connection.cursor() as cursor:
                with transaction.atomic():
                    cursor.execute(clean_sql)
            self.stdout.write(self.style.SUCCESS("Схема ai_staffing успешно создана."))

        if seed_expert:
            self._seed_expert_model()

    def _seed_expert_model(self):
        with connection.cursor() as cursor:
            # Проверяем, есть ли уже активная модель для staffing_recommendation_model
            cursor.execute("""
                SELECT model_version_id, version_label 
                FROM ai_staffing.model_versions 
                WHERE model_name = 'staffing_recommendation_model' AND model_status = 'active'
                LIMIT 1;
            """)
            active = cursor.fetchone()
            if active:
                self.stdout.write(
                    self.style.NOTICE(f"Активная модель уже существует: {active[1]} (id={active[0]}). Пропуск сидирования.")
                )
                return

            # Проверяем, существует ли v1.0-expert
            cursor.execute("""
                SELECT model_version_id 
                FROM ai_staffing.model_versions 
                WHERE model_name = 'staffing_recommendation_model' AND version_label = 'v1.0-expert'
                LIMIT 1;
            """)
            existing = cursor.fetchone()
            if existing:
                model_id = existing[0]
            else:
                cursor.execute("""
                    INSERT INTO ai_staffing.model_versions (
                        version_label, model_name, model_type, algorithm,
                        model_status, sample_size, feature_schema, hyperparameters,
                        created_by, notes
                    ) VALUES (
                        'v1.0-expert', 'staffing_recommendation_model', 'expert', 'weighted_sum',
                        'approved', 0, 
                        '{"criteria": ["K", "P", "T", "Q", "A", "D"]}'::jsonb,
                        '{"weights": {"K": 0.25, "P": 0.15, "T": 0.15, "Q": 0.15, "A": 0.15, "D": 0.15}, "feature_means": {"K": 0.5, "P": 0.5, "T": 0.5, "Q": 0.5, "A": 0.5, "D": 0.5}}'::jsonb,
                        'init_command', 'Базовая экспертная модель подбора исполнителей'
                    ) RETURNING model_version_id;
                """)
                model_id = cursor.fetchone()[0]

                weights = {"K": 0.25, "P": 0.15, "T": 0.15, "Q": 0.15, "A": 0.15, "D": 0.15}
                for code, val in weights.items():
                    cursor.execute("""
                        INSERT INTO ai_staffing.model_coefficients (
                            model_version_id, criterion_code, coefficient_value, is_intercept
                        ) VALUES (%s, %s, %s, FALSE)
                        ON CONFLICT (model_version_id, criterion_code) DO NOTHING;
                    """, [model_id, code, val])

                cursor.execute("""
                    INSERT INTO ai_staffing.model_coefficients (
                        model_version_id, criterion_code, coefficient_value, is_intercept
                    ) VALUES (%s, 'intercept', 0.0, TRUE)
                    ON CONFLICT (model_version_id, criterion_code) DO NOTHING;
                """, [model_id])

            # Активируем через процедуру set_model_status
            cursor.execute("""
                SELECT ai_staffing.set_model_status(%s, 'active', 'init_ai_staffing', 'Активация базовой экспертной модели');
            """, [model_id])

            self.stdout.write(self.style.SUCCESS(f"Экспертная модель v1.0-expert успешно активирована (id={model_id})."))
