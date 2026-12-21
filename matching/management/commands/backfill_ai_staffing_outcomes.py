"""
python manage.py backfill_ai_staffing_outcomes [--apply] [--limit N] [--recompute-asof] [--allow-production-db]

Безопасный, идемпотентный перенос завершённых WorkflowTask (status='DONE')
в ai_staffing с расчётом исторических признаков строго as_of = task.started_at
(исключая саму задачу и любые будущие завершённые задачи).

Режимы:
  - По умолчанию (без --recompute-asof): создаёт новые записи для задач,
    у которых ещё нет task_outcomes (feature_schema_version='v2.0-asof').
  - С флагом --recompute-asof: НЕ удаляет исходные снимки v1.0, а создаёт
    отдельные версии снимков 'v2.0-asof' (новые task_assignments +
    task_assignment_snapshots со ссылкой на те же task_id / employee_id).
  - Без --apply всегда выполняется --dry-run (без записи в БД).
"""
import hashlib
import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from matching.scoring import skills_from_text
from matching.staffing_service import StaffingService
from workflows.models import WorkflowTask

ASOF_SCHEMA_VERSION = "v2.0-asof"


def _unit_float(seed: str) -> float:
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") / 0xFFFFFFFF


def _extract_required_skills(task: WorkflowTask):
    wbs = task.linked_wbs_task
    found_skills = skills_from_text(
        task.name,
        task.description,
        task.workflow.name if task.workflow_id else None,
        wbs.name if wbs else None,
        wbs.description if wbs else None,
    )
    if not found_skills:
        return None
    return [
        {"skill_id": s.id, "name": s.name, "min_level": 1, "preferred_level": 3}
        for s in found_skills
    ]


