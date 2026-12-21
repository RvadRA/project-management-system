"""
Matching views — /api/matching/

POST /api/matching/rank/
{
  "project_id": 7,                       // необязательно: бюджет, домен и состав команды берутся из проекта
  "required_skills": [                   // либо "required_skill_ids": [1, 2, 3]
    {"skill_id": 1, "min_level": 2, "preferred_level": 4}
  ],
  "domain": "FinTech",
  "date_from": "2026-05-01",
  "date_to": "2026-08-31",
  "max_hourly_rate": 4000,               // необязательно: явный предел ставки вместо расчёта по бюджету
  "weights": {
    "w1_competence": 0.35, "w2_experience": 0.20, "w3_availability": 0.25,
    "w4_performance": 0.15, "w5_cost": 0.05
  }
}
"""
import datetime
import logging

from django.conf import settings
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from projects import access
from projects.permissions import CanViewStaff
from .employee_views import CanManageStaffOrReadOnly
from .models import Skill
from .serializers import CandidateScoreSerializer, SkillSerializer
from .scoring import rank_candidates, rank_for_task, RequiredSkill
from .ai import (
    OllamaUnavailable, analyse_task, cosine, explain_candidate, recommendation_embeddings,
)
from .recommendations import deterministic_explanation, semantic_status

logger = logging.getLogger('ai')

WEIGHT_KEYS = {
    'w1_competence': 'w1',
    'w2_experience': 'w2',
    'w3_availability': 'w3',
    'w4_performance': 'w4',
    'w5_cost': 'w5',
    # Also accept short form directly
    'w1': 'w1', 'w2': 'w2', 'w3': 'w3', 'w4': 'w4', 'w5': 'w5',
}


def parse_weights(raw):
    """Веса из запроса (длинные или короткие ключи). Нормировку к сумме 1 делает движок."""
    if not isinstance(raw, dict) or not raw:
        return None
    weights = {}
    for key, value in raw.items():
        if key not in WEIGHT_KEYS:
            continue
        try:
            weights[WEIGHT_KEYS[key]] = float(value)
        except (TypeError, ValueError):
            raise ValidationError({'weights': f'Вес «{key}» должен быть числом.'})
        if weights[WEIGHT_KEYS[key]] < 0:
            raise ValidationError({'weights': f'Вес «{key}» не может быть отрицательным.'})
    return weights or None


def _level(value, default):
    try:
        return max(1, min(5, int(value)))
    except (TypeError, ValueError):
        return default


def parse_rank_params(request):
    """Общий разбор параметров для rank и compare."""
    data = request.data

    # Support both old format (project_start/project_end) and new format (date_from/date_to)
    try:
        start = datetime.date.fromisoformat(data.get('date_from') or data.get('project_start'))
        end = datetime.date.fromisoformat(data.get('date_to') or data.get('project_end'))
    except (TypeError, ValueError):
        raise ValidationError({'error': 'date_from and date_to (YYYY-MM-DD) are required'})
    if end < start:
        raise ValidationError({'error': 'Дата окончания не может быть раньше даты начала.'})

    # Support both required_skill_ids (simple list) and required_skills (detailed list)
    required = []
    details = data.get('required_skills') or []
    if isinstance(details, list) and details:
        for item in details:
            if not isinstance(item, dict) or not item.get('skill_id'):
                raise ValidationError({'required_skills': 'Каждый навык должен содержать skill_id.'})
            min_level = _level(item.get('min_level'), 1)
            try:
                skill_id = int(item['skill_id'])
            except (TypeError, ValueError):
                raise ValidationError({'required_skills': 'skill_id должен быть числом.'})
            required.append(RequiredSkill(
                skill_id=skill_id,
                min_level=min_level,
                preferred_level=max(min_level, _level(item.get('preferred_level'), 3)),
            ))
    else:
        for sid in data.get('required_skill_ids') or []:
            try:
                required.append(RequiredSkill(skill_id=int(sid), min_level=1, preferred_level=3))
            except (TypeError, ValueError):
                raise ValidationError({'required_skill_ids': 'Идентификаторы навыков должны быть числами.'})

    project = None
    if data.get('project_id'):
        from projects.models import Project
        try:
            project = access.filter_visible_projects(
                Project.objects.select_related('calendar').prefetch_related('members'), request.user,
            ).get(id=data.get('project_id'))
        except (Project.DoesNotExist, ValueError, TypeError):
            raise ValidationError({'project_id': 'Проект не найден или недоступен.'})

    max_rate = data.get('max_hourly_rate')
    if max_rate in ('', None):
        max_rate = None
    else:
        try:
            max_rate = float(max_rate)
        except (TypeError, ValueError):
            raise ValidationError({'max_hourly_rate': 'Предельная ставка должна быть числом.'})

    return dict(
        project_start=start,
        project_end=end,
        required_skills=required,
        domain=(data.get('domain') or '').strip() or None,
        max_hourly_rate=max_rate,
        weights=parse_weights(data.get('weights')),
        project=project,
    )


