import { CheckCircle2, AlertTriangle, UserCheck, Clock, Info } from 'lucide-react';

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

const CRITERIA_NAMES: Record<string, { label: string; desc: string; color: string }> = {
  K: { label: 'K · Компетенции', desc: 'Стек технологий, min и preferred уровни', color: 'bg-blue-500' },
  P: { label: 'P · Опыт проекта', desc: 'Участие в проекте или совпадение домена', color: 'bg-indigo-500' },
  T: { label: 'T · Тип задач', desc: 'Опыт решения аналогичных задач', color: 'bg-purple-500' },
  Q: { label: 'Q · Качество', desc: 'Оценки по завершённым проектам', color: 'bg-emerald-500' },
  A: { label: 'A · Доступность', desc: 'Загрузка за период и отпуска (0.5 prior без записей)', color: 'bg-amber-500' },
  D: { label: 'D · Дисциплина', desc: 'Соблюдение сроков и дедлайнов', color: 'bg-cyan-500' },
};

export default function StaffingCandidateCard({
  candidate,
  onAssign,
  isAssigning = false,
  isAssigned = false,
}: {
  candidate: StaffingCandidate;
  onAssign?: (candidate: StaffingCandidate) => void;
  isAssigning?: boolean;
  isAssigned?: boolean;
}) {
  const scorePercent = Math.round(candidate.score * 100);
  const effortTag = candidate.effort_source === 'active_ml' ? 'ML Ridge' : 'эвристика';
  const deadlineTag = candidate.deadline_source === 'active_ml' ? 'ML LogReg' : 'эвристика';

  return (
    <div className={`rounded-xl border p-5 transition-all shadow-md ${
      candidate.rank === 1
        ? 'bg-gradient-to-b from-indigo-950/40 via-slate-900 to-slate-900 border-indigo-500/40 ring-1 ring-indigo-500/30'
        : 'bg-slate-900/80 border-slate-700/60 hover:border-slate-600'
    }`}>
      {/* Шапка кандидата */}
      <div className="flex flex-wrap items-start justify-between gap-3 mb-4">
        <div className="flex items-center gap-3">
          <div className="relative">
            <div className={`w-11 h-11 rounded-xl flex items-center justify-center font-bold text-sm ${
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
          <div>
            <h4 className="text-base font-bold text-white flex flex-wrap items-center gap-2">
              {candidate.full_name}
              {isAssigned && (
                <span className="text-[11px] bg-emerald-500/10 text-emerald-400 border border-emerald-500/30 px-2 py-0.5 rounded-full font-medium">
                  Назначен
                </span>
              )}
              {candidate.workload_known === false && (
                <span className="text-[10px] bg-amber-500/10 text-amber-300 border border-amber-500/30 px-2 py-0.5 rounded-full font-medium">
                  Загрузка не подтверждена
                </span>
              )}
            </h4>
            <p className="text-xs text-slate-400">{candidate.position || 'Разработчик'}</p>
          </div>
        </div>

        {/* Итоговый балл и вероятность */}
        <div className="flex items-center gap-3">
          <div className="text-right">
            <div className="text-2xl font-black font-mono text-white tracking-tight">
              {scorePercent}%
            </div>
            <div className="text-[10px] text-slate-400 font-medium">
              Вероятность: {Math.round(candidate.probability * 100)}%
            </div>
          </div>

          {onAssign && !isAssigned && (
            <button
              type="button"
              onClick={() => onAssign(candidate)}
              disabled={isAssigning}
              className="flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-semibold text-white bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 transition shadow-sm"
            >
              <UserCheck className="w-3.5 h-3.5" />
              {isAssigning ? 'Назначение...' : 'Назначить'}
            </button>
          )}
        </div>
      </div>

      {/* Раскладка по 6 критериям (K, P, T, Q, A, D) + SHAP-вклад */}
      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-2 mb-3">
        {Object.entries(CRITERIA_NAMES).map(([code, info]) => {
          const val = candidate.criteria[code as keyof typeof candidate.criteria] ?? 0;
          const pct = Math.round(val * 100);
          const contrib = candidate.contributions?.[code];
          return (
            <div key={code} className="bg-slate-800/40 rounded-lg p-2 border border-slate-700/40" title={info.desc}>
              <div className="flex items-center justify-between text-[10px] text-slate-400 mb-1">
                <span className="font-semibold text-slate-300">{code}</span>
                <span className="font-mono text-white">{pct}%</span>
              </div>
              <div className="w-full bg-slate-700/50 rounded-full h-1.5 overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all ${info.color}`}
                  style={{ width: `${pct}%` }}
                />
              </div>
              {contrib && (
                <div className={`mt-1 text-[9px] font-mono ${
                  contrib.direction === 'positive'
                    ? 'text-emerald-400'
                    : contrib.direction === 'negative'
                      ? 'text-rose-400'
                      : 'text-slate-500'
                }`}>
                  {contrib.contribution >= 0 ? `+${contrib.contribution.toFixed(3)}` : contrib.contribution.toFixed(3)} вклад
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Прогнозы трудозатрат и соблюдения сроков (с честной пометкой ML vs эвристика) */}
      {(candidate.predicted_effort_hours != null || candidate.on_time_probability != null) && (
        <div className="flex flex-wrap gap-2 mb-3 text-[11px]">
          {candidate.predicted_effort_hours != null && (
            <span className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800/60 px-2.5 py-1 text-slate-300">
              <Clock className="w-3 h-3 text-cyan-400" />
              Прогноз: <strong className="text-white">{candidate.predicted_effort_hours} ч</strong>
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
            <span className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800/60 px-2.5 py-1 text-slate-300">
              <Info className="w-3 h-3 text-indigo-400" />
              В срок: <strong className="text-white">{Math.round(candidate.on_time_probability * 100)}%</strong>
              <span className="text-[10px] text-slate-400">· {deadlineTag}</span>
            </span>
          )}
        </div>
      )}

      {/* Обоснование и факты */}
      {candidate.explanation && (
        <div className="bg-slate-800/60 rounded-lg p-3 text-xs text-slate-300 mb-3 border border-slate-700/40 leading-relaxed">
          <span className="font-semibold text-indigo-300 mr-1.5">Обоснование подбора:</span>
          {candidate.explanation}
        </div>
      )}

      {/* Сильные стороны, риски и пробелы данных */}
      <div className="flex flex-wrap gap-2 text-[11px]">
        {candidate.strengths?.map((str, i) => (
          <span key={`s-${i}`} className="inline-flex items-center gap-1 bg-emerald-500/10 text-emerald-300 border border-emerald-500/20 px-2.5 py-1 rounded-md">
            <CheckCircle2 className="w-3 h-3 text-emerald-400" />
            {str}
          </span>
        ))}
        {candidate.risks?.map((risk, i) => (
          <span key={`r-${i}`} className="inline-flex items-center gap-1 bg-rose-500/10 text-rose-300 border border-rose-500/20 px-2.5 py-1 rounded-md">
            <AlertTriangle className="w-3 h-3 text-rose-400" />
            {risk}
          </span>
        ))}
      </div>
    </div>
  );
}
