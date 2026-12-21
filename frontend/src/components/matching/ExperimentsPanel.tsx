import { useCallback, useEffect, useState } from 'react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer,
} from 'recharts';
import {
  FlaskConical, Play, RefreshCw, Download, XCircle, CheckCircle2, AlertTriangle, Clock,
} from 'lucide-react';
import api from '../../api/client';

interface SummaryRow {
  run_id?: string;
  method: string;
  tasks?: number;
  top1?: number | null;
  top3?: number | null;
  mrr?: number | null;
  ndcg3?: number | null;
  task_coverage?: number | null;
  false_exclusion_rate?: number | null;
  latency_p50_ms?: number | null;
  latency_p95_ms?: number | null;
  errors?: number;
  error_rate?: number;
}

interface ScientificSummary {
  has_results: boolean;
  best_by_metric: Record<string, { method: string; label: string; value: number } | null>;
  vs_baseline: Array<{
    method: string;
    label: string;
    delta_top1: number | null;
    delta_top3: number | null;
    delta_mrr: number | null;
    delta_ndcg3: number | null;
  }>;
  ablation: Array<{
    method: string;
    label: string;
    top1: number | null;
    top3: number | null;
    mrr: number | null;
    ndcg3: number | null;
    task_coverage: number | null;
    false_exclusion_rate: number | null;
    latency_p50_ms: number | null;
  }>;
  limitations: string[];
  conclusion: string;
}

interface ExperimentRecord {
  id: string;
  run_id: string;
  methods: string[];
  method_labels?: string[];
  description?: string;
  model?: string;
  llm_prompt_version?: string | null;
  dataset?: string;
  dataset_version?: string | null;
  seed?: number;
  synthetic?: boolean;
  task_count?: number | null;
  employee_count?: number | null;
  status: 'planned' | 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  started_at?: string | null;
  finished_at?: string | null;
  duration_seconds?: number | null;
  duration_note?: string | null;
  duration_ms?: number;
  error_count?: number;
  error?: string | null;
  key_result?: string;
  summary?: SummaryRow[];
  scientific_summary?: ScientificSummary;
  config?: Record<string, unknown>;
  errors?: Array<{ task_id?: string; method?: string; error?: string }>;
}

interface Counts {
  total: number;
  planned: number;
  queued: number;
  running: number;
  completed: number;
  failed: number;
  cancelled: number;
}

