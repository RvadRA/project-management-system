"""P0 integrity tests: strict as_of snapshots and honest task_outcomes quality."""
import datetime

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from projects.models import Project
from workflows.models import WorkflowInstance, WorkflowTask
from matching.ml_trainer import StaffingMLTrainer
from matching.models import (
    EmployeeProfile,
    EmployeeSkill,
    EmployeeSkillHistory,
    Skill,
    WorkloadEntry,
    WorkloadEntryHistory,
)
from matching.staffing_service import StaffingService

User = get_user_model()


class AsOfSnapshotAndOutcomeIntegrityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='p0_dev',
            email='p0_dev@example.com',
            password='pass',
            role='EMPLOYEE',
        )
        self.profile, _ = EmployeeProfile.objects.update_or_create(
            user=self.user,
            defaults={
                'position': 'Backend Developer',
                'domain': 'FinTech',
            },
        )
        self.skill = Skill.objects.create(name='Python', category='Backend')
        self.emp_skill = EmployeeSkill.objects.create(
            employee=self.profile,
            skill=self.skill,
            level=2,
            last_used_at=datetime.date(2026, 1, 1),
        )
        self.project = Project.objects.create(
            name='P0 Integrity Project',
            domain='FinTech',
            manager=self.user,
        )
        self.workflow = WorkflowInstance.objects.create(name='P0 WF', project=self.project)
        self.as_of = timezone.make_aware(datetime.datetime(2026, 6, 1, 10, 0, 0))
        self.task = WorkflowTask.objects.create(
            workflow=self.workflow,
            name='P0 Target Task',
            task_type='DEVELOPMENT',
            status='IN_PROGRESS',
            assigned_to=self.user,
            started_at=self.as_of,
            due_date=self.as_of + datetime.timedelta(days=10),
            estimated_hours=12.0,
        )
        self.req = [{'skill_id': self.skill.id, 'name': 'Python', 'min_level': 2, 'preferred_level': 4}]

    def test_future_skill_change_does_not_affect_as_of_k(self):
        h1 = EmployeeSkillHistory.objects.create(
            employee=self.profile,
            skill=self.skill,
            level=2,
        )
        EmployeeSkillHistory.objects.filter(pk=h1.pk).update(
            recorded_at=self.as_of - datetime.timedelta(days=30),
        )
        c1, _ = StaffingService.calculate_criteria_with_meta(
            self.profile, self.task, self.req, as_of=self.as_of, exclude_task_id=self.task.id,
        )
        # Future upgrade after as_of
        self.emp_skill.level = 5
        self.emp_skill.last_used_at = self.as_of.date() + datetime.timedelta(days=20)
        self.emp_skill.save()
        h2 = EmployeeSkillHistory.objects.create(
            employee=self.profile,
            skill=self.skill,
            level=5,
        )
        EmployeeSkillHistory.objects.filter(pk=h2.pk).update(
            recorded_at=self.as_of + datetime.timedelta(days=20),
        )
        c2, _ = StaffingService.calculate_criteria_with_meta(
            self.profile, self.task, self.req, as_of=self.as_of, exclude_task_id=self.task.id,
        )
        self.assertEqual(c1['K'], c2['K'])

    def test_missing_workload_history_at_as_of_does_not_leak_current_workload(self):
        # Current workload exists WITHOUT any WorkloadEntryHistory at <= as_of
        WorkloadEntry.objects.create(
            employee=self.profile,
            project=self.project,
            start_date=self.as_of.date(),
            end_date=(self.as_of + datetime.timedelta(days=30)).date(),
            load_percent=95,
        )
        crit, meta = StaffingService.calculate_criteria_with_meta(
            self.profile, self.task, self.req, as_of=self.as_of, exclude_task_id=self.task.id,
        )
        self.assertFalse(meta['availability']['workload_known'])
        self.assertEqual(crit['A'], 0.5)
        self.assertTrue(any('загрузки на as_of' in g for g in meta['data_gaps']))

    def test_future_workload_history_does_not_affect_as_of_a(self):
        other_project = Project.objects.create(name='Other P0', domain='EdTech', manager=self.user)
        entry = WorkloadEntry.objects.create(
            employee=self.profile,
            project=other_project,
            start_date=self.as_of.date(),
            end_date=(self.as_of + datetime.timedelta(days=30)).date(),
            load_percent=20,
        )
        w1 = WorkloadEntryHistory.objects.create(
            workload_entry=entry,
            employee=self.profile,
            start_date=entry.start_date,
            end_date=entry.end_date,
            load_percent=20,
        )
        WorkloadEntryHistory.objects.filter(pk=w1.pk).update(
            recorded_at=self.as_of - datetime.timedelta(days=5),
        )
        c1, meta1 = StaffingService.calculate_criteria_with_meta(
            self.profile, self.task, self.req, as_of=self.as_of, exclude_task_id=self.task.id,
        )
        w2 = WorkloadEntryHistory.objects.create(
            workload_entry=entry,
            employee=self.profile,
            start_date=entry.start_date,
            end_date=entry.end_date,
            load_percent=100,
        )
        WorkloadEntryHistory.objects.filter(pk=w2.pk).update(
            recorded_at=self.as_of + datetime.timedelta(days=5),
        )
        c2, _ = StaffingService.calculate_criteria_with_meta(
            self.profile, self.task, self.req, as_of=self.as_of, exclude_task_id=self.task.id,
        )
        self.assertTrue(meta1['availability']['workload_known'])
        self.assertEqual(c1['A'], c2['A'])

    def test_current_and_future_tasks_excluded_from_t_and_d(self):
        c1, _ = StaffingService.calculate_criteria_with_meta(
            self.profile, self.task, self.req, as_of=self.as_of, exclude_task_id=self.task.id,
        )
        # Complete target task itself & add a future task
        self.task.status = 'DONE'
        self.task.completed_at = self.as_of - datetime.timedelta(days=1)
        self.task.save()
        WorkflowTask.objects.create(
            workflow=self.workflow,
            name='Future Task',
            task_type='DEVELOPMENT',
            status='DONE',
            assigned_to=self.user,
            due_date=self.as_of + datetime.timedelta(days=5),
            completed_at=self.as_of + datetime.timedelta(days=2),
        )
        c2, _ = StaffingService.calculate_criteria_with_meta(
            self.profile, self.task, self.req, as_of=self.as_of, exclude_task_id=self.task.id,
        )
        self.assertEqual(c1['T'], c2['T'])
        self.assertEqual(c1['D'], c2['D'])

    def test_missing_outcome_values_are_not_defaulted_to_success(self):
        try:
            StaffingService.ensure_schema_available()
        except Exception:
            from django.core.management import call_command
            call_command('init_ai_staffing', '--seed-expert', verbosity=0)
            with connection.cursor() as cursor:
                cursor.execute("SET search_path TO public, ai_staffing;")
        outcome_id = StaffingService.record_task_outcome(task=self.task)
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT accepted, quality_score, data_quality_status, outcome_labels
                FROM ai_staffing.task_outcomes
                WHERE outcome_id = %s;
                """,
                [outcome_id],
            )
            accepted, quality_score, dq_status, labels = cursor.fetchone()
        if isinstance(labels, str):
            import json
            labels = json.loads(labels)
        self.assertIsNone(accepted)
        self.assertIsNone(quality_score)
        self.assertEqual(dq_status, 'needs_review')
        self.assertIsNone(labels['target_success'])
        self.assertFalse(labels['quality_score_recorded'])
        self.assertFalse(labels['critical_defects_recorded'])
        self.assertFalse(labels['rework_count_recorded'])
        self.assertFalse(labels['actual_effort_recorded'])

    def test_synthetic_outcome_excluded_from_ml_training(self):
        try:
            StaffingService.ensure_schema_available()
        except Exception:
            from django.core.management import call_command
            call_command('init_ai_staffing', '--seed-expert', verbosity=0)
            with connection.cursor() as cursor:
                cursor.execute("SET search_path TO public, ai_staffing;")
        assignment_id = StaffingService.record_assignment_with_snapshot(
            task=self.task,
            profile=self.profile,
            as_of=self.as_of,
        )
        outcome_id = StaffingService.record_task_outcome(
            task=self.task,
            assignment_id=assignment_id,
            accepted=True,
            quality_score=92.0,
            critical_defects=0,
            total_defects=0,
            rework_count=0,
            actual_effort_hours=10.0,
            is_synthetic=True,
            source='backfill_heuristic',
        )
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT data_quality_status, assessed_by, outcome_labels->>'synthetic'
                FROM ai_staffing.task_outcomes
                WHERE outcome_id = %s;
                """,
                [outcome_id],
            )
            dq_status, assessed_by, is_synth = cursor.fetchone()
        self.assertEqual(dq_status, 'needs_review')
        self.assertEqual(assessed_by, 'synthetic_backfill')
        self.assertEqual(is_synth, 'true')

        _, _, n_default, _ = StaffingMLTrainer.fetch_training_data_with_meta(
            feature_schema_version='v2.0-asof',
        )
        _, _, n_with_synth, _ = StaffingMLTrainer.fetch_training_data_with_meta(
            feature_schema_version='v2.0-asof',
            include_synthetic=True,
            only_valid_quality=False,
        )
        self.assertEqual(n_default, 0)
        self.assertGreaterEqual(n_with_synth, 1)
