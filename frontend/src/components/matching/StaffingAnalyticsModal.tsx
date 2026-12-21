import { useEffect, useState } from 'react';
import { BarChart3, X, AlertTriangle, CheckCircle, Activity } from 'lucide-react';
import {
  ResponsiveContainer,
  LineChart,
  Line,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
} from 'recharts';
import api from '../../api/client';

interface CoefficientPoint {
  version_label: string;
  model_type: string;
  model_status: string;
  sample_size: number;
  trained_at?: string | null;
  coefficients: Record<string, number>;
  metrics: Record<string, number>;
}

interface QualityReport {
  sample_size?: number;
  time_holdout_algorithm?: string;
  class_distribution?: Record<string, number>;
  vif?: Record<string, number | null>;
  high_vif_features?: string[];
  psi?: Record<string, number | null>;
  drifted_features?: string[];
  time_holdout?: {
    roc_auc?: number | null;
    brier_score?: number | null;
    accuracy?: number | null;
    calibration_ece?: number | null;
  } | null;
}

interface WorkloadDistribution {
  cv: number;
  zero_assignment_share: number;
  employees_total: number;
  top_assigned: { name: string; assignments: number }[];
}

interface StaffingAnalyticsData {
  coefficient_history: CoefficientPoint[];
  decision_breakdown: Record<string, number>;
  total_decisions: number;
  acceptance_rate: number | null;
  latest_quality_report: QualityReport | null;
  latest_quality_at: string | null;
  workload_distribution?: WorkloadDistribution;
  counts: Record<string, number>;
}

const CRITERIA_COLORS: Record<string, string> = {
  K: '#818cf8',
  P: '#38bdf8',
  T: '#c084fc',
  Q: '#34d399',
  A: '#fbbf24',
  D: '#fb7185',
};

const DECISION_LABELS: Record<string, string> = {
  accepted_recommendation: 'Принята рекомендация (топ-3)',
  selected_other: 'Выбран другой кандидат',
  rejected_all: 'Отклонены все',
  no_assignment: 'Оставлено без назначения',
  multiple_assignees: 'Несколько исполнителей',
};

