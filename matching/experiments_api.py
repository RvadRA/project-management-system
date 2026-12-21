"""REST API helpers and ViewSet for AI Staffing scientific experiments.

Reads ONLY real saved experiment runs from experiments/results/ and tracks
real asynchronous jobs executed in background threads (or Celery if enabled).
Never fabricates metrics or progress percentages.
"""
from __future__ import annotations

import csv
import datetime
import html
import io
import json
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.http import HttpResponse
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

RESULTS_ROOT = Path(settings.BASE_DIR) / "experiments" / "results"
JOBS_FILE = Path(settings.BASE_DIR) / "experiments" / "jobs_state.json"

ALLOWED_METHODS = [
    "rule",
    "embedding",
    "hybrid",
    "ml_logreg",
    "gbdt_balanced",
    "ltr_catboost",
    "direct_llm",
    "llm_semantic",
    "llm_rag",
    "full_hybrid",
    "random",
    "popularity",
]

METHOD_LABELS: Dict[str, str] = {
    "rule": "E1 Rule-based (baseline)",
    "embedding": "E2 Embedding (semantic)",
    "hybrid": "E3 Hybrid (rule + emb)",
    "ml_logreg": "E4a ML LogReg (balanced)",
    "gbdt_balanced": "E4b ML GBDT (balanced)",
    "ltr_catboost": "E4c CatBoost LTR",
    "direct_llm": "E5 Direct LLM (qwen3:4b)",
    "llm_semantic": "E6 LLM + Semantic Search",
    "llm_rag": "E7 LLM + RAG",
    "full_hybrid": "E8 Full Hybrid (LLM+RAG+Emb+Rule)",
    "random": "Random baseline (20 seeds)",
    "popularity": "Popularity baseline",
}

_SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9._-]+$")
_JOBS_LOCK = threading.Lock()
_ACTIVE_CANCEL_FLAGS: Dict[str, threading.Event] = {}


def _is_manager_or_admin(user: Any) -> bool:
    return bool(
        user
        and user.is_authenticated
        and (getattr(user, "is_superuser", False) or getattr(user, "role", None) in ("ADMIN", "PM", "MANAGER"))
    )


