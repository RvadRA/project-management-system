import math
import json
import logging
from typing import Dict, Any, Tuple, Optional, List

import numpy as np
from sklearn.linear_model import Ridge, LogisticRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, roc_auc_score, brier_score_loss, accuracy_score
from sklearn.model_selection import train_test_split

from django.db import connection
from django.utils import timezone

logger = logging.getLogger('ai')


class StaffingEffortTrainer:
    """
    Модуль машинного обучения для прогнозирования:
    1. Ожидаемых трудозатрат (Ridge Regressor) -> staffing_effort_model
    2. Вероятности сдачи задачи в срок (LogisticRegression) -> staffing_deadline_model
    """

    EFFORT_CRITERIA_CODES = ["K", "P", "T", "Q", "A", "D", "log_planned"]
    DEADLINE_CRITERIA_CODES = ["K", "P", "T", "Q", "A", "D"]

    @classmethod
    def default_schema_version(cls) -> Optional[str]:
        """Возвращает 'v2.0-asof', если в БД есть чистые исторические снимки, иначе None."""
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT 1 FROM ai_staffing.task_assignment_snapshots WHERE feature_schema_version = 'v2.0-asof' LIMIT 1;"
                )
                return 'v2.0-asof' if cursor.fetchone() else None
        except Exception:
            return None

    @classmethod
    def fetch_training_data(cls, feature_schema_version: Optional[str] = None) -> Dict[str, Any]:
        """
        Извлекает обучающую выборку из связки task_assignment_snapshots,
        task_executions и task_outcomes в хронологическом порядке (time_holdout).
        """
        schema_ver = feature_schema_version if feature_schema_version is not None else cls.default_schema_version()
        where_extra = " AND tas.feature_schema_version = %s" if schema_ver else ""
        params = [schema_ver] if schema_ver else []
        with connection.cursor() as cursor:
            cursor.execute(f"""
                SELECT DISTINCT ON (tex.execution_id)
                    tas.criterion_k, tas.criterion_p, tas.criterion_t,
                    tas.criterion_q, tas.criterion_a, tas.criterion_d,
                    tex.planned_effort_hours, tex.actual_effort_hours,
                    tout.on_time, tout.delay_hours, tout.effort_deviation_pct,
                    COALESCE(tex.completed_at, tout.assessed_at, tas.captured_at) AS event_at,
                    tout.assessed_at
                FROM ai_staffing.task_assignment_snapshots tas
                JOIN ai_staffing.task_assignments ta ON ta.assignment_id = tas.assignment_id
                JOIN ai_staffing.task_executions tex ON (
                     (tex.assignment_id IS NOT NULL AND tex.assignment_id = ta.assignment_id)
                  OR (tex.task_id = ta.task_id AND tex.employee_id = ta.employee_id))
                JOIN ai_staffing.task_outcomes tout ON tout.execution_id = tex.execution_id
                WHERE tas.criterion_k IS NOT NULL
                  AND tas.captured_at <= COALESCE(tex.completed_at, tout.assessed_at)
                  AND tex.actual_effort_hours IS NOT NULL
                  AND tex.planned_effort_hours > 0{where_extra}
                ORDER BY tex.execution_id, tas.captured_at DESC, tout.assessed_at DESC;
            """, params)
            rows = cursor.fetchall()

        if rows:
            rows = sorted(rows, key=lambda r: (r[11] or timezone.now()))

        if not rows:
            return {
                "sample_size": 0,
                "X_effort": np.empty((0, 7)),
                "y_effort": np.empty((0,)),
                "planned_hours": np.empty((0,)),
                "actual_hours": np.empty((0,)),
                "X_deadline": np.empty((0, 6)),
                "y_deadline": np.empty((0,)),
                "latest_outcome_at": None,
            }

        X_effort_list = []
        y_effort_list = []
        planned_list = []
        actual_list = []
        X_deadline_list = []
        y_deadline_list = []

        for r in rows:
            k, p, t, q, a, d = float(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])
            planned = float(r[6])
            actual = float(r[7])
            on_time = 1 if (r[8] is True) else 0

            log_planned = math.log(max(planned, 0.1))
            log_ratio = math.log(max(actual, 0.1) / max(planned, 0.1))

            X_effort_list.append([k, p, t, q, a, d, log_planned])
            y_effort_list.append(log_ratio)
            planned_list.append(planned)
            actual_list.append(actual)

            X_deadline_list.append([k, p, t, q, a, d])
            y_deadline_list.append(on_time)

        return {
            "sample_size": len(rows),
            "X_effort": np.array(X_effort_list, dtype=np.float64),
            "y_effort": np.array(y_effort_list, dtype=np.float64),
            "planned_hours": np.array(planned_list, dtype=np.float64),
            "actual_hours": np.array(actual_list, dtype=np.float64),
            "X_deadline": np.array(X_deadline_list, dtype=np.float64),
            "y_deadline": np.array(y_deadline_list, dtype=np.int32),
            "latest_outcome_at": max((r[12] for r in rows if r[12] is not None), default=None),
        }

    @classmethod
    def _existing_model_if_no_new_outcomes(cls, model_name: str, latest_outcome_at) -> Optional[str]:
        if latest_outcome_at is None:
            return None
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT mv.version_label, mtr.training_finished_at
                FROM ai_staffing.model_versions mv
                JOIN ai_staffing.model_training_runs mtr ON mtr.training_run_id = mv.training_run_id
                WHERE mv.model_name = %s
                ORDER BY mtr.training_finished_at DESC, mv.created_at DESC
                LIMIT 1;
            """, [model_name])
            row = cursor.fetchone()
        if row and row[1] and latest_outcome_at <= row[1]:
            return row[0]
        return None

    @classmethod
    def train_effort_model(
        cls,
        auto_activate: bool = True,
        actor: str = "ml_system"
    ) -> Dict[str, Any]:
        """
        Обучение регрессионной модели трудозатрат (Ridge).
        Целевая переменная: y = log(actual / planned).
        Признаки: [K, P, T, Q, A, D, log(planned)].
        """
        started_at = timezone.now()
        data = cls.fetch_training_data()
        sample_size = data["sample_size"]

        if sample_size < 10:
            raise ValueError(f"Недостаточно данных для обучения модели трудозатрат (найдено {sample_size}, требуется минимум 10).")
        existing_version = cls._existing_model_if_no_new_outcomes(
            "staffing_effort_model", data.get("latest_outcome_at")
        )
        if existing_version:
            return {
                "status": "skipped",
                "reason": "no_new_outcomes",
                "message": "С момента предыдущего обучения не добавлялись новые исходы.",
                "version_label": existing_version,
                "model_name": "staffing_effort_model",
                "sample_size": sample_size,
            }

        X = data["X_effort"]
        y = data["y_effort"]
        planned = data["planned_hours"]
        actual = data["actual_hours"]

        split_idx = max(1, min(sample_size - 1, int(sample_size * 0.75)))
        X_train, X_test = X[:split_idx], X[split_idx:]
        y_train, y_test = y[:split_idx], y[split_idx:]
        p_train, p_test = planned[:split_idx], planned[split_idx:]
        a_train, a_test = actual[:split_idx], actual[split_idx:]

        model = Ridge(alpha=1.0)
        model.fit(X_train, y_train)

        # Предсказание на тесте
        y_pred = model.predict(X_test)
        actual_pred = p_test * np.exp(y_pred)
        actual_baseline = p_test * 1.0  # Базовый прогноз: факт = план

        mae = float(mean_absolute_error(a_test, actual_pred))
        rmse = float(np.sqrt(mean_squared_error(a_test, actual_pred)))
        baseline_mae = float(mean_absolute_error(a_test, actual_baseline))
        mae_diff = baseline_mae - mae  # положительное = улучшение относительно плана

        # Evaluation Gate: модель не должна существенно уступать baseline (допускается погрешность 0.5 ч)
        gate_passed = bool(mae_diff >= -0.5)

        intercept = float(model.intercept_)
        raw_coeffs = {code: float(model.coef_[i]) for i, code in enumerate(cls.EFFORT_CRITERIA_CODES)}
        train_residuals = y_train - model.predict(X_train)
        quantile_residuals = {
            "q10": float(np.quantile(train_residuals, 0.10)),
            "q50": float(np.quantile(train_residuals, 0.50)),
            "q90": float(np.quantile(train_residuals, 0.90)),
        }

        finished_at = timezone.now()
        with connection.cursor() as cursor:
            # 1. model_training_runs с реальным временем обучения
            cursor.execute("""
                INSERT INTO ai_staffing.model_training_runs (
                    run_status, model_type, algorithm, training_started_at, training_finished_at,
                    training_sample_size, validation_sample_size, feature_list, hyperparameters, created_by
                ) VALUES (
                    'completed', 'statistical', 'ridge', %s, %s,
                    %s, %s, %s::jsonb, %s::jsonb, %s
                ) RETURNING training_run_id;
            """, [
                started_at, finished_at,
                len(y_train), len(y_test),
                json.dumps(cls.EFFORT_CRITERIA_CODES),
                json.dumps({"alpha": 1.0}),
                actor
            ])
            run_id = str(cursor.fetchone()[0])

            # 2. Номер версии
            cursor.execute("SELECT COUNT(*) FROM ai_staffing.model_versions WHERE model_name = 'staffing_effort_model';")
            v_count = cursor.fetchone()[0] + 1
            version_label = f"v{v_count}.0-effort"

            # 3. model_versions
            initial_status = 'approved' if gate_passed else 'under_review'
            cursor.execute("""
                INSERT INTO ai_staffing.model_versions (
                    training_run_id, version_label, model_name, model_type, algorithm,
                    model_status, trained_at, sample_size, feature_schema,
                    hyperparameters, created_by, notes
                ) VALUES (
                    %s, %s, 'staffing_effort_model', 'statistical', 'ridge',
                    %s, now(), %s, %s::jsonb, %s::jsonb, %s, %s
                ) RETURNING model_version_id;
            """, [
                run_id, version_label, initial_status, sample_size,
                json.dumps({"criteria": cls.EFFORT_CRITERIA_CODES}),
                json.dumps({
                    "alpha": 1.0,
                    "coefficients": raw_coeffs,
                    "intercept": intercept,
                    "baseline_mae": baseline_mae,
                    "quantile_residuals": quantile_residuals,
                }),
                actor,
                f"Модель прогноза трудозатрат на базе {sample_size} завершенных задач. Gate: {'Passed' if gate_passed else 'Blocked'}"
            ])
            model_version_id = str(cursor.fetchone()[0])

            # 4. Коэффициенты
            for code in cls.EFFORT_CRITERIA_CODES:
                cursor.execute("""
                    INSERT INTO ai_staffing.model_coefficients (
                        model_version_id, criterion_code, coefficient_value, is_intercept
                    ) VALUES (%s, %s, %s, FALSE)
                    ON CONFLICT (model_version_id, criterion_code) DO NOTHING;
                """, [model_version_id, code, raw_coeffs[code]])

            cursor.execute("""
                INSERT INTO ai_staffing.model_coefficients (
                    model_version_id, criterion_code, coefficient_value, is_intercept
                ) VALUES (%s, 'intercept', %s, TRUE)
                ON CONFLICT (model_version_id, criterion_code) DO NOTHING;
            """, [model_version_id, intercept])

            # 5. Метрики (на независимом temporal test)
            lo_test = p_test * np.exp(y_pred + quantile_residuals["q10"])
            hi_test = p_test * np.exp(y_pred + quantile_residuals["q90"])
            p10_p90_coverage = float(np.mean((a_test >= lo_test) & (a_test <= hi_test))) if len(a_test) > 0 else 0.0
            metrics_to_store = [
                ("mae", mae),
                ("rmse", rmse),
                ("baseline_mae", baseline_mae),
                ("mae_diff", mae_diff),
                ("p10_p90_coverage", p10_p90_coverage),
            ]
            for mname, mval in metrics_to_store:
                cursor.execute("""
                    INSERT INTO ai_staffing.model_metrics (
                        model_version_id, metric_name, metric_value, dataset_type
                    ) VALUES (%s, %s, %s, 'time_holdout');
                """, [model_version_id, mname, mval])

            # 6. Активация при auto_activate и gate_passed
            if auto_activate and gate_passed:
                cursor.execute("""
                    SELECT ai_staffing.set_model_status(%s, 'active', %s, 'Активация обученной модели прогноза трудозатрат');
                """, [model_version_id, actor])

        return {
            "status": "success",
            "model_version_id": model_version_id,
            "version_label": version_label,
            "model_name": "staffing_effort_model",
            "sample_size": sample_size,
            "gate_passed": gate_passed,
            "metrics": {
                "mae": round(mae, 2),
                "rmse": round(rmse, 2),
                "baseline_mae": round(baseline_mae, 2),
                "mae_diff": round(mae_diff, 2),
            },
            "coefficients": {k: round(v, 4) for k, v in raw_coeffs.items()},
            "intercept": round(intercept, 4),
            "is_active": bool(auto_activate and gate_passed),
        }

    @classmethod
    def train_deadline_model(
        cls,
        auto_activate: bool = True,
        actor: str = "ml_system"
    ) -> Dict[str, Any]:
        """
        Обучение классификационной модели сдачи задачи в срок (LogisticRegression).
        Целевая переменная: on_time (0 или 1).
        Признаки: [K, P, T, Q, A, D].
        """
        started_at = timezone.now()
        data = cls.fetch_training_data()
        sample_size = data["sample_size"]

        if sample_size < 10:
            raise ValueError(f"Недостаточно данных для обучения модели сроков (найдено {sample_size}, требуется минимум 10).")
        existing_version = cls._existing_model_if_no_new_outcomes(
            "staffing_deadline_model", data.get("latest_outcome_at")
        )
        if existing_version:
            return {
                "status": "skipped",
                "reason": "no_new_outcomes",
                "message": "С момента предыдущего обучения не добавлялись новые исходы.",
                "version_label": existing_version,
                "model_name": "staffing_deadline_model",
                "sample_size": sample_size,
            }

        X = data["X_deadline"]
        y = data["y_deadline"]

        unique_classes, class_counts = np.unique(y, return_counts=True)
        if len(unique_classes) < 2:
            raise ValueError("Выборка содержит только один класс сроков. Требуются как своевременные, так и задержанные задачи.")

        split_idx = max(1, min(sample_size - 1, int(sample_size * 0.75)))
        X_train, X_test = X[:split_idx], X[split_idx:]
        y_train, y_test = y[:split_idx], y[split_idx:]
        if len(np.unique(y_train)) < 2 or len(np.unique(y_test)) < 2:
            can_stratify = len(y) >= 20 and int(np.min(class_counts)) >= 2
            X_train, X_test, y_train, y_test = train_test_split(
                X, y, test_size=0.25, random_state=42, stratify=y if can_stratify else None
            )

        model = LogisticRegression(C=1.0, solver='lbfgs', max_iter=500)
        model.fit(X_train, y_train)

        y_prob = model.predict_proba(X_test)[:, 1]
        y_pred = model.predict(X_test)

        auc = float(roc_auc_score(y_test, y_prob)) if len(np.unique(y_test)) > 1 else None
        brier = float(brier_score_loss(y_test, y_prob))
        acc = float(accuracy_score(y_test, y_pred))

        gate_passed = bool(auc is not None and auc >= 0.55)
        intercept = float(model.intercept_[0])
        raw_coeffs = {code: float(model.coef_[0][i]) for i, code in enumerate(cls.DEADLINE_CRITERIA_CODES)}
        finished_at = timezone.now()

        with connection.cursor() as cursor:
            # 1. model_training_runs с реальным временем обучения
            cursor.execute("""
                INSERT INTO ai_staffing.model_training_runs (
                    run_status, model_type, algorithm, training_started_at, training_finished_at,
                    training_sample_size, validation_sample_size, feature_list, hyperparameters, created_by
                ) VALUES (
                    'completed', 'statistical', 'logistic_regression', %s, %s,
                    %s, %s, %s::jsonb, %s::jsonb, %s
                ) RETURNING training_run_id;
            """, [
                started_at, finished_at,
                len(y_train), len(y_test),
                json.dumps(cls.DEADLINE_CRITERIA_CODES),
                json.dumps({"penalty": "l2", "C": 1.0}),
                actor
            ])
            run_id = str(cursor.fetchone()[0])

            # 2. Номер версии
            cursor.execute("SELECT COUNT(*) FROM ai_staffing.model_versions WHERE model_name = 'staffing_deadline_model';")
            v_count = cursor.fetchone()[0] + 1
            version_label = f"v{v_count}.0-deadline"

            # 3. model_versions
            initial_status = 'approved' if gate_passed else 'under_review'
            cursor.execute("""
                INSERT INTO ai_staffing.model_versions (
                    training_run_id, version_label, model_name, model_type, algorithm,
                    model_status, trained_at, sample_size, feature_schema,
                    hyperparameters, created_by, notes
                ) VALUES (
                    %s, %s, 'staffing_deadline_model', 'statistical', 'logistic_regression',
                    %s, now(), %s, %s::jsonb, %s::jsonb, %s, %s
                ) RETURNING model_version_id;
            """, [
                run_id, version_label, initial_status, sample_size,
                json.dumps({"criteria": cls.DEADLINE_CRITERIA_CODES}),
                json.dumps({
                    "penalty": "l2", "C": 1.0,
                    "coefficients": raw_coeffs,
                    "intercept": intercept
                }),
                actor,
                f"Модель прогноза соблюдения сроков на базе {sample_size} задач. Gate: {'Passed' if gate_passed else 'Blocked'}"
            ])
            model_version_id = str(cursor.fetchone()[0])

            # 4. Коэффициенты
            for code in cls.DEADLINE_CRITERIA_CODES:
                cursor.execute("""
                    INSERT INTO ai_staffing.model_coefficients (
                        model_version_id, criterion_code, coefficient_value, is_intercept
                    ) VALUES (%s, %s, %s, FALSE)
                    ON CONFLICT (model_version_id, criterion_code) DO NOTHING;
                """, [model_version_id, code, raw_coeffs[code]])

            cursor.execute("""
                INSERT INTO ai_staffing.model_coefficients (
                    model_version_id, criterion_code, coefficient_value, is_intercept
                ) VALUES (%s, 'intercept', %s, TRUE)
                ON CONFLICT (model_version_id, criterion_code) DO NOTHING;
            """, [model_version_id, intercept])

            # 5. Метрики (только реально вычисленные значения)
            metrics_to_store = [
                ("brier_score", brier),
                ("accuracy", acc),
            ]
            if auc is not None:
                metrics_to_store.append(("roc_auc", auc))
            for mname, mval in metrics_to_store:
                cursor.execute("""
                    INSERT INTO ai_staffing.model_metrics (
                        model_version_id, metric_name, metric_value, dataset_type
                    ) VALUES (%s, %s, %s, 'test');
                """, [model_version_id, mname, mval])

            # 6. Активация
            if auto_activate and gate_passed:
                cursor.execute("""
                    SELECT ai_staffing.set_model_status(%s, 'active', %s, 'Активация модели прогноза сроков');
                """, [model_version_id, actor])

        return {
            "status": "success",
            "model_version_id": model_version_id,
            "version_label": version_label,
            "model_name": "staffing_deadline_model",
            "sample_size": sample_size,
            "gate_passed": gate_passed,
            "metrics": {
                "roc_auc": round(auc, 4) if auc is not None else None,
                "brier_score": round(brier, 4),
                "accuracy": round(acc, 4),
            },
            "coefficients": {k: round(v, 4) for k, v in raw_coeffs.items()},
            "intercept": round(intercept, 4),
            "is_active": bool(auto_activate and gate_passed),
        }

    @classmethod
    def train_new_version(
        cls,
        scope: str = "both",
        auto_activate: bool = True,
        actor: str = "ml_system"
    ) -> Dict[str, Any]:
        """
        Запуск обучения в зависимости от параметра scope ('effort', 'deadline', 'both').
        """
        results: Dict[str, Any] = {"scope": scope}
        if scope in ("effort", "both"):
            try:
                results["effort"] = cls.train_effort_model(auto_activate=auto_activate, actor=actor)
            except Exception as e:
                logger.error("Effort model training failed: %s", e)
                results["effort"] = {"status": "error", "error": str(e)}

        if scope in ("deadline", "both"):
            try:
                results["deadline"] = cls.train_deadline_model(auto_activate=auto_activate, actor=actor)
            except Exception as e:
                logger.error("Deadline model training failed: %s", e)
                results["deadline"] = {"status": "error", "error": str(e)}

        return results
