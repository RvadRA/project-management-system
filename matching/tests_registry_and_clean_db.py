"""Isolated integration tests on a clean test DB:
1. Empty DB -> init_ai_staffing -> employee/skills/project/task -> recommendation persisted.
2. Model Registry lifecycle: A active -> B activated (A archived) -> B used at runtime ->
   A historical recommendation untouched -> rollback to A -> A used again -> under_review ignored.
Never touches production or developer databases (pms_db / pms_synthv2_test).
"""
import datetime
import json

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from matching.models import EmployeeProfile, EmployeeSkill, Skill
from matching.staffing_service import StaffingService
from matching.ml_trainer import StaffingMLTrainer
from projects.models import Project
from workflows.models import WorkflowInstance, WorkflowTask

User = get_user_model()


class CleanDbAndModelRegistryTests(TestCase):
    def setUp(self):
        # Initialize ai_staffing schema cleanly in the isolated test DB
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('ai_staffing.model_versions');")
            exists = cursor.fetchone()[0] is not None
        if not exists:
            call_command('init_ai_staffing', '--seed-expert', verbosity=0)
            with connection.cursor() as cursor:
                cursor.execute("SET search_path TO public, ai_staffing;")

        self.dev_user = User.objects.create_user(
            username='clean_dev',
            email='clean_dev@example.com',
            password='pass',
            role='EMPLOYEE',
        )
        self.profile, _ = EmployeeProfile.objects.update_or_create(
            user=self.dev_user,
            defaults={
                'position': 'Backend Developer',
                'domain': 'FinTech',
            },
        )
        self.skill_py = Skill.objects.create(name='Python', category='Backend')
        self.skill_dj = Skill.objects.create(name='Django', category='Backend')
        EmployeeSkill.objects.create(employee=self.profile, skill=self.skill_py, level=4)
        EmployeeSkill.objects.create(employee=self.profile, skill=self.skill_dj, level=4)

        self.pm_user = User.objects.create_user(
            username='clean_pm',
            email='clean_pm@example.com',
            password='pass',
            role='PM',
        )
        self.project = Project.objects.create(
            name='Clean DB Verification Project',
            domain='FinTech',
            manager=self.pm_user,
        )
        self.workflow = WorkflowInstance.objects.create(
            name='Clean WF',
            project=self.project,
        )
        self.task = WorkflowTask.objects.create(
            workflow=self.workflow,
            name='Implement Django REST endpoint',
            description='Required skills: Python, Django',
            task_type='DEVELOPMENT',
            status='PENDING',
            due_date=timezone.now() + datetime.timedelta(days=14),
            estimated_hours=16.0,
        )
        self.req_skills = [
            {'skill_id': self.skill_py.id, 'name': 'Python', 'min_level': 2, 'preferred_level': 4},
            {'skill_id': self.skill_dj.id, 'name': 'Django', 'min_level': 2, 'preferred_level': 4},
        ]

    def test_clean_db_flow_and_model_registry_a_b_rollback(self):
        # 1. Verify initial active model A (v1.0-expert)
        model_a = StaffingService.get_active_model()
        self.assertEqual(model_a['version_label'], 'v1.0-expert')
        id_a = model_a['model_version_id']

        # 2. First recommendation uses A and persists in ai_staffing.task_recommendations
        rec_a = StaffingService.generate_task_recommendation(
            task=self.task,
            required_skills=self.req_skills,
            candidate_profiles=[self.profile],
            user=self.pm_user,
        )
        self.assertEqual(rec_a['model_version'], 'v1.0-expert')
        self.assertTrue(rec_a['recommendation_id'])
        score_a = rec_a['candidates'][0]['score']

        # 3. Insert an under_review (failed gate) model — must NOT affect runtime
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO ai_staffing.model_versions (
                    model_name, version_label, model_type, algorithm,
                    model_status, sample_size, hyperparameters, notes
                ) VALUES (
                    'staffing_recommendation_model', 'v2.0-gate-failed', 'statistical', 'logistic_regression',
                    'under_review', 20, '{}'::jsonb, 'gate failed test'
                ) RETURNING model_version_id;
                """
            )
            _failed_id = str(cursor.fetchone()[0])
        self.assertEqual(StaffingService.get_active_model()['version_label'], 'v1.0-expert')

        # 4. Insert Version B (statistical with distinct coefficients) and activate via set_model_status
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO ai_staffing.model_versions (
                    model_name, version_label, model_type, algorithm,
                    model_status, sample_size, hyperparameters, notes
                ) VALUES (
                    'staffing_recommendation_model', 'v2.0-test-b', 'statistical', 'logistic_regression',
                    'approved', 50, '{}'::jsonb, 'approved test model B'
                ) RETURNING model_version_id;
                """
            )
            id_b = str(cursor.fetchone()[0])
            for code, val, is_int in [
                ('K', 2.0, False), ('P', 0.5, False), ('T', 0.5, False),
                ('Q', 0.5, False), ('A', 0.5, False), ('D', 0.5, False),
                ('INTERCEPT', -0.5, True),
            ]:
                cursor.execute(
                    """
                    INSERT INTO ai_staffing.model_coefficients (
                        model_version_id, criterion_code, coefficient_value, is_intercept
                    ) VALUES (%s, %s, %s, %s);
                    """,
                    [id_b, code, val, is_int],
                )

        StaffingMLTrainer.activate_version(id_b, actor='test_admin')

        # Verify ONLY 1 active model (B) and A is archived
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT version_label, model_status FROM ai_staffing.model_versions
                WHERE model_name = 'staffing_recommendation_model' AND model_status = 'active';
                """
            )
            active_rows = cursor.fetchall()
            self.assertEqual(len(active_rows), 1)
            self.assertEqual(active_rows[0][0], 'v2.0-test-b')

            cursor.execute(
                "SELECT model_status FROM ai_staffing.model_versions WHERE model_version_id = %s;",
                [id_a],
            )
            self.assertEqual(cursor.fetchone()[0], 'archived')

        # 5. Next recommendation actually uses Version B & produces different score
        rec_b = StaffingService.generate_task_recommendation(
            task=self.task,
            required_skills=self.req_skills,
            candidate_profiles=[self.profile],
            user=self.pm_user,
        )
        self.assertEqual(rec_b['model_version'], 'v2.0-test-b')
        score_b = rec_b['candidates'][0]['score']
        self.assertNotEqual(score_a, score_b)

        # 6. Historical recommendation A MUST still record v1.0-expert
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT model_version_label FROM ai_staffing.task_recommendations WHERE recommendation_id = %s;",
                [rec_a['recommendation_id']],
            )
            self.assertEqual(cursor.fetchone()[0], 'v1.0-expert')

        # 7. Rollback to Version A -> next recommendation uses A again
        StaffingMLTrainer.activate_version(id_a, actor='test_admin')
        rec_c = StaffingService.generate_task_recommendation(
            task=self.task,
            required_skills=self.req_skills,
            candidate_profiles=[self.profile],
            user=self.pm_user,
        )
        self.assertEqual(rec_c['model_version'], 'v1.0-expert')
        self.assertEqual(rec_c['candidates'][0]['score'], score_a)