def _read_json(path: Path) -> Optional[Any]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _read_summary_csv(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                parsed: Dict[str, Any] = {}
                for k, v in row.items():
                    if v in ("", None):
                        parsed[k] = None
                    elif k in ("run_id", "method"):
                        parsed[k] = v
                    else:
                        try:
                            num = float(v)
                            parsed[k] = int(num) if num.is_integer() and k in ("tasks", "target_tasks", "no_target_tasks", "errors", "explanation_checked", "top1_changed_vs_rule") else num
                        except ValueError:
                            parsed[k] = v
                rows.append(parsed)
    except Exception:
        return []
    return rows


def _load_jobs() -> Dict[str, Dict[str, Any]]:
    data = _read_json(JOBS_FILE)
    return data if isinstance(data, dict) else {}


def _save_jobs(jobs: Dict[str, Dict[str, Any]]) -> None:
    try:
        JOBS_FILE.parent.mkdir(parents=True, exist_ok=True)
        JOBS_FILE.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _compute_scientific_summary(summary_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute honest, strictly data-driven comparative conclusions."""
    if not summary_rows:
        return {
            "has_results": False,
            "best_by_metric": {},
            "vs_baseline": [],
            "ablation": [],
            "limitations": ["Нет завершённых результатов экспериментов."],
            "conclusion": "Недостаточно данных для научного вывода.",
        }

    def _best(metric: str, higher_is_better: bool = True) -> Optional[Dict[str, Any]]:
        candidates = [r for r in summary_rows if isinstance(r.get(metric), (int, float))]
        if not candidates:
            return None
        chosen = max(candidates, key=lambda r: r[metric]) if higher_is_better else min(candidates, key=lambda r: r[metric])
        return {
            "method": chosen["method"],
            "label": METHOD_LABELS.get(chosen["method"], chosen["method"]),
            "value": round(float(chosen[metric]), 4),
        }

    best_by_metric = {
        "top1": _best("top1", True),
        "top3": _best("top3", True),
        "mrr": _best("mrr", True),
        "ndcg3": _best("ndcg3", True),
        "task_coverage": _best("task_coverage", True),
        "false_exclusion_rate": _best("false_exclusion_rate", False),
        "latency_p50_ms": _best("latency_p50_ms", False),
    }

    rule_row = next((r for r in summary_rows if r.get("method") == "rule"), None)
    vs_baseline: List[Dict[str, Any]] = []
    if rule_row:
        for r in summary_rows:
            if r.get("method") == "rule":
                continue
            entry: Dict[str, Any] = {
                "method": r["method"],
                "label": METHOD_LABELS.get(r["method"], r["method"]),
            }
            for metric in ("top1", "top3", "mrr", "ndcg3"):
                base_val = rule_row.get(metric)
                cur_val = r.get(metric)
                if isinstance(base_val, (int, float)) and isinstance(cur_val, (int, float)):
                    entry[f"delta_{metric}"] = round(float(cur_val) - float(base_val), 4)
                else:
                    entry[f"delta_{metric}"] = None
            vs_baseline.append(entry)

    ablation_order = ["rule", "direct_llm", "llm_semantic", "llm_rag", "full_hybrid"]
    ablation = []
    for m in ablation_order:
        row = next((r for r in summary_rows if r.get("method") == m), None)
        if row:
            ablation.append({
                "method": m,
                "label": METHOD_LABELS.get(m, m),
                "top1": row.get("top1"),
                "top3": row.get("top3"),
                "mrr": row.get("mrr"),
                "ndcg3": row.get("ndcg3"),
                "task_coverage": row.get("task_coverage"),
                "false_exclusion_rate": row.get("false_exclusion_rate"),
                "latency_p50_ms": row.get("latency_p50_ms"),
                "error_rate": row.get("error_rate"),
            })

    limitations: List[str] = []
    max_tasks = max((int(r.get("tasks") or 0) for r in summary_rows), default=0)
    if max_tasks < 50:
        limitations.append(
            f"Малый размер выборки (n={max_tasks} задач): результаты пригодны для пилотного абляционного анализа, но требуют подтверждения на большей выборке."
        )
    if any((r.get("errors") or 0) > 0 for r in summary_rows):
        err_methods = [r["method"] for r in summary_rows if (r.get("errors") or 0) > 0]
        limitations.append(f"Зафиксированы ошибки выполнения у методов: {', '.join(err_methods)}.")
    limitations.append("Эксперимент проведён на синтетическом датасете synthetic_v2_seed42 (требуется валидация на реальных промышленных проектах).")

    best_ndcg = best_by_metric.get("ndcg3")
    rule_ndcg = rule_row.get("ndcg3") if rule_row else None
    if best_ndcg and rule_row and isinstance(rule_ndcg, (int, float)):
        diff = round(best_ndcg["value"] - float(rule_ndcg), 4)
        if best_ndcg["method"] == "rule":
            conclusion = (
                f"По метрике NDCG@3 лучший результат показал базовый экспертный алгоритм rule ({best_ndcg['value']:.3f}); "
                "гибридные и LLM-конфигурации не превзошли baseline на данном наборе задач."
            )
        elif diff > 0:
            conclusion = (
                f"По метрике NDCG@3 лучший результат показал {best_ndcg['label']} ({best_ndcg['value']:.3f}), "
                f"что выше baseline rule ({float(rule_ndcg):.3f}) на +{diff:.3f}."
            )
        else:
            conclusion = f"Лидер по NDCG@3: {best_ndcg['label']} ({best_ndcg['value']:.3f})."
    elif best_ndcg:
        conclusion = f"Лидер по NDCG@3: {best_ndcg['label']} ({best_ndcg['value']:.3f})."
    else:
        conclusion = "Метрики ранжирования отсутствуют."

    return {
        "has_results": True,
        "best_by_metric": best_by_metric,
        "vs_baseline": vs_baseline,
        "ablation": ablation,
        "limitations": limitations,
        "conclusion": conclusion,
    }


def _build_run_record(run_dir: Path) -> Dict[str, Any]:
    run_id = run_dir.name
    config = _read_json(run_dir / "run_config.json") or {}
    summary = _read_summary_csv(run_dir / "summary.csv")
    errors = _read_json(run_dir / "errors.json") or []
    metrics = _read_json(run_dir / "metrics.json") or {}

    total_errors = sum(int(r.get("errors") or 0) for r in summary)
    if not summary:
        rec_status = "failed"
    elif total_errors > 0 and all((r.get("tasks") or 0) == (r.get("errors") or 0) for r in summary):
        rec_status = "failed"
    else:
        rec_status = "completed"

    sci = _compute_scientific_summary(summary)
    best_ndcg = sci["best_by_metric"].get("ndcg3")
    key_result = (
        f"Лучший NDCG@3: {best_ndcg['value']:.3f} ({best_ndcg['method']})"
        if best_ndcg
        else "Нет метрик"
    )

    methods = config.get("methods") or [r.get("method") for r in summary if r.get("method")]
    return {
        "id": run_id,
        "run_id": run_id,
        "name": run_id,
        "methods": methods,
        "method_labels": [METHOD_LABELS.get(m, m) for m in methods],
        "description": f"Сравнение {len(methods)} методов на {config.get('task_count', '—')} задачах",
        "model": config.get("llm_model") or (config.get("embedding_provider") or {}).get("model") or "rule/ml",
        "llm_prompt_version": config.get("llm_prompt_version"),
        "dataset": config.get("dataset_id") or config.get("dataset_dir") or "—",
        "dataset_version": config.get("dataset_version"),
        "seed": config.get("seed"),
        "synthetic": bool(config.get("synthetic", True)),
        "task_count": config.get("task_count"),
        "employee_count": config.get("employee_count"),
        "status": rec_status,
        "started_at": config.get("created_at_utc"),
        "finished_at": config.get("created_at_utc"),
        "duration_ms": round(sum(float(r.get("latency_p50_ms") or 0) * float(r.get("tasks") or 0) for r in summary), 1),
        "error_count": len(errors) if isinstance(errors, list) else total_errors,
        "key_result": key_result,
        "summary": summary,
        "scientific_summary": sci,
        "has_full_metrics": bool(metrics),
    }


def _render_html_report(record: Dict[str, Any], config: Dict[str, Any], errors: List[Any]) -> str:
    rows_html = []
    for r in record.get("summary", []):
        fmt = lambda v: f"{float(v):.3f}" if isinstance(v, (int, float)) else "—"
        rows_html.append(
            f"<tr><td>{html.escape(METHOD_LABELS.get(r.get('method', ''), str(r.get('method', ''))))}</td>"
            f"<td>{fmt(r.get('top1'))}</td><td>{fmt(r.get('top3'))}</td>"
            f"<td>{fmt(r.get('mrr'))}</td><td>{fmt(r.get('ndcg3'))}</td>"
            f"<td>{fmt(r.get('task_coverage'))}</td><td>{fmt(r.get('false_exclusion_rate'))}</td>"
            f"<td>{fmt(r.get('latency_p50_ms'))}</td></tr>"
        )
    sci = record.get("scientific_summary") or {}
    lim_html = "".join(f"<li>{html.escape(str(item))}</li>" for item in sci.get("limitations", []))
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>Отчёт эксперимента {html.escape(record['run_id'])}</title>
<style>
body{{font-family:Arial,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#111;}}
h1,h2{{margin-top:24px;}} table{{border-collapse:collapse;width:100%;margin-top:12px;}}
th,td{{border:1px solid #cbd5e1;padding:6px 8px;text-align:right;font-size:13px;}}
th:first-child,td:first-child{{text-align:left;}} th{{background:#f1f5f9;}}
.meta{{background:#f8fafc;border:1px solid #e2e8f0;padding:12px;border-radius:6px;font-size:13px;}}
@media print{{.no-print{{display:none;}}}}
</style></head><body>
<button class="no-print" onclick="window.print()">Печать / Сохранить в PDF</button>
<h1>Отчёт по научному эксперименту AI Staffing</h1>
<div class="meta">
  <b>Run ID:</b> {html.escape(record['run_id'])}<br>
  <b>Датасет:</b> {html.escape(str(record.get('dataset')))} (synthetic={record.get('synthetic')})<br>
  <b>Задач / кандидатов:</b> {record.get('task_count')} / {record.get('employee_count')}<br>
  <b>Модель LLM:</b> {html.escape(str(config.get('llm_model') or '—'))} (prompt: {html.escape(str(config.get('llm_prompt_version') or '—'))})<br>
  <b>Seed:</b> {record.get('seed')} | <b>Дата:</b> {html.escape(str(record.get('started_at') or '—'))}<br>
  <b>Ошибки:</b> {len(errors)}
</div>
<h2>Таблица результатов</h2>
<table><thead><tr><th>Метод</th><th>Top-1</th><th>Top-3</th><th>MRR</th><th>NDCG@3</th><th>Coverage</th><th>False Excl.</th><th>Latency p50 (ms)</th></tr></thead>
<tbody>{''.join(rows_html)}</tbody></table>
<h2>Научный вывод</h2><p>{html.escape(str(sci.get('conclusion', '—')))}</p>
<h2>Ограничения</h2><ul>{lim_html}</ul>
</body></html>"""


class ExperimentsViewSet(viewsets.ViewSet):
    """API управления научными экспериментами AI Staffing (/api/matching/experiments/)."""

    permission_classes = [permissions.IsAuthenticated]

    def list(self, request):
        runs: List[Dict[str, Any]] = []
        if RESULTS_ROOT.exists():
            for d in sorted(RESULTS_ROOT.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                if d.is_dir() and (d / "run_config.json").exists():
                    runs.append(_build_run_record(d))

        jobs = _load_jobs()
        existing_ids = {r["run_id"] for r in runs}
        for job_id, job in sorted(jobs.items(), key=lambda kv: kv[1].get("started_at", ""), reverse=True):
            if job.get("run_id") in existing_ids and job.get("status") == "completed":
                continue
            runs.insert(0, {
                "id": job.get("run_id", job_id),
                "run_id": job.get("run_id", job_id),
                "name": job.get("run_id", job_id),
                "methods": job.get("methods", []),
                "method_labels": [METHOD_LABELS.get(m, m) for m in job.get("methods", [])],
                "description": job.get("description", ""),
                "model": job.get("llm_model") or job.get("embedding_provider") or "rule/ml",
                "dataset": job.get("dataset", "synthetic_v2_seed42"),
                "seed": job.get("seed", 42),
                "synthetic": True,
                "task_count": job.get("limit"),
                "status": job.get("status", "queued"),
                "progress": job.get("progress"),
                "started_at": job.get("started_at"),
                "finished_at": job.get("finished_at"),
                "error_count": 1 if job.get("error") else 0,
                "error": job.get("error"),
                "key_result": job.get("key_result") or ("Выполняется..." if job.get("status") == "running" else "—"),
                "summary": [],
            })

        status_counts = {
            "total": len(runs),
            "planned": sum(1 for r in runs if r["status"] == "planned"),
            "queued": sum(1 for r in runs if r["status"] == "queued"),
            "running": sum(1 for r in runs if r["status"] == "running"),
            "completed": sum(1 for r in runs if r["status"] == "completed"),
            "failed": sum(1 for r in runs if r["status"] == "failed"),
            "cancelled": sum(1 for r in runs if r["status"] == "cancelled"),
        }
        return Response({
            "counts": status_counts,
            "experiments": runs,
            "available_methods": [
                {"id": m, "label": METHOD_LABELS.get(m, m)} for m in ALLOWED_METHODS
            ],
        })

    def retrieve(self, request, pk=None):
        run_id = str(pk or "").strip()
        if not _SAFE_RUN_ID.match(run_id):
            return Response({"error": "Некорректный идентификатор эксперимента."}, status=status.HTTP_400_BAD_REQUEST)
        run_dir = RESULTS_ROOT / run_id
        if not run_dir.exists():
            jobs = _load_jobs()
            job = next((j for j in jobs.values() if j.get("run_id") == run_id), None)
            if job:
                return Response(job)
            return Response({"error": "Эксперимент не найден."}, status=status.HTTP_404_NOT_FOUND)
        rec = _build_run_record(run_dir)
        rec["config"] = _read_json(run_dir / "run_config.json") or {}
        rec["errors"] = _read_json(run_dir / "errors.json") or []
        rec["metrics"] = _read_json(run_dir / "metrics.json") or {}
        return Response(rec)

    @action(detail=False, methods=["post"], url_path="run")
    def start_run(self, request):
        if not _is_manager_or_admin(request.user):
            return Response({"error": "Недостаточно прав для запуска эксперимента."}, status=status.HTTP_403_FORBIDDEN)
        methods = request.data.get("methods") or ["rule", "embedding", "hybrid"]
        if not isinstance(methods, list) or not methods:
            return Response({"error": "Укажите список методов."}, status=status.HTTP_400_BAD_REQUEST)
        invalid = [m for m in methods if m not in ALLOWED_METHODS]
        if invalid:
            return Response({"error": f"Неизвестные методы: {invalid}"}, status=status.HTTP_400_BAD_REQUEST)

        seed = int(request.data.get("seed", 42))
        limit = request.data.get("limit")
        limit = int(limit) if limit not in (None, "", 0, "0") else 15
        embedding_provider = str(request.data.get("embedding_provider") or "ollama")
        llm_model = str(request.data.get("llm_model") or "qwen3:4b")
        run_id = str(request.data.get("run_id") or "").strip() or f"ui_{uuid.uuid4().hex[:8]}_seed{seed}"
        if not _SAFE_RUN_ID.match(run_id):
            return Response({"error": "Некорректный run_id."}, status=status.HTTP_400_BAD_REQUEST)

        with _JOBS_LOCK:
            jobs = _load_jobs()
            if any(j.get("run_id") == run_id and j.get("status") in ("queued", "running") for j in jobs.values()):
                return Response({"error": f"Эксперимент {run_id} уже выполняется."}, status=status.HTTP_409_CONFLICT)
            job_id = uuid.uuid4().hex
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            jobs[job_id] = {
                "job_id": job_id,
                "run_id": run_id,
                "status": "queued",
                "methods": methods,
                "seed": seed,
                "limit": limit,
                "embedding_provider": embedding_provider,
                "llm_model": llm_model,
                "dataset": "synthetic_v2_seed42",
                "started_at": now_iso,
                "finished_at": None,
                "error": None,
            }
            _save_jobs(jobs)
            cancel_event = threading.Event()
            _ACTIVE_CANCEL_FLAGS[run_id] = cancel_event

        def _worker():
            with _JOBS_LOCK:
                j = _load_jobs()
                if job_id in j:
                    j[job_id]["status"] = "running"
                    _save_jobs(j)
            try:
                from matching.experiments.io import load_dataset
                from matching.experiments.runner import run_experiment
                dataset_dir = Path(settings.BASE_DIR) / "matching" / "experiments" / "fixtures" / "synthetic_v2_seed42"
                if cancel_event.is_set():
                    raise RuntimeError("Эксперимент отменён пользователем.")
                ds = load_dataset(dataset_dir)
                run_experiment(
                    dataset=ds,
                    dataset_dir=dataset_dir,
                    methods=methods,
                    seed=seed,
                    limit=limit,
                    output_root=RESULTS_ROOT,
                    run_id=run_id,
                    embedding_provider=embedding_provider,
                    llm_model=llm_model,
                    llm_timeout=120,
                )
                with _JOBS_LOCK:
                    j = _load_jobs()
                    if job_id in j:
                        j[job_id]["status"] = "cancelled" if cancel_event.is_set() else "completed"
                        j[job_id]["finished_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                        _save_jobs(j)
            except Exception as exc:
                with _JOBS_LOCK:
                    j = _load_jobs()
                    if job_id in j:
                        j[job_id]["status"] = "cancelled" if cancel_event.is_set() else "failed"
                        j[job_id]["error"] = str(exc)
                        j[job_id]["finished_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                        _save_jobs(j)
            finally:
                _ACTIVE_CANCEL_FLAGS.pop(run_id, None)

        threading.Thread(target=_worker, daemon=True).start()
        return Response(
            {"job_id": job_id, "run_id": run_id, "status": "queued"},
            status=status.HTTP_202_ACCEPTED,
        )

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel_run(self, request, pk=None):
        if not _is_manager_or_admin(request.user):
            return Response({"error": "Недостаточно прав."}, status=status.HTTP_403_FORBIDDEN)
        run_id = str(pk or "").strip()
        ev = _ACTIVE_CANCEL_FLAGS.get(run_id)
        if not ev:
            return Response({"error": "Активный запуск не найден."}, status=status.HTTP_404_NOT_FOUND)
        ev.set()
        return Response({"run_id": run_id, "status": "cancelling"})

    @action(detail=False, methods=["get"], url_path="compare")
    def compare(self, request):
        raw = str(request.query_params.get("runs") or "").strip()
        run_ids = [r.strip() for r in raw.split(",") if r.strip() and _SAFE_RUN_ID.match(r.strip())]
        rows = []
        for run_id in run_ids:
            run_dir = RESULTS_ROOT / run_id
            if not run_dir.exists():
                continue
            for r in _read_summary_csv(run_dir / "summary.csv"):
                rows.append({"run_id": run_id, "method_label": METHOD_LABELS.get(r.get("method", ""), r.get("method")), **r})
        return Response({"runs": run_ids, "rows": rows})

    @action(detail=True, methods=["get"], url_path="export")
    def export(self, request, pk=None):
        run_id = str(pk or "").strip()
        if not _SAFE_RUN_ID.match(run_id):
            return Response({"error": "Некорректный run_id."}, status=status.HTTP_400_BAD_REQUEST)
        run_dir = RESULTS_ROOT / run_id
        if not run_dir.exists():
            return Response({"error": "Эксперимент не найден."}, status=status.HTTP_404_NOT_FOUND)

        fmt = str(request.query_params.get("format") or "json").lower()
        rec = _build_run_record(run_dir)
        config = _read_json(run_dir / "run_config.json") or {}
        errors = _read_json(run_dir / "errors.json") or []

        if fmt == "csv":
            csv_path = run_dir / "summary.csv"
            if csv_path.exists():
                resp = HttpResponse(csv_path.read_text(encoding="utf-8"), content_type="text/csv; charset=utf-8")
            else:
                buf = io.StringIO()
                writer = csv.writer(buf)
                writer.writerow(["method", "top1", "top3", "mrr", "ndcg3"])
                resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
            resp["Content-Disposition"] = f'attachment; filename="{run_id}_summary.csv"'
            return resp

        if fmt in ("html", "pdf"):
            report_html = _render_html_report(rec, config, errors)
            resp = HttpResponse(report_html, content_type="text/html; charset=utf-8")
            resp["Content-Disposition"] = f'inline; filename="{run_id}_report.html"'
            return resp

        payload = {
            "experiment": rec,
            "config": config,
            "errors": errors,
        }
        resp = HttpResponse(
            json.dumps(payload, ensure_ascii=False, indent=2),
            content_type="application/json; charset=utf-8",
        )
        resp["Content-Disposition"] = f'attachment; filename="{run_id}_full.json"'
        return resp
