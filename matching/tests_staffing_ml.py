import math
import uuid
import datetime
from unittest.mock import patch, MagicMock

import numpy as np
from django.test import TestCase, TransactionTestCase
from django.db import connection, transaction
from django.core.management import call_command
from django.utils import timezone

from matching.ml_trainer import StaffingMLTrainer
from matching.effort_trainer import StaffingEffortTrainer
from matching.staffing_service import StaffingService
from matching.tasks import auto_retrain_staffing


class StaffingMLBaseTestCase(TestCase):
    """Базовый класс тестов со схемой ai_staffing."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        call_command('init_ai_staffing', seed_expert=True)


class FeatureContributionsTestCase(StaffingMLBaseTestCase):
    """
    TASK C: Проверка аддитивности линейного эквивалента SHAP (feature contributions)
    abs(sum(contributions) + base_intercept - logit_z) < 1e-5
    """

    def test_statistical_model_additivity(self):
        criteria = {"K": 0.8, "P": 0.6, "T": 0.7, "Q": 0.9, "A": 0.4, "D": 0.85}
        model_info = {
            "model_type": "statistical",
            "intercept": -1.2,
            "coefficients": {
                "K": 1.5,
                "P": 0.8,
                "T": 0.5,
                "Q": 1.2,
                "A": 0.7,
                "D": 1.0,
            },
            "hyperparameters": {
                "feature_means": {
                    "K": 0.6,
                    "P": 0.5,
                    "T": 0.5,
                    "Q": 0.7,
                    "A": 0.5,
                    "D": 0.6,
                }
            }
        }

        resp = StaffingService.explain_contributions(criteria, model_info)

        # 1. Проверка структуры ответа
        self.assertIn("base_intercept", resp)
        self.assertIn("contributions", resp)
        self.assertIn("logit_z", resp)
        self.assertIn("predicted_probability", resp)
        self.assertIn("top_positive", resp)
        self.assertIn("top_negative", resp)

        # 2. Математическое свойство аддитивности (SHAP efficiency)
        sum_phi = sum(c["contribution"] for c in resp["contributions"].values())
        diff = abs(sum_phi + resp["base_intercept"] - resp["logit_z"])
        self.assertLess(diff, 1e-5, f"Нарушена аддитивность: {diff}")

        # 3. Проверка вероятности (сигмоида от logit_z)
        expected_prob = 1.0 / (1.0 + math.exp(-resp["logit_z"]))
        self.assertAlmostEqual(resp["predicted_probability"], round(expected_prob, 4), places=3)

        # 4. Проверка направлений
        for code, c in resp["contributions"].items():
            self.assertIn(c["direction"], ("positive", "negative", "neutral"))

    def test_expert_model_additivity(self):
        criteria = {"K": 0.75, "P": 0.5, "T": 0.8, "Q": 0.9, "A": 0.6, "D": 0.7}
        model_info = {
            "model_type": "expert",
            "intercept": 0.0,
            "coefficients": {
                "K": 0.25,
                "P": 0.15,
                "T": 0.15,
                "Q": 0.20,
                "A": 0.10,
                "D": 0.15,
            },
            "hyperparameters": {}
        }

        resp = StaffingService.explain_contributions(criteria, model_info)
        sum_phi = sum(c["contribution"] for c in resp["contributions"].values())
        diff = abs(sum_phi + resp["base_intercept"] - resp["logit_z"])
        self.assertLess(diff, 1e-5, f"Нарушена аддитивность в экспертной модели: {diff}")
        self.assertEqual(resp["base_intercept"], 0.0)
        self.assertGreater(resp["predicted_probability"], 0.0)


class EffortAndDeadlinePredictionsTestCase(StaffingMLBaseTestCase):
    """
    TASK B: Проверка методов predict_effort и predict_deadline и их fallback-режимов.
    """

    def test_predict_effort_boundary_cases(self):
        criteria = {"K": 0.8, "P": 0.7, "T": 0.6, "Q": 0.9, "A": 0.5, "D": 0.8}

        # 1. planned_hours <= 0
        resp_zero = StaffingService.predict_effort(criteria, 0.0)
        self.assertIsNone(resp_zero["predicted_effort_hours"])
        self.assertIsNone(resp_zero["effort_ratio"])
        self.assertEqual(resp_zero["effort_risk_pct"], 0.0)
        self.assertIsNone(resp_zero["model_version"])

        # 2. planned_hours is None
        resp_none = StaffingService.predict_effort(criteria, None)
        self.assertIsNone(resp_none["predicted_effort_hours"])

    def test_predict_effort_heuristic_fallback(self):
        criteria = {"K": 0.5, "P": 0.5, "T": 0.5, "Q": 0.5, "A": 0.5, "D": 0.2}  # Низкая дисциплина
        planned = 10.0

        with patch.object(StaffingService, 'get_active_model_by_name', return_value=None):
            resp = StaffingService.predict_effort(criteria, planned)
            self.assertIsNotNone(resp["predicted_effort_hours"])
            # При D=0.2 ожидаем коэффициент 1.3 - 0.4*0.2 = 1.22 -> 12.2 часов
            self.assertAlmostEqual(resp["predicted_effort_hours"], 12.2, places=1)
            self.assertGreater(resp["effort_risk_pct"], 0)
            self.assertIsNone(resp["model_version"])

    def test_predict_deadline_heuristic_fallback(self):
        criteria = {"K": 0.5, "P": 0.5, "T": 0.5, "Q": 0.5, "A": 0.8, "D": 0.6}
        with patch.object(StaffingService, 'get_active_model_by_name', return_value=None):
            resp = StaffingService.predict_deadline(criteria)
            # При отсутствии модели fallback: 0.5*0.6 + 0.5*0.8 = 0.7
            self.assertAlmostEqual(resp["on_time_probability"], 0.7, places=3)
            self.assertIsNone(resp["model_version"])

    def test_predict_effort_and_deadline_with_active_models(self):
        criteria = {"K": 0.9, "P": 0.8, "T": 0.7, "Q": 0.9, "A": 0.6, "D": 0.85}
        planned = 16.0

        mock_effort = {
            "version_label": "v1.0-effort-test",
            "intercept": 0.05,
            "coefficients": {
                "K": -0.1, "P": -0.05, "T": -0.05, "Q": 0.0, "A": 0.0, "D": -0.1, "log_planned": 0.01
            }
        }
        mock_deadline = {
            "version_label": "v1.0-deadline-test",
            "intercept": 0.5,
            "coefficients": {
                "K": 0.5, "P": 0.4, "T": 0.3, "Q": 0.2, "A": 0.8, "D": 1.2
            }
        }

        def mock_get_active(name):
            if name == "staffing_effort_model":
                return mock_effort
            if name == "staffing_deadline_model":
                return mock_deadline
            return None

        with patch.object(StaffingService, 'get_active_model_by_name', side_effect=mock_get_active):
            eff_resp = StaffingService.predict_effort(criteria, planned)
            self.assertEqual(eff_resp["model_version"], "v1.0-effort-test")
            self.assertIsNotNone(eff_resp["predicted_effort_hours"])
            self.assertGreater(eff_resp["predicted_effort_hours"], 0.5)

            dead_resp = StaffingService.predict_deadline(criteria)
            self.assertEqual(dead_resp["model_version"], "v1.0-deadline-test")
            self.assertGreater(dead_resp["on_time_probability"], 0.5)


class StaffingRetrainReadinessTestCase(StaffingMLBaseTestCase):
    """
    TASK A: Проверка порогов готовности к переобучению (is_ready_to_train).
    """

    def test_is_ready_to_train_thresholds(self):
        # 1. Меньше min_total
        with patch.object(StaffingMLTrainer, 'fetch_training_data') as mock_fetch, \
             patch.object(StaffingMLTrainer, 'pending_examples_count', return_value=5):
            mock_fetch.return_value = ([], [1] * 5, 5)
            ready, diag = StaffingMLTrainer.is_ready_to_train(min_new=5, min_total=10)
            self.assertFalse(ready)
            self.assertEqual(diag["reason"], "not_enough_total_data")

        # 2. Меньше min_new
        with patch.object(StaffingMLTrainer, 'fetch_training_data') as mock_fetch, \
             patch.object(StaffingMLTrainer, 'pending_examples_count', return_value=3):
            mock_fetch.return_value = ([], [1] * 10 + [0] * 5, 15)
            ready, diag = StaffingMLTrainer.is_ready_to_train(min_new=10, min_total=10)
            self.assertFalse(ready)
            self.assertEqual(diag["reason"], "not_enough_new_data")
            self.assertEqual(diag["pending_new_outcomes"], 3)

        # 3. Один класс (все 1 или все 0)
        with patch.object(StaffingMLTrainer, 'fetch_training_data') as mock_fetch, \
             patch.object(StaffingMLTrainer, 'pending_examples_count', return_value=25):
            mock_fetch.return_value = ([], [1] * 30, 30)
            ready, diag = StaffingMLTrainer.is_ready_to_train(min_new=10, min_total=10)
            self.assertFalse(ready)
            self.assertEqual(diag["reason"], "single_class")

        # 4. Норма (все условия выполнены)
        with patch.object(StaffingMLTrainer, 'fetch_training_data') as mock_fetch, \
             patch.object(StaffingMLTrainer, 'pending_examples_count', return_value=25):
            mock_fetch.return_value = ([], [1] * 20 + [0] * 10, 30)
            ready, diag = StaffingMLTrainer.is_ready_to_train(min_new=10, min_total=10)
            self.assertTrue(ready)
            self.assertEqual(diag["reason"], "ready")
            self.assertEqual(diag["total_available_samples"], 30)


class AdvisoryLockTestCase(TransactionTestCase):
    """
    TASK A: Проверка реального взаимоисключения advisory-lock между двумя независимыми DB-сессиями.
    """

    def test_advisory_lock_mutual_exclusion(self):
        from django.db import connections
        lock_expr = "SELECT pg_try_advisory_lock(hashtext('staffing_auto_retrain'));"
        unlock_expr = "SELECT pg_advisory_unlock(hashtext('staffing_auto_retrain'));"

        # Создаём отдельное независимое соединение с той же тестовой БД
        conn2_wrapper = connections.create_connection('default')
        try:
            with connection.cursor() as cursor1:
                cursor1.execute(lock_expr)
                self.assertTrue(cursor1.fetchone()[0], "Первая сессия должна захватить блокировку")
                try:
                    with conn2_wrapper.cursor() as cursor2:
                        cursor2.execute(lock_expr)
                        acquired2 = cursor2.fetchone()[0]
                        self.assertFalse(acquired2, "Вторая сессия не должна захватить занятую блокировку")
                finally:
                    cursor1.execute(unlock_expr)
                    self.assertTrue(cursor1.fetchone()[0], "Блокировка должна быть освобождена")
        finally:
            conn2_wrapper.close()


class StaffingEffortTrainerIntegrationTestCase(StaffingMLBaseTestCase):
    """
    TASK B: Обучение регрессоров трудозатрат и сроков и запись метрик.
    """

    def test_effort_trainer_with_mocked_data(self):
        X_effort = []
        y_effort = []
        planned = []
        actual = []
        X_deadline = []
        y_deadline = []
        for i in range(25):
            k = 0.4 + (i % 6) * 0.1
            p = 0.3 + (i % 5) * 0.1
            t = 0.5 + (i % 4) * 0.1
            q = 0.6 + (i % 3) * 0.1
            a = 0.5 + (i % 5) * 0.1
            d = 0.4 + (i % 6) * 0.1
            pl = 10.0 + (i % 10) * 2.0
            act = pl * (1.1 - 0.2 * d)
            ot = 1 if (i % 2 == 0) else 0
            log_pl = math.log(max(pl, 0.1))
            log_ratio = math.log(max(act, 0.1) / max(pl, 0.1))
            X_effort.append([k, p, t, q, a, d, log_pl])
            y_effort.append(log_ratio)
            planned.append(pl)
            actual.append(act)
            X_deadline.append([k, p, t, q, a, d])
            y_deadline.append(ot)

        mocked_data = {
            "sample_size": 25,
            "X_effort": np.array(X_effort, dtype=np.float64),
            "y_effort": np.array(y_effort, dtype=np.float64),
            "planned_hours": np.array(planned, dtype=np.float64),
            "actual_hours": np.array(actual, dtype=np.float64),
            "X_deadline": np.array(X_deadline, dtype=np.float64),
            "y_deadline": np.array(y_deadline, dtype=np.int32),
        }

        with patch.object(StaffingEffortTrainer, 'fetch_training_data', return_value=mocked_data):
            result = StaffingEffortTrainer.train_new_version(
                scope='both',
                auto_activate=True,
                actor='test_runner'
            )

            self.assertEqual(result.get('scope'), 'both')
            self.assertIn('effort', result)
            self.assertIn('deadline', result)
            self.assertEqual(result['effort']['status'], 'success')
            self.assertEqual(result['deadline']['status'], 'success')

            eff = result['effort']
            self.assertIn('mae', eff['metrics'])
            self.assertIn('rmse', eff['metrics'])
            self.assertIn('mae_diff', eff['metrics'])

            dead = result['deadline']
            self.assertIn('roc_auc', dead['metrics'])
            self.assertIn('brier_score', dead['metrics'])
            self.assertIn('accuracy', dead['metrics'])

            # Проверяем, что модели записаны в базу данных
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT model_name, version_label, model_status 
                    FROM ai_staffing.model_versions 
                    WHERE model_name IN ('staffing_effort_model', 'staffing_deadline_model');
                """)
                rows = cursor.fetchall()
                model_names = [r[0] for r in rows]
                self.assertIn('staffing_effort_model', model_names)
                self.assertIn('staffing_deadline_model', model_names)


