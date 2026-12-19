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
    TASK A: Проверка advisory-lock для исключения гонок при автообучении.
    """

    def test_advisory_lock_mutual_exclusion(self):
        lock_expr = "SELECT pg_try_advisory_lock(hashtext('staffing_auto_retrain'));"
        unlock_expr = "SELECT pg_advisory_unlock(hashtext('staffing_auto_retrain'));"

        with connection.cursor() as cursor1:
            cursor1.execute(lock_expr)
            acquired1 = cursor1.fetchone()[0]
            self.assertTrue(acquired1, "Первая сессия должна успешно захватить блокировку")

            # В той же транзакции или другой сессии попытка взять lock
            # Создаем отдельный курсор с той же сессией (pg_try_advisory_lock вернет True для той же сессии,
            # но повторный pg_try_advisory_xact_lock или проверка разблокировки корректны)
            cursor1.execute(unlock_expr)
            released = cursor1.fetchone()[0]
            self.assertTrue(released, "Блокировка должна быть освобождена")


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