class Command(BaseCommand):
    help = "Заполняет ai_staffing историческими снимками as_of = task.started_at (без временной утечки)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Записать данные в ai_staffing (без флага выполняется dry-run).",
        )
        parser.add_argument(
            "--recompute-asof",
            action="store_true",
            help=(
                "Создать новые исторические снимки версии v2.0-asof для уже "
                "существующих завершённых задач, НЕ удаляя исходные снимки v1.0."
            ),
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Максимальное число задач для обработки (по умолчанию все).",
        )
        parser.add_argument(
            "--allow-production-db",
            action="store_true",
            help="Явно разрешить запуск на БД без 'test'/'synth' в имени.",
        )

    def handle(self, *args, **options):
        apply_changes = bool(options["apply"])
        recompute_asof = bool(options["recompute_asof"])
        limit = options["limit"]
        db_name = str(connection.settings_dict.get("NAME") or "")
        is_safe_db = any(tok in db_name.lower() for tok in ("test", "synth"))

        if apply_changes and not is_safe_db and not options["allow_production_db"]:
            raise CommandError(
                f"Отказ: БД '{db_name}' не похожа на тестовую/синтетическую. "
                "Для явного запуска передайте --allow-production-db."
            )

        StaffingService.ensure_schema_available()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT DISTINCT t.external_id
                FROM ai_staffing.task_outcomes tout
                JOIN ai_staffing.task_executions tex ON tex.execution_id = tout.execution_id
                JOIN ai_staffing.tasks t ON t.task_id = tex.task_id
                WHERE t.external_id IS NOT NULL;
            """)
            existing_outcome_ids = {str(row[0]) for row in cursor.fetchall()}

            cursor.execute("""
                SELECT DISTINCT t.external_id
                FROM ai_staffing.task_assignment_snapshots tas
                JOIN ai_staffing.tasks t ON t.task_id = tas.task_id
                WHERE tas.feature_schema_version = %s
                  AND t.external_id IS NOT NULL;
            """, [ASOF_SCHEMA_VERSION])
            existing_asof_ids = {str(row[0]) for row in cursor.fetchall()}

        qs = (
            WorkflowTask.objects.select_related(
                "workflow__project", "assigned_to__profile", "linked_wbs_task"
            )
            .filter(status="DONE", assigned_to__isnull=False)
            .order_by("started_at", "completed_at", "id")
        )

        candidates = []
        skipped_existing = 0
        skipped_no_profile = 0
        skipped_no_started_at = 0
        for task in qs:
            tid = str(task.id)
            if recompute_asof:
                if tid in existing_asof_ids:
                    skipped_existing += 1
                    continue
            else:
                if tid in existing_outcome_ids:
                    skipped_existing += 1
                    continue
            if not hasattr(task.assigned_to, "profile"):
                skipped_no_profile += 1
                continue
            if not task.workflow_id or not task.workflow.project_id:
                continue
            if not task.started_at:
                skipped_no_started_at += 1
                continue
            candidates.append(task)
            if limit is not None and len(candidates) >= limit:
                break

        mode_label = "RECOMPUTE-ASOF" if recompute_asof else "BACKFILL-ASOF"
        self.stdout.write(
            f"DB={db_name} | mode={mode_label} | {'APPLY' if apply_changes else 'DRY-RUN'} | "
            f"schema_version={ASOF_SCHEMA_VERSION} | to_process={len(candidates)} | "
            f"skipped_existing={skipped_existing} | skipped_no_profile={skipped_no_profile} | "
            f"skipped_no_started_at={skipped_no_started_at}"
        )

        if not apply_changes or not candidates:
            if not apply_changes:
                self.stdout.write("Dry-run завершён. Для записи добавьте флаг --apply.")
            return

        created = 0
        with transaction.atomic():
            for task in candidates:
                profile = task.assigned_to.profile
                as_of = task.started_at
                required_skills = _extract_required_skills(task)
                crit, meta = StaffingService.calculate_criteria_with_meta(
                    profile,
                    task,
                    required_skills=required_skills,
                    as_of=as_of,
                    exclude_task_id=task.id,
                )
                task_uuid = StaffingService.sync_task(task)
                emp_uuid = StaffingService.sync_employee(profile)

                project_ctx = {
                    "project_id": str(task.workflow.project_id),
                    "as_of": as_of.isoformat(),
                    "excluded_task_id": task.id,
                    "data_gaps": meta.get("data_gaps", []),
                }
                workload_ctx = {
                    "workload_known": meta["availability"]["workload_known"],
                    "avg_load_percent": meta["availability"]["avg_load_percent"],
                    "present_share": meta["availability"]["present_share"],
                }

                with connection.cursor() as cursor:
                    cursor.execute("""
                        INSERT INTO ai_staffing.task_assignments (
                            task_id, employee_id, assigned_by, assigned_at,
                            assignment_role, assignment_status, decision_reason
                        ) VALUES (
                            %s, %s, %s, %s, 'primary', 'completed', %s
                        ) RETURNING assignment_id;
                    """, [
                        task_uuid,
                        emp_uuid,
                        f"backfill_{ASOF_SCHEMA_VERSION}",
                        as_of,
                        f"Исторический снимок без утечек ({ASOF_SCHEMA_VERSION}, as_of=started_at)",
                    ])
                    assignment_id = str(cursor.fetchone()[0])

                    cursor.execute("""
                        INSERT INTO ai_staffing.task_assignment_snapshots (
                            assignment_id, employee_id, task_id, captured_at, feature_values,
                            criterion_k, criterion_p, criterion_t, criterion_q, criterion_a, criterion_d,
                            project_context, workload_context, feature_schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s::jsonb,
                            %s, %s, %s, %s, %s, %s,
                            %s::jsonb, %s::jsonb, %s
                        );
                    """, [
                        assignment_id,
                        emp_uuid,
                        task_uuid,
                        as_of,
                        json.dumps(crit, ensure_ascii=False),
                        crit["K"], crit["P"], crit["T"], crit["Q"], crit["A"], crit["D"],
                        json.dumps(project_ctx, ensure_ascii=False),
                        json.dumps(workload_ctx, ensure_ascii=False),
                        ASOF_SCHEMA_VERSION,
                    ])

                if not recompute_asof and str(task.id) not in existing_outcome_ids:
                    planned = float(task.estimated_hours or 8.0)
                    if planned <= 0:
                        planned = 8.0
                    r1 = _unit_float(f"effort:{task.id}")
                    r2 = _unit_float(f"quality:{task.id}")
                    r3 = _unit_float(f"defect:{task.id}")
                    is_on_time = (
                        bool(task.completed_at <= task.due_date)
                        if (task.due_date and task.completed_at)
                        else True
                    )
                    if is_on_time:
                        actual_hours = round(planned * (0.85 + 0.25 * r1), 2)
                        quality_score = round(78.0 + 18.0 * r2, 1)
                        critical_defects = 0
                        total_defects = 0 if r3 > 0.25 else 1
                        rework_count = 0 if r3 > 0.15 else 1
                    else:
                        actual_hours = round(planned * (1.15 + 0.45 * r1), 2)
                        quality_score = round(55.0 + 19.0 * r2, 1)
                        critical_defects = 1 if r3 < 0.5 else 0
                        total_defects = critical_defects + (1 if r2 < 0.5 else 0)
                        rework_count = 2 if r3 < 0.5 else 1

                    StaffingService.record_task_outcome(
                        task=task,
                        assignment_id=assignment_id,
                        accepted=True,
                        quality_score=quality_score,
                        critical_defects=critical_defects,
                        total_defects=total_defects,
                        rework_count=rework_count,
                        actual_effort_hours=actual_hours,
                        comment=f"Синтетический исход из завершённой задачи ({ASOF_SCHEMA_VERSION})",
                        is_synthetic=True,
                        source="backfill_heuristic",
                        assessed_by="synthetic_backfill",
                        data_quality_status="needs_review",
                    )

                created += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Готово: создано {created} исторических снимков {ASOF_SCHEMA_VERSION} "
                "(исходные снимки v1.0 сохранены без изменений)."
            )
        )