class CeleryTaskAndCommandTestCase(StaffingMLBaseTestCase):
    """
    TASK A: Проверка команды staffing_autotrain и фоновой Celery-задачи.
    """

    def test_autotrain_command_dry_run(self):
        from io import StringIO
        out = StringIO()
        call_command('staffing_autotrain', '--dry-run', stdout=out)
        output_str = out.getvalue()
        self.assertIn("[DRY-RUN] Готовность:", output_str)

    def test_celery_task_execution(self):
        with patch.object(StaffingMLTrainer, 'is_ready_to_train', return_value=(False, {'reason': 'test_skip'})):
            report = auto_retrain_staffing()
            self.assertEqual(report.get("status"), "skipped")
            self.assertEqual(report.get("reason"), "test_skip")


class BalancedClassWeightTestCase(StaffingMLBaseTestCase):
    """Проверка поддержки class_weight='balanced' и диагностики single-class предсказаний."""

    def test_invalid_class_weight_raises(self):
        with self.assertRaises(ValueError):
            StaffingMLTrainer.train_new_version(auto_activate=False, class_weight="invalid")

    def test_balanced_class_weight_is_persisted_and_returned(self):
        X = np.array([
            [0.9, 0.8, 0.9, 0.8, 0.9, 0.9],
            [0.85, 0.7, 0.8, 0.85, 0.8, 0.9],
            [0.8, 0.8, 0.8, 0.8, 0.85, 0.8],
            [0.9, 0.9, 0.7, 0.9, 0.8, 0.85],
            [0.75, 0.7, 0.8, 0.75, 0.7, 0.8],
            [0.8, 0.75, 0.7, 0.8, 0.75, 0.75],
            [0.85, 0.8, 0.85, 0.7, 0.8, 0.85],
            [0.9, 0.85, 0.9, 0.8, 0.9, 0.8],
            [0.7, 0.8, 0.7, 0.7, 0.75, 0.7],
            [0.8, 0.7, 0.8, 0.75, 0.7, 0.8],
            [0.82, 0.76, 0.82, 0.78, 0.74, 0.82],
            [0.88, 0.82, 0.84, 0.86, 0.82, 0.88],
            [0.2, 0.3, 0.2, 0.3, 0.2, 0.25],
            [0.3, 0.2, 0.25, 0.2, 0.3, 0.2],
            [0.25, 0.25, 0.3, 0.25, 0.2, 0.3],
            [0.15, 0.2, 0.2, 0.2, 0.25, 0.15],
        ], dtype=np.float64)
        y = np.array([1] * 12 + [0] * 4, dtype=np.int32)
        with patch.object(StaffingMLTrainer, 'fetch_training_data', return_value=(X, y, len(y))):
            result = StaffingMLTrainer.train_new_version(
                version_label='v_balanced_test',
                auto_activate=False,
                actor='test_runner',
                class_weight='balanced',
            )
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['class_weight'], 'balanced')
        self.assertIn('single_class_warning', result)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT hyperparameters->>'class_weight' FROM ai_staffing.model_versions WHERE model_version_id = %s;",
                [result['model_version_id']],
            )
            self.assertEqual(cursor.fetchone()[0], 'balanced')


