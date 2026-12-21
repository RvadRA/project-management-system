import logging
from celery import shared_task
from django.conf import settings
from django.db import connection

from .ml_trainer import StaffingMLTrainer

logger = logging.getLogger('ai')


@shared_task(name='matching.tasks.auto_retrain_staffing')
def auto_retrain_staffing():
    """
    Периодическая фоновая задача автоматического переобучения модели подбора персонала.
    Проверяет накопление новых исходов выполнения задач и безопасность параллельного запуска (advisory lock).
    """
    if not getattr(settings, 'STAFFING_AUTO_TRAIN_ENABLED', True):
        logger.info("Auto retrain skipped: STAFFING_AUTO_TRAIN_ENABLED is False")
        return {"status": "disabled", "message": "Автоматическое переобучение отключено в настройках."}

    lock_acquired = False
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(hashtext('staffing_auto_retrain'));")
            lock_acquired = cursor.fetchone()[0]

        if not lock_acquired:
            logger.warning("Auto retrain skipped: advisory lock 'staffing_auto_retrain' is busy")
            return {"status": "skipped", "reason": "locked", "message": "Процесс переобучения уже выполняется другим процессом."}

        ready, diag = StaffingMLTrainer.is_ready_to_train()
        if not ready:
            logger.info("Auto retrain skipped: not enough data (%s)", diag)
            return {
                "status": "skipped",
                "reason": diag.get("reason", "not_enough_data"),
                "diagnostics": diag
            }

        logger.info("Starting auto retraining with diagnostics: %s", diag)
        result = StaffingMLTrainer.train_new_version(auto_activate=True, actor="auto_scheduler")
        logger.info("Auto retraining completed: version=%s, status=%s, gate_passed=%s",
                    result.get("version_label"), result.get("status"), result.get("gate_passed"))
        return {
            "status": "trained",
            "version_label": result.get("version_label"),
            "gate_passed": result.get("gate_passed"),
            "metrics": result.get("metrics"),
            "sample_size": result.get("sample_size"),
            "diagnostics": diag
        }
    except Exception as exc:
        logger.exception("Auto retrain encountered error: %s", exc)
        return {"status": "error", "error": str(exc)}
    finally:
        if lock_acquired:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(hashtext('staffing_auto_retrain'));")
            except Exception as unlock_err:
                logger.error("Failed to release advisory lock: %s", unlock_err)


@shared_task(bind=True, name='matching.tasks.run_matching_experiment_task')
def run_matching_experiment_task(
    self,
    job_id: str,
    run_id: str,
    methods: list,
    seed: int = 42,
    limit: int = 15,
    embedding_provider: str = 'ollama',
    llm_model: str = 'qwen3:4b',
    llm_timeout: int = 120,
):
    """Выполняет научный эксперимент AI Staffing в Celery worker с реальной отменой."""
    from .experiments_api import execute_experiment_job

    return execute_experiment_job(
        job_id=job_id,
        run_id=run_id,
        methods=methods,
        seed=seed,
        limit=limit,
        embedding_provider=embedding_provider,
        llm_model=llm_model,
        llm_timeout=llm_timeout,
        executor='celery',
    )