export default function StaffingAnalyticsModal({ onClose }: { onClose: () => void }) {
  const [data, setData] = useState<StaffingAnalyticsData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    api.get<StaffingAnalyticsData>('/matching/staffing-analytics/')
      .then((res) => {
        if (!active) return;
        setData(res.data);
        setError(null);
      })
      .catch((e: unknown) => {
        if (!active) return;
        const msg = (e as { response?: { data?: { error?: string } } })?.response?.data?.error;
        setError(msg || 'Не удалось загрузить аналитику AI Staffing.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const chartData = (data?.coefficient_history ?? []).map((item) => ({
    name: item.version_label,
    K: item.coefficients.K ?? 0,
    P: item.coefficients.P ?? 0,
    T: item.coefficients.T ?? 0,
    Q: item.coefficients.Q ?? 0,
    A: item.coefficients.A ?? 0,
    D: item.coefficients.D ?? 0,
  }));

  const qr = data?.latest_quality_report ?? null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
      <div className="bg-slate-900 border border-slate-700/80 rounded-2xl w-full max-w-5xl max-h-[88vh] flex flex-col shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 bg-slate-950/60">
          <div className="flex items-center gap-3">
            <BarChart3 className="w-5 h-5 text-indigo-400" />
            <div>
              <h3 className="text-lg font-bold text-white">Аналитика AI Staffing и контроль качества</h3>
              <p className="text-xs text-slate-400">
                Динамика коэффициентов K, P, T, Q, A, D · Acceptance Rate · VIF · PSI-дрейф · Time Holdout
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-6 overflow-y-auto space-y-6">
          {loading && (
            <div className="text-center py-12 text-sm text-slate-400">Загрузка аналитики…</div>
          )}

          {!loading && error && (
            <div className="rounded-xl border border-rose-500/30 bg-rose-950/30 p-4 text-sm text-rose-200 flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-rose-400 flex-shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {!loading && !error && data && (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                  <div className="text-[11px] text-slate-400">Снимки назначений</div>
                  <div className="text-xl font-bold text-white">{data.counts.task_assignment_snapshots ?? 0}</div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                  <div className="text-[11px] text-slate-400">Исходы задач (outcomes)</div>
                  <div className="text-xl font-bold text-emerald-300">{data.counts.task_outcomes ?? 0}</div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                  <div className="text-[11px] text-slate-400" title="Строки записываются отдельно на каждый обучающий запуск; одинаковые исходы могут повторяться в разных версиях.">Строки обучающих запусков</div>
                  <div className="text-xl font-bold text-indigo-300">{data.counts.model_training_examples ?? 0}</div>
                  <div className="text-[10px] text-slate-500">Уникальных исходов: {data.counts.unique_training_examples ?? 0}</div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                  <div className="text-[11px] text-slate-400" title="Доля решений руководителя, в которых был назначен рекомендованный кандидат. Считается только по журналу assignment_decisions.">Acceptance Rate руководителей</div>
                  <div className="text-xl font-bold text-amber-300">
                    {data.acceptance_rate !== null ? `${Math.round(data.acceptance_rate * 100)}%` : 'нет решений'}
                  </div>
                  <div className="text-[10px] text-slate-500">Решений: {data.total_decisions}</div>
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-4">
                <div className="text-sm font-semibold text-white mb-3 flex items-center gap-2">
                  <Activity className="w-4 h-4 text-indigo-400" />
                  Динамика коэффициентов K, P, T, Q, A, D по версиям моделей
                </div>
                {chartData.length > 0 ? (
                  <div className="h-64 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={chartData} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                        <XAxis dataKey="name" stroke="#94a3b8" tick={{ fontSize: 11 }} />
                        <YAxis stroke="#94a3b8" tick={{ fontSize: 11 }} />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: '#0f172a',
                            border: '1px solid #334155',
                            borderRadius: '8px',
                            fontSize: '12px',
                          }}
                        />
                        <Legend wrapperStyle={{ fontSize: '12px' }} />
                        {(['K', 'P', 'T', 'Q', 'A', 'D'] as const).map((code) => (
                          <Line
                            key={code}
                            type="monotone"
                            dataKey={code}
                            stroke={CRITERIA_COLORS[code]}
                            strokeWidth={2}
                            dot={{ r: 3 }}
                          />
                        ))}
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                ) : (
                  <p className="text-xs text-slate-400 py-6 text-center">Недостаточно версий моделей для графика.</p>
                )}
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-4">
                  <div className="text-sm font-semibold text-white mb-2">Решения руководителей (assignment_decisions)</div>
                  {data.total_decisions > 0 ? (
                    <div className="space-y-1.5 text-xs">
                      {Object.entries(data.decision_breakdown).map(([key, count]) => (
                        <div key={key} className="flex items-center justify-between text-slate-300">
                          <span>{DECISION_LABELS[key] || key}</span>
                          <span className="font-mono font-semibold text-white">{count}</span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="text-xs text-slate-400">
                      Пока нет зафиксированных решений из UI. Заполняется автоматически при назначении через кнопку «Назначить».
                    </p>
                  )}
                </div>

                <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-4">
                  <div className="text-sm font-semibold text-white mb-2">Последняя диагностика обучения (VIF / PSI / Time Holdout)</div>
                  {qr ? (
                    <div className="space-y-2 text-xs">
                      {qr.time_holdout && (
                        <div className="flex flex-wrap gap-3 text-slate-300">
                          <span>
                            Time Holdout ({qr.time_holdout_algorithm || 'LogReg, старый расчёт'}) ROC-AUC:{' '}
                            <strong className="text-white font-mono">{qr.time_holdout.roc_auc ?? 'н/д'}</strong>
                          </span>
                          <span>Brier: <strong className="text-white font-mono">{qr.time_holdout.brier_score ?? 'н/д'}</strong></span>
                          <span>ECE: <strong className="text-white font-mono">{qr.time_holdout.calibration_ece ?? 'н/д'}</strong></span>
                        </div>
                      )}
                      <p className="text-slate-400">
                        Time Holdout — проверка на более позднем временном отрезке. VIF оценивает взаимную зависимость признаков; «н/д» означает константный признак или слишком мало значений. PSI ≥ 0.2 — сигнал дрейфа признака, а не ошибка обучения.
                      </p>
                      {qr.vif && (
                        <div className="text-slate-300">
                          <span className="text-slate-400">VIF: </span>
                          {Object.entries(qr.vif).map(([k, v]) => `${k}=${v ?? 'н/д'}`).join(' · ')}
                        </div>
                      )}
                      {qr.psi && (
                        <div className="text-slate-300">
                          <span className="text-slate-400">PSI (дрейф): </span>
                          {Object.entries(qr.psi).map(([k, v]) => `${k}=${v ?? 'н/д'}`).join(' · ')}
                        </div>
                      )}
                      {(qr.high_vif_features?.length || qr.drifted_features?.length) ? (
                        <div className="flex items-start gap-1.5 text-amber-300 pt-1">
                          <AlertTriangle className="w-3.5 h-3.5 flex-shrink-0 mt-0.5" />
                          <span>
                            {qr.high_vif_features?.length ? `Высокий VIF: ${qr.high_vif_features.join(', ')}. ` : ''}
                            {qr.drifted_features?.length ? `Дрейф (PSI ≥ 0.2): ${qr.drifted_features.join(', ')}.` : ''}
                          </span>
                        </div>
                      ) : (
                        <div className="flex items-center gap-1.5 text-emerald-300 pt-1">
                          <CheckCircle className="w-3.5 h-3.5" />
                          <span>Мультиколлинеарность и критичный дрейф признаков не обнаружены.</span>
                        </div>
                      )}
                    </div>
                  ) : (
                    <p className="text-xs text-slate-400">
                      Запустите «Обучить на новых данных», чтобы сформировать отчёт VIF, PSI и временной валидации time_holdout.
                    </p>
                  )}
                </div>
              </div>

              {data.workload_distribution && data.workload_distribution.top_assigned.length > 0 && (
                <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                    <div className="text-sm font-semibold text-white">
                      Равномерность назначений (контроль петли обратной связи)
                    </div>
                    <div className="flex gap-3 text-[11px] text-slate-400">
                      <span>CV: <strong className="text-white font-mono">{data.workload_distribution.cv}</strong></span>
                      <span>
                        Без назначений:{' '}
                        <strong className="text-amber-300 font-mono">
                          {Math.round(data.workload_distribution.zero_assignment_share * 100)}%
                        </strong>
                      </span>
                    </div>
                  </div>
                  <div className="h-52 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={data.workload_distribution.top_assigned} margin={{ top: 4, right: 12, left: 0, bottom: 24 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                        <XAxis
                          dataKey="name"
                          stroke="#94a3b8"
                          tick={{ fontSize: 10 }}
                          interval={0}
                          angle={-20}
                          textAnchor="end"
                        />
                        <YAxis stroke="#94a3b8" tick={{ fontSize: 11 }} allowDecimals={false} />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: '#0f172a',
                            border: '1px solid #334155',
                            borderRadius: '8px',
                            fontSize: '12px',
                          }}
                        />
                        <Bar dataKey="assignments" name="Назначения" fill="#6366f1" radius={[4, 4, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