class DataIntegrityAndAnalyticsTestCase(StaffingMLBaseTestCase):
    """Проверка достоверности данных: VIF, PSI, ECE, time_holdout, training_examples, analytics."""

    def test_vif_psi_ece_helpers(self):
        from matching.ml_trainer import compute_vif, compute_psi, compute_calibration_ece

        X = np.array([
            [0.9, 0.2, 0.8, 0.7, 0.6, 0.9],
            [0.8, 0.4, 0.7, 0.8, 0.5, 0.8],
            [0.6, 0.6, 0.5, 0.6, 0.7, 0.7],
            [0.5, 0.8, 0.4, 0.5, 0.8, 0.6],
            [0.3, 0.9, 0.3, 0.4, 0.9, 0.5],
            [0.7, 0.3, 0.6, 0.7, 0.4, 0.7],
            [0.4, 0.7, 0.5, 0.4, 0.6, 0.4],
            [0.2, 0.8, 0.2, 0.3, 0.8, 0.3],
            [0.85, 0.25, 0.75, 0.82, 0.55, 0.85],
            [0.45, 0.65, 0.45, 0.48, 0.65, 0.45],
        ], dtype=np.float64)
        vif = compute_vif(X, StaffingMLTrainer.CRITERIA_CODES)
        self.assertEqual(set(vif.keys()), set(StaffingMLTrainer.CRITERIA_CODES))
        self.assertTrue(all(v is None or v >= 1.0 for v in vif.values()))

        psi_same = compute_psi(X[:5, 0], X[:5, 0])
        self.assertEqual(psi_same, 0.0)
        ece = compute_calibration_ece(np.array([1, 0, 1, 0]), np.array([0.9, 0.1, 0.8, 0.2]))
        self.assertIsNotNone(ece)
        self.assertLess(ece, 0.2)

    def test_analytics_and_time_holdout_endpoint(self):
        from django.contrib.auth import get_user_model
        from django.urls import resolve
        from rest_framework.test import APIRequestFactory, force_authenticate

        X = np.array([
            [0.9, 0.8, 0.9, 0.8, 0.9, 0.9],
            [0.85, 0.7, 0.8, 0.85, 0.8, 0.9],
            [0.8, 0.8, 0.8, 0.8, 0.85, 0.8],
            [0.2, 0.3, 0.2, 0.3, 0.2, 0.25],
            [0.9, 0.9, 0.7, 0.9, 0.8, 0.85],
            [0.75, 0.7, 0.8, 0.75, 0.7, 0.8],
            [0.3, 0.2, 0.25, 0.2, 0.3, 0.2],
            [0.8, 0.75, 0.7, 0.8, 0.75, 0.75],
            [0.85, 0.8, 0.85, 0.7, 0.8, 0.85],
            [0.25, 0.25, 0.3, 0.25, 0.2, 0.3],
            [0.9, 0.85, 0.9, 0.8, 0.9, 0.8],
            [0.7, 0.8, 0.7, 0.7, 0.75, 0.7],
            [0.82, 0.76, 0.82, 0.78, 0.74, 0.82],
            [0.15, 0.2, 0.2, 0.2, 0.25, 0.15],
            [0.88, 0.82, 0.84, 0.86, 0.82, 0.88],
            [0.22, 0.28, 0.22, 0.25, 0.25, 0.22],
        ], dtype=np.float64)
        y = np.array([1, 1, 1, 0, 1, 1, 0, 1, 1, 0, 1, 1, 1, 0, 1, 0], dtype=np.int32)
        with patch.object(StaffingMLTrainer, 'fetch_training_data', return_value=(X, y, len(y))):
            res = StaffingMLTrainer.train_new_version(
                version_label='v_analytics_test',
                auto_activate=False,
                actor='test_runner',
                class_weight='balanced',
            )
        self.assertIn('data_quality_report', res)
        self.assertIsNotNone(res['data_quality_report'].get('time_holdout'))

        User = get_user_model()
        user = User(id=9999, username='analytics_pm', role='ADMIN', is_staff=True, is_active=True)
        match = resolve('/api/matching/staffing-analytics/')
        rf = APIRequestFactory()
        req = rf.get('/api/matching/staffing-analytics/')
        force_authenticate(req, user=user)
        resp = match.func(req, *match.args, **match.kwargs)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('coefficient_history', resp.data)
        self.assertIn('decision_breakdown', resp.data)
        self.assertIn('latest_quality_report', resp.data)
        self.assertIn('workload_distribution', resp.data)
        self.assertIn('counts', resp.data)
        self.assertIn('threshold', res)
        self.assertIn('confusion_matrix', res)
        self.assertIn('calibrated', res)

    def test_catboost_algorithm_option_trains_and_persists(self):
        X = np.array([
            [0.9, 0.8, 0.9, 0.8, 0.9, 0.9],
            [0.85, 0.7, 0.8, 0.85, 0.8, 0.9],
            [0.8, 0.8, 0.8, 0.8, 0.85, 0.8],
            [0.2, 0.3, 0.2, 0.3, 0.2, 0.25],
            [0.9, 0.9, 0.7, 0.9, 0.8, 0.85],
            [0.75, 0.7, 0.8, 0.75, 0.7, 0.8],
            [0.3, 0.2, 0.25, 0.2, 0.3, 0.2],
            [0.8, 0.75, 0.7, 0.8, 0.75, 0.75],
            [0.85, 0.8, 0.85, 0.7, 0.8, 0.85],
            [0.25, 0.25, 0.3, 0.25, 0.2, 0.3],
            [0.9, 0.85, 0.9, 0.8, 0.9, 0.8],
            [0.7, 0.8, 0.7, 0.7, 0.75, 0.7],
            [0.82, 0.76, 0.82, 0.78, 0.74, 0.82],
            [0.15, 0.2, 0.2, 0.2, 0.25, 0.15],
            [0.88, 0.82, 0.84, 0.86, 0.82, 0.88],
            [0.22, 0.28, 0.22, 0.25, 0.25, 0.22],
        ], dtype=np.float64)
        y = np.array([1, 1, 1, 0, 1, 1, 0, 1, 1, 0, 1, 1, 1, 0, 1, 0], dtype=np.int32)
        with patch.object(StaffingMLTrainer, 'fetch_training_data', return_value=(X, y, len(y))):
            res = StaffingMLTrainer.train_new_version(
                version_label='v_cb_test',
                auto_activate=False,
                actor='test_runner',
                class_weight='balanced',
                calibrate=True,
                algorithm='catboost',
            )
        self.assertEqual(res['status'], 'success')
        self.assertIn(res['algorithm'], ('catboost', 'hist_gradient_boosting'))
        self.assertTrue(res['calibrated'])


