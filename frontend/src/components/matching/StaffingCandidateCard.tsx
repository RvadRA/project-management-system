import { useState } from 'react';
import {
  CheckCircle2, AlertTriangle, UserCheck, Clock, Info,
  ChevronDown, ChevronUp, ShieldAlert,
} from 'lucide-react';

export interface StaffingCandidate {
  candidate_id?: string;
  employee_id: number;
  user_id?: number;
  full_name: string;
  position?: string;
  rank: number;
  score: number;
  probability: number;
  criteria: {
    K: number;
    P: number;
    T: number;
    Q: number;
    A: number;
    D: number;
  };
  contributions?: Record<string, {
    value: number;
    weight: number;
    contribution: number;
    direction: 'positive' | 'negative' | 'neutral';
  }>;
  predicted_effort_hours?: number | null;
  effort_p10_hours?: number | null;
  effort_p50_hours?: number | null;
  effort_p90_hours?: number | null;
  effort_ratio?: number | null;
  effort_risk_pct?: number;
  effort_source?: 'active_ml' | 'heuristic_fallback';
  on_time_probability?: number | null;
  deadline_source?: 'active_ml' | 'heuristic_fallback';
  data_gaps?: string[];
  workload_known?: boolean;
  strengths: string[];
  risks: string[];
  explanation: string;
}

const CRITERIA_NAMES: Record<string, { label: string; desc: string; source: string; color: string }> = {
  K: { label: 'K · Навыки и компетенции', desc: 'Стек технологий, min и preferred уровни', source: 'Профиль + история навыков', color: 'bg-blue-500' },
  P: { label: 'P · Опыт проекта', desc: 'Участие в проекте, домене и стеке модулей', source: 'Участие и модули проекта', color: 'bg-indigo-500' },
  T: { label: 'T · Тип задач', desc: 'Опыт решения аналогичных задач', source: 'История задач до даты старта', color: 'bg-purple-500' },
  Q: { label: 'Q · Качество', desc: 'Оценки по завершённым проектам', source: 'Оценки руководителей', color: 'bg-emerald-500' },
  A: { label: 'A · Доступность', desc: 'Загрузка за период и отпуска (0.5 prior без записей)', source: 'Календарь и записи загрузки', color: 'bg-amber-500' },
  D: { label: 'D · Соблюдение сроков', desc: 'Дисциплина дедлайнов без внешних блокировок', source: 'Выполненные задачи', color: 'bg-cyan-500' },
};