class MatchingViewSet(viewsets.ViewSet):
    # Подбор раскрывает ставки и загрузку сотрудников — только для менеджеров и выше
    permission_classes = [IsAuthenticated, CanViewStaff]

    @action(detail=False, methods=['get', 'post'], url_path='recommend/(?P<task_id>[^/.]+)')
    def recommend_for_task(self, request, task_id=None):
        """
        GET/POST /api/matching/recommend/{task_id}/ — подбор исполнителя на задачу процесса.
        POST принимает {"weights": {...}} в том же формате, что и rank.
        """
        from workflows.models import WorkflowTask
        weights = parse_weights(request.data.get('weights')) if request.method == 'POST' else None
        try:
            task = WorkflowTask.objects.select_related('workflow__project', 'linked_wbs_task').get(id=task_id)
        except (WorkflowTask.DoesNotExist, ValueError):
            return Response({'error': 'Задача не найдена.'}, status=status.HTTP_404_NOT_FOUND)
        # Подбирать исполнителя может тот, кто вправе назначать его в этом проекте
        project = task.workflow.project
        allowed = (
            access.has_project_perm(request.user, project, 'can_assign_tasks') if project
            else access.has_global_access(request.user) or task.workflow.created_by_id == request.user.id
        )
        if not allowed:
            return Response({'error': 'Задача не найдена.'}, status=status.HTTP_404_NOT_FOUND)
        results = rank_for_task(task, weights=weights)
        return Response(CandidateScoreSerializer(results, many=True).data)

    @action(detail=False, methods=['post'], url_path='ai-recommend/(?P<task_id>[^/.]+)')
    def ai_recommend_for_task(self, request, task_id=None):
        """Top-three eligible candidates using local LLM extraction and embeddings."""
        from workflows.models import WorkflowTask
        try:
            task = WorkflowTask.objects.select_related('workflow__project', 'linked_wbs_task').get(id=task_id)
        except (WorkflowTask.DoesNotExist, ValueError):
            return Response({'error': 'Task not found.'}, status=status.HTTP_404_NOT_FOUND)
        project = task.workflow.project
        allowed = access.has_project_perm(request.user, project, 'can_assign_tasks') if project else (
            access.has_global_access(request.user) or task.workflow.created_by_id == request.user.id
        )
        if not allowed:
            return Response({'error': 'Task not found.'}, status=status.HTTP_404_NOT_FOUND)
        try:
            requirements = analyse_task(task)
            requirements.setdefault(
                'skills_source', 'llm' if requirements.get('skills') else 'none',
            )
            known_skills = Skill.objects.filter(name__in=requirements['skills'])
            required = [RequiredSkill(skill_id=item.id, min_level=2, preferred_level=3) for item in known_skills]
            candidates = rank_for_task(task, weights=parse_weights(request.data.get('weights')), required_skills=required)

            # A semantic failure must not hide the deterministic recommendation list.
            eligible = []
            excluded = []
            for candidate in candidates:
                details = candidate.details['competence']
                reasons = []
                missing = list(details.get('missing') or [])
                below_minimum = list(details.get('below_minimum') or [])
                if missing:
                    reasons.append({
                        'code': 'missing_required_skills',
                        'skills': missing,
                        'message': 'Нет обязательных навыков: ' + ', '.join(missing),
                    })
                if below_minimum:
                    reasons.append({
                        'code': 'below_minimum_skills',
                        'skills': below_minimum,
                        'message': 'Навыки ниже минимального уровня: ' + ', '.join(below_minimum),
                    })
                if candidate.availability <= 0:
                    reasons.append({
                        'code': 'zero_availability',
                        'message': 'Нет доступности в выбранном периоде.',
                    })
                # Mandatory extracted skills and availability are constraints, not preferences.
                if reasons:
                    excluded.append({
                        'employee_id': candidate.employee.id,
                        'full_name': candidate.employee.user.get_full_name() or candidate.employee.user.username,
                        'position': candidate.employee.position,
                        'reasons': reasons,
                    })
                    continue
                candidate.details['deterministic_score'] = round(candidate.total_score, 4)
                eligible.append(candidate)

            task_vector = None
            employee_vectors = {}
            if eligible:
                task_text = f"{task.name}\n{task.description}\n{requirements['summary']}"
                try:
                    task_vector, employee_vectors = recommendation_embeddings(
                        task_text,
                        [candidate.employee for candidate in eligible],
                        persist=True,
                        keep_alive=settings.OLLAMA_KEEP_ALIVE,
                    )
                except OllamaUnavailable as exc:
                    logger.warning(
                        'Task or employee embeddings are unavailable; keeping deterministic ranking: %s',
                        exc,
                    )

            for candidate in eligible:
                semantic = None
                if task_vector is not None:
                    vector = employee_vectors.get(candidate.employee.id)
                    if vector:
                        semantic = cosine(task_vector, vector)
                if semantic is None:
                    candidate.details['semantic_similarity'] = None
                    candidate.details['semantic_available'] = False
                else:
                    candidate.details['semantic_similarity'] = round(semantic, 4)
                    candidate.details['semantic_available'] = True
                    candidate.total_score = round(candidate.total_score * .8 + semantic * .2, 4)
                candidate.explanation = deterministic_explanation(candidate, semantic)
                candidate.details['explanation_source'] = 'deterministic'

            eligible.sort(key=lambda item: item.total_score, reverse=True)
            top = eligible[:3]
            for candidate in top:
                semantic = candidate.details.get('semantic_similarity')
                try:
                    candidate.explanation = explain_candidate(task, requirements, candidate, semantic)
                    candidate.details['explanation_source'] = 'llm'
                except OllamaUnavailable as exc:
                    # Explanation is an enhancement: failure must never break the response.
                    logger.warning(
                        'LLM explanation is unavailable for profile %s; using deterministic fallback: %s',
                        candidate.employee.id, exc,
                    )
                except Exception:
                    logger.exception(
                        'Unexpected explanation error for profile %s; using deterministic fallback.',
                        candidate.employee.id,
                    )

            return Response({
                'requirements': requirements,
                'scoring': {
                    'formula': '0.80 × deterministic score + 0.20 × semantic similarity (when available)',
                    'constraints': (
                        'All extracted catalog skills at level 2+ and availability above zero.'
                        if required else
                        'Обязательные навыки не извлечены; фильтр компетенций не применялся.'
                    ),
                    'semantic_status': semantic_status(eligible),
                    'competence_filter_applied': bool(required),
                    'skills_source': requirements['skills_source'],
                    'total_considered': len(candidates),
                    'eligible_count': len(eligible),
                    'excluded_count': len(excluded),
                    'top_limit': 3,
                },
                'excluded_candidates': excluded,
                'candidates': CandidateScoreSerializer(top, many=True).data,
            })
        except OllamaUnavailable as exc:
            return Response({'error': str(exc), 'code': 'ollama_unavailable'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

    @action(detail=False, methods=['post'])
    def rank(self, request):
        results = rank_candidates(**parse_rank_params(request))
        return Response(CandidateScoreSerializer(results, many=True).data)

    @action(detail=False, methods=['post'])
    def compare(self, request):
        candidate_ids = request.data.get('candidate_ids') or []
        if not isinstance(candidate_ids, list) or not candidate_ids:
            return Response({'error': 'candidate_ids are required'}, status=status.HTTP_400_BAD_REQUEST)
        results = rank_candidates(employee_ids=candidate_ids, **parse_rank_params(request))
        return Response(CandidateScoreSerializer(results, many=True).data)


    @action(detail=False, methods=['get'], url_path='staffing-models')
    def get_staffing_models(self, request):
        """Получить список всех версий моделей, их честный статус и предупреждения о качестве."""
        from django.db import connection
        from .staffing_service import StaffingSchemaUnavailable, StaffingService
        from .ml_trainer import StaffingMLTrainer
        try:
            active_model = StaffingService.get_active_model()
            all_versions = StaffingMLTrainer.list_all_versions()
            data_schema = StaffingMLTrainer.default_schema_version()
            training_data = StaffingMLTrainer.training_data_diagnostics(data_schema)
            effort_model = StaffingService.get_active_model_by_name("staffing_effort_model")
            deadline_model = StaffingService.get_active_model_by_name("staffing_deadline_model")

            # Определяем честный статус каждой модели (active_ml | expert_baseline | under_review | heuristic_fallback)
            rec_status = 'active_ml' if active_model.get('model_type') == 'statistical' else 'expert_baseline'

            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT model_name, model_status
                    FROM ai_staffing.model_versions
                    WHERE model_name IN ('staffing_effort_model', 'staffing_deadline_model')
                    ORDER BY created_at DESC;
                """)
                latest_by_name = {}
                for mname, mstatus in cursor.fetchall():
                    latest_by_name.setdefault(mname, mstatus)

                cursor.execute("""
                    SELECT mc.comparison_result, mc.metrics_diff, mc.evaluated_at,
                           cand.version_label, base.version_label
                    FROM ai_staffing.model_comparisons mc
                    JOIN ai_staffing.model_versions cand ON cand.model_version_id = mc.candidate_version_id
                    JOIN ai_staffing.model_versions base ON base.model_version_id = mc.baseline_version_id
                    ORDER BY mc.evaluated_at DESC
                    LIMIT 10;
                """)
                comparisons = [
                    {
                        'comparison_result': row[0],
                        'metrics_diff': row[1],
                        'evaluated_at': row[2].isoformat() if row[2] else None,
                        'candidate_version': row[3],
                        'baseline_version': row[4],
                    }
                    for row in cursor.fetchall()
                ]

            def _aux_status(model_obj, model_name):
                if model_obj is not None:
                    return 'active_ml' if model_obj.get('model_type') == 'statistical' else 'expert_baseline'
                if latest_by_name.get(model_name) == 'under_review':
                    return 'under_review'
                return 'heuristic_fallback'

            active_model_warnings = []
            active_ver = next(
                (v for v in all_versions if v['model_version_id'] == active_model['model_version_id']),
                None,
            )
            if active_ver and active_ver.get('model_type') == 'statistical':
                m = active_ver.get('metrics') or {}
                rec = m.get('recall')
                prec = m.get('precision')
                acc = m.get('accuracy')
                if rec is not None and rec >= 0.999 and prec is not None and acc is not None and abs(prec - acc) < 1e-3:
                    active_model_warnings.append(
                        f"Активная ML-модель {active_ver['version_label']} предсказывает один класс на тесте "
                        f"(recall={rec:.2f}, precision={prec:.2f}, accuracy={acc:.2f}). "
                        "Вероятности годятся только для относительного ранжирования; требуется больше сбалансированных данных."
                    )
        except StaffingSchemaUnavailable as exc:
            return Response({'error': str(exc), 'code': 'schema_unavailable'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT DISTINCT feature_schema_version
                FROM ai_staffing.task_assignment_snapshots
                WHERE feature_schema_version IS NOT NULL
                ORDER BY feature_schema_version DESC;
            """)
            available_schema_versions = [str(r[0]) for r in cursor.fetchall()]

        from django.conf import settings as django_settings
        return Response({
            'active_model': active_model,
            'recommendation_status': rec_status,
            'effort_model': effort_model,
            'effort_status': _aux_status(effort_model, 'staffing_effort_model'),
            'deadline_model': deadline_model,
            'deadline_status': _aux_status(deadline_model, 'staffing_deadline_model'),
            'active_model_warnings': active_model_warnings,
            'model_comparisons': comparisons,
            'available_schema_versions': available_schema_versions,
            'training_data': training_data,
            'db_label': connection.settings_dict.get('NAME') if django_settings.DEBUG else None,
            'all_versions': all_versions,
        })

    @action(detail=False, methods=['get'], url_path='staffing-analytics')
    def get_staffing_analytics(self, request):
        """Аналитика эволюции моделей: динамика весов K..D, Acceptance Rate, VIF, PSI-дрейф."""
        from .staffing_service import StaffingSchemaUnavailable, StaffingService
        from .ml_trainer import StaffingMLTrainer
        try:
            StaffingService.ensure_schema_available()
            data = StaffingMLTrainer.get_analytics()
        except StaffingSchemaUnavailable as exc:
            return Response({'error': str(exc), 'code': 'schema_unavailable'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(data)

    @action(detail=False, methods=['post'], url_path='staffing-train')
    def train_staffing_model(self, request):
        """Запустить обучение новой статистической модели на основе накопленной истории (только Администратор)."""
        if not access.is_admin(request.user):
            return Response(
                {'error': 'Запуск переобучения модели доступен только системному администратору.'},
                status=status.HTTP_403_FORBIDDEN
            )
        from .ml_trainer import StaffingMLTrainer
        version_label = request.data.get('version_label')
        auto_activate = request.data.get('auto_activate', True)
        class_weight = request.data.get('class_weight')
        feature_schema_version = request.data.get('feature_schema_version') or None
        calibrate = bool(request.data.get('calibrate', True))
        algorithm = request.data.get('algorithm') or 'logistic_regression'
        if class_weight == '':
            class_weight = None
        if class_weight not in (None, 'balanced'):
            return Response(
                {'error': "class_weight должен быть 'balanced' или не задан."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if algorithm not in ('logistic_regression', 'catboost'):
            return Response(
                {'error': "algorithm должен быть 'logistic_regression' или 'catboost'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        actor = request.user.username if request.user and request.user.is_authenticated else 'admin'
        try:
            result = StaffingMLTrainer.train_new_version(
                version_label=version_label,
                auto_activate=auto_activate,
                actor=actor,
                class_weight=class_weight,
                feature_schema_version=feature_schema_version,
                calibrate=calibrate,
                algorithm=algorithm,
            )
            return Response(result, status=status.HTTP_201_CREATED)
        except ValueError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], url_path='staffing-activate')
    def activate_staffing_model(self, request):
        """Активировать конкретную версию модели или откатиться к экспертной (только Администратор)."""
        if not access.is_admin(request.user):
            return Response(
                {'error': 'Управление версиями моделей и откат доступны только системному администратору.'},
                status=status.HTTP_403_FORBIDDEN
            )
        from .ml_trainer import StaffingMLTrainer
        model_version_id = request.data.get('model_version_id')
        if not model_version_id:
            return Response({'error': 'model_version_id is required'}, status=status.HTTP_400_BAD_REQUEST)
        actor = request.user.username if request.user and request.user.is_authenticated else 'admin'
        try:
            from django.db import connection
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT model_name, model_status, model_type, algorithm, artifact_uri "
                    "FROM ai_staffing.model_versions WHERE model_version_id = %s;",
                    [model_version_id],
                )
                version = cursor.fetchone()
            if not version:
                return Response({'error': 'Версия модели не найдена.'}, status=status.HTTP_404_NOT_FOUND)
            model_name, model_status, model_type, algorithm, artifact_uri = version
            if model_name != 'staffing_recommendation_model':
                return Response(
                    {'error': 'Эта версия относится к другой задаче и не может стать моделью подбора.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if model_type == 'statistical' and model_status not in ('approved', 'active'):
                return Response(
                    {'error': 'ML-версия не прошла Evaluation Gate и не может быть активирована.'},
                    status=status.HTTP_409_CONFLICT,
                )
            if model_type == 'statistical' and algorithm == 'catboost' and not artifact_uri:
                return Response(
                    {'error': 'CatBoost нельзя активировать: артефакт модели не сохранён, production-подбор не сможет выполнить её предсказание.'},
                    status=status.HTTP_409_CONFLICT,
                )
            StaffingMLTrainer.activate_version(model_version_id, actor=actor)
            return Response({'status': 'activated', 'model_version_id': model_version_id})
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['post'], url_path='staffing-train-effort')
    def train_effort_models(self, request):
        """Запустить обучение моделей оценки трудозатрат и сроков (только Администратор / Staff)."""
        if not (request.user and (request.user.is_staff or access.is_admin(request.user))):
            return Response(
                {'error': 'Запуск переобучения моделей трудозатрат и сроков доступен только администраторам.'},
                status=status.HTTP_403_FORBIDDEN
            )
        from .effort_trainer import StaffingEffortTrainer
        scope = request.data.get('scope', 'both')
        if scope not in ('effort', 'deadline', 'both'):
            return Response({'error': "scope must be 'effort', 'deadline', or 'both'"}, status=status.HTTP_400_BAD_REQUEST)
        actor = request.user.username if request.user and request.user.is_authenticated else 'admin'
        try:
            result = StaffingEffortTrainer.train_new_version(
                scope=scope,
                auto_activate=True,
                actor=actor
            )
            return Response(result, status=status.HTTP_200_OK)
        except ValueError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @staticmethod
    def _can_manage_task(user, task) -> bool:
        project = task.workflow.project if task.workflow_id else None
        if project:
            return access.has_project_perm(user, project, 'can_assign_tasks')
        return access.has_global_access(user) or (task.workflow_id and task.workflow.created_by_id == user.id)

    @action(detail=False, methods=['post'], url_path='staffing-recommend')
    def staffing_recommend(self, request):
        """Сгенерировать рекомендацию с расчётом K, P, T, Q, A, D и зафиксировать снимки."""
        from .staffing_service import StaffingSchemaUnavailable, StaffingService
        from .scoring import skills_from_text
        from workflows.models import WorkflowTask
        task_id = request.data.get('task_id')
        if not task_id:
            return Response({'error': 'task_id is required'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            task = WorkflowTask.objects.select_related('workflow__project', 'linked_wbs_task').get(id=task_id)
        except (WorkflowTask.DoesNotExist, ValueError, TypeError):
            return Response({'error': f'Task {task_id} not found'}, status=status.HTTP_404_NOT_FOUND)
        if not self._can_manage_task(request.user, task):
            return Response({'error': 'Задача не найдена.'}, status=status.HTTP_404_NOT_FOUND)

        required_skills = request.data.get('required_skills')
        skills_extraction_status = 'explicit' if required_skills is not None else 'none_extracted'
        task_analysis_meta = {}
        pre_fetched_docs = StaffingService._fetch_related_docs(task, user=request.user)
        rag_context = '\n'.join(
            f"- {d.get('title', '')}: {d.get('snippet', '')}"
            for d in pre_fetched_docs
        )
        if required_skills is None:
            from .ai import OllamaUnavailable, analyse_task
            from .models import Skill
            try:
                analysis = analyse_task(task, rag_context=rag_context)
                extracted_names = analysis.get('skills') or []
                if extracted_names:
                    by_lower = {s.name.lower(): s for s in Skill.objects.filter(name__in=extracted_names)}
                    matched = [by_lower[n.lower()] for n in extracted_names if n.lower() in by_lower]
                    if matched:
                        required_skills = [
                            {'skill_id': s.id, 'name': s.name, 'min_level': 2, 'preferred_level': 3}
                            for s in matched
                        ]
                        skills_extraction_status = 'llm'
                task_analysis_meta = {
                    'skill_sources': analysis.get('skill_sources', {}),
                    'model_name': analysis.get('model_name'),
                    'prompt_version': analysis.get('prompt_version'),
                    'llm_task_type': analysis.get('task_type'),
                    'llm_complexity': analysis.get('complexity'),
                    'llm_summary': analysis.get('summary'),
                    'rag_used_in_llm': bool(rag_context),
                }
            except OllamaUnavailable:
                pass

            if not required_skills:
                wbs = task.linked_wbs_task
                found = skills_from_text(
                    task.name, task.description, task.workflow.name if task.workflow_id else None,
                    wbs.name if wbs else None, wbs.description if wbs else None,
                )
                if found:
                    required_skills = [
                        {'skill_id': s.id, 'name': s.name, 'min_level': 2, 'preferred_level': 3}
                        for s in found
                    ]
                    skills_extraction_status = 'catalog_fallback'
        apply_filters = request.data.get('apply_filters', True)
        if isinstance(apply_filters, str):
            apply_filters = apply_filters.lower() not in ('false', '0', 'no')
        try:
            result = StaffingService.generate_task_recommendation(
                task=task,
                required_skills=required_skills,
                apply_filters=bool(apply_filters),
                user=request.user,
                task_analysis_meta=task_analysis_meta,
            )
        except StaffingSchemaUnavailable as exc:
            return Response({'error': str(exc), 'code': 'schema_unavailable'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        result['skills_extraction_status'] = skills_extraction_status
        result['extracted_skills'] = [s['name'] for s in (required_skills or [])]
        if skills_extraction_status == 'none_extracted':
            result['skills_warning'] = 'Навыки не извлечены из задачи — фильтр компетенций не применялся.'
        elif skills_extraction_status == 'catalog_fallback':
            result['skills_warning'] = 'LLM недоступна: навыки определены по каталогу в тексте задачи.'
        return Response(result)

    @action(detail=False, methods=['post'], url_path='staffing-assign')
    def record_assignment(self, request):
        """Зафиксировать назначение исполнителя и снимок его параметров."""
        from .staffing_service import StaffingSchemaUnavailable, StaffingService
        from workflows.models import WorkflowTask
        from .models import EmployeeProfile
        task_id = request.data.get('task_id')
        employee_id = request.data.get('employee_id')
        recommendation_id = request.data.get('recommendation_id')
        candidate_id = request.data.get('candidate_id')
        decision_reason = request.data.get('decision_reason')

        if not task_id or not employee_id:
            return Response({'error': 'task_id and employee_id are required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            task = WorkflowTask.objects.select_related('workflow__project').get(id=task_id)
            profile = EmployeeProfile.objects.select_related('user').get(id=employee_id)
        except (WorkflowTask.DoesNotExist, EmployeeProfile.DoesNotExist, ValueError, TypeError) as e:
            return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)
        if not self._can_manage_task(request.user, task):
            return Response({'error': 'Задача не найдена.'}, status=status.HTTP_404_NOT_FOUND)

        actor = request.user.username if request.user and request.user.is_authenticated else 'pm'
        try:
            assignment_id = StaffingService.record_assignment_with_snapshot(
                task=task,
                profile=profile,
                recommendation_id=recommendation_id,
                candidate_id=candidate_id,
                assigned_by=actor,
                decision_reason=decision_reason,
            )
        except StaffingSchemaUnavailable as exc:
            return Response({'error': str(exc), 'code': 'schema_unavailable'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        # Связываем в Django WorkflowTask, только если исполнитель действительно изменился
        if task.assigned_to_id != profile.user_id:
            task.assigned_to = profile.user
            task.save(update_fields=['assigned_to'])

        return Response({'status': 'assigned', 'assignment_id': assignment_id})

    @action(detail=False, methods=['post'], url_path='staffing-outcome')
    def record_outcome(self, request):
        """Зафиксировать результат выполнения задачи (дефекты, возвраты, качество)."""
        from .staffing_service import StaffingSchemaUnavailable, StaffingService
        from workflows.models import WorkflowTask
        task_id = request.data.get('task_id')
        if not task_id:
            return Response({'error': 'task_id is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            task = WorkflowTask.objects.select_related('workflow__project', 'assigned_to__profile').get(id=task_id)
        except (WorkflowTask.DoesNotExist, ValueError, TypeError):
            return Response({'error': f'Task {task_id} not found'}, status=status.HTTP_404_NOT_FOUND)
        if not self._can_manage_task(request.user, task):
            return Response({'error': 'Задача не найдена.'}, status=status.HTTP_404_NOT_FOUND)

        if 'accepted' not in request.data or 'quality_score' not in request.data:
            return Response(
                {'error': 'Поля accepted и quality_score обязательны для фиксации объективного исхода.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            raw_accepted = request.data.get('accepted')
            if isinstance(raw_accepted, str):
                accepted = raw_accepted.lower() in ('true', '1', 'yes')
            else:
                accepted = bool(raw_accepted)
            quality_score = float(request.data.get('quality_score'))
            critical_defects = int(request.data.get('critical_defects', 0))
            total_defects = int(request.data.get('total_defects', 0))
            rework_count = int(request.data.get('rework_count', 0))
            raw_actual = request.data.get('actual_effort_hours')
            actual_effort_hours = float(raw_actual) if raw_actual not in (None, '') else None
        except (TypeError, ValueError):
            return Response({'error': 'Некорректные числовые параметры исхода задачи.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            outcome_id = StaffingService.record_task_outcome(
                task=task,
                assignment_id=request.data.get('assignment_id'),
                accepted=accepted,
                quality_score=quality_score,
                critical_defects=critical_defects,
                total_defects=total_defects,
                rework_count=rework_count,
                actual_effort_hours=actual_effort_hours,
                comment=str(request.data.get('comment') or ''),
            )
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except StaffingSchemaUnavailable as exc:
            return Response({'error': str(exc), 'code': 'schema_unavailable'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({'status': 'recorded', 'outcome_id': outcome_id})


class SkillViewSet(viewsets.ModelViewSet):
    queryset = Skill.objects.all().order_by('category', 'name')
    serializer_class = SkillSerializer
    permission_classes = [IsAuthenticated, CanManageStaffOrReadOnly]