class HistoricalSnapshotLeakageTestCase(TestCase):
    """P1: Проверка отсутствия временной утечки в calculate_criteria_with_meta(as_of=...)."""

    def setUp(self):
        import datetime
        from django.contrib.auth import get_user_model
        from projects.models import Project
        from workflows.models import WorkflowInstance, WorkflowTask
        from matching.models import EmployeeProfile, ProjectParticipation
        from matching.staffing_service import StaffingService

        self.StaffingService = StaffingService
        User = get_user_model()
        self.user = User.objects.create_user(username='leak_test_dev', password='pw', role='DEVELOPER')
        self.profile, _ = EmployeeProfile.objects.get_or_create(
            user=self.user,
            defaults={'position': 'Backend Developer', 'domain': 'FinTech'},
        )
        self.profile.domain = 'FinTech'
        self.profile.save()
        self.project = Project.objects.create(name='Leakage Test Project', domain='FinTech', status='ACTIVE')
        self.wf = WorkflowInstance.objects.create(name='Main WF', project=self.project)
        self.tz = datetime.timezone.utc

        # Задача ДО as_of (2025-01-10 -> завершена в срок 2025-01-15)
        self.past_task = WorkflowTask.objects.create(
            workflow=self.wf,
            name='Past on-time task',
            task_type='DEVELOPMENT',
            status='DONE',
            assigned_to=self.user,
            started_at=datetime.datetime(2025, 1, 10, 9, 0, tzinfo=self.tz),
            due_date=datetime.datetime(2025, 1, 20, 18, 0, tzinfo=self.tz),
            completed_at=datetime.datetime(2025, 1, 15, 18, 0, tzinfo=self.tz),
        )
        # Целевая задача (as_of = 2025-03-01) — специально завершена с опозданием!
        self.target_task = WorkflowTask.objects.create(
            workflow=self.wf,
            name='Target late task',
            task_type='DEVELOPMENT',
            status='DONE',
            assigned_to=self.user,
            started_at=datetime.datetime(2025, 3, 1, 9, 0, tzinfo=self.tz),
            due_date=datetime.datetime(2025, 3, 5, 18, 0, tzinfo=self.tz),
            completed_at=datetime.datetime(2025, 3, 12, 18, 0, tzinfo=self.tz),
        )
        self.ProjectParticipation = ProjectParticipation
        self.WorkflowTask = WorkflowTask
        self.as_of = self.target_task.started_at

    def test_future_history_does_not_change_snapshot(self):
        import datetime

        crit_before, _ = self.StaffingService.calculate_criteria_with_meta(
            self.profile, self.target_task, as_of=self.as_of, exclude_task_id=self.target_task.id,
        )
        # Добавляем будущую просроченную задачу ПОСЛЕ as_of и будущую оценку проекта
        self.WorkflowTask.objects.create(
            workflow=self.wf,
            name='Future late task',
            task_type='DEVELOPMENT',
            status='DONE',
            assigned_to=self.user,
            started_at=datetime.datetime(2025, 5, 1, 9, 0, tzinfo=self.tz),
            due_date=datetime.datetime(2025, 5, 5, 18, 0, tzinfo=self.tz),
            completed_at=datetime.datetime(2025, 5, 15, 18, 0, tzinfo=self.tz),
        )
        self.ProjectParticipation.objects.create(
            employee=self.profile,
            project=self.project,
            role='Dev',
            performance_score=0.2,
            rated_at=datetime.datetime(2025, 6, 1, 12, 0, tzinfo=self.tz),
        )
        crit_after, _ = self.StaffingService.calculate_criteria_with_meta(
            self.profile, self.target_task, as_of=self.as_of, exclude_task_id=self.target_task.id,
        )
        self.assertEqual(crit_before, crit_after)

    def test_target_task_outcome_does_not_leak_into_d(self):
        import datetime

        # Сначала целевая задача опоздала (completed_at > due_date) -> D должна опираться только на past_task (1/1 = 1.0)
        crit_late, meta_late = self.StaffingService.calculate_criteria_with_meta(
            self.profile, self.target_task, as_of=self.as_of, exclude_task_id=self.target_task.id,
        )
        self.assertEqual(crit_late['D'], 1.0)
        self.assertEqual(meta_late['deadline']['completed_with_dates'], 1)

        # Меняем исход целевой задачи на completed_at <= due_date (раньше дедлайна)
        self.target_task.completed_at = datetime.datetime(2025, 3, 2, 12, 0, tzinfo=self.tz)
        self.target_task.save(update_fields=['completed_at'])
        crit_ontime, meta_ontime = self.StaffingService.calculate_criteria_with_meta(
            self.profile, self.target_task, as_of=self.as_of, exclude_task_id=self.target_task.id,
        )
        self.assertEqual(crit_late, crit_ontime)
        self.assertEqual(meta_late['deadline']['completed_with_dates'], meta_ontime['deadline']['completed_with_dates'])

    def test_past_tasks_included_and_reproducible(self):
        crit1, meta1 = self.StaffingService.calculate_criteria_with_meta(
            self.profile, self.target_task, as_of=self.as_of, exclude_task_id=self.target_task.id,
        )
        crit2, _ = self.StaffingService.calculate_criteria_with_meta(
            self.profile, self.target_task, as_of=self.as_of, exclude_task_id=self.target_task.id,
        )
        self.assertEqual(crit1, crit2)
        self.assertTrue(meta1['project']['in_project'])
        self.assertEqual(meta1['task_type']['similar_done'], 1)
        self.assertEqual(meta1['deadline']['completed_with_dates'], 1)
        # Если сдвинуть as_of ДО past_task — прошлые задачи не учитываются и ставится prior D=0.60
        import datetime
        early_as_of = datetime.datetime(2024, 12, 1, 9, 0, tzinfo=self.tz)
        crit_early, meta_early = self.StaffingService.calculate_criteria_with_meta(
            self.profile, self.target_task, as_of=early_as_of, exclude_task_id=self.target_task.id,
        )
        self.assertEqual(crit_early['D'], 0.6)
        self.assertTrue(meta_early['deadline']['is_prior'])
        self.assertEqual(meta_early['task_type']['similar_done'], 0)
        self.assertFalse(meta_early['project']['in_project'])

    def test_skill_history_and_recency_decay(self):
        import datetime
        from matching.models import Skill, EmployeeSkill, EmployeeSkillHistory

        skill = Skill.objects.create(name='FastAPI', category='Backend')
        es = EmployeeSkill.objects.create(
            employee=self.profile,
            skill=skill,
            level=2,
            assessment_source='manager',
            last_used_at=datetime.date(2025, 2, 1),
        )
        # Сдвигаем дату записи истории на 2025-02-01 (до as_of = 2025-03-01)
        EmployeeSkillHistory.objects.filter(employee=self.profile, skill=skill).update(
            recorded_at=datetime.datetime(2025, 2, 1, 10, 0, tzinfo=self.tz)
        )
        # Повышаем текущий уровень до 5 ПОСЛЕ as_of
        es.level = 5
        es.save()
        EmployeeSkillHistory.objects.filter(employee=self.profile, skill=skill, level=5).update(
            recorded_at=datetime.datetime(2025, 4, 1, 10, 0, tzinfo=self.tz)
        )

        req = [{'skill_id': skill.id, 'name': 'FastAPI', 'min_level': 2, 'preferred_level': 4}]
        crit, meta = self.StaffingService.calculate_criteria_with_meta(
            self.profile, self.target_task, required_skills=req, as_of=self.as_of, exclude_task_id=self.target_task.id,
        )
        # Должен взяться исторический уровень 2 (а не текущий 5)
        self.assertIn('FastAPI (2)', meta['competence']['matched'])
        self.assertLess(crit['K'], 0.8)
        self.assertNotIn('История уровней навыков на as_of не хранится (использован текущий профиль)', meta['data_gaps'])


