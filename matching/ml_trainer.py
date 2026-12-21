import json
import uuid
import datetime
from typing import Dict, Any, Tuple, Optional, List

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score, brier_score_loss, accuracy_score, precision_score, recall_score, f1_score
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split

from django.db import connection
from django.utils import timezone


def compute_vif(X: np.ndarray, feature_names: List[str]) -> Dict[str, Optional[float]]:
    """Расчёт коэффициента инфляции дисперсии (VIF) для проверки мультиколлинеарности."""
    result: Dict[str, Optional[float]] = {}
    if X.shape[0] <= X.shape[1] + 1:
        return {name: None for name in feature_names}
    for idx, name in enumerate(feature_names):
        y_col = X[:, idx]
        std_y = float(np.std(y_col))
        if std_y < 1e-8:
            result[name] = None
            continue
        other_cols = np.delete(X, idx, axis=1)
        design = np.column_stack([np.ones(X.shape[0]), other_cols])
        coef, *_ = np.linalg.lstsq(design, y_col, rcond=None)
        pred = design @ coef
        ss_res = float(np.sum((y_col - pred) ** 2))
        ss_tot = float(np.sum((y_col - np.mean(y_col)) ** 2))
        if ss_tot < 1e-12:
            result[name] = None
            continue
        r2 = max(0.0, min(0.9999, 1.0 - ss_res / ss_tot))
        result[name] = round(1.0 / (1.0 - r2), 2)
    return result


def compute_psi(expected: np.ndarray, actual: np.ndarray, bins: int = 5) -> Optional[float]:
    """Population Stability Index (PSI) для оценки дрейфа признака между периодами."""
    if len(expected) < 5 or len(actual) < 5:
        return None
    quantiles = np.linspace(0.0, 1.0, bins + 1)
    edges = np.unique(np.quantile(expected, quantiles))
    if len(edges) < 2:
        return 0.0
    edges[0] = -np.inf
    edges[-1] = np.inf
    exp_counts, _ = np.histogram(expected, bins=edges)
    act_counts, _ = np.histogram(actual, bins=edges)
    eps = 1e-4
    exp_pct = np.clip(exp_counts / max(len(expected), 1), eps, 1.0)
    act_pct = np.clip(act_counts / max(len(actual), 1), eps, 1.0)
    return round(float(np.sum((act_pct - exp_pct) * np.log(act_pct / exp_pct))), 4)


def compute_calibration_ece(y_true: np.ndarray, y_prob: np.ndarray, n_bins: int = 5) -> Optional[float]:
    """Expected Calibration Error (ECE) — расхождение между вероятностью и фактом."""
    if len(y_true) == 0:
        return None
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    for i in range(n_bins):
        low, high = edges[i], edges[i + 1]
        if i == n_bins - 1:
            mask = (y_prob >= low) & (y_prob <= high)
        else:
            mask = (y_prob >= low) & (y_prob < high)
        if np.any(mask):
            weight = float(np.sum(mask)) / len(y_true)
            ece += weight * abs(float(np.mean(y_true[mask])) - float(np.mean(y_prob[mask])))
    return round(float(ece), 4)


