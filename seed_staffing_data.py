import os
import django
import random
import datetime

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.db import connection
from django.utils import timezone
from matching.models import EmployeeProfile
from workflows.models import WorkflowTask
from matching.staffing_service import StaffingService

def seed_history():
    with connection.cursor() as cursor:
        cursor.execute("""
            DELETE FROM ai_staffing.task_outcomes;
            DELETE FROM ai_staffing.task_executions;
            DELETE FROM ai_staffing.task_assignment_snapshots;
            DELETE FROM ai_staffing.task_assignments;
        """)

    profiles = list(EmployeeProfile.objects.select_related('user').all())
    tasks = list(WorkflowTask.objects.all())

    if not profiles or not tasks:
        print("Недостаточно профилей или задач в БД.")
        return

    print(f"Найдено {len(profiles)} профилей сотрудников и {len(tasks)} задач.")
    created_count = 0

    for i, task in enumerate(tasks):
        # Выбираем случайного сотрудника из доступных (или назначенного)
        emp = task.assigned_to.profile if (task.assigned_to and hasattr(task.assigned_to, 'profile')) else random.choice(profiles)

        # 1. Фиксируем назначение со снимком
        rec_id = None
        cand_id = None
        assignment_id = StaffingService.record_assignment_with_snapshot(
            task=task,
            profile=emp,
            recommendation_id=rec_id,
            candidate_id=cand_id,
            assigned_by="seed_script"
        )

        # 2. Моделируем правдоподобный исход выполнения задачи:
        # Если у сотрудника высокий K (компетенции) и A (доступность) — вероятность успеха выше
        crit = StaffingService.calculate_criteria(emp, task)
        success_prob = 0.2 + 0.35 * crit["K"] + 0.25 * crit["P"] + 0.2 * crit["A"]
        is_success = random.random() < success_prob

        critical_defects = 0 if is_success else random.choice([1, 2])
        rework_count = random.choice([0, 1]) if is_success else random.choice([2, 3])
        quality = round(random.uniform(80.0, 100.0) if is_success else random.uniform(30.0, 65.0), 1)
        actual_hours = float(task.estimated_hours or 8.0) * (random.uniform(0.9, 1.1) if is_success else random.uniform(1.2, 1.6))

        # 3. Фиксируем исход
        StaffingService.record_task_outcome(
            task=task,
            assignment_id=assignment_id,
            accepted=is_success,
            quality_score=quality,
            critical_defects=critical_defects,
            total_defects=critical_defects + random.randint(0, 2),
            rework_count=rework_count,
            actual_effort_hours=actual_hours
        )
        created_count += 1

    print(f"Успешно создано {created_count} исторических записей со снимками и результатами выполнения!")

if __name__ == '__main__':
    seed_history()
