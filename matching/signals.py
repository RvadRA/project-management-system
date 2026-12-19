from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_profile_for_new_user(sender, instance, created, raw=False, **kwargs):
    """
    Пользователь, созданный в «Настройках», раньше оставался без профиля сотрудника
    и поэтому не участвовал в подборе команды. Администраторам профиль не создаём.
    """
    if raw or not created or instance.role == 'ADMIN':
        return
    from .services import ensure_profile
    ensure_profile(instance)


@receiver(post_save, sender='projects.Project')
def record_participations_on_completion(sender, instance, raw=False, **kwargs):
    """При завершении проекта сохраняем участие команды в историю сотрудников."""
    if raw or instance.status != 'COMPLETED':
        return
    from .services import sync_project_participations
    sync_project_participations(instance)


@receiver(post_save, sender='workflows.WorkflowTask')
def record_task_assignment_snapshot_on_assign(sender, instance, created, raw=False, **kwargs):
    """
    При любом назначении исполнителя на задачу (на доске, в плане или через API)
    автоматически фиксируем неизменяемый снимок характеристик в ai_staffing.task_assignment_snapshots.
    """
    if raw or not instance.assigned_to:
        return

    from matching.models import EmployeeProfile
    profile = EmployeeProfile.objects.filter(user=instance.assigned_to).first()
    if not profile:
        return

    try:
        from matching.staffing_service import StaffingService
        from django.db import connection, transaction
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT 1 FROM information_schema.tables 
                    WHERE table_schema = 'ai_staffing' AND table_name = 'task_assignments';
                """)
                if not cursor.fetchone():
                    return

                cursor.execute("""
                    SELECT 1 FROM ai_staffing.task_assignments ta
                    JOIN ai_staffing.task_assignment_snapshots tas ON tas.assignment_id = ta.assignment_id
                    JOIN ai_staffing.tasks t ON t.task_id = ta.task_id
                    JOIN ai_staffing.employees e ON e.employee_id = ta.employee_id
                    WHERE t.source_system = 'pms' AND t.external_id = %s
                      AND e.source_system = 'pms' AND e.external_id = %s;
                """, [str(instance.id), str(profile.id)])
                if cursor.fetchone():
                    return  # Снимок на момент назначения уже сохранен

            StaffingService.record_assignment_with_snapshot(
                task=instance,
                profile=profile,
                assigned_by="auto_signal"
            )
    except Exception as exc:
        import logging
        logging.getLogger('ai').warning("Automatic snapshot creation via signal failed: %s", exc)