const STATUS_META: Record<string, { label: string; cls: string }> = {
  planned: { label: 'Запланирован', cls: 'bg-slate-700/60 text-slate-200 border-slate-600' },
  queued: { label: 'Ожидает', cls: 'bg-amber-500/20 text-amber-200 border-amber-500/40' },
  running: { label: 'Выполняется', cls: 'bg-sky-500/20 text-sky-200 border-sky-500/40 animate-pulse' },
  completed: { label: 'Завершён', cls: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/40' },
  failed: { label: 'Ошибка', cls: 'bg-rose-500/20 text-rose-200 border-rose-500/40' },
  cancelled: { label: 'Отменён', cls: 'bg-slate-600/40 text-slate-300 border-slate-500/40' },
};

const METHOD_SHORT: Record<string, string> = {
  rule: 'Rule (E1)',
  embedding: 'Emb (E2)',
  hybrid: 'Hybrid (E3)',
  ml_logreg: 'LogReg (E4a)',
  gbdt_balanced: 'GBDT (E4b)',
  ltr_catboost: 'LTR (E4c)',
  direct_llm: 'LLM (E5)',
  llm_semantic: 'LLM+Emb (E6)',
  llm_rag: 'LLM+RAG (E7)',
  full_hybrid: 'Full (E8)',
  random: 'Random',
  popularity: 'Popularity',
};

const fmt = (v?: number | null, digits = 3) =>
  typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : '—';

export default function ExperimentsPanel() {
  const [experiments, setExperiments] = useState<ExperimentRecord[]>([]);
  const [counts, setCounts] = useState<Counts>({
    total: 0, planned: 0, queued: 0, running: 0, completed: 0, failed: 0, cancelled: 0,
  });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<ExperimentRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [launching, setLaunching] = useState(false);
  const [runMethods, setRunMethods] = useState<string[]>(['rule', 'embedding', 'hybrid', 'direct_llm', 'llm_rag', 'full_hybrid']);
  const [runLimit, setRunLimit] = useState(10);

  const loadList = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.get('/matching/experiments/');
      const list: ExperimentRecord[] = res.data?.experiments || [];
      setExperiments(list);
      if (res.data?.counts) setCounts(res.data.counts);
      if (!selectedId && list.length > 0) {
        const preferred = list.find(e => e.run_id.includes('ablation')) || list.find(e => e.status === 'completed') || list[0];
        setSelectedId(preferred.run_id);
      }
    } catch (err: unknown) {
      const msg = (err as { response?: { data?: { error?: string } } })?.response?.data?.error;
      setError(msg || 'Не удалось загрузить список экспериментов.');
    } finally {
      setLoading(false);
    }
  }, [selectedId]);

  const loadDetail = useCallback(async (runId: string) => {
    try {
      const res = await api.get(`/matching/experiments/${encodeURIComponent(runId)}/`);
      setSelectedDetail(res.data);
    } catch {
      setSelectedDetail(null);
    }
  }, []);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  useEffect(() => {
    if (selectedId) {
      void loadDetail(selectedId);
    }
  }, [selectedId, loadDetail]);

  // Poll only when there is an active queued/running experiment (no fake timer progress)
  useEffect(() => {
    const hasActive = experiments.some(e => e.status === 'queued' || e.status === 'running');
    if (!hasActive) return;
    const id = window.setInterval(() => {
      void loadList();
    }, 5000);
    return () => window.clearInterval(id);
  }, [experiments, loadList]);

  const handleLaunch = async () => {
    setLaunching(true);
    setError(null);
    try {
      const res = await api.post('/matching/experiments/run/', {
        methods: runMethods,
        limit: runLimit,
        seed: 42,
        embedding_provider: 'ollama',
        llm_model: 'qwen3:4b',
      });
      setSelectedId(res.data?.run_id || null);
      await loadList();
    } catch (err: unknown) {
      const msg = (err as { response?: { data?: { error?: string } } })?.response?.data?.error;
      setError(msg || 'Не удалось запустить эксперимент.');
    } finally {
      setLaunching(false);
    }
  };

  const handleCancel = async (runId: string) => {
    try {
      await api.post(`/matching/experiments/${encodeURIComponent(runId)}/cancel/`);
      await loadList();
    } catch {
      setError('Не удалось отменить запуск.');
    }
  };

  const handleExport = async (runId: string, format: 'csv' | 'json' | 'html') => {
    const reportWindow = format === 'html' ? window.open('', '_blank') : null;
    try {
      const response = await api.get(
        `/matching/experiments/${encodeURIComponent(runId)}/export/`,
        { params: { export_format: format }, responseType: 'blob' },
      );
      const disposition = String(response.headers['content-disposition'] || '');
      const utfName = disposition.match(/filename\*=UTF-8''([^;]+)/i);
      const plainName = disposition.match(/filename="?([^";]+)"?/i);
      const fileName = utfName
        ? decodeURIComponent(utfName[1])
        : plainName?.[1] || `${runId}.${format === 'html' ? 'html' : format}`;
      const blobUrl = URL.createObjectURL(response.data);

      if (format === 'html' && reportWindow) {
        reportWindow.location.href = blobUrl;
        reportWindow.opener = null;
        window.setTimeout(() => URL.revokeObjectURL(blobUrl), 60_000);
      } else {
        reportWindow?.close();
        const link = document.createElement('a');
        link.href = blobUrl;
        link.download = fileName;
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(blobUrl);
      }
    } catch (err: unknown) {
      reportWindow?.close();
      const data = (err as { response?: { data?: Blob } })?.response?.data;
      if (data instanceof Blob) {
        try {
          const payload = JSON.parse(await data.text()) as { error?: string };
          setError(payload.error || 'Не удалось скачать результат эксперимента.');
          return;
        } catch {
          // Use the generic message for non-JSON server errors.
        }
      }
      setError('Не удалось скачать результат эксперимента. Проверьте авторизацию и наличие файлов запуска.');
    }
  };

  const toggleMethod = (m: string) => {
    setRunMethods(prev => (prev.includes(m) ? prev.filter(x => x !== m) : [...prev, m]));
  };

  const summaryRows = selectedDetail?.summary || [];
  const chartData = summaryRows.map(r => ({
    name: METHOD_SHORT[r.method] || r.method,
    top1: r.top1 ?? 0,
    top3: r.top3 ?? 0,
    mrr: r.mrr ?? 0,
    ndcg3: r.ndcg3 ?? 0,
    coverage: r.task_coverage ?? 0,
    falseExclusion: r.false_exclusion_rate ?? 0,
    latency: r.latency_p50_ms ?? 0,
  }));
  const ablationData = (selectedDetail?.scientific_summary?.ablation || []).map(a => ({
    name: METHOD_SHORT[a.method] || a.method,
    top1: a.top1 ?? 0,
    top3: a.top3 ?? 0,
    ndcg3: a.ndcg3 ?? 0,
  }));

  return (
    <div className="space-y-6">
      {/* A. Общий статус */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        {[
          { label: 'Всего', value: counts.total, color: 'text-slate-100' },
          { label: 'Запланировано', value: counts.planned, color: 'text-slate-300' },
          { label: 'Ожидают', value: counts.queued, color: 'text-amber-300' },
          { label: 'Выполняются', value: counts.running, color: 'text-sky-300' },
          { label: 'Завершены', value: counts.completed, color: 'text-emerald-300' },
          { label: 'Ошибки', value: counts.failed, color: 'text-rose-300' },
        ].map(card => (
          <div key={card.label} className="bg-slate-900/80 border border-slate-800 rounded-xl p-3.5">
            <div className="text-[11px] text-slate-400">{card.label}</div>
            <div className={`text-2xl font-bold mt-1 ${card.color}`}>{card.value}</div>
          </div>
        ))}
      </div>

      {error && (
        <div className="bg-rose-500/10 border border-rose-500/30 text-rose-200 rounded-xl px-4 py-3 text-sm flex items-center gap-2">
          <AlertTriangle size={16} />
          <span>{error}</span>
        </div>
      )}

      {/* Панель запуска */}
      <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div className="space-y-2">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <FlaskConical size={16} className="text-violet-400" />
            Запуск нового эксперимента (Ollama qwen3:4b + qwen3-embedding:0.6b)
          </div>
          <div className="flex flex-wrap gap-1.5">
            {['rule', 'embedding', 'hybrid', 'ml_logreg', 'gbdt_balanced', 'direct_llm', 'llm_semantic', 'llm_rag', 'full_hybrid'].map(m => (
              <button
                key={m}
                type="button"
                onClick={() => toggleMethod(m)}
                className={`px-2 py-1 text-[11px] rounded-md border transition ${
                  runMethods.includes(m)
                    ? 'bg-violet-600/30 border-violet-500 text-violet-100'
                    : 'bg-slate-800/60 border-slate-700 text-slate-400 hover:text-slate-200'
                }`}
              >
                {METHOD_SHORT[m] || m}
              </button>
            ))}
          </div>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <label className="text-xs text-slate-400 flex items-center gap-1.5">
            Задач:
            <input
              type="number"
              min={1}
              max={240}
              value={runLimit}
              onChange={e => setRunLimit(Math.max(1, Math.min(240, Number(e.target.value) || 10)))}
              className="w-16 bg-slate-800 border border-slate-700 rounded-md px-2 py-1 text-xs text-slate-100"
            />
          </label>
          <button
            type="button"
            onClick={() => void handleLaunch()}
            disabled={launching || runMethods.length === 0}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-violet-600 hover:bg-violet-500 disabled:opacity-50 text-xs font-medium text-white"
          >
            <Play size={13} /> {launching ? 'Запуск...' : 'Запустить'}
          </button>
          <button
            type="button"
            onClick={() => void loadList()}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 border border-slate-700"
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>
      </div>

      {/* B. Список экспериментов */}
      <div className="bg-slate-900/80 border border-slate-800 rounded-xl overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-800 text-sm font-semibold text-slate-100">
          История экспериментов
        </div>
        {loading && experiments.length === 0 ? (
          <div className="p-6 text-sm text-slate-400">Загрузка экспериментов...</div>
        ) : experiments.length === 0 ? (
          <div className="p-6 text-sm text-slate-400">Завершённых экспериментов пока нет.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-slate-800/50 text-slate-400">
                <tr>
                  <th className="text-left px-3 py-2">ID</th>
                  <th className="text-left px-3 py-2">Методы</th>
                  <th className="text-left px-3 py-2">Модель</th>
                  <th className="text-left px-3 py-2">Датасет</th>
                  <th className="text-left px-3 py-2">Статус</th>
                  <th className="text-left px-3 py-2">Длительность</th>
                  <th className="text-left px-3 py-2">Ключевой результат</th>
                  <th className="text-right px-3 py-2">Действия</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {experiments.map(exp => {
                  const st = STATUS_META[exp.status] || STATUS_META.planned;
                  const active = selectedId === exp.run_id;
                  return (
                    <tr
                      key={exp.run_id}
                      onClick={() => setSelectedId(exp.run_id)}
                      className={`cursor-pointer transition ${active ? 'bg-violet-600/15' : 'hover:bg-slate-800/40'}`}
                    >
                      <td className="px-3 py-2 font-mono text-slate-200">{exp.run_id}</td>
                      <td className="px-3 py-2 text-slate-300">{(exp.methods || []).length} методов</td>
                      <td className="px-3 py-2 text-slate-300">{exp.model || '—'}</td>
                      <td className="px-3 py-2 text-slate-400">{exp.dataset || '—'}</td>
                      <td className="px-3 py-2">
                        <span className={`inline-flex px-2 py-0.5 rounded-full border text-[10px] font-medium ${st.cls}`}>
                          {st.label}
                        </span>
                      </td>
                      <td className="px-3 py-2 font-mono text-slate-400">
                        {typeof exp.duration_seconds === 'number'
                          ? `${exp.duration_seconds.toFixed(1)} с`
                          : <span title={exp.duration_note || 'Длительность не сохранена'}>н/д</span>}
                      </td>
                      <td className="px-3 py-2 text-slate-200">{exp.key_result || '—'}</td>
                      <td className="px-3 py-2 text-right">
                        {(exp.status === 'running' || exp.status === 'queued') ? (
                          <button
                            type="button"
                            onClick={e => { e.stopPropagation(); void handleCancel(exp.run_id); }}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded bg-rose-500/20 text-rose-200 text-[10px]"
                          >
                            <XCircle size={12} /> Отменить
                          </button>
                        ) : exp.status === 'completed' ? (
                          <div className="inline-flex items-center gap-1">
                            <button
                              type="button"
                              onClick={e => { e.stopPropagation(); handleExport(exp.run_id, 'csv'); }}
                              className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-[10px]"
                              title="Скачать CSV"
                            >
                              <Download size={10} /> CSV
                            </button>
                            <button
                              type="button"
                              onClick={e => { e.stopPropagation(); handleExport(exp.run_id, 'html'); }}
                              className="inline-flex items-center gap-1 px-2 py-1 rounded bg-indigo-600/70 hover:bg-indigo-500 text-white text-[10px]"
                              title="Открыть отчёт и при необходимости сохранить его в PDF"
                            >
                              Отчёт
                            </button>
                          </div>
                        ) : (
                          <span className="text-slate-600">—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* C–F. Детали выбранного эксперимента */}
      {selectedDetail && (
        <div className="space-y-5">
          {/* C. Карточка эксперимента + экспорт */}
          <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-4 space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="text-sm font-semibold text-slate-100 font-mono">{selectedDetail.run_id}</div>
                <div className="text-xs text-slate-400 mt-0.5">
                  Датасет: {selectedDetail.dataset || '—'} · Задач: {selectedDetail.task_count ?? '—'} · Кандидатов: {selectedDetail.employee_count ?? '—'} · Seed: {selectedDetail.seed ?? '—'} · LLM: {selectedDetail.model || '—'} {selectedDetail.llm_prompt_version ? `(${selectedDetail.llm_prompt_version})` : ''}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleExport(selectedDetail.run_id, 'csv')}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200"
                >
                  <Download size={12} /> CSV
                </button>
                <button
                  type="button"
                  onClick={() => handleExport(selectedDetail.run_id, 'json')}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200"
                >
                  <Download size={12} /> JSON
                </button>
                <button
                  type="button"
                  onClick={() => handleExport(selectedDetail.run_id, 'html')}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-indigo-600/80 hover:bg-indigo-500 text-xs text-white"
                >
                  <Download size={12} /> Отчёт (HTML)
                </button>
              </div>
            </div>

            {selectedDetail.errors && selectedDetail.errors.length > 0 && (
              <div className="bg-amber-500/10 border border-amber-500/30 rounded-lg p-3 text-xs text-amber-200">
                <div className="font-medium mb-1">Ошибки в запуске ({selectedDetail.errors.length}):</div>
                <ul className="list-disc pl-4 space-y-0.5 max-h-28 overflow-y-auto">
                  {selectedDetail.errors.slice(0, 10).map((e, i) => (
                    <li key={i}>{e.method} · {e.task_id}: {e.error}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          {/* D. Сравнительная таблица */}
          {summaryRows.length > 0 && (
            <div className="bg-slate-900/80 border border-slate-800 rounded-xl overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-800 text-sm font-semibold text-slate-100">
                Сравнение алгоритмов
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="bg-slate-800/50 text-slate-400">
                    <tr>
                      <th className="text-left px-3 py-2">Метод</th>
                      <th className="text-right px-3 py-2">Top-1</th>
                      <th className="text-right px-3 py-2">Top-3</th>
                      <th className="text-right px-3 py-2">MRR</th>
                      <th className="text-right px-3 py-2">NDCG@3</th>
                      <th className="text-right px-3 py-2">Coverage</th>
                      <th className="text-right px-3 py-2">False Excl.</th>
                      <th className="text-right px-3 py-2">Latency p50 (ms)</th>
                      <th className="text-right px-3 py-2">Ошибки</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    {summaryRows.map(r => (
                      <tr key={r.method} className="hover:bg-slate-800/30">
                        <td className="px-3 py-2 font-medium text-slate-100">{METHOD_SHORT[r.method] || r.method}</td>
                        <td className="px-3 py-2 text-right font-mono text-slate-200">{fmt(r.top1)}</td>
                        <td className="px-3 py-2 text-right font-mono text-slate-200">{fmt(r.top3)}</td>
                        <td className="px-3 py-2 text-right font-mono text-slate-200">{fmt(r.mrr)}</td>
                        <td className="px-3 py-2 text-right font-mono text-violet-300">{fmt(r.ndcg3)}</td>
                        <td className="px-3 py-2 text-right font-mono text-slate-200">{fmt(r.task_coverage)}</td>
                        <td className="px-3 py-2 text-right font-mono text-slate-200">{fmt(r.false_exclusion_rate)}</td>
                        <td className="px-3 py-2 text-right font-mono text-slate-300">{fmt(r.latency_p50_ms, 1)}</td>
                        <td className="px-3 py-2 text-right font-mono text-slate-300">{r.errors ?? 0}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Графики */}
          {chartData.length > 0 && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-4">
                <div className="text-xs font-semibold text-slate-200 mb-3">1. Top-1 и Top-3 Accuracy</div>
                <ResponsiveContainer width="100%" height={220}>
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="name" tick={{ fill: '#94a3b8', fontSize: 10 }} />
                    <YAxis domain={[0, 1]} tick={{ fill: '#94a3b8', fontSize: 10 }} />
                    <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                    <Legend wrapperStyle={{ fontSize: 11 }} />
                    <Bar dataKey="top1" name="Top-1" fill="#8b5cf6" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="top3" name="Top-3" fill="#06b6d4" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>

              <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-4">
                <div className="text-xs font-semibold text-slate-200 mb-3">2. MRR и NDCG@3</div>
                <ResponsiveContainer width="100%" height={220}>
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="name" tick={{ fill: '#94a3b8', fontSize: 10 }} />
                    <YAxis domain={[0, 1]} tick={{ fill: '#94a3b8', fontSize: 10 }} />
                    <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                    <Legend wrapperStyle={{ fontSize: 11 }} />
                    <Bar dataKey="mrr" name="MRR" fill="#10b981" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="ndcg3" name="NDCG@3" fill="#f59e0b" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>

              <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-4">
                <div className="text-xs font-semibold text-slate-200 mb-3">3. Coverage и False Exclusion Rate</div>
                <ResponsiveContainer width="100%" height={220}>
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="name" tick={{ fill: '#94a3b8', fontSize: 10 }} />
                    <YAxis domain={[0, 1]} tick={{ fill: '#94a3b8', fontSize: 10 }} />
                    <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                    <Legend wrapperStyle={{ fontSize: 11 }} />
                    <Bar dataKey="coverage" name="Coverage" fill="#38bdf8" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="falseExclusion" name="False Excl." fill="#f43f5e" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>

              <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-4">
                <div className="text-xs font-semibold text-slate-200 mb-3">4. Latency p50 (ms)</div>
                <ResponsiveContainer width="100%" height={220}>
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="name" tick={{ fill: '#94a3b8', fontSize: 10 }} />
                    <YAxis tick={{ fill: '#94a3b8', fontSize: 10 }} />
                    <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                    <Bar dataKey="latency" name="Latency p50 (ms)" fill="#a855f7" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          )}

          {/* E. Абляционное исследование */}
          {ablationData.length > 0 && (
            <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-4">
              <div className="text-sm font-semibold text-slate-100 mb-3">
                5. Абляционное исследование вклада LLM, Semantic Search и RAG
              </div>
              <ResponsiveContainer width="100%" height={240}>
                <BarChart data={ablationData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="name" tick={{ fill: '#cbd5e1', fontSize: 11 }} />
                  <YAxis domain={[0, 1]} tick={{ fill: '#94a3b8', fontSize: 10 }} />
                  <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Bar dataKey="top1" name="Top-1" fill="#8b5cf6" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="top3" name="Top-3" fill="#06b6d4" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="ndcg3" name="NDCG@3" fill="#10b981" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}

          {/* F. Научный вывод */}
          {selectedDetail.scientific_summary?.has_results && (
            <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-4 space-y-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                <CheckCircle2 size={16} className="text-emerald-400" />
                Научный вывод (сформирован строго по данным эксперимента)
              </div>
              <p className="text-sm text-slate-200">{selectedDetail.scientific_summary.conclusion}</p>
              {selectedDetail.scientific_summary.limitations.length > 0 && (
                <div className="bg-slate-800/60 border border-slate-700/60 rounded-lg p-3">
                  <div className="flex items-center gap-1.5 text-xs font-medium text-amber-300 mb-1">
                    <Clock size={12} /> Ограничения и замечания
                  </div>
                  <ul className="list-disc pl-4 text-xs text-slate-300 space-y-0.5">
                    {selectedDetail.scientific_summary.limitations.map((lim, idx) => (
                      <li key={idx}>{lim}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
