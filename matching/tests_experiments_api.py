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