function candidateStatus(score: number, workloadKnown?: boolean) {
  if (score >= 0.7 && workloadKnown !== false) {
    return { label: 'Подходит', className: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30' };
  }
  if (score >= 0.45) {
    return { label: 'Условно подходит', className: 'bg-amber-500/10 text-amber-300 border-amber-500/30' };
  }
  return { label: 'Не рекомендуется', className: 'bg-rose-500/10 text-rose-300 border-rose-500/30' };
}

export default function StaffingCandidateCard({
  candidate,
  modelStatus = 'expert_baseline',
  onAssign,
  isAssigning = false,
  isAssigned = false,
}: {
  candidate: StaffingCandidate;
  modelStatus?: string;
  onAssign?: (candidate: StaffingCandidate) => void;
  isAssigning?: boolean;
  isAssigned?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const score100 = Math.round(candidate.score * 100);
  const isML = modelStatus === 'active_ml';
  const statusBadge = candidateStatus(candidate.score, candidate.workload_known);
  const effortTag = candidate.effort_source === 'active_ml' ? 'ML Ridge' : 'эвристика';
  const deadlineTag = candidate.deadline_source === 'active_ml' ? 'ML LogReg' : 'эвристика';

  const kPct = Math.round((candidate.criteria?.K ?? 0) * 100);
  const aPct = Math.round((candidate.criteria?.A ?? 0) * 100);

  return (
    <div className={`rounded-xl border p-4 transition-all shadow-sm ${
      candidate.rank === 1
        ? 'bg-gradient-to-b from-indigo-950/35 via-slate-900 to-slate-900 border-indigo-500/40 ring-1 ring-indigo-500/25'
        : 'bg-slate-900/80 border-slate-700/60 hover:border-slate-600'
    }`}>
      {/* Шапка кандидата */}
      <div className="flex flex-wrap items-start justify-between gap-3 mb-3">
        <div className="flex items-center gap-3 min-w-0">
          <div className="relative flex-shrink-0">
            <div className={`w-10 h-10 rounded-xl flex items-center justify-center font-bold text-sm ${
              candidate.rank === 1
                ? 'bg-gradient-to-tr from-amber-500 to-yellow-400 text-slate-950 shadow-md shadow-amber-500/20'
                : 'bg-slate-800 text-slate-200 border border-slate-700'
            }`}>
              #{candidate.rank}
            </div>
            {candidate.rank === 1 && (
              <span className="absolute -top-1.5 -right-1.5 bg-amber-400 text-slate-950 text-[9px] font-black px-1 rounded-full uppercase">
                ТОП
              </span>
            )}
          </div>
          <div className="min-w-0">
            <h4 className="text-sm font-bold text-white flex flex-wrap items-center gap-1.5">
              <span>{candidate.full_name}</span>
              <span className={`text-[10px] border px-2 py-0.5 rounded-full font-medium ${statusBadge.className}`}>
                {statusBadge.label}
              </span>
              {isAssigned && (
                <span className="text-[10px] bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 px-2 py-0.5 rounded-full font-semibold">
                  Назначен на задачу
                </span>
              )}
              {candidate.workload_known === false && (
                <span className="text-[10px] bg-amber-500/10 text-amber-300 border border-amber-500/30 px-2 py-0.5 rounded-full font-medium">
                  Загрузка не подтверждена
                </span>
              )}
            </h4>
            <p className="text-xs text-slate-400 mt-0.5">
              {candidate.position || 'Разработчик'}
              <span className="text-slate-500"> · Навыки {kPct}% · Доступность {aPct}%{candidate.workload_known === false ? ' (оценка)' : ''}</span>
            </p>
          </div>
        </div>

        {/* Итоговый балл и кнопка назначения */}
        <div className="flex items-center gap-3 flex-shrink-0">
          <div className="text-right">
            <div className="text-xl font-black font-mono text-white tracking-tight">
              {score100}<span className="text-xs font-semibold text-slate-400">/100</span>
            </div>
            <div className="text-[10px] text-slate-400 font-medium">
              {isML
                ? `Вероятность успеха: ${Math.round(candidate.probability * 100)}%`
                : 'Экспертный балл (baseline)'}
            </div>
          </div>

          {onAssign && !isAssigned && (
            <button
              type="button"
              onClick={() => onAssign(candidate)}
              disabled={isAssigning}
              className="flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold text-white bg-violet-600 hover:bg-violet-500 disabled:opacity-50 transition shadow-sm"
            >
              <UserCheck className="w-3.5 h-3.5" />
              {isAssigning ? 'Назначение...' : 'Назначить'}
            </button>
          )}
        </div>
      </div>

      {/* Прогнозы трудозатрат и соблюдения сроков */}
      {(candidate.predicted_effort_hours != null || candidate.on_time_probability != null) && (
        <div className="flex flex-wrap gap-2 mb-2.5 text-[11px]">
          {candidate.predicted_effort_hours != null && (
            <span className="inline-flex items-center gap-1.5 rounded-md border border-slate-700/80 bg-slate-800/60 px-2.5 py-1 text-slate-300">
              <Clock className="w-3 h-3 text-cyan-400" />
              Трудозатраты: <strong className="text-white">{candidate.predicted_effort_hours} ч</strong>
              {candidate.effort_p10_hours != null && candidate.effort_p90_hours != null && (
                <span className="text-[10px] text-slate-400">
                  (P10–P90: {candidate.effort_p10_hours}–{candidate.effort_p90_hours} ч)
                </span>
              )}
              {candidate.effort_risk_pct ? ` (+${candidate.effort_risk_pct}% риск)` : ''}
              <span className="text-[10px] text-slate-400">· {effortTag}</span>
            </span>
          )}
          {candidate.on_time_probability != null && (
            <span className="inline-flex items-center gap-1.5 rounded-md border border-slate-700/80 bg-slate-800/60 px-2.5 py-1 text-slate-300">
              <Info className="w-3 h-3 text-indigo-400" />
              Соблюдение срока: <strong className="text-white">{Math.round(candidate.on_time_probability * 100)}%</strong>
              <span className="text-[10px] text-slate-400">· {deadlineTag}</span>
            </span>
          )}
        </div>
      )}

      {/* Краткое объяснение */}
      {candidate.explanation && (
        <p className={`text-xs text-slate-300 leading-relaxed mb-2.5 ${expanded ? '' : 'line-clamp-2'}`}>
          {candidate.explanation}
        </p>
      )}

      {/* Основные риски/плюсы (компактно) + кнопка раскрытия K/P/T/Q/A/D */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800/80">
        <div className="flex flex-wrap gap-1.5 text-[11px]">
          {candidate.strengths?.slice(0, expanded ? undefined : 2).map((str, i) => (
            <span key={`s-${i}`} className="inline-flex items-center gap-1 bg-emerald-500/10 text-emerald-300 border border-emerald-500/20 px-2 py-0.5 rounded-md">
              <CheckCircle2 className="w-3 h-3 text-emerald-400" />
              {str}
            </span>
          ))}
          {candidate.risks?.slice(0, expanded ? undefined : 1).map((risk, i) => (
            <span key={`r-${i}`} className="inline-flex items-center gap-1 bg-rose-500/10 text-rose-300 border border-rose-500/20 px-2 py-0.5 rounded-md">
              <AlertTriangle className="w-3 h-3 text-rose-400" />
              {risk}
            </span>
          ))}
        </div>

        <button
          type="button"
          onClick={() => setExpanded(prev => !prev)}
          className="inline-flex items-center gap-1 text-[11px] font-medium text-indigo-300 hover:text-indigo-200 transition-colors ml-auto"
        >
          <span>{expanded ? 'Скрыть критерии K–D' : 'Подробнее: K, P, T, Q, A, D'}</span>
          {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
        </button>
      </div>

      {/* Раскрываемая секция Block F: подробная оценка K/P/T/Q/A/D и пробелы данных */}
      {expanded && (
        <div className="mt-3 pt-3 border-t border-slate-800 space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2">
            {Object.entries(CRITERIA_NAMES).map(([code, info]) => {
              const val = candidate.criteria[code as keyof typeof candidate.criteria] ?? 0;
              const pct = Math.round(val * 100);
              const contrib = candidate.contributions?.[code];
              return (
                <div key={code} className="bg-slate-800/45 rounded-lg p-2.5 border border-slate-700/50">
                  <div className="flex items-center justify-between text-[11px] mb-1">
                    <span className="font-semibold text-slate-200">{info.label}</span>
                    <span className="font-mono font-bold text-white">{pct}%</span>
                  </div>
                  <div className="w-full bg-slate-700/50 rounded-full h-1.5 overflow-hidden mb-1.5">
                    <div className={`h-full rounded-full transition-all ${info.color}`} style={{ width: `${pct}%` }} />
                  </div>
                  <div className="flex items-center justify-between text-[10px] text-slate-400">
                    <span>{info.source}</span>
                    {contrib && (
                      <span className={`font-mono ${
                        contrib.direction === 'positive'
                          ? 'text-emerald-400'
                          : contrib.direction === 'negative'
                            ? 'text-rose-400'
                            : 'text-slate-500'
                      }`}>
                        {contrib.contribution >= 0 ? `+${contrib.contribution.toFixed(3)}` : contrib.contribution.toFixed(3)} вклад
                      </span>
                    )}
                  </div>
                  <p className="text-[10px] text-slate-500 mt-1">{info.desc}</p>
                </div>
              );
            })}
          </div>

          {candidate.data_gaps && candidate.data_gaps.length > 0 && (
            <div className="rounded-lg border border-amber-500/20 bg-amber-500/5 px-3 py-2 text-[11px] text-amber-200 flex items-start gap-2">
              <ShieldAlert className="w-3.5 h-3.5 text-amber-400 flex-shrink-0 mt-0.5" />
              <div>
                <span className="font-semibold">Недостающие данные (применены нейтральные значения):</span>{' '}
                {candidate.data_gaps.join('; ')}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