class StaffingMLTrainer:
    """
    Модуль машинного обучения и адаптивного перерасчёта весовых коэффициентов
    (Logistic Regression) на основе накопленной истории задач в ai_staffing.
    """

    CRITERIA_CODES = ["K", "P", "T", "Q", "A", "D"]

    @classmethod
    def find_identical_training_version(
        cls,
        X: np.ndarray,
        y: np.ndarray,
        meta_rows: List[Dict[str, Any]],
        algorithm: str,
        class_weight: Optional[str],
        calibrate: bool,
        feature_schema_version: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        """Find an existing version trained on the same examples and configuration."""
        if not meta_rows or len(meta_rows) != len(y):
            return None

        current_examples: Dict[str, Dict[str, Any]] = {}
        for idx, meta in enumerate(meta_rows):
            execution_id = str(meta.get("execution_id") or "")
            if not execution_id:
                return None
            current_examples.setdefault(execution_id, {
                "features": {
                    code: round(float(X[idx, col]), 6)
                    for col, code in enumerate(cls.CRITERIA_CODES)
                },
                "targets": {
                    "target_success": int(y[idx]),
                    "quality_score": meta.get("quality_score"),
                    "on_time": meta.get("on_time"),
                    "effort_deviation_pct": meta.get("effort_deviation_pct"),
                },
            })

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT model_version_id, version_label, hyperparameters, training_run_id
                           , model_status
                FROM ai_staffing.model_versions
                WHERE model_name = 'staffing_recommendation_model'
                  AND model_type = 'statistical'
                  AND algorithm = %s
                  AND training_run_id IS NOT NULL
                ORDER BY created_at DESC;
            """, [algorithm])
            candidates = cursor.fetchall()

            for model_version_id, version_label, hyperparameters, training_run_id, model_status in candidates:
                if isinstance(hyperparameters, str):
                    hyperparameters = json.loads(hyperparameters)
                hyperparameters = hyperparameters or {}
                if (
                    hyperparameters.get("class_weight") != class_weight
                    or bool(hyperparameters.get("calibrated", True)) != calibrate
                    or hyperparameters.get("feature_schema_version") != feature_schema_version
                ):
                    continue

                cursor.execute("""
                    SELECT execution_id, features, targets
                    FROM ai_staffing.model_training_examples
                    WHERE training_run_id = %s;
                """, [training_run_id])
                stored_rows = cursor.fetchall()
                if len(stored_rows) != len(current_examples):
                    continue

                stored_examples: Dict[str, Dict[str, Any]] = {}
                for execution_id, features, targets in stored_rows:
                    if isinstance(features, str):
                        features = json.loads(features)
                    if isinstance(targets, str):
                        targets = json.loads(targets)
                    stored_examples[str(execution_id)] = {
                        "features": features,
                        "targets": targets,
                    }
                if stored_examples == current_examples:
                    cursor.execute("""
                        SELECT metric_name, metric_value
                        FROM ai_staffing.model_metrics
                        WHERE model_version_id = %s AND dataset_type = 'test';
                    """, [model_version_id])
                    metrics = {str(name): float(value) for name, value in cursor.fetchall()}
                    return {
                        "model_version_id": str(model_version_id),
                        "version_label": version_label,
                        "sample_size": len(stored_examples),
                        "model_status": model_status,
                        "metrics": metrics,
                    }
        return None

    @classmethod
    def fetch_training_data_with_meta(
        cls,
        feature_schema_version: Optional[str] = None,
        include_synthetic: bool = False,
        only_valid_quality: bool = True,
    ) -> Tuple[np.ndarray, np.ndarray, int, List[Dict[str, Any]]]:
        """
        Извлекает выборку (X, y) и метаданные строк (ID, временные метки)
        в хронологическом порядке для проверки time_holdout и материализации
        ai_staffing.model_training_examples.
        При передаче feature_schema_version (например, 'v2.0-asof') берёт
        только снимки указанной версии (без смешивания со старыми снимками).
        По умолчанию исключает синтетические исходы и записи с неполным качеством.
        """
        where_clauses = ["tas.criterion_k IS NOT NULL"]
        params: List[Any] = []
        if feature_schema_version:
            where_clauses.append("tas.feature_schema_version = %s")
            params.append(feature_schema_version)
        if only_valid_quality:
            where_clauses.append("tout.data_quality_status = 'valid'")
        if not include_synthetic:
            where_clauses.append("COALESCE(tout.outcome_labels->>'synthetic', 'false') <> 'true'")
            where_clauses.append("COALESCE(tout.assessed_by, '') <> 'synthetic_backfill'")
        where_clauses.append(
            "tout.accepted IS NOT NULL"
        )
        # A missing quality/defect observation is unknown, not a negative label.
        # Treating NULL as class 0 silently poisoned the training target.
        where_clauses.append("tout.critical_defects IS NOT NULL")
        where_clauses.append(
            "(tout.outcome_labels->>'target_success' IS NULL OR tout.outcome_labels->>'target_success' IN ('true', 'false'))"
        )
        where_sql = " AND ".join(where_clauses)
        with connection.cursor() as cursor:
            cursor.execute(f"""
                SELECT DISTINCT ON (tex.execution_id)
                    tas.criterion_k,
                    tas.criterion_p,
                    tas.criterion_t,
                    tas.criterion_q,
                    tas.criterion_a,
                    tas.criterion_d,
                    CASE 
                        WHEN tout.accepted IS TRUE 
                             AND tout.critical_defects = 0 
                             AND (tout.outcome_labels->>'target_success' IS NULL OR tout.outcome_labels->>'target_success' = 'true') 
                        THEN 1 
                        ELSE 0 
                    END AS target,
                    tex.execution_id,
                    ta.assignment_id,
                    ta.employee_id,
                    ta.task_id,
                    tas.captured_at,
                    COALESCE(tex.completed_at, tout.assessed_at, tas.captured_at) AS event_at,
                    tout.quality_score,
                    tout.on_time,
                    tout.effort_deviation_pct,
                    tout.assessed_at
                FROM ai_staffing.task_assignment_snapshots tas
                JOIN ai_staffing.task_assignments ta ON ta.assignment_id = tas.assignment_id
                JOIN ai_staffing.task_executions tex ON (
                    (tex.assignment_id IS NOT NULL AND tex.assignment_id = ta.assignment_id)
                    OR (tex.task_id = ta.task_id AND tex.employee_id = ta.employee_id)
                )
                JOIN ai_staffing.task_outcomes tout ON tout.execution_id = tex.execution_id
                WHERE {where_sql}
                  AND tas.captured_at <= COALESCE(tex.completed_at, tout.assessed_at)
                ORDER BY tex.execution_id, tas.captured_at DESC, tout.assessed_at DESC;
            """, params)
            rows = cursor.fetchall()

        if not rows:
            return np.empty((0, 6)), np.empty((0,)), 0, []

        rows.sort(key=lambda r: (r[12] or timezone.now()))

        X = np.array([[float(r[i]) for i in range(6)] for r in rows], dtype=np.float64)
        y = np.array([int(r[6]) for r in rows], dtype=np.int32)
        meta = [
            {
                "execution_id": str(r[7]),
                "assignment_id": str(r[8]) if r[8] else None,
                "employee_id": str(r[9]),
                "task_id": str(r[10]),
                "feature_timestamp": r[11],
                "event_at": r[12],
                "quality_score": float(r[13]) if r[13] is not None else None,
                "on_time": bool(r[14]) if r[14] is not None else None,
                "effort_deviation_pct": float(r[15]) if r[15] is not None else None,
                "outcome_assessed_at": r[16],
            }
            for r in rows
        ]
        return X, y, len(rows), meta

    @classmethod
    def default_schema_version(cls) -> Optional[str]:
        """Возвращает 'v2.0-asof', если в БД есть чистые исторические снимки, иначе None."""
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT 1 FROM ai_staffing.task_assignment_snapshots "
                    "WHERE feature_schema_version = 'v2.0-asof' LIMIT 1;"
                )
                return "v2.0-asof" if cursor.fetchone() else None
        except Exception:
            return None

    @classmethod
    def training_data_diagnostics(cls, feature_schema_version: Optional[str] = None) -> Dict[str, Any]:
        """Explain how snapshots and outcomes flow into the eligible ML sample."""
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    COUNT(DISTINCT tas.snapshot_id) AS snapshots,
                    COUNT(DISTINCT tas.snapshot_id) FILTER (WHERE ta.assignment_id IS NOT NULL) AS assigned,
                    COUNT(DISTINCT tas.snapshot_id) FILTER (WHERE tex.execution_id IS NOT NULL) AS executed,
                    COUNT(DISTINCT tas.snapshot_id) FILTER (WHERE tout.outcome_id IS NOT NULL) AS has_outcome,
                    COUNT(DISTINCT tas.snapshot_id) FILTER (WHERE tout.data_quality_status = 'valid') AS valid_quality,
                    COUNT(DISTINCT tas.snapshot_id) FILTER (
                        WHERE COALESCE(tout.outcome_labels->>'synthetic', 'false') <> 'true'
                          AND COALESCE(tout.assessed_by, '') <> 'synthetic_backfill'
                    ) AS non_synthetic,
                    COUNT(DISTINCT tex.execution_id) FILTER (
                        WHERE tout.accepted IS NOT NULL AND tout.critical_defects IS NOT NULL
                          AND tas.captured_at <= COALESCE(tex.completed_at, tout.assessed_at)
                          AND tas.criterion_k IS NOT NULL
                          AND (%s::text IS NULL OR tas.feature_schema_version = %s::text)
                          AND tout.data_quality_status = 'valid'
                          AND COALESCE(tout.outcome_labels->>'synthetic', 'false') <> 'true'
                          AND COALESCE(tout.assessed_by, '') <> 'synthetic_backfill'
                          AND (tout.outcome_labels->>'target_success' IS NULL
                               OR tout.outcome_labels->>'target_success' IN ('true', 'false'))
                    ) AS eligible
                    , COUNT(DISTINCT tex.execution_id) FILTER (
                        WHERE tout.accepted IS NOT NULL AND tout.critical_defects IS NOT NULL
                          AND tas.captured_at <= COALESCE(tex.completed_at, tout.assessed_at)
                          AND tas.criterion_k IS NOT NULL
                          AND (%s::text IS NULL OR tas.feature_schema_version = %s::text)
                          AND tout.data_quality_status = 'valid'
                          AND COALESCE(tout.outcome_labels->>'synthetic', 'false') <> 'true'
                          AND COALESCE(tout.assessed_by, '') <> 'synthetic_backfill'
                          AND tout.accepted IS TRUE AND tout.critical_defects = 0
                          AND (tout.outcome_labels->>'target_success' IS NULL OR tout.outcome_labels->>'target_success' = 'true')
                    ) AS positive_examples
                    , COUNT(DISTINCT tex.execution_id) FILTER (
                        WHERE tout.accepted IS NOT NULL AND tout.critical_defects IS NOT NULL
                          AND tas.captured_at <= COALESCE(tex.completed_at, tout.assessed_at)
                          AND tas.criterion_k IS NOT NULL
                          AND (%s::text IS NULL OR tas.feature_schema_version = %s::text)
                          AND tout.data_quality_status = 'valid'
                          AND COALESCE(tout.outcome_labels->>'synthetic', 'false') <> 'true'
                          AND COALESCE(tout.assessed_by, '') <> 'synthetic_backfill'
                          AND NOT (tout.accepted IS TRUE AND tout.critical_defects = 0
                                   AND (tout.outcome_labels->>'target_success' IS NULL OR tout.outcome_labels->>'target_success' = 'true'))
                    ) AS negative_examples
                    , (SELECT COUNT(*) FROM ai_staffing.task_assignments) AS assignment_rows
                    , (SELECT COUNT(*) FROM ai_staffing.task_outcomes) AS outcome_rows
                    , (SELECT COUNT(*) FROM ai_staffing.model_training_examples) AS stored_training_examples
                    , (SELECT COUNT(DISTINCT execution_id) FROM ai_staffing.model_training_examples) AS stored_unique_examples
                FROM ai_staffing.task_assignment_snapshots tas
                RIGHT JOIN (SELECT 1) AS anchor ON TRUE
                LEFT JOIN ai_staffing.task_assignments ta ON ta.assignment_id = tas.assignment_id
                LEFT JOIN ai_staffing.task_executions tex ON (
                    (tex.assignment_id IS NOT NULL AND tex.assignment_id = ta.assignment_id)
                    OR (tex.task_id = ta.task_id AND tex.employee_id = ta.employee_id)
                )
                LEFT JOIN ai_staffing.task_outcomes tout ON tout.execution_id = tex.execution_id;
            """, [feature_schema_version, feature_schema_version] * 3)
            row = cursor.fetchone()
            cursor.execute("""
                SELECT feature_schema_version, COUNT(*)
                FROM ai_staffing.task_assignment_snapshots
                GROUP BY feature_schema_version
                ORDER BY feature_schema_version;
            """)
            schemas = {str(version or 'unspecified'): int(count) for version, count in cursor.fetchall()}
            cursor.execute("""
                WITH example_rows AS (
                    SELECT
                        tex.execution_id,
                        (tout.accepted IS NOT NULL AND tout.critical_defects IS NOT NULL
                         AND (tout.outcome_labels->>'target_success' IS NULL
                              OR tout.outcome_labels->>'target_success' IN ('true', 'false'))) AS target_ok,
                        tas.criterion_k IS NOT NULL AS k_ok,
                        (%s::text IS NULL OR tas.feature_schema_version = %s::text) AS schema_ok,
                        (COALESCE(tex.completed_at, tout.assessed_at) IS NOT NULL
                         AND tas.captured_at <= COALESCE(tex.completed_at, tout.assessed_at)) AS time_ok
                    FROM ai_staffing.task_assignment_snapshots tas
                    JOIN ai_staffing.task_assignments ta ON ta.assignment_id = tas.assignment_id
                    JOIN ai_staffing.task_executions tex ON (
                        (tex.assignment_id IS NOT NULL AND tex.assignment_id = ta.assignment_id)
                        OR (tex.task_id = ta.task_id AND tex.employee_id = ta.employee_id)
                    )
                    JOIN ai_staffing.task_outcomes tout ON tout.execution_id = tex.execution_id
                    WHERE tout.data_quality_status = 'valid'
                      AND COALESCE(tout.outcome_labels->>'synthetic', 'false') <> 'true'
                      AND COALESCE(tout.assessed_by, '') <> 'synthetic_backfill'
                ), per_execution AS (
                    SELECT execution_id,
                           BOOL_OR(target_ok) AS has_target,
                           BOOL_OR(target_ok AND k_ok) AS has_target_and_k,
                           BOOL_OR(target_ok AND k_ok AND schema_ok) AS has_target_k_and_schema,
                           BOOL_OR(target_ok AND k_ok AND schema_ok AND time_ok) AS eligible
                    FROM example_rows
                    GROUP BY execution_id
                )
                SELECT
                    COUNT(*) FILTER (WHERE NOT has_target),
                    COUNT(*) FILTER (WHERE has_target AND NOT has_target_and_k),
                    COUNT(*) FILTER (WHERE has_target_and_k AND NOT has_target_k_and_schema),
                    COUNT(*) FILTER (WHERE has_target_k_and_schema AND NOT eligible)
                FROM per_execution;
            """, [feature_schema_version, feature_schema_version])
            exclusion_row = cursor.fetchone()

        (total, assigned, executed, outcomes, valid, real, eligible, positive, negative,
         assignment_rows, outcome_rows, stored_examples, stored_unique_examples) = (
            int(value or 0) for value in row
        )
        excluded_detail = {
            'missing_target': int(exclusion_row[0] or 0),
            'missing_k': int(exclusion_row[1] or 0),
            'schema_mismatch': int(exclusion_row[2] or 0),
            'snapshot_after_outcome': int(exclusion_row[3] or 0),
        }
        reasons = []
        if total == 0:
            reasons.append('В базе нет снимков назначений.')
        if assignment_rows and assigned == 0:
            reasons.append(f'В таблице есть назначения ({assignment_rows}), но ни одно не связано со снимком.')
        if outcome_rows and outcomes == 0:
            reasons.append(f'В таблице есть исходы ({outcome_rows}), но ни один не связан со снимком назначения через выполнение.')
        if assignment_rows and assigned == 0:
            reasons.append(f'В таблице есть назначения ({assignment_rows}), но ни одно не связано со снимком.')
        if outcome_rows and outcomes == 0:
            reasons.append(f'В таблице есть исходы ({outcome_rows}), но ни один не связан со снимком назначения через выполнение.')
        if total > assigned:
            reasons.append(f'Без связанного назначения: {total - assigned}.')
        if assigned > executed:
            reasons.append(f'Без связанного выполнения: {assigned - executed}.')
        if executed > outcomes:
            reasons.append(f'Без связанного исхода: {executed - outcomes}.')
        if outcomes > valid:
            reasons.append(f'Исходы с качеством, отличным от valid: {outcomes - valid}.')
        if outcomes > real:
            reasons.append(f'Синтетические/восстановленные исходы: {outcomes - real}.')
        return {
            'feature_schema_version': feature_schema_version,
            'snapshots': total,
            'assignment_rows': assignment_rows,
            'with_assignment': assigned,
            'with_execution': executed,
            'outcome_rows': outcome_rows,
            'with_outcome': outcomes,
            'valid_quality': valid,
            'non_synthetic': real,
            'eligible_examples': eligible,
            'class_distribution': {'success': positive, 'not_success': negative},
            'stored_training_examples': stored_examples,
            'stored_unique_examples': stored_unique_examples,
            'by_feature_schema_version': schemas,
            'excluded_reasons': reasons,
            'excluded_detail': excluded_detail,
        }

    @classmethod
    def fetch_training_data(cls, feature_schema_version: Optional[str] = None) -> Tuple[np.ndarray, np.ndarray, int]:
        """
        Извлекает выборку (X, y) из связки снимков характеристик и результатов выполнения.
        Гарантирует строгое соответствие: снимок сотрудника E на задачу T сопоставляется
        только с результатом выполнения этой же задачи этим же сотрудником E.
        """
        if feature_schema_version is None:
            feature_schema_version = cls.default_schema_version()
        X, y, n, _meta = cls.fetch_training_data_with_meta(feature_schema_version=feature_schema_version)
        return X, y, n

    @classmethod
    def _select_f1_threshold(cls, y_true: np.ndarray, y_prob: np.ndarray) -> float:
        """Подбирает порог классификации по максимуму F1 на обучающей/валидационной выборке."""
        best_thr = 0.5
        best_f1 = -1.0
        for thr in np.linspace(0.25, 0.85, 25):
            pred = (y_prob >= thr).astype(int)
            score = float(f1_score(y_true, pred, zero_division=0))
            if score > best_f1:
                best_f1 = score
                best_thr = float(thr)
        return round(best_thr, 2)

    @classmethod
    def _compute_ips_weights(cls, meta_rows: List[Dict[str, Any]]) -> np.ndarray:
        """
        Вычисляет веса обратной вероятности назначения (Inverse Propensity Scoring)
        по журналу решений руководителя (`ai_staffing.assignment_decisions`) для
        снижения смещения исторических назначений.
        """
        n = len(meta_rows)
        if n == 0:
            return np.ones(0, dtype=np.float64)
        assignment_ids = [m["assignment_id"] for m in meta_rows if m.get("assignment_id")]
        propensities: Dict[str, float] = {}
        if assignment_ids:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT ta.assignment_id::text, ad.recommendation_accepted, tc.rank_position
                        FROM ai_staffing.task_assignments ta
                        LEFT JOIN ai_staffing.assignment_decisions ad
                          ON ad.task_id = ta.task_id AND ad.final_employee_id = ta.employee_id
                        LEFT JOIN ai_staffing.task_candidates tc
                          ON tc.candidate_id = ad.selected_candidate_id
                        WHERE ta.assignment_id::text = ANY(%s);
                        """,
                        [assignment_ids],
                    )
                    for aid, accepted, rank_pos in cursor.fetchall():
                        if accepted is True and rank_pos is not None:
                            p = max(0.25, 0.85 / (1.0 + 0.35 * max(0, int(rank_pos) - 1)))
                        elif accepted is False:
                            p = 0.40
                        else:
                            p = 0.70
                        propensities[str(aid)] = p
            except Exception:
                pass
        raw = np.array(
            [1.0 / propensities.get(str(m.get("assignment_id")), 0.70) for m in meta_rows],
            dtype=np.float64,
        )
        clipped = np.clip(raw, 0.5, 2.5)
        mean_w = float(np.mean(clipped)) or 1.0
        return clipped / mean_w

    @classmethod
    def train_new_version(
        cls,
        version_label: Optional[str] = None,
        auto_activate: bool = True,
        actor: str = "ml_system",
        class_weight: Optional[str] = None,
        feature_schema_version: Optional[str] = None,
        calibrate: bool = True,
        algorithm: str = "logistic_regression",
        use_ips_weights: bool = True,
    ) -> Dict[str, Any]:
        """
        Запускает цикл обучения новой модели:
          1. Сбор выборки (при feature_schema_version — только указанная версия снимков).
          2. Обучение LogisticRegression (или CatBoost/HistGBDT).
          3. Калибровка вероятностей строго внутри train (CalibratedClassifierCV)
             и подбор порога threshold по F1 внутри train.
          4. Расчёт метрик (ROC-AUC, Brier, ECE, Precision, Recall, F1, CV AUC, time_holdout).
          5. Сохранение в model_training_runs, model_training_examples, model_versions,
             model_coefficients, model_metrics.
          6. При auto_activate=True и gate_passed — активация через set_model_status.
        """
        from sklearn.calibration import CalibratedClassifierCV
        from sklearn.metrics import confusion_matrix
        from sklearn.model_selection import cross_val_predict

        if class_weight not in (None, "balanced"):
            raise ValueError("class_weight должен быть None или 'balanced'.")
        if algorithm not in ("logistic_regression", "catboost"):
            raise ValueError("algorithm должен быть 'logistic_regression' или 'catboost'.")
        meta_rows: List[Dict[str, Any]] = []
        if getattr(cls.fetch_training_data, "__func__", None) is not getattr(StaffingMLTrainer, "_orig_fetch", None):
            X, y, sample_size = cls.fetch_training_data()
        else:
            X, y, sample_size, meta_rows = cls.fetch_training_data_with_meta(
                feature_schema_version=feature_schema_version
            )
        started_at = timezone.now()

        if sample_size < 10:
            raise ValueError(
                f"Недостаточно исторических данных для обучения: доступно {sample_size} наблюдений, "
                f"требуется минимум 10. Запустите сидирование истории задач."
            )

        existing_version = cls.find_identical_training_version(
            X=X,
            y=y,
            meta_rows=meta_rows,
            algorithm=algorithm,
            class_weight=class_weight,
            calibrate=calibrate,
            feature_schema_version=feature_schema_version,
        )
        if existing_version:
            return {
                "status": "skipped",
                "reason": "unchanged_training_data",
                "message": "Такая версия уже обучена на тех же примерах с теми же настройками.",
                "model_version_id": existing_version["model_version_id"],
                "version_label": existing_version["version_label"],
                "sample_size": existing_version["sample_size"],
                "algorithm": algorithm,
                "model_status": existing_version.get("model_status"),
                "metrics": existing_version.get("metrics", {}),
                "is_active": existing_version.get("model_status") == "active",
            }

        # Проверка баланса классов
        unique_classes, class_counts = np.unique(y, return_counts=True)
        if len(unique_classes) < 2:
            raise ValueError(
                "Выборка содержит только один целевой класс. Для логистической регрессии "
                "необходимы как успешные, так и неуспешные исходы выполнения задач."
            )

        # Обучение модели (стратифицированный split при достаточной численности обоих классов)
        indices = np.arange(len(y))
        can_stratify = len(y) >= 20 and int(np.min(class_counts)) >= 2
        train_idx, test_idx = train_test_split(
            indices, test_size=0.25, random_state=42, stratify=y if can_stratify else None
        )
        X_train, X_test = X[train_idx], X[test_idx]
        y_train, y_test = y[train_idx], y[test_idx]
        train_meta = [meta_rows[i] for i in train_idx] if meta_rows and len(meta_rows) == len(y) else []
        train_weights = cls._compute_ips_weights(train_meta) if (use_ips_weights and train_meta) else None

        def _make_base_estimator():
            if algorithm == "catboost":
                try:
                    from catboost import CatBoostClassifier
                except ImportError as exc:
                    raise ValueError(
                        "Выбран CatBoost, но пакет catboost недоступен в backend. "
                        "Пересоберите backend/celery образы с зависимостями из requirements.txt."
                    ) from exc
                return (
                    CatBoostClassifier(
                        iterations=120,
                        depth=4,
                        learning_rate=0.06,
                        auto_class_weights="Balanced" if class_weight == "balanced" else None,
                        random_seed=42,
                        verbose=0,
                    ),
                    "catboost",
                )
            return (
                LogisticRegression(C=1.0, solver='lbfgs', max_iter=500, class_weight=class_weight),
                "logistic_regression",
            )

        base_clf, effective_algo = _make_base_estimator()
        if train_weights is not None:
            base_clf.fit(X_train, y_train, sample_weight=train_weights)
        else:
            base_clf.fit(X_train, y_train)

        # Кросс-валидация на обучающей выборке для более устойчивой оценки качества
        cv_auc_mean = None
        min_train_class = int(np.min(np.unique(y_train, return_counts=True)[1])) if len(np.unique(y_train)) >= 2 else 0
        if min_train_class >= 2:
            n_splits = min(5, min_train_class)
            cv = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42)
            cv_est, _ = _make_base_estimator()
            cv_scores = cross_val_score(cv_est, X_train, y_train, cv=cv, scoring='roc_auc')
            cv_auc_mean = float(np.mean(cv_scores))

        # Калибровка вероятностей строго внутри train (CalibratedClassifierCV)
        eval_clf = base_clf
        calibrated_used = False
        if calibrate and min_train_class >= 3:
            cal_est, _ = _make_base_estimator()
            eval_clf = CalibratedClassifierCV(cal_est, method='sigmoid', cv=3)
            if train_weights is not None:
                eval_clf.fit(X_train, y_train, sample_weight=train_weights)
            else:
                eval_clf.fit(X_train, y_train)
            calibrated_used = True

        # Подбор оптимального порога threshold строго на OOF внутри train
        selected_threshold = 0.5
        if calibrated_used and min_train_class >= 3:
            oof_est, _ = _make_base_estimator()
            oof_cal = CalibratedClassifierCV(oof_est, method='sigmoid', cv=2)
            oof_probs = cross_val_predict(
                oof_cal,
                X_train,
                y_train,
                cv=StratifiedKFold(n_splits=min(3, min_train_class), shuffle=True, random_state=42),
                method='predict_proba',
            )[:, 1]
            selected_threshold = cls._select_f1_threshold(y_train, oof_probs)

        # TASK C: Сохранение средних значений признаков для линейного SHAP-эквивалента
        feature_means = {
            code: round(float(np.mean(X_train[:, i])), 4)
            for i, code in enumerate(cls.CRITERIA_CODES)
        }

        # Оценка на тестовой выборке (без подмены ROC-AUC фиктивным значением!)
        y_prob = eval_clf.predict_proba(X_test)[:, 1]
        y_pred = (y_prob >= selected_threshold).astype(int)
        cm = confusion_matrix(y_test, y_pred, labels=[0, 1]).tolist()

        auc = float(roc_auc_score(y_test, y_prob)) if len(np.unique(y_test)) > 1 else None
        brier = float(brier_score_loss(y_test, y_prob))
        acc = float(accuracy_score(y_test, y_pred))
        prec = float(precision_score(y_test, y_pred, zero_division=0))
        rec = float(recall_score(y_test, y_pred, zero_division=0))
        f1 = float(f1_score(y_test, y_pred, zero_division=0))
        ece = compute_calibration_ece(y_test, y_prob)
        test_class_counts = np.bincount(y_test.astype(int), minlength=2)

        vif_scores = compute_vif(X, cls.CRITERIA_CODES)
        high_vif = [k for k, v in vif_scores.items() if v is not None and v >= 5.0]
        split_pt = max(1, int(len(X) * 0.75))
        psi_scores = {
            code: compute_psi(X[:split_pt, i], X[split_pt:, i])
            for i, code in enumerate(cls.CRITERIA_CODES)
        }
        drifted_features = [k for k, v in psi_scores.items() if v is not None and v >= 0.2]

        time_holdout_metrics: Dict[str, Optional[float]] = {}
        time_holdout_class_distribution: Dict[int, int] = {}
        time_holdout_predicted_distribution: Dict[int, int] = {}
        if split_pt >= 6 and (len(X) - split_pt) >= 3:
            yt_tr, yt_te = y[:split_pt], y[split_pt:]
            if len(np.unique(yt_tr)) >= 2:
                clf_th, _ = _make_base_estimator()
                th_weights = (
                    cls._compute_ips_weights(meta_rows[:split_pt])
                    if use_ips_weights and len(meta_rows) == len(y)
                    else None
                )
                th_min_class = int(np.min(np.unique(yt_tr, return_counts=True)[1]))
                th_eval_clf = clf_th
                if calibrate and th_min_class >= 3:
                    th_cal_est, _ = _make_base_estimator()
                    th_eval_clf = CalibratedClassifierCV(th_cal_est, method='sigmoid', cv=3)
                if th_weights is not None:
                    th_eval_clf.fit(X[:split_pt], yt_tr, sample_weight=th_weights)
                else:
                    th_eval_clf.fit(X[:split_pt], yt_tr)
                pth = th_eval_clf.predict_proba(X[split_pt:])[:, 1]
                ypth = (pth >= 0.5).astype(int)
                th_auc = float(roc_auc_score(yt_te, pth)) if len(np.unique(yt_te)) > 1 else None
                time_holdout_class_distribution = {
                    int(k): int(v) for k, v in zip(*np.unique(yt_te, return_counts=True))
                }
                time_holdout_predicted_distribution = {
                    int(k): int(v) for k, v in zip(*np.unique(ypth, return_counts=True))
                }
                time_holdout_metrics = {
                    "roc_auc": round(th_auc, 4) if th_auc is not None else None,
                    "brier_score": round(float(brier_score_loss(yt_te, pth)), 4),
                    "accuracy": round(float(accuracy_score(yt_te, ypth)), 4),
                    "calibration_ece": compute_calibration_ece(yt_te, pth),
                }

        data_quality_report = {
            "sample_size": sample_size,
            "feature_schema_version": feature_schema_version,
            "algorithm": effective_algo,
            "calibrated": calibrated_used,
            "threshold": selected_threshold,
            "confusion_matrix": cm,
            "class_distribution": {int(k): int(v) for k, v in zip(unique_classes, class_counts)},
            "test_class_distribution": {0: int(test_class_counts[0]), 1: int(test_class_counts[1])},
            "predicted_class_distribution": {int(k): int(v) for k, v in zip(*np.unique(y_pred, return_counts=True))},
            "vif": vif_scores,
            "high_vif_features": high_vif,
            "psi": psi_scores,
            "drifted_features": drifted_features,
            "time_holdout_algorithm": effective_algo,
            "time_holdout_threshold": 0.5,
            "time_holdout_class_distribution": time_holdout_class_distribution,
            "time_holdout_predicted_class_distribution": time_holdout_predicted_distribution,
            "time_holdout": time_holdout_metrics or None,
        }

        single_class_warning = None
        if len(np.unique(y_pred)) < 2:
            if class_weight == "balanced":
                balance_advice = "Балансировка классов уже включена; проверьте порог решения, признаки и качество/размер выборки."
            else:
                balance_advice = "Для следующего запуска включите class_weight='balanced' и пополните выборку."
            single_class_warning = (
                f"Модель предсказывает один класс на тесте (класс={int(y_pred[0])}, "
                f"recall={rec:.2f}, precision={prec:.2f}, accuracy={acc:.2f}). "
                f"{balance_advice}"
            )

        # Извлечение весов (для LogReg — коэффициенты; для бустинга — нормированная важность признаков)
        if effective_algo == "logistic_regression":
            intercept = float(base_clf.intercept_[0])
            raw_weights = {code: float(base_clf.coef_[0][i]) for i, code in enumerate(cls.CRITERIA_CODES)}
        else:
            intercept = 0.0
            if hasattr(base_clf, "get_feature_importance"):
                imps = base_clf.get_feature_importance()
                total_imp = float(np.sum(imps)) or 1.0
                raw_weights = {code: float(imps[i]) / total_imp for i, code in enumerate(cls.CRITERIA_CODES)}
            else:
                raw_weights = {code: round(1.0 / len(cls.CRITERIA_CODES), 4) for code in cls.CRITERIA_CODES}

        # Model Evaluation Gate: оценка текущей активной модели (baseline) на той же тестовой выборке
        baseline_model_id = None
        baseline_version_label = None
        baseline_auc = None
        baseline_brier = None

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT model_version_id, version_label, model_type
                FROM ai_staffing.v_active_model LIMIT 1;
            """)
            base_row = cursor.fetchone()
            if base_row:
                baseline_model_id = str(base_row[0])
                baseline_version_label = base_row[1]
                baseline_model_type = base_row[2] or 'statistical'
                cursor.execute("""
                    SELECT criterion_code, coefficient_value, is_intercept
                    FROM ai_staffing.model_coefficients
                    WHERE model_version_id = %s;
                """, [base_row[0]])
                base_coeffs = {}
                base_intercept = 0.0
                for c_code, c_val, c_is_int in cursor.fetchall():
                    if c_is_int or c_code == 'intercept':
                        base_intercept = float(c_val)
                    else:
                        base_coeffs[c_code] = float(c_val)

                z_base = np.full(len(X_test), base_intercept, dtype=np.float64)
                for idx, c_code in enumerate(cls.CRITERIA_CODES):
                    z_base += base_coeffs.get(c_code, 0.0) * X_test[:, idx]
                if baseline_model_type == 'statistical':
                    p_base = 1.0 / (1.0 + np.exp(-np.clip(z_base, -20.0, 20.0)))
                else:
                    # Экспертная модель линейна: не искажаем её сигмоидой при сравнении.
                    p_base = np.clip(z_base, 0.0, 1.0)
                if len(np.unique(y_test)) > 1:
                    baseline_auc = float(roc_auc_score(y_test, p_base))
                baseline_brier = float(brier_score_loss(y_test, p_base))

        auc_diff = (auc - baseline_auc) if (auc is not None and baseline_auc is not None) else None
        brier_diff = (baseline_brier - brier) if baseline_brier is not None else None
        # Не пропускаем модель, если ROC-AUC невозможно честно вычислить (один класс в тесте).
        gate_reasons: List[str] = []
        if auc is None:
            gate_reasons.append("ROC-AUC нельзя вычислить: тестовая выборка содержит только один истинный класс.")
        elif auc < 0.55:
            gate_reasons.append(f"ROC-AUC ниже минимального порога 0.55 (получено {auc:.4f}).")
        if int(np.min(test_class_counts)) < 2:
            gate_reasons.append("В тестовой выборке недостаточно примеров одного из классов: требуется минимум 2 каждого класса.")
        if len(np.unique(y_pred)) < 2:
            gate_reasons.append("Модель предсказывает только один класс на тестовой выборке.")
        if auc_diff is not None and auc_diff < -0.05:
            gate_reasons.append(f"ROC-AUC хуже активной базовой модели более чем на 0.05 (разница {auc_diff:.4f}).")
        if cv_auc_mean is not None and cv_auc_mean < 0.50:
            gate_reasons.append(f"Средний ROC-AUC кросс-валидации ниже случайного уровня (получено {cv_auc_mean:.4f}).")
        if sample_size >= 20:
            if not time_holdout_metrics:
                gate_reasons.append("Не удалось рассчитать временную проверку на более позднем периоде.")
            else:
                th_auc = time_holdout_metrics.get("roc_auc")
                th_ece = time_holdout_metrics.get("calibration_ece")
                if th_auc is None:
                    gate_reasons.append("В более позднем периоде отсутствуют оба класса, поэтому time holdout нельзя оценить по ROC-AUC.")
                elif th_auc < 0.55:
                    gate_reasons.append(f"Time holdout ROC-AUC ниже минимального порога 0.55 (получено {th_auc:.4f}).")
                if len(time_holdout_predicted_distribution) < 2:
                    gate_reasons.append("На более позднем периоде модель предсказывает только один класс.")
                if th_ece is not None and th_ece > 0.20:
                    gate_reasons.append(f"Time holdout ECE выше допустимого порога 0.20 (получено {th_ece:.4f}).")
        if effective_algo == "catboost":
            gate_reasons.append(
                "CatBoost обучен как кандидат, но production-подбор пока не загружает его артефакт; активация небезопасна."
            )
        gate_passed = not gate_reasons
        data_quality_report["evaluation_gate_reasons"] = gate_reasons
        if auc_diff is None:
            comparison_result = 'equivalent'
        elif auc_diff > 0.01:
            comparison_result = 'better'
        elif auc_diff >= -0.02:
            comparison_result = 'equivalent'
        else:
            comparison_result = 'worse'
        final_activate = bool(auto_activate and gate_passed)
        initial_status = 'approved' if gate_passed else 'under_review'
        finished_at = timezone.now()

        with connection.cursor() as cursor:
            # 1. Запись model_training_runs с реальными метками времени
            cursor.execute("""
                INSERT INTO ai_staffing.model_training_runs (
                    run_status, model_type, algorithm, training_started_at, training_finished_at,
                    training_sample_size, validation_sample_size, feature_list, hyperparameters,
                    data_quality_report, created_by
                ) VALUES (
                    'completed', 'statistical', %s, %s, %s,
                    %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s
                ) RETURNING training_run_id;
            """, [
                effective_algo,
                started_at,
                finished_at,
                len(y_train),
                len(y_test),
                json.dumps(cls.CRITERIA_CODES),
                json.dumps({
                    "C": 1.0,
                    "solver": "lbfgs",
                    "class_weight": class_weight,
                    "calibrated": calibrated_used,
                    "threshold": selected_threshold,
                    "feature_schema_version": feature_schema_version,
                    "cv_auc_mean": round(cv_auc_mean, 4) if cv_auc_mean is not None else None,
                    "gate_reasons": gate_reasons,
                }),
                json.dumps(data_quality_report, ensure_ascii=False),
                actor
            ])
            run_id = str(cursor.fetchone()[0])

            if meta_rows and len(meta_rows) == sample_size:
                train_idx_set = {int(i) for i in train_idx}
                example_params = []
                for idx_row, m in enumerate(meta_rows):
                    feat_dict = {code: round(float(X[idx_row, ci]), 6) for ci, code in enumerate(cls.CRITERIA_CODES)}
                    tgt_dict = {
                        "target_success": int(y[idx_row]),
                        "quality_score": m.get("quality_score"),
                        "on_time": m.get("on_time"),
                        "effort_deviation_pct": m.get("effort_deviation_pct"),
                    }
                    example_params.append((
                        run_id,
                        m["execution_id"],
                        m["assignment_id"],
                        m["employee_id"],
                        m["task_id"],
                        m["feature_timestamp"] or started_at,
                        json.dumps(feat_dict),
                        json.dumps(tgt_dict),
                        "train" if idx_row in train_idx_set else "test",
                    ))
                cursor.executemany("""
                    INSERT INTO ai_staffing.model_training_examples (
                        training_run_id, execution_id, assignment_id, employee_id, task_id,
                        feature_timestamp, features, targets, split_type, label_quality
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, 'valid'
                    ) ON CONFLICT (training_run_id, execution_id) DO NOTHING;
                """, example_params)

            # 2. Определение лейбла версии
            if not version_label:
                cursor.execute("SELECT COUNT(*) FROM ai_staffing.model_versions WHERE model_type = 'statistical';")
                stat_count = cursor.fetchone()[0] + 1
                version_label = f"v{stat_count}.0-ml"
            else:
                cursor.execute("SELECT 1 FROM ai_staffing.model_versions WHERE version_label = %s;", [version_label])
                if cursor.fetchone():
                    ts = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
                    version_label = f"{version_label}-{ts}"

            # 3. Запись model_versions
            cursor.execute("""
                INSERT INTO ai_staffing.model_versions (
                    training_run_id, version_label, model_name, model_type, algorithm,
                    model_status, trained_at, sample_size, feature_schema,
                    hyperparameters, created_by, notes
                ) VALUES (
                    %s, %s, 'staffing_recommendation_model', 'statistical', %s,
                    %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s
                ) RETURNING model_version_id;
            """, [
                run_id,
                version_label,
                effective_algo,
                initial_status,
                finished_at,
                sample_size,
                json.dumps({"criteria": cls.CRITERIA_CODES, "feature_schema_version": feature_schema_version}),
                json.dumps({
                    "penalty": "l2",
                    "C": 1.0,
                    "class_weight": class_weight,
                    "calibrated": calibrated_used,
                    "threshold": selected_threshold,
                    "feature_means": feature_means,
                    "cv_roc_auc_mean": round(cv_auc_mean, 4) if cv_auc_mean is not None else None,
                    "gate_reasons": gate_reasons,
                }),
                actor,
                f"Статистическая модель на базе {sample_size} завершенных задач. Gate: {'Passed' if gate_passed else 'Blocked'}"
            ])
            model_version_id = str(cursor.fetchone()[0])

            # 4. Запись коэффициентов
            for code in cls.CRITERIA_CODES:
                cursor.execute("""
                    INSERT INTO ai_staffing.model_coefficients (
                        model_version_id, criterion_code, coefficient_value, is_intercept
                    ) VALUES (%s, %s, %s, FALSE);
                """, [model_version_id, code, raw_weights[code]])

            cursor.execute("""
                INSERT INTO ai_staffing.model_coefficients (
                    model_version_id, criterion_code, coefficient_value, is_intercept
                ) VALUES (%s, 'intercept', %s, TRUE);
            """, [model_version_id, intercept])

            # 5. Запись метрик (только реально вычисленные значения)
            metrics_to_store = [
                ("brier_score", brier),
                ("accuracy", acc),
                ("precision", prec),
                ("recall", rec),
                ("f1", f1),
            ]
            if auc is not None:
                metrics_to_store.append(("roc_auc", auc))
            if ece is not None:
                metrics_to_store.append(("calibration_ece", ece))
            for mname, mval in metrics_to_store:
                cursor.execute("""
                    INSERT INTO ai_staffing.model_metrics (
                        model_version_id, metric_name, metric_value, dataset_type
                    ) VALUES (%s, %s, %s, 'test');
                """, [model_version_id, mname, mval])
            if cv_auc_mean is not None:
                cursor.execute("""
                    INSERT INTO ai_staffing.model_metrics (
                        model_version_id, metric_name, metric_value, dataset_type
                    ) VALUES (%s, 'cv_roc_auc_mean', %s, 'validation');
                """, [model_version_id, cv_auc_mean])
            for mname, mval in time_holdout_metrics.items():
                if mval is not None:
                    cursor.execute("""
                        INSERT INTO ai_staffing.model_metrics (
                            model_version_id, metric_name, metric_value, dataset_type
                        ) VALUES (%s, %s, %s, 'time_holdout');
                    """, [model_version_id, mname, mval])

            # 6. Запись в model_comparisons
            if baseline_model_id and baseline_model_id != model_version_id:
                cursor.execute("""
                    INSERT INTO ai_staffing.model_comparisons (
                        candidate_version_id, baseline_version_id, comparison_result,
                        metrics_diff, evaluated_at, evaluated_by, practical_assessment
                    ) VALUES (
                        %s, %s, %s, %s::jsonb, now(), %s, %s
                    );
                """, [
                    model_version_id,
                    baseline_model_id,
                    comparison_result,
                    json.dumps({
                        "auc_diff": round(auc_diff, 4) if auc_diff is not None else None,
                        "brier_diff": round(brier_diff, 4) if brier_diff is not None else None,
                        "cand_auc": round(auc, 4) if auc is not None else None,
                        "base_auc": round(baseline_auc, 4) if baseline_auc is not None else None,
                        "cand_brier": round(brier, 4),
                        "base_brier": round(baseline_brier, 4) if baseline_brier is not None else None,
                    }),
                    actor,
                    f"Model Evaluation Gate: {'Активация разрешена' if gate_passed else 'Качество ниже базового или недостаточно классов в тесте, активация заблокирована'}"
                ])

            # 7. Если gate_passed и auto_activate — вызываем функцию set_model_status
            if final_activate:
                cursor.execute("""
                    SELECT ai_staffing.set_model_status(%s, 'active', %s, 'Активация новой обученной модели');
                """, [model_version_id, actor])

        return {
            "status": "success",
            "model_version_id": model_version_id,
            "version_label": version_label,
            "sample_size": sample_size,
            "gate_passed": gate_passed,
            "gate_status": "passed" if gate_passed else "blocked",
            "gate_reasons": gate_reasons,
            "comparison_result": comparison_result,
            "baseline_version": baseline_version_label,
            "class_weight": class_weight,
            "algorithm": effective_algo,
            "calibrated": calibrated_used,
            "threshold": selected_threshold,
            "confusion_matrix": cm,
            "feature_schema_version": feature_schema_version,
            "single_class_warning": single_class_warning,
            "metrics": {
                "roc_auc": round(auc, 4) if auc is not None else None,
                "cv_roc_auc_mean": round(cv_auc_mean, 4) if cv_auc_mean is not None else None,
                "brier_score": round(brier, 4),
                "accuracy": round(acc, 4),
                "precision": round(prec, 4),
                "recall": round(rec, 4),
                "f1": round(f1, 4),
                "calibration_ece": ece,
                "auc_diff": round(auc_diff, 4) if auc_diff is not None else None,
            },
            "data_quality_report": data_quality_report,
            "coefficients": {k: round(v, 4) for k, v in raw_weights.items()},
            "intercept": round(intercept, 4),
            "is_active": final_activate
        }

    @classmethod
    def list_all_versions(cls) -> list:
        """Возвращает список всех зарегистрированных версий моделей (без N+1 запросов)."""
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    mv.model_version_id,
                    mv.version_label,
                    mv.model_name,
                    mv.model_type,
                    mv.algorithm,
                    mv.model_status,
                    mv.sample_size,
                    mv.trained_at,
                    mv.activated_at
                FROM ai_staffing.model_versions mv
                ORDER BY mv.created_at DESC;
            """)
            rows = cursor.fetchall()
            if not rows:
                return []

            version_ids = [r[0] for r in rows]
            coeffs_by_id: Dict[str, Dict[str, float]] = {str(vid): {} for vid in version_ids}
            metrics_by_id: Dict[str, Dict[str, float]] = {str(vid): {} for vid in version_ids}

            cursor.execute("""
                SELECT model_version_id, criterion_code, coefficient_value
                FROM ai_staffing.model_coefficients
                WHERE model_version_id = ANY(%s::uuid[]);
            """, [version_ids])
            for vid, code, val in cursor.fetchall():
                coeffs_by_id.setdefault(str(vid), {})[code] = round(float(val), 4)

            cursor.execute("""
                SELECT model_version_id, metric_name, metric_value, dataset_type
                FROM ai_staffing.model_metrics
                WHERE model_version_id = ANY(%s::uuid[]);
            """, [version_ids])
            for vid, name, val, dataset_type in cursor.fetchall():
                metric_key = name if dataset_type == 'test' else f"{dataset_type}_{name}"
                metrics_by_id.setdefault(str(vid), {})[metric_key] = round(float(val), 4)

            return [
                {
                    "model_version_id": str(row[0]),
                    "version_label": row[1],
                    "model_name": row[2],
                    "model_type": row[3],
                    "algorithm": row[4],
                    "model_status": row[5],
                    "sample_size": row[6],
                    "trained_at": row[7].isoformat() if row[7] else None,
                    "activated_at": row[8].isoformat() if row[8] else None,
                    "coefficients": coeffs_by_id.get(str(row[0]), {}),
                    "metrics": metrics_by_id.get(str(row[0]), {}),
                }
                for row in rows
            ]

    @classmethod
    def activate_version(cls, model_version_id: str, actor: str = "pm") -> bool:
        """Переключает активную модель через процедуру set_model_status."""
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT ai_staffing.set_model_status(%s, 'active', %s, 'Переключение версии пользователем');
            """, [model_version_id, actor])
        return True

    @classmethod
    def pending_examples_count(cls) -> int:
        """
        Число пригодных снимков/исходов, у которых assessed_at позже training_finished_at
        последнего успешного прогона (model_name='staffing_recommendation_model',
        model_status IN ('active', 'approved')). Если прогонов нет — считать все исходы.
        """
        training_finished_at = None
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT mtr.training_finished_at
                FROM ai_staffing.model_versions mv
                JOIN ai_staffing.model_training_runs mtr ON mtr.training_run_id = mv.training_run_id
                WHERE mv.model_name = 'staffing_recommendation_model'
                  AND mv.model_status IN ('active', 'approved')
                ORDER BY mtr.training_finished_at DESC
                LIMIT 1;
            """)
            row = cursor.fetchone()
            training_finished_at = row[0] if row else None
        schema_version = cls.default_schema_version()
        _X, _y, _size, metadata = cls.fetch_training_data_with_meta(
            feature_schema_version=schema_version,
        )
        if training_finished_at is None:
            return len(metadata)
        return sum(
            1 for item in metadata
            if item.get("outcome_assessed_at") and item["outcome_assessed_at"] > training_finished_at
        )

    @classmethod
    def is_ready_to_train(cls, min_new: Optional[int] = None, min_total: int = 10) -> Tuple[bool, Dict[str, Any]]:
        """
        Проверяет готовность к переобучению:
        - число новых исходов >= min_new (по умолчанию из настроек STAFFING_AUTO_TRAIN_MIN_NEW_OUTCOMES);
        - общий размер выборки >= min_total;
        - присутствуют оба целевых класса (0 и 1).
        Возвращает (ready: bool, diagnostics: dict).
        """
        if min_new is None:
            from django.conf import settings
            min_new = getattr(settings, 'STAFFING_AUTO_TRAIN_MIN_NEW_OUTCOMES', 20)

        pending_count = cls.pending_examples_count()
        X, y, sample_size = cls.fetch_training_data()

        unique_classes, counts = np.unique(y, return_counts=True) if len(y) > 0 else (np.array([]), np.array([]))
        class_distribution = {int(k): int(v) for k, v in zip(unique_classes, counts)}
        has_both_classes = len(unique_classes) >= 2
        enough_total = sample_size >= min_total
        enough_new = pending_count >= min_new

        ready = bool(enough_total and enough_new and has_both_classes)
        if not enough_total:
            reason = "not_enough_total_data"
        elif not has_both_classes:
            reason = "single_class"
        elif not enough_new:
            reason = "not_enough_new_data"
        else:
            reason = "ready"

        diagnostics = {
            "ready": ready,
            "reason": reason,
            "pending_new_outcomes": pending_count,
            "min_new_required": min_new,
            "total_available_samples": sample_size,
            "min_total_required": min_total,
            "class_distribution": class_distribution,
        }
        return ready, diagnostics

    @classmethod
    def get_analytics(cls) -> Dict[str, Any]:
        """
        Сводная аналитика подбора и эволюции моделей:
        - динамика коэффициентов (K, P, T, Q, A, D) по версиям;
        - Acceptance Rate и распределение решений руководителей;
        - последний отчёт о качестве данных (VIF, PSI-дрейф, time_holdout);
        - счётчики накопленной истории.
        """
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT mv.model_version_id, mv.version_label, mv.model_type, mv.model_status,
                       mv.sample_size, mv.trained_at, mv.created_at
                FROM ai_staffing.model_versions mv
                WHERE mv.model_name = 'staffing_recommendation_model'
                ORDER BY mv.created_at ASC;
            """)
            ver_rows = cursor.fetchall()
            ver_ids = [r[0] for r in ver_rows]
            coeffs_map: Dict[str, Dict[str, float]] = {str(v): {} for v in ver_ids}
            metrics_map: Dict[str, Dict[str, float]] = {str(v): {} for v in ver_ids}
            if ver_ids:
                cursor.execute("""
                    SELECT model_version_id, criterion_code, coefficient_value
                    FROM ai_staffing.model_coefficients
                    WHERE model_version_id = ANY(%s::uuid[]);
                """, [ver_ids])
                for vid, code, val in cursor.fetchall():
                    coeffs_map.setdefault(str(vid), {})[code] = round(float(val), 4)
                cursor.execute("""
                    SELECT model_version_id, metric_name, metric_value, dataset_type
                    FROM ai_staffing.model_metrics
                    WHERE model_version_id = ANY(%s::uuid[]);
                """, [ver_ids])
                for vid, mname, mval, dtype in cursor.fetchall():
                    key = mname if dtype == 'test' else f"{dtype}_{mname}"
                    metrics_map.setdefault(str(vid), {})[key] = round(float(mval), 4)

            coefficient_history = [
                {
                    "version_label": r[1],
                    "model_type": r[2],
                    "model_status": r[3],
                    "sample_size": r[4],
                    "trained_at": r[5].isoformat() if r[5] else (r[6].isoformat() if r[6] else None),
                    "coefficients": coeffs_map.get(str(r[0]), {}),
                    "metrics": metrics_map.get(str(r[0]), {}),
                }
                for r in ver_rows
            ]

            cursor.execute("""
                SELECT decision, COUNT(*)
                FROM ai_staffing.assignment_decisions
                GROUP BY decision;
            """)
            decisions: Dict[str, int] = {row[0]: int(row[1]) for row in cursor.fetchall()}
            total_decisions = sum(decisions.values())
            accepted_rec = decisions.get("accepted_recommendation", 0)
            acceptance_rate = round(accepted_rec / total_decisions, 4) if total_decisions > 0 else None

            cursor.execute("""
                SELECT data_quality_report, training_finished_at, algorithm
                FROM ai_staffing.model_training_runs
                WHERE data_quality_report IS NOT NULL AND data_quality_report <> '{}'::jsonb
                ORDER BY created_at DESC
                LIMIT 1;
            """)
            dq_row = cursor.fetchone()
            latest_quality_report = dq_row[0] if dq_row else None
            if isinstance(latest_quality_report, str):
                latest_quality_report = json.loads(latest_quality_report)

            counts: Dict[str, int] = {}
            for tbl in (
                "task_recommendations",
                "task_candidates",
                "task_assignments",
                "task_assignment_snapshots",
                "task_outcomes",
                "model_training_examples",
                "assignment_decisions",
            ):
                cursor.execute(f"SELECT COUNT(*) FROM ai_staffing.{tbl};")
                counts[tbl] = int(cursor.fetchone()[0])
            cursor.execute("SELECT COUNT(DISTINCT execution_id) FROM ai_staffing.model_training_examples;")
            counts["unique_training_examples"] = int(cursor.fetchone()[0])

            # Распределение назначений по сотрудникам (контроль петли обратной связи)
            cursor.execute("""
                SELECT e.full_name, COUNT(ta.assignment_id) AS cnt
                FROM ai_staffing.employees e
                LEFT JOIN ai_staffing.task_assignments ta ON ta.employee_id = e.employee_id
                GROUP BY e.employee_id, e.full_name
                ORDER BY cnt DESC, e.full_name ASC;
            """)
            dist_rows = cursor.fetchall()
            dist_counts = np.array([int(r[1]) for r in dist_rows], dtype=np.float64) if dist_rows else np.array([])
            dist_mean = float(np.mean(dist_counts)) if len(dist_counts) else 0.0
            dist_cv = round(float(np.std(dist_counts) / dist_mean), 4) if dist_mean > 0 else 0.0
            zero_share = round(float(np.sum(dist_counts == 0) / len(dist_counts)), 4) if len(dist_counts) else 0.0
            workload_distribution = {
                "cv": dist_cv,
                "zero_assignment_share": zero_share,
                "employees_total": len(dist_rows),
                "top_assigned": [{"name": r[0], "assignments": int(r[1])} for r in dist_rows[:10]],
            }

        return {
            "coefficient_history": coefficient_history,
            "decision_breakdown": decisions,
            "total_decisions": total_decisions,
            "acceptance_rate": acceptance_rate,
            "latest_quality_report": latest_quality_report,
            "latest_quality_at": dq_row[1].isoformat() if (dq_row and dq_row[1]) else None,
            "workload_distribution": workload_distribution,
            "counts": counts,
        }


StaffingMLTrainer._orig_fetch = StaffingMLTrainer.fetch_training_data.__func__

