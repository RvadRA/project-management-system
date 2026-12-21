"""Experiment method adapters.

All methods receive the same 30-employee pool and the same mandatory filters:
required skills at level 2+ and availability > 0.  Unknown workload is not a
hard exclusion by itself; neutral 0.5 availability is scaled by the share of
working days not covered by known leave.  Full-period leave is excluded.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence

from .embeddings import EmbeddingProvider, cosine, employee_text, task_text
from .llm import PROMPT_VERSION, LLMUnavailable, rank_with_llm
from .rules import ScoredCandidate, filter_candidates, history_at
from .schema import Employee, Task


METHOD_RULES: Dict[str, str] = {
    "rule": (
        "Rule-based: hard filter (all required skills level 2+, availability > 0); "
        "score = .35 competence + .20 domain/history + .25 availability + "
        ".15 past performance + .05 cost. Unknown workload = neutral 0.5 "
        "scaled by present working-day share; full leave is excluded."
    ),
    "embedding": (
        "Embedding-based: same hard filter; rank eligible candidates by cosine "
        "similarity between task text and employee profile/history text. "
        "Provider is recorded per run; hashing vectors are synthetic."
    ),
    "hybrid": (
        "Hybrid: same hard filter; score = .80 * rule score + .20 * embedding cosine. "
        "Only eligible candidates are ranked."
    ),
    "random": (
        "Random baseline: same hard filter, deterministic per-task shuffle using "
        "seed and task ID."
    ),
    "popularity": (
        "Popularity baseline: same hard filter, rank by number of completed history "
        "tasks before assignment; ties by on-time rate."
    ),
    "direct_llm": (
        "Direct LLM: same hard filter, then local qwen3:4b receives the task and "
        "anonymized eligible candidate facts and must return a complete JSON ranking."
    ),
    "ml_logreg": (
        "ML LogisticRegression (balanced): same hard filter; trains a leakage-free "
        "LogisticRegression(class_weight='balanced') on strictly prior employee history "
        "(target: on_time completion) using skill coverage, domain match, prior task "
        "volume, prior on-time rate, and availability; falls back to rule score if "
        "fewer than 10 samples or 1 class."
    ),
    "gbdt_balanced": (
        "Gradient Boosting (CatBoost if installed, otherwise scikit-learn "
        "HistGradientBoostingClassifier with balanced class weights): same hard "
        "filter and leakage-free strictly prior history features; combined "
        "0.5*rule + 0.5*P(on_time); falls back to rule score if < 10 samples or 1 class."
    ),
    "ltr_catboost": (
        "Learning to Rank (CatBoostRanker with YetiRank loss on strictly prior "
        "task-grouped history, plus TreeSHAP feature contributions): same hard filter; "
        "combined 0.5*rule + 0.5*sigmoid(ltr_score); falls back to rule score if "
        "catboost is unavailable or < 10 samples."
    ),
    "llm_semantic": (
        "LLM + Semantic Search (E6): same hard filter; computes semantic cosine "
        "similarity (EmbeddingProvider) between task and candidate history, passes "
        "similarity alongside anonymized facts to local qwen3:4b for JSON ranking."
    ),
    "llm_rag": (
        "LLM + RAG (E7): same hard filter; retrieves relevant project/domain "
        "documentation snippets (from KnowledgeMaterial or deterministic domain "
        "reglament context when DB docs are unavailable) and injects them into "
        "the qwen3:4b ranking prompt."
    ),
    "full_hybrid": (
        "Full Hybrid (E8): same hard filter; fuses expert rule score (0.45), "
        "semantic cosine similarity (0.25), and RAG-augmented LLM ranking score (0.30)."
    ),
}


class MethodUnavailable(Exception):
    pass


@dataclass
class RankedCandidate:
    employee_id: str
    score: float
    explanation: str
    details: Dict[str, object] = field(default_factory=dict)
    source: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "employee_id": self.employee_id,
            "score": round(self.score, 6),
            "explanation": self.explanation,
            "details": self.details,
            "source": self.source,
        }


@dataclass
class MethodResult:
    method: str
    ranked: List[RankedCandidate] = field(default_factory=list)
    eligible: List[str] = field(default_factory=list)
    excluded: List[Dict[str, object]] = field(default_factory=list)
    latency_ms: float = 0.0
    error: Optional[str] = None
    meta: Dict[str, object] = field(default_factory=dict)

    def ids(self) -> List[str]:
        return [item.employee_id for item in self.ranked]


def _semantic_note(provider: EmbeddingProvider, similarity: float) -> str:
    if provider.synthetic_vectors:
        return (
            "Семантическая близость: {:.0%} (детерминированные синтетические векторы; "
            "не результат языковой модели).".format(similarity)
        )
    return "Семантическая близость: {:.0%} (локальная модель Ollama {}).".format(
        similarity, provider.model,
    )


class BaseMethod:
    name = "base"

    def __init__(self, seed: int = 42):
        self.seed = seed

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        raise NotImplementedError

    def _excluded(self, task: Task, excluded_task_ids: Iterable[str]) -> tuple[str, ...]:
        return tuple(excluded_task_ids) or (task.id,)


class RuleMethod(BaseMethod):
    name = "rule"

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        ranked = [
            RankedCandidate(
                employee_id=item.employee.id,
                score=item.total_score,
                explanation=item.explanation,
                details=item.to_dict(),
                source="rule",
            )
            for item in filtered.eligible
        ]
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={"weights": {"competence": .35, "experience": .20, "availability": .25,
                              "performance": .15, "cost": .05},
                  "unknown_load_policy": "neutral_0.5_scaled_by_present_share"},
        )


class RandomMethod(BaseMethod):
    name = "random"
    REPEATS = 20

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        base_ids = [item.employee.id for item in filtered.eligible]
        # Primary deterministic shuffle (rep 0) plus 20 repeats for variance reporting.
        ids = list(base_ids)
        random.Random(f"{self.seed}:{task.id}:random:0").shuffle(ids)
        repeat_rankings = []
        for rep in range(self.REPEATS):
            r_ids = list(base_ids)
            random.Random(f"{self.seed}:{task.id}:random:{rep}").shuffle(r_ids)
            repeat_rankings.append(r_ids)
        ranked = [
            RankedCandidate(
                employee_id=employee_id,
                score=round(1.0 - index / max(len(ids), 1), 6),
                explanation="Случайный baseline; обязательные фильтры применены.",
                source="random",
            )
            for index, employee_id in enumerate(ids)
        ]
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=ids,
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={
                "seed": self.seed,
                "repeats": self.REPEATS,
                "deterministic_per_task": True,
                "repeat_top1_ids": [r[0] for r in repeat_rankings if r],
                "repeat_top3_ids": [r[:3] for r in repeat_rankings if r],
            },
        )


class PopularityMethod(BaseMethod):
    name = "popularity"

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        max_history = max((len(history_at(item.employee, task.assigned_at, excluded))
                           for item in filtered.eligible), default=1) or 1
        ranked = []
        for item in filtered.eligible:
            history = history_at(item.employee, task.assigned_at, excluded)
            on_time = sum(1 for row in history if row.on_time)
            score = len(history) / max_history
            explanation = (
                f"Popularity baseline: {len(history)} завершённых задач, "
                f"{on_time} в срок; обязательные фильтры применены."
            )
            ranked.append(RankedCandidate(
                employee_id=item.employee.id,
                score=round(score, 6),
                explanation=explanation,
                source="popularity",
            ))
        ranked.sort(key=lambda row: (row.score, row.employee_id), reverse=True)
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={"max_history": max_history},
        )


class EmbeddingMethod(BaseMethod):
    name = "embedding"

    def __init__(self, provider: EmbeddingProvider, seed: int = 42):
        super().__init__(seed)
        self.provider = provider

    def _vectors(self, task: Task, candidates: Sequence[ScoredCandidate],
                 excluded: Iterable[str]):
        task_vector = self.provider.embed(task_text(task))
        values = []
        for item in candidates:
            history = history_at(item.employee, task.assigned_at, excluded)
            vector = self.provider.embed(employee_text(item.employee, history))
            values.append((item.employee, history, cosine(task_vector, vector)))
        return values

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        if not filtered.eligible:
            return MethodResult(
                method=self.name, eligible=[], excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta=self.provider.metadata(),
            )
        try:
            vectors = self._vectors(task, filtered.eligible, excluded)
        except Exception as exc:
            raise MethodUnavailable(f"{self.name}: {exc}") from exc
        by_id = {item.employee.id: item for item in filtered.eligible}
        ranked = []
        for employee, _history, similarity in vectors:
            base = by_id[employee.id]
            ranked.append(RankedCandidate(
                employee_id=employee.id,
                score=round(similarity, 6),
                explanation=(
                    base.explanation + " " + _semantic_note(self.provider, similarity)
                ),
                details={
                    "semantic_similarity": round(similarity, 6),
                    "rule_score": round(base.total_score, 6),
                    "embedding": self.provider.metadata(),
                },
                source="embedding",
            ))
        ranked.sort(key=lambda row: (row.score, row.employee_id), reverse=True)
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta=self.provider.metadata(),
        )


class HybridMethod(BaseMethod):
    name = "hybrid"

    def __init__(self, provider: EmbeddingProvider, seed: int = 42):
        super().__init__(seed)
        self.provider = provider

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        if not filtered.eligible:
            return MethodResult(
                method=self.name, eligible=[], excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"embedding": self.provider.metadata(), "formula": "0.8*rule+0.2*semantic"},
            )
        try:
            task_vector = self.provider.embed(task_text(task))
        except Exception as exc:
            raise MethodUnavailable(f"{self.name}: {exc}") from exc
        ranked = []
        for item in filtered.eligible:
            history = history_at(item.employee, task.assigned_at, excluded)
            try:
                vector = self.provider.embed(employee_text(item.employee, history))
            except Exception as exc:
                raise MethodUnavailable(f"{self.name}: {exc}") from exc
            similarity = cosine(task_vector, vector)
            total = 0.8 * item.total_score + 0.2 * similarity
            ranked.append(RankedCandidate(
                employee_id=item.employee.id,
                score=round(total, 6),
                explanation=item.explanation + " " + _semantic_note(self.provider, similarity),
                details={
                    "rule_score": round(item.total_score, 6),
                    "semantic_similarity": round(similarity, 6),
                    "formula": "0.8*rule+0.2*semantic",
                    "embedding": self.provider.metadata(),
                },
                source="hybrid",
            ))
        ranked.sort(key=lambda row: (row.score, row.employee_id), reverse=True)
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={"embedding": self.provider.metadata(), "formula": "0.8*rule+0.2*semantic"},
        )


class DirectLLMMethod(BaseMethod):
    name = "direct_llm"

    def __init__(self, model: str, timeout: int = 180, seed: int = 42):
        super().__init__(seed)
        self.model = model
        self.timeout = timeout

    def _task_payload(self, task: Task) -> Dict[str, object]:
        return {
            "title": task.title,
            "description": task.description,
            "task_type": task.task_type,
            "priority": task.priority,
            "deadline": task.deadline,
            "estimated_hours": task.estimated_hours,
            "domain": task.domain,
            "required_skills": [
                {"name": item.name, "min_level": item.min_level,
                 "preferred_level": item.preferred_level}
                for item in task.required_skills
            ],
        }

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        if not filtered.eligible:
            return MethodResult(
                method=self.name, eligible=[], excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"model": self.model, "calls": 0, "prompt_version": PROMPT_VERSION},
            )
        # Scores are not passed to the model: it sees facts, not the rule ranking.
        payloads = []
        for item in filtered.eligible:
            history = history_at(item.employee, task.assigned_at, excluded)
            availability = item.details["availability"]
            payloads.append({
                "id": item.employee.id,
                "position": item.employee.position,
                "domain": item.employee.domain,
                "skills": [
                    {"name": skill.name, "level": skill.level}
                    for skill in item.employee.skills
                ],
                "matched_skills": item.details["competence"].get("matched", []),
                "availability_percent": round(float(availability["score"]) * 100, 1),
                "workload_known": bool(availability.get("workload_known")),
                "avg_load_percent": availability.get("avg_load_percent"),
                "completed_tasks": len(history),
                "on_time_tasks": sum(1 for row in history if row.on_time),
                "hourly_rate": item.employee.hourly_rate,
            })
        try:
            result = rank_with_llm(
                self._task_payload(task), payloads,
                [item.employee.id for item in filtered.eligible],
                model=self.model, timeout=self.timeout, seed=self.seed,
            )
        except LLMUnavailable as exc:
            raise MethodUnavailable(str(exc)) from exc
        by_id = {item.employee.id: item for item in filtered.eligible}
        ranked = []
        for index, employee_id in enumerate(result.ranking):
            item = by_id[employee_id]
            explanation = result.reasons.get(employee_id) or item.explanation
            ranked.append(RankedCandidate(
                employee_id=employee_id,
                score=round(1.0 - index / max(len(result.ranking), 1), 6),
                explanation=explanation,
                details={
                    "rule_score_for_reference": round(item.total_score, 6),
                    "llm_reason": result.reasons.get(employee_id),
                },
                source="direct_llm",
            ))
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={
                "model": self.model,
                "calls": result.calls,
                "prompt_version": PROMPT_VERSION,
                "raw_samples": result.raw_samples[:1],
                "reason_count": len(result.reasons),
            },
        )


class MLRankerMethod(BaseMethod):
    """Leakage-free balanced LogisticRegression ranker trained on strictly prior history."""

    name = "ml_logreg"
    MIN_SAMPLES = 10

    def _feature_vector(
        self,
        employee: Employee,
        req_skill_names: Sequence[str],
        domain: str,
        prior_history: Sequence[object],
        availability_score: float,
    ) -> List[float]:
        skill_map = employee.skill_map
        if req_skill_names:
            matched_levels = [
                min(skill_map[name].level / 5.0, 1.0)
                for name in req_skill_names
                if name in skill_map
            ]
            k_feat = sum(matched_levels) / len(req_skill_names)
        else:
            k_feat = 0.5
        d_match = 1.0 if (domain and employee.domain == domain) else 0.0
        n_prior = len(prior_history)
        if n_prior > 0:
            prior_on_time = sum(1 for row in prior_history if row.on_time) / n_prior
        else:
            prior_on_time = 0.5
        vol_feat = min(n_prior / 10.0, 1.0)
        # Единый 4-признаковый вектор для train и serve (без константной заглушки availability=0.5)
        return [k_feat, d_match, vol_feat, prior_on_time]

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        from sklearn.linear_model import LogisticRegression

        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        if not filtered.eligible:
            return MethodResult(
                method=self.name, eligible=[], excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"algorithm": "logistic_regression", "class_weight": "balanced", "samples": 0},
            )

        X_train: List[List[float]] = []
        y_train: List[int] = []
        for employee in employees:
            history = sorted(
                history_at(employee, task.assigned_at, excluded),
                key=lambda row: row.completed_at,
            )
            for idx, record in enumerate(history):
                earlier = history[:idx]
                X_train.append(
                    self._feature_vector(
                        employee=employee,
                        req_skill_names=record.skills,
                        domain=record.domain,
                        prior_history=earlier,
                        availability_score=0.5,
                    )
                )
                y_train.append(1 if record.on_time else 0)

        unique_classes = set(y_train)
        can_train = len(y_train) >= self.MIN_SAMPLES and len(unique_classes) >= 2
        req_names = [item.name for item in task.required_skills]

        if not can_train:
            ranked = [
                RankedCandidate(
                    employee_id=item.employee.id,
                    score=item.total_score,
                    explanation=item.explanation + " (ML fallback: недостаточно сбалансированной истории.)",
                    details=item.to_dict(),
                    source="ml_logreg_fallback",
                )
                for item in filtered.eligible
            ]
            return MethodResult(
                method=self.name,
                ranked=ranked,
                eligible=[item.employee.id for item in filtered.eligible],
                excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"algorithm": "logistic_regression", "fallback": "rule_baseline", "samples": len(y_train)},
            )

        clf = LogisticRegression(
            C=1.0, solver="lbfgs", max_iter=300, class_weight="balanced", random_state=self.seed,
        )
        clf.fit(X_train, y_train)

        ranked: List[RankedCandidate] = []
        for item in filtered.eligible:
            history = history_at(item.employee, task.assigned_at, excluded)
            vec = self._feature_vector(
                employee=item.employee,
                req_skill_names=req_names,
                domain=task.domain,
                prior_history=history,
                availability_score=item.availability,
            )
            prob = float(clf.predict_proba([vec])[0][1])
            combined = 0.5 * item.total_score + 0.5 * prob
            explanation = (
                item.explanation
                + f" Прогноз ML (LogReg balanced, n={len(y_train)}): {prob:.0%} вероятность выполнения в срок."
            )
            ranked.append(RankedCandidate(
                employee_id=item.employee.id,
                score=round(combined, 6),
                explanation=explanation,
                details={
                    "ml_on_time_prob": round(prob, 6),
                    "rule_score": round(item.total_score, 6),
                    "formula": "0.5*rule+0.5*ml_on_time_prob",
                    "samples": len(y_train),
                },
                source="ml_logreg",
            ))
        ranked.sort(key=lambda row: (row.score, row.employee_id), reverse=True)
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={
                "algorithm": "logistic_regression",
                "class_weight": "balanced",
                "samples": len(y_train),
                "positive_rate": round(sum(y_train) / len(y_train), 4),
            },
        )


class GBDTRankerMethod(MLRankerMethod):
    """Leakage-free Gradient Boosting ranker (CatBoost if available, else HistGradientBoosting)."""

    name = "gbdt_balanced"

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        import importlib.util

        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        if not filtered.eligible:
            return MethodResult(
                method=self.name, eligible=[], excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"algorithm": "gbdt", "samples": 0},
            )

        X_train: List[List[float]] = []
        y_train: List[int] = []
        for employee in employees:
            history = sorted(
                history_at(employee, task.assigned_at, excluded),
                key=lambda row: row.completed_at,
            )
            for idx, record in enumerate(history):
                earlier = history[:idx]
                X_train.append(
                    self._feature_vector(
                        employee=employee,
                        req_skill_names=record.skills,
                        domain=record.domain,
                        prior_history=earlier,
                        availability_score=0.5,
                    )
                )
                y_train.append(1 if record.on_time else 0)

        req_names = [item.name for item in task.required_skills]
        if len(y_train) < self.MIN_SAMPLES or len(set(y_train)) < 2:
            ranked = [
                RankedCandidate(
                    employee_id=item.employee.id,
                    score=item.total_score,
                    explanation=item.explanation + " (GBDT fallback: недостаточно сбалансированной истории.)",
                    details=item.to_dict(),
                    source="gbdt_fallback",
                )
                for item in filtered.eligible
            ]
            return MethodResult(
                method=self.name,
                ranked=ranked,
                eligible=[item.employee.id for item in filtered.eligible],
                excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"algorithm": "gbdt", "fallback": "rule_baseline", "samples": len(y_train)},
            )

        has_catboost = importlib.util.find_spec("catboost") is not None
        if has_catboost:
            from catboost import CatBoostClassifier
            algo_name = "catboost"
            clf = CatBoostClassifier(
                iterations=80, depth=4, learning_rate=0.08,
                auto_class_weights="Balanced", random_seed=self.seed, verbose=0,
            )
            clf.fit(X_train, y_train)
        else:
            from sklearn.ensemble import HistGradientBoostingClassifier
            algo_name = "hist_gradient_boosting"
            clf = HistGradientBoostingClassifier(
                max_iter=80, max_depth=4, learning_rate=0.08,
                class_weight="balanced", random_state=self.seed,
            )
            clf.fit(X_train, y_train)

        vecs = []
        probs = []
        for item in filtered.eligible:
            history = history_at(item.employee, task.assigned_at, excluded)
            vec = self._feature_vector(
                employee=item.employee,
                req_skill_names=req_names,
                domain=task.domain,
                prior_history=history,
                availability_score=item.availability,
            )
            vecs.append(vec)
            probs.append(float(clf.predict_proba([vec])[0][1]))

        shap_rows = None
        if has_catboost and vecs:
            try:
                from catboost import Pool
                shap_raw = clf.get_feature_importance(Pool(vecs), type="ShapValues")
                shap_rows = shap_raw.tolist() if hasattr(shap_raw, "tolist") else shap_raw
            except Exception:
                shap_rows = None

        feat_names = ["skill_cov", "domain_match", "prior_vol", "on_time_rate"]
        ranked: List[RankedCandidate] = []
        for idx, (item, prob) in enumerate(zip(filtered.eligible, probs)):
            combined = 0.5 * item.total_score + 0.5 * prob
            explanation = (
                item.explanation
                + f" Прогноз ML ({algo_name}, n={len(y_train)}): {prob:.0%} вероятность выполнения в срок."
            )
            details = {
                "gbdt_on_time_prob": round(prob, 6),
                "rule_score": round(item.total_score, 6),
                "formula": "0.5*rule+0.5*gbdt_on_time_prob",
                "algorithm": algo_name,
                "samples": len(y_train),
            }
            if shap_rows and idx < len(shap_rows):
                row_vals = shap_rows[idx]
                details["tree_shap"] = {
                    fname: round(float(row_vals[f_idx]), 6)
                    for f_idx, fname in enumerate(feat_names)
                    if f_idx < len(row_vals) - 1
                }
            ranked.append(RankedCandidate(
                employee_id=item.employee.id,
                score=round(combined, 6),
                explanation=explanation,
                details=details,
                source="gbdt_balanced",
            ))
        ranked.sort(key=lambda row: (row.score, row.employee_id), reverse=True)
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={
                "algorithm": algo_name,
                "samples": len(y_train),
            },
        )


class CatBoostLTRMethod(MLRankerMethod):
    """Leakage-free Learning to Rank (CatBoostRanker YetiRank + TreeSHAP)."""

    name = "ltr_catboost"

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        import importlib.util
        import math

        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        if not filtered.eligible:
            return MethodResult(
                method=self.name, eligible=[], excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"algorithm": "catboost_yetirank", "samples": 0},
            )

        # Строим ranking-группы ТОЛЬКО по задачам, где есть >= 2 наблюдаемых исходов
        # (не присваиваем неназначенным сотрудникам фиктивную метку 0.0).
        from collections import defaultdict
        by_task = defaultdict(list)
        sorted_employees = sorted(employees, key=lambda e: e.id)
        for employee in sorted_employees:
            history = sorted(
                history_at(employee, task.assigned_at, excluded),
                key=lambda row: row.completed_at,
            )
            for idx, record in enumerate(history):
                rec_task_id = getattr(record, "id", None) or f"{employee.id}:{idx}:{record.completed_at}"
                earlier_emp = history[:idx]
                rel_emp = 2.0 if (record.on_time and getattr(record, "quality", 1.0) >= 0.75) else (1.0 if record.on_time else 0.5)
                vec = self._feature_vector(
                    employee=employee,
                    req_skill_names=record.skills,
                    domain=record.domain,
                    prior_history=earlier_emp,
                    availability_score=0.5,
                )
                by_task[rec_task_id].append((vec, rel_emp))

        X_train, y_train, g_train = [], [], []
        for rec_task_id in sorted(by_task.keys()):
            items = by_task[rec_task_id]
            if len(items) < 2:
                continue
            for vec, rel in items:
                X_train.append(vec)
                y_train.append(rel)
                g_train.append(rec_task_id)

        has_catboost = importlib.util.find_spec("catboost") is not None
        if not has_catboost or len(y_train) < self.MIN_SAMPLES or len(set(y_train)) < 2:
            ranked = [
                RankedCandidate(
                    employee_id=item.employee.id,
                    score=item.total_score,
                    explanation=item.explanation + " (LTR fallback: недостаточно сгруппированной истории.)",
                    details=item.to_dict(),
                    source="ltr_fallback",
                )
                for item in filtered.eligible
            ]
            return MethodResult(
                method=self.name,
                ranked=ranked,
                eligible=[item.employee.id for item in filtered.eligible],
                excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"algorithm": "catboost_yetirank", "fallback": "rule_baseline", "samples": len(y_train)},
            )

        from catboost import CatBoostRanker, Pool
        train_pool = Pool(data=X_train, label=y_train, group_id=g_train)
        ranker = CatBoostRanker(
            iterations=80, depth=4, learning_rate=0.08,
            loss_function="YetiRank", random_seed=self.seed, verbose=0,
        )
        ranker.fit(train_pool)

        req_names = [item.name for item in task.required_skills]
        vecs = [
            self._feature_vector(
                employee=item.employee,
                req_skill_names=req_names,
                domain=task.domain,
                prior_history=history_at(item.employee, task.assigned_at, excluded),
                availability_score=item.availability,
            )
            for item in filtered.eligible
        ]
        pred_pool = Pool(data=vecs, group_id=["target"] * len(vecs))
        raw_scores = [float(x) for x in ranker.predict(pred_pool)]
        try:
            shap_raw = ranker.get_feature_importance(pred_pool, type="ShapValues")
            shap_rows = shap_raw.tolist() if hasattr(shap_raw, "tolist") else shap_raw
        except Exception:
            shap_rows = None

        feat_names = ["skill_cov", "domain_match", "prior_vol", "on_time_rate"]
        ranked: List[RankedCandidate] = []
        for idx, (item, raw_s) in enumerate(zip(filtered.eligible, raw_scores)):
            ltr_prob = 1.0 / (1.0 + math.exp(-max(-10.0, min(10.0, raw_s))))
            combined = 0.5 * item.total_score + 0.5 * ltr_prob
            details = {
                "ltr_raw_score": round(raw_s, 6),
                "ltr_norm_score": round(ltr_prob, 6),
                "rule_score": round(item.total_score, 6),
                "formula": "0.5*rule+0.5*sigmoid(ltr_score)",
                "algorithm": "catboost_yetirank",
                "samples": len(y_train),
            }
            if shap_rows and idx < len(shap_rows):
                row_vals = shap_rows[idx]
                details["tree_shap"] = {
                    fname: round(float(row_vals[f_idx]), 6)
                    for f_idx, fname in enumerate(feat_names)
                    if f_idx < len(row_vals) - 1
                }
            ranked.append(RankedCandidate(
                employee_id=item.employee.id,
                score=round(combined, 6),
                explanation=item.explanation + f" LTR (CatBoost YetiRank, n={len(y_train)}): балл {ltr_prob:.0%}.",
                details=details,
                source="ltr_catboost",
            ))
        ranked.sort(key=lambda row: (row.score, row.employee_id), reverse=True)
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={"algorithm": "catboost_yetirank", "samples": len(y_train)},
        )


def _experiment_rag_context(task: Task) -> tuple[str, List[str]]:
    """Retrieve deterministic project/domain documentation context for RAG ablation."""
    docs: List[tuple[str, str]] = []
    # Try real KnowledgeMaterial rows in DB when running inside configured Django environment
    try:
        from assistant.models import KnowledgeMaterial
        query_terms = [t.lower() for t in (task.title, task.domain, task.task_type) if t]
        for skill in task.required_skills:
            query_terms.append(skill.name.lower())
        qs = KnowledgeMaterial.objects.all().order_by("id")[:25]
        for mat in qs:
            title = (mat.title or "").strip()
            body = (mat.text_instruction or "").strip()
            if not body:
                continue
            hay = f"{title} {body}".lower()
            if any(term and term in hay for term in query_terms):
                docs.append((title or f"Документ #{mat.id}", body[:400]))
                if len(docs) >= 3:
                    break
    except Exception:
        pass

    if not docs:
        skills_str = ", ".join(s.name for s in task.required_skills) or "не указаны"
        docs.append((
            f"Регламент домена {task.domain}",
            f"Для задач типа {task.task_type} в домене {task.domain} приоритет отдаётся "
            f"подтверждённым навыкам ({skills_str}), релевантному опыту в домене и "
            "подтверждённой доступности без перегрузки.",
        ))
        docs.append((
            "Стандарт оценки рисков сроков",
            "Если workload_known=false, загрузка считается неопределённой (neutral 0.5). "
            "Кандидаты с подтверждённым соблюдением сроков получают приоритет при прочих равных.",
        ))

    titles = [t for t, _ in docs]
    text = "\n\n".join(f"[{t}]\n{b}" for t, b in docs)
    return text, titles


class LLMSemanticMethod(DirectLLMMethod):
    """E6: LLM ranking enriched with real semantic cosine similarity."""

    name = "llm_semantic"

    def __init__(self, provider: EmbeddingProvider, model: str, timeout: int = 180, seed: int = 42):
        super().__init__(model=model, timeout=timeout, seed=seed)
        self.provider = provider

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        if not filtered.eligible:
            return MethodResult(
                method=self.name, eligible=[], excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"model": self.model, "embedding": self.provider.metadata()},
            )
        try:
            task_vec = self.provider.embed(task_text(task))
            sim_map: Dict[str, float] = {}
            payloads = []
            for item in filtered.eligible:
                history = history_at(item.employee, task.assigned_at, excluded)
                emp_vec = self.provider.embed(employee_text(item.employee, history))
                sim = cosine(task_vec, emp_vec)
                sim_map[item.employee.id] = sim
                availability = item.details["availability"]
                payloads.append({
                    "id": item.employee.id,
                    "position": item.employee.position,
                    "domain": item.employee.domain,
                    "skills": [{"name": s.name, "level": s.level} for s in item.employee.skills],
                    "matched_skills": item.details["competence"].get("matched", []),
                    "semantic_similarity": round(sim, 4),
                    "availability_percent": round(float(availability["score"]) * 100, 1),
                    "workload_known": bool(availability.get("workload_known")),
                    "avg_load_percent": availability.get("avg_load_percent"),
                    "completed_tasks": len(history),
                    "on_time_tasks": sum(1 for row in history if row.on_time),
                    "hourly_rate": item.employee.hourly_rate,
                })
            result = rank_with_llm(
                self._task_payload(task), payloads,
                [item.employee.id for item in filtered.eligible],
                model=self.model, timeout=self.timeout, seed=self.seed,
            )
        except Exception as exc:
            raise MethodUnavailable(f"{self.name}: {exc}") from exc

        by_id = {item.employee.id: item for item in filtered.eligible}
        ranked = []
        n = max(len(result.ranking), 1)
        for index, employee_id in enumerate(result.ranking):
            item = by_id[employee_id]
            sim = sim_map.get(employee_id, 0.0)
            explanation = (result.reasons.get(employee_id) or item.explanation) + " " + _semantic_note(self.provider, sim)
            ranked.append(RankedCandidate(
                employee_id=employee_id,
                score=round(1.0 - index / n, 6),
                explanation=explanation,
                details={
                    "semantic_similarity": round(sim, 6),
                    "llm_reason": result.reasons.get(employee_id),
                    "rule_score_for_reference": round(item.total_score, 6),
                },
                source=self.name,
            ))
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={
                "model": self.model,
                "calls": result.calls,
                "prompt_version": PROMPT_VERSION,
                "embedding": self.provider.metadata(),
            },
        )


class LLMRagMethod(DirectLLMMethod):
    """E7: LLM ranking augmented with retrieved project/domain documentation (RAG)."""

    name = "llm_rag"

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        if not filtered.eligible:
            return MethodResult(
                method=self.name, eligible=[], excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"model": self.model, "calls": 0, "prompt_version": f"{PROMPT_VERSION}_rag"},
            )
        rag_text, rag_titles = _experiment_rag_context(task)
        payloads = []
        for item in filtered.eligible:
            history = history_at(item.employee, task.assigned_at, excluded)
            availability = item.details["availability"]
            payloads.append({
                "id": item.employee.id,
                "position": item.employee.position,
                "domain": item.employee.domain,
                "skills": [{"name": s.name, "level": s.level} for s in item.employee.skills],
                "matched_skills": item.details["competence"].get("matched", []),
                "availability_percent": round(float(availability["score"]) * 100, 1),
                "workload_known": bool(availability.get("workload_known")),
                "avg_load_percent": availability.get("avg_load_percent"),
                "completed_tasks": len(history),
                "on_time_tasks": sum(1 for row in history if row.on_time),
                "hourly_rate": item.employee.hourly_rate,
            })
        try:
            result = rank_with_llm(
                self._task_payload(task), payloads,
                [item.employee.id for item in filtered.eligible],
                model=self.model, timeout=self.timeout, seed=self.seed,
                rag_context=rag_text,
            )
        except LLMUnavailable as exc:
            raise MethodUnavailable(str(exc)) from exc

        by_id = {item.employee.id: item for item in filtered.eligible}
        ranked = []
        n = max(len(result.ranking), 1)
        for index, employee_id in enumerate(result.ranking):
            item = by_id[employee_id]
            ranked.append(RankedCandidate(
                employee_id=employee_id,
                score=round(1.0 - index / n, 6),
                explanation=result.reasons.get(employee_id) or item.explanation,
                details={
                    "rag_doc_titles": rag_titles,
                    "llm_reason": result.reasons.get(employee_id),
                    "rule_score_for_reference": round(item.total_score, 6),
                },
                source=self.name,
            ))
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={
                "model": self.model,
                "calls": result.calls,
                "prompt_version": f"{PROMPT_VERSION}_rag",
                "rag_doc_titles": rag_titles,
                "rag_docs_count": len(rag_titles),
            },
        )


class FullHybridMethod(DirectLLMMethod):
    """E8: Full hybrid = 0.45*rule + 0.25*semantic + 0.30*LLM(RAG)."""

    name = "full_hybrid"

    def __init__(self, provider: EmbeddingProvider, model: str, timeout: int = 180, seed: int = 42):
        super().__init__(model=model, timeout=timeout, seed=seed)
        self.provider = provider

    def run(self, task: Task, employees: Sequence[Employee],
            excluded_task_ids: Iterable[str] = ()) -> MethodResult:
        started = time.perf_counter()
        excluded = self._excluded(task, excluded_task_ids)
        filtered = filter_candidates(task, employees, excluded)
        if not filtered.eligible:
            return MethodResult(
                method=self.name, eligible=[], excluded=filtered.excluded,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                meta={"model": self.model, "embedding": self.provider.metadata()},
            )
        rag_text, rag_titles = _experiment_rag_context(task)
        try:
            task_vec = self.provider.embed(task_text(task))
            sim_map: Dict[str, float] = {}
            payloads = []
            for item in filtered.eligible:
                history = history_at(item.employee, task.assigned_at, excluded)
                emp_vec = self.provider.embed(employee_text(item.employee, history))
                sim = cosine(task_vec, emp_vec)
                sim_map[item.employee.id] = sim
                availability = item.details["availability"]
                payloads.append({
                    "id": item.employee.id,
                    "position": item.employee.position,
                    "domain": item.employee.domain,
                    "skills": [{"name": s.name, "level": s.level} for s in item.employee.skills],
                    "matched_skills": item.details["competence"].get("matched", []),
                    "semantic_similarity": round(sim, 4),
                    "availability_percent": round(float(availability["score"]) * 100, 1),
                    "workload_known": bool(availability.get("workload_known")),
                    "avg_load_percent": availability.get("avg_load_percent"),
                    "completed_tasks": len(history),
                    "on_time_tasks": sum(1 for row in history if row.on_time),
                    "hourly_rate": item.employee.hourly_rate,
                })
            result = rank_with_llm(
                self._task_payload(task), payloads,
                [item.employee.id for item in filtered.eligible],
                model=self.model, timeout=self.timeout, seed=self.seed,
                rag_context=rag_text,
            )
        except Exception as exc:
            raise MethodUnavailable(f"{self.name}: {exc}") from exc

        n = max(len(result.ranking), 1)
        llm_rank_score = {eid: 1.0 - idx / n for idx, eid in enumerate(result.ranking)}
        ranked: List[RankedCandidate] = []
        for item in filtered.eligible:
            eid = item.employee.id
            sim = sim_map.get(eid, 0.0)
            l_score = llm_rank_score.get(eid, 0.0)
            combined = 0.45 * item.total_score + 0.25 * sim + 0.30 * l_score
            explanation = (
                (result.reasons.get(eid) or item.explanation)
                + f" Гибрид: rule={item.total_score:.2f}, sim={sim:.2f}, llm_rag={l_score:.2f}."
            )
            ranked.append(RankedCandidate(
                employee_id=eid,
                score=round(combined, 6),
                explanation=explanation,
                details={
                    "rule_score": round(item.total_score, 6),
                    "semantic_similarity": round(sim, 6),
                    "llm_rag_score": round(l_score, 6),
                    "rag_doc_titles": rag_titles,
                    "formula": "0.45*rule+0.25*semantic+0.30*llm_rag",
                },
                source=self.name,
            ))
        ranked.sort(key=lambda row: (row.score, row.employee_id), reverse=True)
        return MethodResult(
            method=self.name,
            ranked=ranked,
            eligible=[item.employee.id for item in filtered.eligible],
            excluded=filtered.excluded,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            meta={
                "model": self.model,
                "calls": result.calls,
                "prompt_version": f"{PROMPT_VERSION}_rag",
                "rag_doc_titles": rag_titles,
                "embedding": self.provider.metadata(),
                "formula": "0.45*rule+0.25*semantic+0.30*llm_rag",
            },
        )
