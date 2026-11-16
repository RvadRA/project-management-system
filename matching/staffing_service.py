import json
import math
import uuid
import datetime
from decimal import Decimal
from typing import Dict, List, Optional, Tuple, Any

from django.db import connection, models
from django.utils import timezone

from matching.models import (
    EmployeeProfile, EmployeeSkill, EmployeeUnavailability,
    ProjectParticipation, Skill, WorkloadEntry
)
from workflows.models import WorkflowTask
from projects.models import Project, Task


class StaffingService:
    """
    Интеллектуальный сервис подбора исполнителей, интегрированный со схемой ai_staffing.
    Реализует:
      1. Загрузку активной модели и коэффициентов (K, P, T, Q, A, D).
      2. Расчёт 6 базовых критериев для каждого кандидата.
      3. Формирование рекомендаций и сохранение снимков характеристик.
      4. Фиксацию назначения и сохранение снимка на момент назначения (task_assignment_snapshots).
      5. Фиксацию результатов выполнения задачи (task_outcomes).
    """

    @classmethod
    def get_active_model(cls) -> Dict[str, Any]:
        """Получить текущую активную модель и её коэффициенты из ai_staffing."""
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT model_version_id, model_name, version_label, model_type, algorithm, activated_at, sample_size
                FROM ai_staffing.v_active_model
                LIMIT 1;
            """)
            row = cursor.fetchone()
            if not row:
                raise RuntimeError("В схеме ai_staffing нет активной модели. Запустите init_expert_model.py")

            model_info = {
                "model_version_id": str(row[0]),
                "model_name": row[1],
                "version_label": row[2],
                "model_type": row[3],
                "algorithm": row[4],
                "activated_at": row[5].isoformat() if row[5] else None,
                "sample_size": row[6],
                "coefficients": {},
                "intercept": 0.0,
            }

            cursor.execute("""
                SELECT criterion_code, coefficient_value, is_intercept
                FROM ai_staffing.model_coefficients
                WHERE model_version_id = %s;
            """, [row[0]])

            for code, val, is_intercept in cursor.fetchall():
                fval = float(val)
                if is_intercept or code == "intercept":
                    model_info["intercept"] = fval
                else:
                    model_info["coefficients"][code] = fval

            return model_info

    @classmethod
    def sync_employee(cls, profile: EmployeeProfile) -> str:
        """Синхронизирует профиль сотрудника в ai_staffing.employees и возвращает его UUID."""
        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO ai_staffing.employees (
                    external_id, source_system, full_name, email, job_title, specialization, profile_data
                ) VALUES (
                    %s, 'pms', %s, %s, %s, %s, %s::jsonb
                )
                ON CONFLICT (source_system, external_id) DO UPDATE SET
                    full_name = EXCLUDED.full_name,
                    email = EXCLUDED.email,
                    job_title = EXCLUDED.job_title,
                    specialization = EXCLUDED.specialization,
                    profile_data = EXCLUDED.profile_data,
                    updated_at = now()
                RETURNING employee_id;
            """, [
                str(profile.id),
                profile.user.get_full_name() or profile.user.username,
                profile.user.email or "",
                profile.position or "",
                profile.domain or "",
                json.dumps({
                    "hourly_rate": float(profile.hourly_rate or 0),
                    "bio": profile.bio or ""
                })
            ])
            return str(cursor.fetchone()[0])

    @classmethod
    def sync_project(cls, project: Project) -> str:
        """Синхронизирует проект в ai_staffing.projects и возвращает его UUID."""
        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO ai_staffing.projects (
                    external_id, source_system, project_name, description, domain
                ) VALUES (
                    %s, 'pms', %s, %s, %s
                )
                ON CONFLICT (source_system, external_id) DO UPDATE SET
                    project_name = EXCLUDED.project_name,
                    description = EXCLUDED.description,
                    domain = EXCLUDED.domain,
                    updated_at = now()
                RETURNING project_id;
            """, [
                str(project.id),
                project.name,
                project.description or "",
                project.domain or ""
            ])
            return str(cursor.fetchone()[0])

    @classmethod
    def sync_task(cls, workflow_task: WorkflowTask) -> str:
        """Синхронизирует задачу в ai_staffing.tasks и возвращает её UUID."""
        project = None
        if workflow_task.workflow and workflow_task.workflow.project:
            project = workflow_task.workflow.project
        else:
            project = Project.objects.first()

        project_uuid = cls.sync_project(project) if project else None

        # complexity_level (1-5)
        risk_map = {"LOW": 1, "MEDIUM": 3, "HIGH": 5}
        comp_lvl = risk_map.get(str(workflow_task.risk_level).upper(), 3)

        due_at = None
        if workflow_task.due_date:
            due_at = datetime.datetime.combine(workflow_task.due_date, datetime.time(18, 0), tzinfo=timezone.get_current_timezone())

        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO ai_staffing.tasks (
                    external_id, source_system, project_id, title, description,
                    task_type, complexity_level, planned_effort_hours, planned_due_at
                ) VALUES (
                    %s, 'pms', %s, %s, %s, %s, %s, %s, %s
                )
                ON CONFLICT (source_system, external_id) DO UPDATE SET
                    project_id = EXCLUDED.project_id,
                    title = EXCLUDED.title,
                    description = EXCLUDED.description,
                    task_type = EXCLUDED.task_type,
                    complexity_level = EXCLUDED.complexity_level,
                    planned_effort_hours = EXCLUDED.planned_effort_hours,
                    planned_due_at = EXCLUDED.planned_due_at,
                    updated_at = now()
                RETURNING task_id;
            """, [
                str(workflow_task.id),
                project_uuid,
                workflow_task.name,
                workflow_task.description or "",
                workflow_task.task_type or "DEVELOPMENT",
                comp_lvl,
                float(workflow_task.estimated_hours or 8.0),
                due_at
            ])
            return str(cursor.fetchone()[0])

    @classmethod
    def calculate_criteria(
        cls,
        profile: EmployeeProfile,
        task: Any,
        required_skills: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, float]:
        """
        Расчёт 6 фундаментальных критериев подбора (K, P, T, Q, A, D) в диапазоне [0.0, 1.0]:
          K — Компетенции (соответствие стека и уровней владения)
          P — Опыт проекта (участие в проекте, знание его домена и модулей)
          T — Опыт аналогичных задач (выполнение задач схожего типа/сложности)
          Q — Качество (доля задач без дефектов и без повторных переделок)
          A — Доступность (1 - процент текущей загрузки, отсутствие отпусков)
          D — Дисциплина/сроки (соблюдение дедлайнов и плановых оценок)
        Поддерживает как сохранённый WorkflowTask, так и словарь черновика задачи.
        """
        # 1. Критерий K (Компетенции)
        user_skills = {es.skill.name.lower(): es.level for es in profile.employee_skills.all()}
        user_skill_ids = {es.skill_id: es.level for es in profile.employee_skills.all()}
        if required_skills:
            scores = []
            for req in required_skills:
                sname = req.get("name", "").lower()
                sid = req.get("skill_id")
                min_lvl = req.get("min_level", 2)
                user_lvl = user_skill_ids.get(sid) or user_skills.get(sname, 0)
                if user_lvl >= min_lvl:
                    scores.append(1.0)
                elif user_lvl > 0:
                    scores.append(user_lvl / min_lvl)
                else:
                    scores.append(0.0)
            k_score = sum(scores) / len(scores) if scores else 0.5
        else:
            # Если навыки не выделены явно — берем средний уровень подтвержденных навыков
            if user_skills:
                k_score = min(sum(user_skills.values()) / (len(user_skills) * 5.0), 1.0)
            else:
                k_score = 0.3

        # 2. Критерий P (Опыт в проекте и домене)
        if hasattr(task, 'workflow') and task.workflow and task.workflow.project:
            project = task.workflow.project
        elif isinstance(task, dict) and task.get('project'):
            project = task.get('project')
        elif hasattr(task, 'project') and task.project:
            project = task.project
        else:
            project = None

        p_score = 0.2
        if project:
            # Участие в этом же проекте
            in_project = ProjectParticipation.objects.filter(employee=profile, project=project).exists()
            domain_match = bool(profile.domain and project.domain and profile.domain.lower() == project.domain.lower())
            if in_project:
                p_score = 1.0
            elif domain_match:
                p_score = 0.7
            else:
                p_score = 0.4

        # 3. Критерий T (Опыт аналогичных задач)
        task_type = getattr(task, 'task_type', None) or (task.get('task_type') if isinstance(task, dict) else 'DEVELOPMENT')
        similar_done = WorkflowTask.objects.filter(
            assigned_to=profile.user,
            task_type=task_type,
            status__in=['DONE', 'COMPLETED']
        ).count()
        t_score = min(similar_done / 5.0, 1.0)
        if t_score < 0.2:
            t_score = 0.2

        # 4. Критерий Q (Качество)
        # Оцениваем по историческим отзывам и рейтингам
        participations = ProjectParticipation.objects.filter(employee=profile, performance_score__gt=0)
        if participations.exists():
            avg_perf = sum(p.performance_score for p in participations) / participations.count()
            q_score = max(0.1, min(1.0, avg_perf))
        else:
            q_score = 0.7  # Нейтральный prior при отсутствии дефектов

        # 5. Критерий A (Доступность)
        workload = profile.current_workload_percentage
        free_ratio = max(0.0, (100.0 - workload) / 100.0)
        today = datetime.date.today()
        raw_due = getattr(task, 'due_date', None) or (task.get('due_date') if isinstance(task, dict) else None)
        if isinstance(raw_due, str):
            try:
                task_due = datetime.date.fromisoformat(raw_due)
            except ValueError:
                task_due = today + datetime.timedelta(days=7)
        elif isinstance(raw_due, datetime.date):
            task_due = raw_due
        else:
            task_due = today + datetime.timedelta(days=7)

        has_absence = EmployeeUnavailability.objects.filter(
            employee=profile,
            start_date__lte=task_due,
            end_date__gte=today
        ).exists()
        if has_absence:
            free_ratio *= 0.3
        a_score = round(max(0.05, min(1.0, free_ratio)), 4)

        # 6. Критерий D (Соблюдение сроков и дисциплина)
        completed_tasks = WorkflowTask.objects.filter(
            assigned_to=profile.user,
            status__in=['DONE', 'COMPLETED']
        )
        total_comp = completed_tasks.count()
        if total_comp > 0:
            on_time = completed_tasks.filter(completed_at__date__lte=models.F('due_date')).count()
            d_score = max(0.1, min(1.0, on_time / total_comp))
        else:
            d_score = 0.6  # Нейтральный prior

        return {
            "K": round(k_score, 4),
            "P": round(p_score, 4),
            "T": round(t_score, 4),
            "Q": round(q_score, 4),
            "A": round(a_score, 4),
            "D": round(d_score, 4),
        }

    @classmethod
    def score_candidate(
        cls,
        criteria: Dict[str, float],
        model_info: Dict[str, Any]
    ) -> Tuple[float, float]:
        """
        Вычисляет итоговый балл и вероятность успеха:
        - Для 'expert' модели: взвешенная сумма критериев.
        - Для 'statistical' (логистическая регрессия):
            z = intercept + sum(beta_i * C_i)
            p = 1 / (1 + exp(-z))
        """
        coeffs = model_info["coefficients"]
        intercept = model_info.get("intercept", 0.0)
        mtype = model_info.get("model_type", "expert")

        z = intercept
        for code, val in criteria.items():
            weight = coeffs.get(code, 0.15)
            z += weight * val

        if mtype == "statistical":
            # Сигмоида
            prob = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, z))))
            score = prob
        else:
            # Экспертная линейная нормированная свертка
            score = max(0.0, min(1.0, z))
            prob = score

        return round(score, 4), round(prob, 4)

    @classmethod
    def generate_task_recommendation(
        cls,
        task: WorkflowTask,
        required_skills: Optional[List[Dict[str, Any]]] = None,
        candidate_profiles: Optional[List[EmployeeProfile]] = None
    ) -> Dict[str, Any]:
        """
        Генерирует рекомендацию подбора для задачи, сохраняет результаты
        в ai_staffing.task_recommendations, task_candidates и candidate_feature_snapshots.
        """
        model_info = cls.get_active_model()
        task_uuid = cls.sync_task(task)

        if candidate_profiles is None:
            candidate_profiles = list(EmployeeProfile.objects.select_related('user').all())

        candidates_data = []
        for prof in candidate_profiles:
            emp_uuid = cls.sync_employee(prof)
            crit = cls.calculate_criteria(prof, task, required_skills)
            score, prob = cls.score_candidate(crit, model_info)

            # Генерация обоснования
            strengths = []
            risks = []
            if crit["K"] >= 0.7:
                strengths.append("Высокое соответствие требуемым навыкам")
            elif crit["K"] < 0.4:
                risks.append("Недостаточный уровень ключевых компетенций")

            if crit["P"] >= 0.7:
                strengths.append("Знаком с архитектурой и доменной областью проекта")
            if crit["A"] >= 0.7:
                strengths.append("Высокая доступность, нет рисков перегрузки")
            elif crit["A"] < 0.3:
                risks.append("Высокая текущая занятость или пересечение с отпуском")

            if crit["D"] >= 0.8:
                strengths.append("Стабильное соблюдение сроков выполнения")

            explanation = (
                f"Кандидат набрал балл {score:.1%} (K={crit['K']:.2f}, P={crit['P']:.2f}, "
                f"T={crit['T']:.2f}, Q={crit['Q']:.2f}, A={crit['A']:.2f}, D={crit['D']:.2f}). "
                + ("; ".join(strengths) if strengths else "Базовые показатели.")
            )

            candidates_data.append({
                "profile": prof,
                "employee_uuid": emp_uuid,
                "criteria": crit,
                "score_total": score,
                "score_probability": prob,
                "is_eligible": crit["A"] > 0.05,
                "exclusion_reason": "Критическая перегрузка" if crit["A"] <= 0.05 else None,
                "strengths": strengths,
                "risks": risks,
                "explanation": explanation
            })

        # Ранжирование по баллу
        candidates_data.sort(key=lambda x: x["score_total"], reverse=True)
        for rank, c in enumerate(candidates_data, start=1):
            c["rank_position"] = rank

        # Запись в ai_staffing
        with connection.cursor() as cursor:
            # 1. Создание рекомендации
            cursor.execute("""
                INSERT INTO ai_staffing.task_recommendations (
                    task_id, model_version_id, recommendation_status, task_analysis,
                    model_type, model_version_label, confidence
                ) VALUES (
                    %s, %s, 'generated', %s::jsonb, %s, %s, %s
                ) RETURNING recommendation_id;
            """, [
                task_uuid,
                model_info["model_version_id"],
                json.dumps({
                    "task_title": task.name,
                    "task_type": task.task_type,
                    "complexity": task.risk_level,
                    "required_skills": required_skills or []
                }, ensure_ascii=False),
                model_info["model_type"],
                model_info["version_label"],
                0.85
            ])
            rec_id = str(cursor.fetchone()[0])

            # 2. Сохранение кандидатов и снимков
            for c in candidates_data:
                cursor.execute("""
                    INSERT INTO ai_staffing.task_candidates (
                        recommendation_id, task_id, employee_id, rank_position,
                        is_eligible, exclusion_reason, score_total, score_probability,
                        criterion_scores, strengths, risks, explanation
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s
                    ) RETURNING candidate_id;
                """, [
                    rec_id,
                    task_uuid,
                    c["employee_uuid"],
                    c["rank_position"],
                    c["is_eligible"],
                    c["exclusion_reason"],
                    c["score_total"],
                    c["score_probability"],
                    json.dumps(c["criteria"]),
                    json.dumps(c["strengths"], ensure_ascii=False),
                    json.dumps(c["risks"], ensure_ascii=False),
                    c["explanation"]
                ])
                cand_id = str(cursor.fetchone()[0])
                c["candidate_id"] = cand_id

                # Сохранение candidate_feature_snapshots
                cursor.execute("""
                    INSERT INTO ai_staffing.candidate_feature_snapshots (
                        candidate_id, feature_values, criterion_k, criterion_p,
                        criterion_t, criterion_q, criterion_a, criterion_d, feature_schema_version
                    ) VALUES (
                        %s, %s::jsonb, %s, %s, %s, %s, %s, %s, 'v1.0'
                    );
                """, [
                    cand_id,
                    json.dumps(c["criteria"]),
                    c["criteria"]["K"],
                    c["criteria"]["P"],
                    c["criteria"]["T"],
                    c["criteria"]["Q"],
                    c["criteria"]["A"],
                    c["criteria"]["D"]
                ])

        return {
            "recommendation_id": rec_id,
            "model_version": model_info["version_label"],
            "model_type": model_info["model_type"],
            "coefficients": model_info["coefficients"],
            "candidates": [
                {
                    "candidate_id": c["candidate_id"],
                    "employee_id": c["profile"].id,
                    "full_name": c["profile"].user.get_full_name() or c["profile"].user.username,
                    "position": c["profile"].position,
                    "rank": c["rank_position"],
                    "score": c["score_total"],
                    "probability": c["score_probability"],
                    "criteria": c["criteria"],
                    "strengths": c["strengths"],
                    "risks": c["risks"],
                    "explanation": c["explanation"]
                }
                for c in candidates_data[:5]
            ]
        }

    @classmethod
    def record_assignment_with_snapshot(
        cls,
        task: WorkflowTask,
        profile: EmployeeProfile,
        recommendation_id: Optional[str] = None,
        candidate_id: Optional[str] = None,
        assigned_by: str = "pm"
    ) -> str:
        """
        Фиксирует назначение сотрудника на задачу и создаёт неизменяемый снимок
        характеристик кандидата на момент назначения (task_assignment_snapshots).
        """
        task_uuid = cls.sync_task(task)
        emp_uuid = cls.sync_employee(profile)
        crit = cls.calculate_criteria(profile, task)

        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO ai_staffing.task_assignments (
                    task_id, employee_id, recommendation_id, candidate_id,
                    assigned_by, assigned_at, assignment_role, assignment_status
                ) VALUES (
                    %s, %s, %s, %s, %s, now(), 'primary', 'completed'
                ) RETURNING assignment_id;
            """, [
                task_uuid,
                emp_uuid,
                recommendation_id,
                candidate_id,
                assigned_by
            ])
            assignment_id = str(cursor.fetchone()[0])

            # Сохранение снимка на момент назначения
            cursor.execute("""
                INSERT INTO ai_staffing.task_assignment_snapshots (
                    assignment_id, employee_id, task_id, captured_at, feature_values,
                    criterion_k, criterion_p, criterion_t, criterion_q, criterion_a, criterion_d,
                    project_context, workload_context, feature_schema_version
                ) VALUES (
                    %s, %s, %s, now(), %s::jsonb,
                    %s, %s, %s, %s, %s, %s,
                    %s::jsonb, %s::jsonb, 'v1.0'
                );
            """, [
                assignment_id,
                emp_uuid,
                task_uuid,
                json.dumps(crit),
                crit["K"], crit["P"], crit["T"], crit["Q"], crit["A"], crit["D"],
                json.dumps({"project_id": str(task.workflow.project.id if task.workflow and task.workflow.project else "")}),
                json.dumps({"current_workload_pct": profile.current_workload_percentage})
            ])

            return assignment_id

    @classmethod
    def record_task_outcome(
        cls,
        task: WorkflowTask,
        assignment_id: Optional[str] = None,
        accepted: bool = True,
        quality_score: float = 85.0,
        critical_defects: int = 0,
        total_defects: int = 0,
        rework_count: int = 0,
        actual_effort_hours: Optional[float] = None
    ) -> str:
        """
        Записывает фактический результат выполнения задачи в task_executions и task_outcomes.
        Эти данные используются в качестве целевых меток (target) при машинном обучении.
        """
        task_uuid = cls.sync_task(task)
        emp_uuid = cls.sync_employee(task.assigned_to.profile) if (task.assigned_to and hasattr(task.assigned_to, 'profile')) else None
        if not emp_uuid:
            # Fallback к первому доступному сотруднику если у задачи нет исполнителя
            emp_uuid = cls.sync_employee(EmployeeProfile.objects.first())

        planned_hours = float(task.estimated_hours or 8.0)
        actual_hours = float(actual_effort_hours) if actual_effort_hours is not None else planned_hours
        effort_dev_pct = round(((actual_hours - planned_hours) / planned_hours) * 100.0, 2) if planned_hours > 0 else 0.0

        # Целевой бинарный показатель успешности:
        # задача принята, нет критических дефектов и не более 1 возврата на доработку
        target_success = bool(accepted and critical_defects == 0 and rework_count <= 1 and quality_score >= 70.0)

        with connection.cursor() as cursor:
            # 1. Создаем execution
            cursor.execute("""
                INSERT INTO ai_staffing.task_executions (
                    task_id, assignment_id, employee_id, started_at, completed_at,
                    planned_effort_hours, actual_effort_hours, execution_status
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, 'completed'
                ) RETURNING execution_id;
            """, [
                task_uuid,
                assignment_id,
                emp_uuid,
                task.started_at or timezone.now(),
                task.completed_at or timezone.now(),
                planned_hours,
                actual_hours
            ])
            exec_id = str(cursor.fetchone()[0])

            # 2. Создаем outcome
            cursor.execute("""
                INSERT INTO ai_staffing.task_outcomes (
                    execution_id, accepted, acceptance_score, quality_score,
                    critical_defects, total_defects, rework_count,
                    on_time, effort_deviation_pct, outcome_labels,
                    data_quality_status, assessed_by
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, 'valid', 'evaluator'
                ) RETURNING outcome_id;
            """, [
                exec_id,
                accepted,
                100.0 if accepted else 0.0,
                quality_score,
                critical_defects,
                total_defects,
                rework_count,
                effort_dev_pct <= 10.0,
                effort_dev_pct,
                json.dumps({
                    "target_success": target_success,
                    "review_comment": task.review_comment or "",
                    "recorded_at": timezone.now().isoformat()
                })
            ])
            outcome_id = str(cursor.fetchone()[0])

            return outcome_id