class TaskAnalysisAndRagTestCase(TestCase):
    """Проверка JSON Schema, skill_sources в analyse_task и graceful fallback для RAG."""

    def test_analyse_task_retry_and_skill_sources(self):
        import json
        from matching import ai
        from matching.models import Skill

        Skill.objects.get_or_create(name='FastAPI', defaults={'category': 'Backend'})
        Skill.objects.get_or_create(name='PostgreSQL', defaults={'category': 'Database'})

        fake_task = type('FakeTask', (), {
            'name': 'API на FastAPI',
            'description': 'Разработать API с хранением в PostgreSQL',
            'workflow_id': None,
            'workflow': None,
            'linked_wbs_task': None,
        })()

        bad_json = '{"summary": "broken"'
        good_json = json.dumps({
            'skills': ['FastAPI', 'PostgreSQL'],
            'task_type': 'backend',
            'complexity': 'medium',
            'summary': 'Нужен FastAPI и PostgreSQL',
        })
        with patch.object(ai, '_post', side_effect=[
            {'message': {'content': bad_json}},
            {'message': {'content': good_json}},
        ]) as mock_post:
            res = ai.analyse_task(fake_task)
            self.assertEqual(mock_post.call_count, 2)
            self.assertEqual(res['prompt_version'], ai.TASK_ANALYSIS_PROMPT_VERSION)
            self.assertEqual(res['skills'], ['FastAPI', 'PostgreSQL'])
            self.assertIn('skill_sources', res)
            self.assertEqual(res['skill_sources'].get('FastAPI'), ['task.name'])
            self.assertEqual(res['skill_sources'].get('PostgreSQL'), ['task.description'])

    def test_fetch_related_docs_graceful_fallback(self):
        from matching.staffing_service import StaffingService

        fake_task = type('FakeTask', (), {
            'name': 'Backend API',
            'description': 'REST endpoints',
            'workflow': type('WF', (), {'project': type('Proj', (), {'id': 1, 'owner': object()})()})(),
        })()

        with patch('assistant.services.search_materials', side_effect=RuntimeError('ollama down')):
            docs = StaffingService._fetch_related_docs(fake_task)
            self.assertEqual(docs, [])

        fake_mat = type('Mat', (), {'id': 7, 'title': 'API Guide', 'project_id': 1, 'file': None, 'text_instruction': 'REST'})()
        other_proj_mat = type('Mat', (), {'id': 8, 'title': 'Other Secret', 'project_id': 999, 'file': None, 'text_instruction': 'Secret'})()
        with patch('assistant.services.search_materials', return_value=[(other_proj_mat, 'Secret'), (fake_mat, 'Руководство по REST')]):
            docs = StaffingService._fetch_related_docs(fake_task)
            self.assertEqual(len(docs), 1)
            self.assertEqual(docs[0]['id'], 7)
            self.assertEqual(docs[0]['title'], 'API Guide')


