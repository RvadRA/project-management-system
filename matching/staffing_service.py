import datetime
import json
import math
import uuid
from decimal import Decimal
from typing import Dict, List, Optional, Tuple, Any

from django.db import connection, models
from django.utils import timezone

from matching.capacity import holidays_for, period_capacity, workday_hours
from matching.models import (
    EmployeeProfile, EmployeeSkill, EmployeeTaskContribution,
    EmployeeUnavailability, ProjectModule, ProjectParticipation,
    Skill, WorkloadEntry, WorkloadEntryHistory,
)
from workflows.models import WorkflowTask
from projects.models import Project, Task


class StaffingSchemaUnavailable(RuntimeError):
    """Raised when the ai_staffing PostgreSQL schema is not initialized in the active database."""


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
    def ensure_schema_available(cls) -> None:
        """Проверяет, что схема ai_staffing создана в текущей БД."""
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'ai_staffing' AND table_name = 'model_versions';
            """)
            if not cursor.fetchone():
                raise StaffingSchemaUnavailable(
                    "Схема ai_staffing не инициализирована в текущей базе данных. "
                    "Выполните: python manage.py init_ai_staffing --seed-expert"
                )

    @classmethod
    def get_active_model_by_name(cls, model_name: str) -> Optional[Dict[str, Any]]:
        """Получить активную модель заданного типа (модуля) и её коэффициенты из ai_staffing."""
        cls.ensure_schema_available()
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT model_version_id, model_name, version_label, model_type, algorithm, activated_at, sample_size, hyperparameters
                FROM ai_staffing.model_versions
                WHERE model_status = 'active' AND model_name = %s
                ORDER BY activated_at DESC NULLS LAST
                LIMIT 1;
            """, [model_name])
            row = cursor.fetchone()
            if not row:
                return None

            hp = row[7]
            if isinstance(hp, str):
                try:
                    hp = json.loads(hp)
                except Exception:
                    hp = {}
            elif not isinstance(hp, dict):
                hp = {}

            model_info = {
                "model_version_id": str(row[0]),
                "model_name": row[1],
                "version_label": row[2],
                "model_type": row[3],
                "algorithm": row[4],
                "activated_at": row[5].isoformat() if row[5] else None,
                "sample_size": row[6],
                "hyperparameters": hp,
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
    def get_active_model(cls) -> Dict[str, Any]:
        """Получить текущую активную модель подбора (staffing_recommendation_model) и её коэффициенты."""
        rec_model = cls.get_active_model_by_name("staffing_recommendation_model")
        if rec_model:
            return rec_model

        # Fallback на v_active_model (если статус выставлен напрямую)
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
                "hyperparameters": {},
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
    def explain_contributions(
        cls,
        criteria: Dict[str, float],
        model_info: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Вклад признаков (feature contributions, linear SHAP equivalent).
        Формула для логистической регрессии z = beta_0 + sum(beta_i * x_i):
          - базовое значение base_intercept = beta_0 + sum(beta_i * mean_x_i)
          - вклад признака phi_i = beta_i * (x_i - mean_x_i)
          - аддитивность: sum(phi_i) + base_intercept == z
        Для expert-модели (z = sum(w_i * x_i)):
          - phi_i = w_i * x_i
          - base_intercept = intercept (обычно 0.0)
          - sum(phi_i) + base_intercept == z
        """
        coeffs = model_info.get("coefficients", {})
        intercept = float(model_info.get("intercept", 0.0))
        mtype = model_info.get("model_type", "expert")
        hyperparams = model_info.get("hyperparameters") or {}
        feature_means = hyperparams.get("feature_means") or {}

        contributions = {}
        top_pos_candidates = []
        top_neg_candidates = []

        if mtype == "statistical":
            base_intercept = intercept
            sum_phi = 0.0
            z = intercept

            for code in ["K", "P", "T", "Q", "A", "D"]:
                val = float(criteria.get(code, 0.0))
                weight = float(coeffs.get(code, 0.0))
                mean_val = float(feature_means.get(code, 0.5))

                base_intercept += weight * mean_val
                phi = weight * (val - mean_val)
                sum_phi += phi
                z += weight * val

                if phi > 1e-4:
                    direction = "positive"
                    top_pos_candidates.append((code, phi))
                elif phi < -1e-4:
                    direction = "negative"
                    top_neg_candidates.append((code, phi))
                else:
                    direction = "neutral"

                contributions[code] = {
                    "value": round(val, 4),
                    "weight": round(weight, 4),
                    "contribution": round(phi, 6),
                    "direction": direction,
                }

            prob = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, z))))
            base_intercept_rounded = round(base_intercept, 6)
            logit_z_rounded = round(base_intercept_rounded + sum(c["contribution"] for c in contributions.values()), 6)
        else:
            base_intercept = intercept
            z = intercept
            for code in ["K", "P", "T", "Q", "A", "D"]:
                val = float(criteria.get(code, 0.0))
                weight = float(coeffs.get(code, 0.15))
                phi = weight * val
                z += phi

                if phi > 1e-4:
                    direction = "positive"
                    top_pos_candidates.append((code, phi))
                elif phi < -1e-4:
                    direction = "negative"
                    top_neg_candidates.append((code, phi))
                else:
                    direction = "neutral"

                contributions[code] = {
                    "value": round(val, 4),
                    "weight": round(weight, 4),
                    "contribution": round(phi, 6),
                    "direction": direction,
                }

            prob = max(0.0, min(1.0, z))
            base_intercept_rounded = round(base_intercept, 6)
            logit_z_rounded = round(base_intercept_rounded + sum(c["contribution"] for c in contributions.values()), 6)

        top_pos_candidates.sort(key=lambda x: x[1], reverse=True)
        top_neg_candidates.sort(key=lambda x: x[1])

        return {
            "base_intercept": base_intercept_rounded,
            "contributions": contributions,
            "logit_z": logit_z_rounded,
            "predicted_probability": round(prob, 4),
            "top_positive": [item[0] for item in top_pos_candidates[:2]],
            "top_negative": [item[0] for item in top_neg_candidates[:2]],
        }

    @classmethod
    def predict_effort(
        cls,
        criteria: Dict[str, float],
        planned_hours: Optional[float]
    ) -> Dict[str, Any]:
        """
        Прогноз ожидаемых трудозатрат на основе staffing_effort_model
        или эвристического fallback при её отсутствии.
        """
        if planned_hours is None or float(planned_hours) <= 0:
            return {
                "predicted_effort_hours": None,
                "effort_ratio": None,
                "effort_risk_pct": 0.0,
                "model_version": None,
            }

        planned = float(planned_hours)
        effort_model = cls.get_active_model_by_name("staffing_effort_model")

        if effort_model:
            coeffs = effort_model.get("coefficients", {})
            intercept = float(effort_model.get("intercept", 0.0))
            log_planned = math.log(max(planned, 0.5))

            feat_map = {
                "K": float(criteria.get("K", 0.5)),
                "P": float(criteria.get("P", 0.5)),
                "T": float(criteria.get("T", 0.5)),
                "Q": float(criteria.get("Q", 0.5)),
                "A": float(criteria.get("A", 0.5)),
                "D": float(criteria.get("D", 0.5)),
                "log_planned": log_planned,
            }
            log_ratio = intercept
            for feat_name, feat_val in feat_map.items():
                log_ratio += float(coeffs.get(feat_name, 0.0)) * feat_val

            ratio = math.exp(max(-3.0, min(3.0, log_ratio)))
            predicted_hours = planned * ratio
            predicted_hours = max(0.5, min(predicted_hours, planned * 5.0))
            ratio = predicted_hours / planned
            risk_pct = max(0.0, (ratio - 1.0) * 100.0)

            q_res = (effort_model.get("hyperparameters") or {}).get("quantile_residuals") or {}
            q10 = float(q_res.get("q10", -0.18))
            q50 = float(q_res.get("q50", 0.0))
            q90 = float(q_res.get("q90", 0.22))
            p10_hours = max(0.5, min(planned * math.exp(max(-3.0, min(3.0, log_ratio + q10))), planned * 5.0))
            p50_hours = max(0.5, min(planned * math.exp(max(-3.0, min(3.0, log_ratio + q50))), planned * 5.0))
            p90_hours = max(0.5, min(planned * math.exp(max(-3.0, min(3.0, log_ratio + q90))), planned * 5.0))

            return {
                "predicted_effort_hours": round(predicted_hours, 1),
                "effort_p10_hours": round(p10_hours, 1),
                "effort_p50_hours": round(p50_hours, 1),
                "effort_p90_hours": round(p90_hours, 1),
                "effort_ratio": round(ratio, 2),
                "effort_risk_pct": round(risk_pct, 1),
                "model_version": effort_model.get("version_label"),
                "source": "active_ml",
            }
        else:
            d_val = float(criteria.get("D", 0.6))
            predicted_hours = planned * (1.3 - 0.4 * d_val)
            predicted_hours = max(0.5, min(predicted_hours, planned * 5.0))
            ratio = predicted_hours / planned
            risk_pct = max(0.0, (ratio - 1.0) * 100.0)

            return {
                "predicted_effort_hours": round(predicted_hours, 1),
                "effort_p10_hours": round(max(0.5, predicted_hours * 0.85), 1),
                "effort_p50_hours": round(predicted_hours, 1),
                "effort_p90_hours": round(min(planned * 5.0, predicted_hours * 1.25), 1),
                "effort_ratio": round(ratio, 2),
                "effort_risk_pct": round(risk_pct, 1),
                "model_version": None,
                "source": "heuristic_fallback",
            }

    @classmethod
    def predict_deadline(cls, criteria: Dict[str, float]) -> Dict[str, Any]:
        """
        Прогноз вероятности выполнения в срок на основе staffing_deadline_model
        или эвристического fallback при её отсутствии.
        """
        deadline_model = cls.get_active_model_by_name("staffing_deadline_model")

        if deadline_model:
            coeffs = deadline_model.get("coefficients", {})
            intercept = float(deadline_model.get("intercept", 0.0))
            z = intercept
            for c in ["K", "P", "T", "Q", "A", "D"]:
                z += float(coeffs.get(c, 0.0)) * float(criteria.get(c, 0.5))

            p = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, z))))
            return {
                "on_time_probability": round(p, 4),
                "model_version": deadline_model.get("version_label"),
                "source": "active_ml",
            }
        else:
            p = 0.5 * float(criteria.get("D", 0.6)) + 0.5 * float(criteria.get("A", 0.5))
            p = max(0.0, min(1.0, p))
            return {
                "on_time_probability": round(p, 4),
                "model_version": None,
                "source": "heuristic_fallback",
            }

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
        project = workflow_task.workflow.project if (workflow_task.workflow and workflow_task.workflow.project) else None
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
    def calculate_criteria_with_meta(
        cls,
        profile: EmployeeProfile,
        task: Any,
        required_skills: Optional[List[Dict[str, Any]]] = None,
        as_of: Optional[datetime.datetime] = None,
        exclude_task_id: Optional[int] = None,
    ) -> Tuple[Dict[str, float], Dict[str, Any]]:
        """
        Расчёт 6 критериев (K, P, T, Q, A, D) в [0.0, 1.0] и метаданных достоверности/пробелов.
        Единые правила с scoring.py:
          - K учитывает и min_level, и preferred_level (по умолчанию 3).
          - A НЕ считает отсутствие WorkloadEntry за 100% свободное время (нейтральный prior 0.5).
          - P раздельно отмечает участие в проекте (in_project) и совпадение домена (domain_match).
          - При передаче as_of учитываются только события строго до as_of, а exclude_task_id исключается.
        """
        data_gaps: List[str] = []
        if exclude_task_id is None and hasattr(task, 'id') and getattr(task, 'id', None) is not None:
            exclude_task_id = task.id if as_of is not None else None
        if as_of is not None:
            if isinstance(as_of, datetime.date) and not isinstance(as_of, datetime.datetime):
                as_of = datetime.datetime.combine(as_of, datetime.time.min, tzinfo=timezone.get_current_timezone())
            elif timezone.is_naive(as_of):
                as_of = timezone.make_aware(as_of, timezone.get_current_timezone())

        # 1. Критерий K (Компетенции) — один запрос с select_related('skill')
        emp_skills = list(profile.employee_skills.select_related('skill').all())
        user_skills = {es.skill.name.lower(): es.level for es in emp_skills}
        user_skill_ids = {es.skill_id: es.level for es in emp_skills}
        skill_decay = {}
        ref_day = as_of.date() if as_of is not None else datetime.date.today()
        for es in emp_skills:
            last_used = getattr(es, 'last_used_at', None)
            if last_used and (as_of is None or last_used <= ref_day):
                days_ago = max(0, (ref_day - last_used).days)
                gamma = max(0.7, math.exp(-days_ago / 730.0))
                skill_decay[es.skill.name.lower()] = gamma
                skill_decay[es.skill_id] = gamma

        used_skill_history = False
        if as_of is not None:
            from .models import EmployeeSkillHistory
            hist_rows = list(
                EmployeeSkillHistory.objects.filter(employee=profile, recorded_at__lte=as_of)
                .select_related('skill')
                .order_by('skill_id', '-recorded_at', '-id')
            )
            if hist_rows:
                used_skill_history = True
                seen_sids = set()
                user_skills = {}
                user_skill_ids = {}
                skill_decay = {}
                for hr in hist_rows:
                    if hr.skill_id in seen_sids:
                        continue
                    seen_sids.add(hr.skill_id)
                    user_skills[hr.skill.name.lower()] = hr.level
                    user_skill_ids[hr.skill_id] = hr.level
                    hr_day = hr.recorded_at.date() if hr.recorded_at else ref_day
                    days_ago = max(0, (ref_day - hr_day).days)
                    gamma = max(0.7, math.exp(-days_ago / 730.0))
                    skill_decay[hr.skill.name.lower()] = gamma
                    skill_decay[hr.skill_id] = gamma

        k_matched: List[str] = []
        k_below_minimum: List[str] = []
        k_missing: List[str] = []

        if required_skills:
            scores = []
            for req in required_skills:
                raw_name = req.get("name", "")
                sname = raw_name.lower()
                label = raw_name or f"#{req.get('skill_id')}"
                sid = req.get("skill_id")
                min_lvl = max(1, min(5, int(req.get("min_level", 2) or 2)))
                pref_lvl = max(min_lvl, min(5, int(req.get("preferred_level", 3) or 3)))
                user_lvl = user_skill_ids.get(sid) if sid in user_skill_ids else user_skills.get(sname, 0)
                gamma = skill_decay.get(sid, skill_decay.get(sname, 1.0))
                if not user_lvl:
                    scores.append(0.0)
                    k_missing.append(label)
                elif user_lvl < min_lvl:
                    scores.append(0.5 * (user_lvl / min_lvl) * gamma)
                    k_below_minimum.append(f"{label} ({user_lvl} из {min_lvl})")
                else:
                    # Совпадает с scoring.py: минимум = 0.5, остаток по близости к preferred_level
                    scores.append((0.5 + 0.5 * min(user_lvl / pref_lvl, 1.0)) * gamma)
                    k_matched.append(f"{label} ({user_lvl})")
            k_score = sum(scores) / len(scores) if scores else 0.5
        else:
            if user_skills and as_of is None:
                k_score = min(sum(user_skills.values()) / (len(user_skills) * 5.0), 1.0)
            elif as_of is not None:
                k_score = 0.5
                data_gaps.append("Требуемые навыки задачи не указаны на момент as_of (K=0.50 prior)")
            else:
                k_score = 0.3
                data_gaps.append("Навыки не заполнены")
        if as_of is not None and not used_skill_history:
            data_gaps.append("История уровней навыков на as_of не хранится (использован текущий профиль)")

        # 2. Критерий P (Опыт в проекте и домене)
        if hasattr(task, 'workflow') and task.workflow and task.workflow.project:
            project = task.workflow.project
        elif isinstance(task, dict) and task.get('project'):
            project = task.get('project')
        elif hasattr(task, 'project') and task.project:
            project = task.project
        else:
            project = None

        in_project = False
        domain_match = False
        project_domain = project.domain if project else ""
        p_score = 0.2
        if project:
            if as_of is not None:
                prior_proj_tasks = WorkflowTask.objects.filter(
                    assigned_to=profile.user,
                    workflow__project=project,
                    status__in=['DONE', 'COMPLETED'],
                    completed_at__isnull=False,
                    completed_at__lt=as_of,
                )
                if exclude_task_id is not None:
                    prior_proj_tasks = prior_proj_tasks.exclude(id=exclude_task_id)
                in_project = prior_proj_tasks.exists()
            else:
                in_project = ProjectParticipation.objects.filter(employee=profile, project=project).exists()
            domain_match = bool(profile.domain and project.domain and profile.domain.lower() == project.domain.lower())
            if in_project:
                p_score = 1.0
            elif domain_match:
                p_score = 0.7
            else:
                p_score = 0.4
            # Учёт знакомства со стеком архитектурных модулей проекта (ProjectModule)
            if p_score < 1.0:
                module_techs = {
                    str(t).strip().lower()
                    for mod in ProjectModule.objects.filter(project=project)
                    for t in (mod.tech_stack or [])
                    if t
                }
                if module_techs:
                    emp_skills_lower = {
                        es.skill.name.strip().lower()
                        for es in profile.skills.select_related('skill').all()
                    }
                    overlap_ratio = len(module_techs & emp_skills_lower) / len(module_techs)
                    p_score = min(1.0, p_score + 0.15 * overlap_ratio)
            if not profile.domain:
                data_gaps.append("Домен в профиле не указан")

        # 3. Критерий T (Опыт аналогичных задач)
        task_type = getattr(task, 'task_type', None) or (task.get('task_type') if isinstance(task, dict) else 'DEVELOPMENT')
        similar_qs = WorkflowTask.objects.filter(
            assigned_to=profile.user,
            task_type=task_type,
            status__in=['DONE', 'COMPLETED'],
        )
        if as_of is not None:
            similar_qs = similar_qs.filter(completed_at__isnull=False, completed_at__lt=as_of)
        if exclude_task_id is not None:
            similar_qs = similar_qs.exclude(id=exclude_task_id)
        similar_done = similar_qs.count()
        t_is_prior = similar_done == 0
        if similar_done > 0:
            on_time_sim = similar_qs.filter(
                models.Q(due_date__isnull=True) | models.Q(completed_at__lte=models.F('due_date'))
            ).count()
            late_sim = similar_done - on_time_sim
            weighted_sum = on_time_sim * 1.0 + late_sim * 0.65
            # Байесовское сглаживание к prior=0.20 (m=2) + учёт объёма опыта до 5 задач
            quality_avg = (weighted_sum + 0.20 * 2.0) / (similar_done + 2.0)
            volume_factor = min(similar_done / 5.0, 1.0)
            t_score = round(max(0.20, min(1.0, 0.20 + 0.80 * volume_factor * quality_avg)), 4)
        else:
            t_score = 0.2
        if t_is_prior and as_of is not None:
            data_gaps.append("Нет аналогичных завершённых задач до as_of (T=0.20 prior)")

        # 4. Критерий Q (Качество)
        participations = ProjectParticipation.objects.filter(employee=profile, performance_score__gt=0)
        if as_of is not None:
            participations = participations.filter(rated_at__isnull=False, rated_at__lt=as_of)
        rated_count = participations.count()
        if rated_count > 0:
            avg_perf = sum(p.performance_score for p in participations) / rated_count
            q_score = max(0.1, min(1.0, avg_perf))
            q_is_prior = False
        else:
            q_score = 0.7
            q_is_prior = True
            data_gaps.append("Нет оценок завершённых проектов (Q=0.70 prior)")

        # 5. Критерий A (Доступность по рабочим дням календаря на период задачи)
        ref_date = as_of.date() if as_of is not None else datetime.date.today()
        raw_due = getattr(task, 'due_date', None) or (task.get('due_date') if isinstance(task, dict) else None)
        if isinstance(raw_due, datetime.datetime):
            task_due = raw_due.date()
        elif isinstance(raw_due, datetime.date):
            task_due = raw_due
        elif isinstance(raw_due, str):
            try:
                task_due = datetime.date.fromisoformat(raw_due[:10])
            except ValueError:
                task_due = ref_date + datetime.timedelta(days=7)
        else:
            task_due = ref_date + datetime.timedelta(days=7)
        if task_due < ref_date:
            task_due = ref_date + datetime.timedelta(days=7)

        if as_of is not None:
            hist_rows = list(
                WorkloadEntryHistory.objects.filter(
                    employee=profile,
                    recorded_at__lte=as_of,
                    start_date__lte=task_due,
                    end_date__gte=ref_date,
                ).select_related('workload_entry').order_by('workload_entry_id', '-recorded_at')
            )
            seen_entries = {}
            for h in hist_rows:
                if h.workload_entry_id not in seen_entries:
                    seen_entries[h.workload_entry_id] = h
            if seen_entries:
                period_entries = list(seen_entries.values())
                workload_known = True
                if project:
                    period_entries = [
                        e for e in period_entries
                        if getattr(e.workload_entry, 'project_id', None) != project.id
                    ]
            else:
                # Без временной утечки: при as_of не подставляем текущую загрузку.
                period_entries = []
                workload_known = False
                data_gaps.append("Нет исторических записей загрузки на as_of (A рассчитана от нейтральных 50%)")
        else:
            period_entries = list(
                profile.active_entries().filter(start_date__lte=task_due, end_date__gte=ref_date)
            )
            workload_known = bool(period_entries)
            if project:
                period_entries = [e for e in period_entries if e.project_id != project.id]
        unavail = list(
            EmployeeUnavailability.objects.filter(
                employee=profile, start_date__lte=task_due, end_date__gte=ref_date
            )
        )
        holidays = holidays_for(project.calendar if project is not None else None)
        cap = period_capacity(period_entries, unavail, ref_date, task_due, holidays, workday_hours())
        if workload_known:
            free_ratio = max(0.0, 1.0 - cap['avg_load_percent'] / 100.0)
        else:
            # Единое правило с scoring.py: отсутствие записей ≠ 100% свободного времени.
            free_ratio = 0.5
            data_gaps.append("Нет записей загрузки за период (A рассчитана от нейтральных 50%)")
        a_score = round(max(0.0, min(1.0, free_ratio * cap['present_share'])), 4)

        # 6. Критерий D (Соблюдение сроков и дисциплина)
        completed_tasks = WorkflowTask.objects.filter(
            assigned_to=profile.user,
            status__in=['DONE', 'COMPLETED'],
            due_date__isnull=False,
            completed_at__isnull=False,
        )
        if as_of is not None:
            completed_tasks = completed_tasks.filter(completed_at__lt=as_of)
        if exclude_task_id is not None:
            completed_tasks = completed_tasks.exclude(id=exclude_task_id)
        # Исключаем просрочки, вызванные внешними блокировками или изменением объёма
        excused_task_ids = set(
            EmployeeTaskContribution.objects.filter(
                employee=profile,
            ).filter(
                models.Q(external_blocker=True) | models.Q(scope_changed=True)
            ).values_list('task_id', flat=True)
        )
        if excused_task_ids:
            completed_tasks = completed_tasks.exclude(
                id__in=excused_task_ids, completed_at__gt=models.F('due_date')
            )
        total_comp = completed_tasks.count()
        if total_comp > 0:
            on_time = completed_tasks.filter(completed_at__lte=models.F('due_date')).count()
            d_score = max(0.1, min(1.0, on_time / total_comp))
            d_is_prior = False
        else:
            d_score = 0.6
            d_is_prior = True
            data_gaps.append("Нет завершённых задач с дедлайнами (D=0.60 prior)")

        criteria = {
            "K": round(k_score, 4),
            "P": round(p_score, 4),
            "T": round(t_score, 4),
            "Q": round(q_score, 4),
            "A": round(a_score, 4),
            "D": round(d_score, 4),
        }
        meta = {
            "competence": {
                "required": len(required_skills or []),
                "matched": k_matched,
                "below_minimum": k_below_minimum,
                "missing": k_missing,
            },
            "project": {
                "in_project": in_project,
                "domain_match": domain_match,
                "project_domain": project_domain or None,
                "profile_domain": profile.domain or None,
            },
            "task_type": {"task_type": task_type, "similar_done": similar_done, "is_prior": t_is_prior},
            "quality": {"rated_projects": rated_count, "is_prior": q_is_prior},
            "availability": {
                "workload_known": workload_known,
                "avg_load_percent": cap['avg_load_percent'] if workload_known else None,
                "peak_load_percent": cap['peak_load_percent'] if workload_known else None,
                "present_share": cap['present_share'],
                "unavailable_days": cap['unavailable_days'],
                "working_days": cap['working_days'],
            },
            "deadline": {"completed_with_dates": total_comp, "is_prior": d_is_prior},
            "as_of": as_of.isoformat() if as_of is not None else None,
            "excluded_task_id": exclude_task_id,
            "data_gaps": data_gaps,
        }
        return criteria, meta

    @classmethod
    def calculate_criteria(
        cls,
        profile: EmployeeProfile,
        task: Any,
        required_skills: Optional[List[Dict[str, Any]]] = None,
        as_of: Optional[datetime.datetime] = None,
        exclude_task_id: Optional[int] = None,
    ) -> Dict[str, float]:
        """Возвращает только словарь критериев K, P, T, Q, A, D (совместимый интерфейс)."""
        criteria, _meta = cls.calculate_criteria_with_meta(
            profile, task, required_skills, as_of=as_of, exclude_task_id=exclude_task_id,
        )
        return criteria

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
    def _fetch_related_docs(
        cls,
        task: WorkflowTask,
        user: Any = None,
        limit: int = 3,
    ) -> List[Dict[str, Any]]:
        """
        Подтягивает релевантные материалы из базы знаний (RAG) по названию и описанию задачи.
        При недоступности Ollama/БЗ возвращает пустой список без сбоя подбора.
        """
        try:
            workflow = getattr(task, "workflow", None)
            project = getattr(workflow, "project", None) or getattr(getattr(task, "process", None), "project", None)
            effective_user = user or getattr(project, "owner", None) or getattr(task, "assignee", None)
            if effective_user is None:
                return []
            query_parts = [getattr(task, "name", "") or "", getattr(task, "description", "") or ""]
            query = " ".join(p.strip() for p in query_parts if p and p.strip())[:500]
            if not query:
                return []
            from assistant.services import search_materials
            hits = search_materials(effective_user, query, limit=limit * 3)
            proj_id = getattr(project, "id", None)
            filtered = []
            for mat, body in (hits or []):
                mat_proj = getattr(mat, "project_id", None)
                # Строгий фильтр изоляции: либо документ этого же проекта, либо общий регламент (project_id=None)
                if mat_proj is not None and mat_proj != proj_id:
                    continue
                # Исключаем файлы без текстового регламента/совпадения, если они не привязаны к текущему проекту
                if mat_proj is None and getattr(mat, "file", None) and not (getattr(mat, "text_instruction", "") or "").strip():
                    continue
                filtered.append({
                    "id": getattr(mat, "id", None),
                    "title": getattr(mat, "title", ""),
                    "project_id": mat_proj,
                    "snippet": (body or "")[:240],
                })
                if len(filtered) >= limit:
                    break
            return filtered
        except Exception:
            return []

    @classmethod
    def generate_task_recommendation(
        cls,
        task: WorkflowTask,
        required_skills: Optional[List[Dict[str, Any]]] = None,
        candidate_profiles: Optional[List[EmployeeProfile]] = None,
        apply_filters: bool = True,
        user: Any = None,
        task_analysis_meta: Optional[Dict[str, Any]] = None,
        as_of: Optional[datetime.datetime] = None,
    ) -> Dict[str, Any]:
        """
        Генерирует рекомендацию подбора для задачи с едиными жёсткими фильтрами
        и честными объяснениями, сохраняет результаты в ai_staffing.
        Использует строгий исторический расчёт as_of и исключает саму задачу.
        """
        effective_as_of = as_of or timezone.now()
        exclude_tid = getattr(task, 'id', None)
        model_info = cls.get_active_model()
        task_uuid = cls.sync_task(task)
        planned_hours = float(getattr(task, 'estimated_hours', None) or (task.get('estimated_hours') if isinstance(task, dict) else 8.0) or 8.0)

        if candidate_profiles is None:
            candidate_profiles = list(
                EmployeeProfile.objects.select_related('user').filter(user__is_active=True).exclude(user__role='ADMIN')
            )

        candidates_data = []
        for prof in candidate_profiles:
            emp_uuid = cls.sync_employee(prof)
            crit, meta = cls.calculate_criteria_with_meta(
                prof, task, required_skills,
                as_of=effective_as_of,
                exclude_task_id=exclude_tid,
            )
            score, prob = cls.score_candidate(crit, model_info)
            contrib_info = cls.explain_contributions(crit, model_info)
            effort_info = cls.predict_effort(crit, planned_hours)
            deadline_info = cls.predict_deadline(crit)

            # Единые жёсткие фильтры (совпадают с scoring.py / ai-recommend)
            exclusion_reasons = []
            comp_meta = meta["competence"]
            avail_meta = meta["availability"]
            proj_meta = meta["project"]

            if apply_filters and required_skills:
                if comp_meta["missing"]:
                    exclusion_reasons.append({
                        "code": "missing_required_skills",
                        "skills": comp_meta["missing"],
                        "message": "Нет обязательных навыков: " + ", ".join(comp_meta["missing"]),
                    })
                if comp_meta["below_minimum"]:
                    exclusion_reasons.append({
                        "code": "below_minimum_skills",
                        "skills": comp_meta["below_minimum"],
                        "message": "Навыки ниже минимального уровня: " + ", ".join(comp_meta["below_minimum"]),
                    })
            if crit["A"] <= 0.0:
                exclusion_reasons.append({
                    "code": "zero_availability",
                    "message": "Нет доступности в выбранном периоде.",
                })
            is_eligible = len(exclusion_reasons) == 0
            exclusion_reason = "; ".join(r["message"] for r in exclusion_reasons) if exclusion_reasons else None

            # Честные сильные стороны и риски (без ложных утверждений про проект и неизвестную загрузку!)
            strengths = []
            risks = []
            if required_skills and not comp_meta["missing"] and not comp_meta["below_minimum"]:
                if crit["K"] >= 0.95:
                    strengths.append("Полное соответствие требуемым навыкам (не ниже рекомендуемого уровня)")
                else:
                    strengths.append("Обязательные навыки подтверждены (ниже желаемого уровня)")
            elif crit["K"] >= 0.7:
                strengths.append("Высокий уровень навыков профиля")
            elif crit["K"] < 0.4:
                risks.append("Недостаточный уровень ключевых компетенций")

            if proj_meta["in_project"]:
                strengths.append("Участвовал в этом проекте")
            elif proj_meta["domain_match"]:
                strengths.append(f"Опыт в домене проекта ({proj_meta['project_domain']}), но в этом проекте не участвовал")

            if not avail_meta["workload_known"]:
                risks.append("Нет записей загрузки за период — доступность не подтверждена (нейтральная оценка)")
            elif crit["A"] >= 0.7:
                strengths.append("Высокая доступность, нет рисков перегрузки")
            elif crit["A"] < 0.3:
                risks.append("Высокая текущая занятость или пересечение с отпуском")

            if meta["deadline"]["is_prior"]:
                risks.append("Нет истории завершённых задач с дедлайнами (D=prior)")
            elif crit["D"] >= 0.8:
                strengths.append("Стабильное соблюдение сроков выполнения")

            if meta["quality"]["is_prior"]:
                risks.append("Нет ручных оценок проектов (Q=prior)")

            explanation = (
                f"Кандидат набрал балл {score:.1%} по {model_info['version_label']} "
                f"(K={crit['K']:.2f}, P={crit['P']:.2f}, T={crit['T']:.2f}, "
                f"Q={crit['Q']:.2f}, A={crit['A']:.2f}, D={crit['D']:.2f}). "
                + ("; ".join(strengths) if strengths else "Базовые показатели.")
            )
            if not avail_meta["workload_known"]:
                explanation += " Внимание: фактическая загрузка не подтверждена."

            candidates_data.append({
                "profile": prof,
                "employee_uuid": emp_uuid,
                "criteria": crit,
                "meta": meta,
                "score_total": score,
                "score_probability": prob,
                "is_eligible": is_eligible,
                "exclusion_reason": exclusion_reason,
                "exclusion_reasons": exclusion_reasons,
                "strengths": strengths,
                "risks": risks,
                "explanation": explanation,
                "contributions": contrib_info["contributions"],
                "top_factors": {
                    "positive": contrib_info["top_positive"],
                    "negative": contrib_info["top_negative"],
                },
                "predicted_effort_hours": effort_info["predicted_effort_hours"],
                "effort_p10_hours": effort_info.get("effort_p10_hours"),
                "effort_p50_hours": effort_info.get("effort_p50_hours"),
                "effort_p90_hours": effort_info.get("effort_p90_hours"),
                "effort_ratio": effort_info["effort_ratio"],
                "effort_risk_pct": effort_info["effort_risk_pct"],
                "effort_model_version": effort_info["model_version"],
                "effort_source": effort_info["source"],
                "on_time_probability": deadline_info["on_time_probability"],
                "deadline_model_version": deadline_info["model_version"],
                "deadline_source": deadline_info["source"],
                "data_gaps": meta["data_gaps"],
                "workload_known": avail_meta["workload_known"],
            })

        # Ранжирование: сначала eligible по баллу, затем excluded
        candidates_data.sort(key=lambda x: (x["is_eligible"], x["score_total"]), reverse=True)
        eligible_list = [c for c in candidates_data if c["is_eligible"]]
        excluded_list = [c for c in candidates_data if not c["is_eligible"]]
        for rank, c in enumerate(eligible_list, start=1):
            c["rank_position"] = rank
        for idx, c in enumerate(excluded_list, start=len(eligible_list) + 1):
            c["rank_position"] = idx

        # Запись в ai_staffing
        related_docs = cls._fetch_related_docs(task, user=user)
        analysis_meta = task_analysis_meta or {}
        with connection.cursor() as cursor:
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
                    "as_of": effective_as_of.isoformat(),
                    "excluded_task_id": exclude_tid,
                    "required_skills": required_skills or [],
                    "skill_sources": analysis_meta.get("skill_sources", []),
                    "analysis_model": analysis_meta.get("model_name"),
                    "prompt_version": analysis_meta.get("prompt_version"),
                    "llm_task_type": analysis_meta.get("llm_task_type"),
                    "llm_complexity": analysis_meta.get("llm_complexity"),
                    "llm_summary": analysis_meta.get("llm_summary"),
                    "rag_used_in_llm": analysis_meta.get("rag_used_in_llm", False),
                    "related_docs": related_docs,
                    "predictions": {
                        c["employee_uuid"]: {
                            "contributions": c["contributions"],
                            "top_factors": c["top_factors"],
                            "predicted_effort_hours": c["predicted_effort_hours"],
                            "effort_ratio": c["effort_ratio"],
                            "effort_risk_pct": c["effort_risk_pct"],
                            "on_time_probability": c["on_time_probability"],
                        }
                        for c in candidates_data
                    },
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
                        %s, %s::jsonb, %s, %s, %s, %s, %s, %s, 'v2.0-asof'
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
            "algorithm": model_info["algorithm"],
            "model_status": "active_ml" if model_info["model_type"] == "statistical" else "expert_baseline",
            "coefficients": model_info["coefficients"],
            "intercept": model_info.get("intercept", 0.0),
            "competence_filter_applied": bool(apply_filters and required_skills),
            "related_docs": related_docs,
            "total_considered": len(candidates_data),
            "eligible_count": len(eligible_list),
            "excluded_count": len(excluded_list),
            "excluded_candidates": [
                {
                    "employee_id": c["profile"].id,
                    "full_name": c["profile"].user.get_full_name() or c["profile"].user.username,
                    "position": c["profile"].position,
                    "reasons": c["exclusion_reasons"],
                }
                for c in excluded_list
            ],
            "candidates": [
                {
                    "candidate_id": c["candidate_id"],
                    "employee_id": c["profile"].id,
                    "user_id": c["profile"].user_id,
                    "full_name": c["profile"].user.get_full_name() or c["profile"].user.username,
                    "position": c["profile"].position,
                    "rank": c["rank_position"],
                    "score": c["score_total"],
                    "probability": c["score_probability"],
                    "criteria": c["criteria"],
                    "strengths": c["strengths"],
                    "risks": c["risks"],
                    "explanation": c["explanation"],
                    "contributions": c["contributions"],
                    "top_factors": c["top_factors"],
                    "predicted_effort_hours": c["predicted_effort_hours"],
                    "effort_p10_hours": c["effort_p10_hours"],
                    "effort_p50_hours": c["effort_p50_hours"],
                    "effort_p90_hours": c["effort_p90_hours"],
                    "effort_ratio": c["effort_ratio"],
                    "effort_risk_pct": c["effort_risk_pct"],
                    "effort_model_version": c["effort_model_version"],
                    "effort_source": c["effort_source"],
                    "on_time_probability": c["on_time_probability"],
                    "deadline_model_version": c["deadline_model_version"],
                    "deadline_source": c["deadline_source"],
                    "data_gaps": c["data_gaps"],
                    "workload_known": c["workload_known"],
                }
                for c in eligible_list
            ]
        }

    @classmethod
    def record_assignment_decision(
        cls,
        recommendation_id: str,
        task_uuid: str,
        selected_candidate_id: Optional[str],
        decision: str,
        decided_by: str = "pm",
        reason: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """Фиксирует решение менеджера по рекомендации в ai_staffing.assignment_decisions."""
        allowed = {
            'accepted_recommendation', 'selected_other', 'rejected_all',
            'no_assignment', 'multiple_assignees',
        }
        if decision not in allowed:
            raise ValueError(f"Недопустимое решение по рекомендации: {decision}")
        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO ai_staffing.assignment_decisions (
                    recommendation_id, task_id, selected_candidate_id,
                    decision, decided_by, reason, metadata
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s::jsonb
                ) RETURNING decision_id;
            """, [
                recommendation_id,
                task_uuid,
                selected_candidate_id,
                decision,
                decided_by,
                reason,
                json.dumps(metadata or {}, ensure_ascii=False),
            ])
            row = cursor.fetchone()
            return str(row[0]) if row else None

    @classmethod
    def record_assignment_with_snapshot(
        cls,
        task: WorkflowTask,
        profile: EmployeeProfile,
        recommendation_id: Optional[str] = None,
        candidate_id: Optional[str] = None,
        assigned_by: str = "pm",
        decision_reason: Optional[str] = None,
        as_of: Optional[datetime.datetime] = None,
    ) -> str:
        """
        Фиксирует назначение сотрудника на задачу и создаёт неизменяемый снимок
        характеристик кандидата строго на момент назначения (task_assignment_snapshots).
        Если передан recommendation_id — фиксирует решение ПМ в assignment_decisions.
        """
        cls.ensure_schema_available()
        effective_as_of = as_of or timezone.now()
        exclude_tid = getattr(task, 'id', None)
        task_uuid = cls.sync_task(task)
        emp_uuid = cls.sync_employee(profile)
        crit, meta = cls.calculate_criteria_with_meta(
            profile, task, as_of=effective_as_of, exclude_task_id=exclude_tid,
        )

        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO ai_staffing.task_assignments (
                    task_id, employee_id, recommendation_id, candidate_id,
                    assigned_by, assigned_at, assignment_role, assignment_status, decision_reason
                ) VALUES (
                    %s, %s, %s, %s, %s, now(), 'primary', 'active', %s
                ) RETURNING assignment_id;
            """, [
                task_uuid,
                emp_uuid,
                recommendation_id,
                candidate_id,
                assigned_by,
                decision_reason,
            ])
            assignment_id = str(cursor.fetchone()[0])

            # Если указана рекомендация — фиксируем решение в assignment_decisions
            if recommendation_id:
                resolved_candidate_id = candidate_id
                rank_position = None
                if resolved_candidate_id:
                    cursor.execute("""
                        SELECT rank_position FROM ai_staffing.task_candidates
                        WHERE candidate_id = %s AND recommendation_id = %s LIMIT 1;
                    """, [resolved_candidate_id, recommendation_id])
                    cand_row = cursor.fetchone()
                    if cand_row:
                        rank_position = cand_row[0]
                else:
                    cursor.execute("""
                        SELECT candidate_id, rank_position FROM ai_staffing.task_candidates
                        WHERE recommendation_id = %s AND employee_id = %s
                        ORDER BY rank_position ASC NULLS LAST LIMIT 1;
                    """, [recommendation_id, emp_uuid])
                    cand_row = cursor.fetchone()
                    if cand_row:
                        resolved_candidate_id = str(cand_row[0])
                        rank_position = cand_row[1]

                decision = (
                    'accepted_recommendation'
                    if resolved_candidate_id and rank_position is not None and rank_position <= 3
                    else 'selected_other'
                )
                cls.record_assignment_decision(
                    recommendation_id=recommendation_id,
                    task_uuid=task_uuid,
                    selected_candidate_id=resolved_candidate_id,
                    decision=decision,
                    decided_by=assigned_by,
                    reason=decision_reason,
                    metadata={"rank_position": rank_position, "assignment_id": assignment_id},
                )

            # Сохранение снимка на момент назначения (строго as_of)
            cursor.execute("""
                INSERT INTO ai_staffing.task_assignment_snapshots (
                    assignment_id, employee_id, task_id, captured_at, feature_values,
                    criterion_k, criterion_p, criterion_t, criterion_q, criterion_a, criterion_d,
                    project_context, workload_context, feature_schema_version
                ) VALUES (
                    %s, %s, %s, %s, %s::jsonb,
                    %s, %s, %s, %s, %s, %s,
                    %s::jsonb, %s::jsonb, 'v2.0-asof'
                );
            """, [
                assignment_id,
                emp_uuid,
                task_uuid,
                effective_as_of,
                json.dumps(crit),
                crit["K"], crit["P"], crit["T"], crit["Q"], crit["A"], crit["D"],
                json.dumps({
                    "project_id": str(task.workflow.project.id if task.workflow and task.workflow.project else ""),
                    "as_of": effective_as_of.isoformat(),
                    "excluded_task_id": exclude_tid,
                    "data_gaps": meta.get("data_gaps", []),
                }, ensure_ascii=False),
                json.dumps({
                    "workload_known": meta.get("availability", {}).get("workload_known", False),
                    "avg_load_percent": meta.get("availability", {}).get("avg_load_percent"),
                }, ensure_ascii=False),
            ])

            return assignment_id

    @classmethod
    def record_task_outcome(
        cls,
        task: WorkflowTask,
        assignment_id: Optional[str] = None,
        accepted: Optional[bool] = None,
        quality_score: Optional[float] = None,
        critical_defects: Optional[int] = None,
        total_defects: Optional[int] = None,
        rework_count: Optional[int] = None,
        actual_effort_hours: Optional[float] = None,
        comment: str = "",
        is_synthetic: bool = False,
        source: str = "manual",
        assessed_by: Optional[str] = None,
        data_quality_status: Optional[str] = None,
    ) -> str:
        """
        Записывает фактический результат выполнения задачи в task_executions и task_outcomes.
        Неизвестные фактические метрики НЕ подменяются искусственно хорошими значениями:
        - отсутствующие quality_score/accepted/on_time сохраняются как NULL;
        - для колонок дефектов/возвратов с ограничением NOT NULL в БД факт отсутствия
          явно фиксируется флагами *_recorded в outcome_labels;
        - синтетические исходы помечаются synthetic=True и data_quality_status='needs_review'.
        """
        cls.ensure_schema_available()
        if not task.assigned_to or not hasattr(task.assigned_to, 'profile'):
            raise ValueError(
                "У задачи нет назначенного исполнителя с профилем сотрудника — "
                "невозможно корректно зафиксировать исход для обучения модели."
            )

        task_uuid = cls.sync_task(task)
        emp_uuid = cls.sync_employee(task.assigned_to.profile)

        planned_hours = float(task.estimated_hours or 8.0)
        actual_hours = float(actual_effort_hours) if actual_effort_hours is not None else None
        if actual_hours is not None and planned_hours > 0:
            effort_dev_pct = round(((actual_hours - planned_hours) / planned_hours) * 100.0, 2)
        else:
            effort_dev_pct = None

        finished_at = task.completed_at or timezone.now()
        if task.due_date is not None:
            on_time = bool(finished_at <= task.due_date)
        elif effort_dev_pct is not None:
            on_time = bool(effort_dev_pct <= 10.0)
        else:
            on_time = None

        # Целевой бинарный показатель успешности:
        # None если фактических данных недостаточно, чтобы не создавать ложноположительные метки.
        all_success_fields_known = (
            accepted is not None
            and quality_score is not None
            and critical_defects is not None
            and rework_count is not None
        )
        explicit_failure = (
            (accepted is False)
            or (critical_defects is not None and critical_defects > 0)
            or (rework_count is not None and rework_count > 1)
            or (quality_score is not None and quality_score < 70.0)
        )
        if explicit_failure:
            target_success: Optional[bool] = False
        elif all_success_fields_known:
            target_success = True
        else:
            target_success = None

        effective_status = data_quality_status
        if effective_status is None:
            if is_synthetic:
                effective_status = 'needs_review'
            elif all_success_fields_known:
                effective_status = 'valid'
            else:
                effective_status = 'needs_review'

        effective_assessed_by = assessed_by or ('synthetic_backfill' if is_synthetic else 'evaluator')
        db_critical = int(critical_defects) if critical_defects is not None else 0
        db_total = int(total_defects) if total_defects is not None else db_critical
        if db_total < db_critical:
            db_total = db_critical
        db_rework = int(rework_count) if rework_count is not None else 0
        acceptance_score = (100.0 if accepted else 0.0) if accepted is not None else None
        exec_status = 'completed' if accepted is True else 'in_progress'
        review_comment = (comment or task.review_comment or "").strip()

        with connection.cursor() as cursor:
            # 1. Создаем execution
            cursor.execute("""
                INSERT INTO ai_staffing.task_executions (
                    task_id, assignment_id, employee_id, started_at, completed_at,
                    planned_effort_hours, actual_effort_hours,
                    planned_due_at, actual_completed_at, execution_status
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                ) RETURNING execution_id;
            """, [
                task_uuid,
                assignment_id,
                emp_uuid,
                task.started_at or finished_at,
                finished_at if accepted is True else None,
                planned_hours,
                actual_hours,
                task.due_date,
                finished_at if accepted is True else None,
                exec_status,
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
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s
                ) RETURNING outcome_id;
            """, [
                exec_id,
                accepted,
                acceptance_score,
                quality_score,
                db_critical,
                db_total,
                db_rework,
                on_time,
                effort_dev_pct,
                json.dumps({
                    "target_success": target_success,
                    "quality_score_recorded": quality_score is not None,
                    "critical_defects_recorded": critical_defects is not None,
                    "total_defects_recorded": total_defects is not None,
                    "rework_count_recorded": rework_count is not None,
                    "actual_effort_recorded": actual_hours is not None,
                    "synthetic": bool(is_synthetic),
                    "source": source,
                    "review_comment": review_comment,
                    "recorded_at": timezone.now().isoformat(),
                }, ensure_ascii=False),
                effective_status,
                effective_assessed_by,
            ])
            outcome_id = str(cursor.fetchone()[0])

            # 3. Если задача принята — закрываем активное назначение
            if accepted is True:
                if assignment_id:
                    cursor.execute("""
                        UPDATE ai_staffing.task_assignments
                        SET assignment_status = 'completed'
                        WHERE assignment_id = %s AND assignment_status = 'active';
                    """, [assignment_id])
                else:
                    cursor.execute("""
                        UPDATE ai_staffing.task_assignments
                        SET assignment_status = 'completed'
                        WHERE task_id = %s AND employee_id = %s AND assignment_status = 'active';
                    """, [task_uuid, emp_uuid])

            return outcome_id
