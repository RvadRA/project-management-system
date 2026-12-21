"""Tests for ExperimentsViewSet API and scientific summary logic."""
import json
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from matching.experiments_api import _compute_scientific_summary

User = get_user_model()


class ExperimentsApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.manager = User.objects.create_user(
            username='exp_mgr', email='exp_mgr@example.com', password='pass', role='MANAGER',
        )
        self.client.force_authenticate(user=self.manager)

    def test_list_experiments_returns_counts_and_methods(self):
        res = self.client.get('/api/matching/experiments/')
        self.assertEqual(res.status_code, 200)
        self.assertIn('counts', res.data)
        self.assertIn('experiments', res.data)
        self.assertIn('available_methods', res.data)
        for key in ('total', 'planned', 'queued', 'running', 'completed', 'failed', 'cancelled'):
            self.assertIn(key, res.data['counts'])

    def test_scientific_summary_does_not_claim_unproven_gain(self):
        summary = _compute_scientific_summary([
            {'method': 'rule', 'tasks': 15, 'top1': 0.6, 'top3': 0.8, 'mrr': 0.7, 'ndcg3': 0.75, 'task_coverage': 1.0, 'false_exclusion_rate': 0.0, 'latency_p50_ms': 1.0, 'errors': 0},
            {'method': 'direct_llm', 'tasks': 15, 'top1': 0.4, 'top3': 0.6, 'mrr': 0.5, 'ndcg3': 0.55, 'task_coverage': 1.0, 'false_exclusion_rate': 0.0, 'latency_p50_ms': 4000.0, 'errors': 0},
        ])
        self.assertTrue(summary['has_results'])
        self.assertEqual(summary['best_by_metric']['ndcg3']['method'], 'rule')
        self.assertIn('не превзошли baseline', summary['conclusion'])

    def test_reject_invalid_run_id_on_retrieve(self):
        res = self.client.get('/api/matching/experiments/..%2Fsecret/')
        self.assertIn(res.status_code, (400, 404))

    def test_employee_cannot_launch_experiment(self):
        emp = User.objects.create_user(
            username='exp_emp', email='exp_emp@example.com', password='pass', role='EMPLOYEE',
        )
        self.client.force_authenticate(user=emp)
        res = self.client.post('/api/matching/experiments/run/', {'methods': ['rule']}, format='json')
        self.assertEqual(res.status_code, 403)

    def test_runner_cancellation_before_start_saves_cancelled_status(self):
        import tempfile
        from matching.experiments.io import load_dataset
        from matching.experiments.runner import run_experiment
        from matching.experiments_api import _build_run_record

        dataset_dir = Path(__file__).resolve().parent / 'experiments' / 'fixtures' / 'synthetic_v2_seed42'
        ds = load_dataset(dataset_dir)
        with tempfile.TemporaryDirectory() as tmp:
            res = run_experiment(
                dataset=ds,
                dataset_dir=dataset_dir,
                methods=['rule', 'popularity'],
                seed=42,
                limit=3,
                output_root=Path(tmp),
                run_id='test_cancel_before',
                should_cancel=lambda: True,
            )
            self.assertTrue(res['cancelled'])
            self.assertEqual(res['status'], 'cancelled')
            self.assertEqual(res['rows'], 0)
            self.assertGreaterEqual(res['duration_seconds'], 0.0)
            rec = _build_run_record(Path(tmp) / 'test_cancel_before')
            self.assertEqual(rec['status'], 'cancelled')

    def test_runner_cancellation_mid_run_saves_partial_results_and_duration(self):
        import tempfile
        from matching.experiments.io import load_dataset
        from matching.experiments.runner import run_experiment
        from matching.experiments_api import _build_run_record

        dataset_dir = Path(__file__).resolve().parent / 'experiments' / 'fixtures' / 'synthetic_v2_seed42'
        ds = load_dataset(dataset_dir)
        calls = {'n': 0}

        def _cancel_after_two():
            calls['n'] += 1
            return calls['n'] > 3

        with tempfile.TemporaryDirectory() as tmp:
            res = run_experiment(
                dataset=ds,
                dataset_dir=dataset_dir,
                methods=['rule', 'popularity'],
                seed=42,
                limit=3,
                output_root=Path(tmp),
                run_id='test_cancel_mid',
                should_cancel=_cancel_after_two,
            )
            self.assertTrue(res['cancelled'])
            self.assertEqual(res['status'], 'cancelled')
            self.assertGreater(res['rows'], 0)
            self.assertLess(res['rows'], res['expected_rows'])
            self.assertIsNotNone(res['started_at_utc'])
            self.assertIsNotNone(res['finished_at_utc'])
            self.assertGreaterEqual(res['duration_seconds'], 0.0)
            rec = _build_run_record(Path(tmp) / 'test_cancel_mid')
            self.assertEqual(rec['status'], 'cancelled')
            self.assertTrue(rec['partial'])
            self.assertEqual(rec['duration_seconds'], res['duration_seconds'])

    def test_celery_experiment_task_is_registered(self):
        from matching.tasks import run_matching_experiment_task
        self.assertEqual(run_matching_experiment_task.name, 'matching.tasks.run_matching_experiment_task')