class ExtendedThesisFeaturesTestCase(StaffingMLBaseTestCase):
    """Проверка WorkloadEntryHistory, EmployeeTaskContribution, ProjectModule, квантилей и vector_store."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        with connection.cursor() as cur:
            cur.execute("SET search_path TO public, ai_staffing;")

    def test_workload_history_as_of_and_excused_delay(self):
        import datetime
        from django.contrib.auth import get_user_model
        from django.utils import timezone
        from projects.models import Project
        from workflows.models import WorkflowInstance, WorkflowTask
        from matching.models import (
            EmployeeProfile, EmployeeTaskContribution, ProjectModule,
            WorkloadEntry, WorkloadEntryHistory,
        )
        from matching.staffing_service import StaffingService

        User = get_user_model()
        user = User.objects.create_user(username='ext_thesis_user', password='x', first_name='Test', last_name='User')
        profile, _ = EmployeeProfile.objects.get_or_create(user=user, defaults={'position': 'Backend Dev', 'domain': 'FinTech'})
        project = Project.objects.create(name='Ext Proj', domain='FinTech')
        workflow = WorkflowInstance.objects.create(name='Ext WF', project=project)

        tz = timezone.get_current_timezone()
        as_of = datetime.datetime(2025, 6, 1, 9, 0, tzinfo=tz)

        we = WorkloadEntry.objects.create(
            employee=profile,
            project=project,
            start_date=datetime.date(2025, 5, 25),
            end_date=datetime.date(2025, 6, 10),
            load_percent=20,
        )
        WorkloadEntryHistory.objects.filter(workload_entry=we).update(
            recorded_at=datetime.datetime(2025, 5, 20, 10, 0, tzinfo=tz)
        )
        # Меняем загрузку ПОСЛЕ as_of на 90%
        we.load_percent = 90
        we.save()
        WorkloadEntryHistory.objects.filter(workload_entry=we, load_percent=90).update(
            recorded_at=datetime.datetime(2025, 6, 5, 10, 0, tzinfo=tz)
        )

        # Просроченная задача с external_blocker=True не должна портить D
        late_task = WorkflowTask.objects.create(
            workflow=workflow,
            name='Blocked Task',
            assigned_to=user,
            status='DONE',
            due_date=datetime.datetime(2025, 5, 10, 12, 0, tzinfo=tz),
            completed_at=datetime.datetime(2025, 5, 15, 12, 0, tzinfo=tz),
        )
        EmployeeTaskContribution.objects.create(
            task=late_task,
            employee=profile,
            contribution_share=0.5,
            external_blocker=True,
        )
        ProjectModule.objects.create(
            project=project,
            name='Core API',
            architecture='Microservices',
            tech_stack=['Python', 'PostgreSQL'],
        )

        target = WorkflowTask.objects.create(
            workflow=workflow,
            name='New Task',
            due_date=datetime.datetime(2025, 6, 10, 12, 0, tzinfo=tz),
        )
        crit, _ = StaffingService.calculate_criteria_with_meta(
            profile, target, as_of=as_of, exclude_task_id=target.id,
        )
        self.assertGreaterEqual(crit['A'], 0.7)
        self.assertEqual(crit['D'], 0.6)  # единственная просрочка исключена из-за external_blocker

    def test_predict_effort_quantiles_and_vector_cache(self):
        from matching.staffing_service import StaffingService
        from matching.vector_store import get_or_create_embeddings

        eff = StaffingService.predict_effort(
            {"K": 0.9, "P": 0.8, "T": 0.8, "Q": 0.8, "A": 0.7, "D": 0.8},
            planned_hours=20.0,
        )
        self.assertIn("effort_p10_hours", eff)
        self.assertIn("effort_p50_hours", eff)
        self.assertIn("effort_p90_hours", eff)
        self.assertLessEqual(eff["effort_p10_hours"], eff["effort_p50_hours"])
        self.assertLessEqual(eff["effort_p50_hours"], eff["effort_p90_hours"])

        fake_vec = [0.1] * 1024
        with patch('matching.ai.embedding_batch', return_value=[fake_vec]) as mock_emb:
            v1 = get_or_create_embeddings([('test_doc', 'doc-1', 'Django REST API guide')], model_name='test-embed')
            self.assertEqual(mock_emb.call_count, 1)
            self.assertIn('doc-1', v1)
            v2 = get_or_create_embeddings([('test_doc', 'doc-1', 'Django REST API guide')], model_name='test-embed')
            self.assertEqual(mock_emb.call_count, 1)  # второй вызов из PostgreSQL-кэша!
            self.assertEqual(len(v2['doc-1']), 1024)


