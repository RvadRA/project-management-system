import { useState, useEffect } from 'react';
import { Cpu, RefreshCw, History, CheckCircle, X, Sparkles, AlertTriangle, BarChart3 } from 'lucide-react';
import api from '../../api/client';
import { toast } from 'react-hot-toast';
import { useAuth } from '../../context/AuthContext';
import StaffingAnalyticsModal from './StaffingAnalyticsModal';

type AuxStatus = 'active_ml' | 'expert_baseline' | 'under_review' | 'heuristic_fallback' | 'unavailable';

interface ModelVersion {
  model_version_id: string;
  version_label: string;
  model_type: 'expert' | 'statistical' | 'fallback';
  algorithm: string;
  model_status: 'draft' | 'under_review' | 'approved' | 'active' | 'archived';
  sample_size: number;
  trained_at?: string;
  activated_at?: string;
  coefficients: Record<string, number>;
  metrics: Record<string, number>;
}

interface ModelComparison {
  comparison_result: string;
  metrics_diff: Record<string, number | null>;
  evaluated_at?: string;
  candidate_version: string;
  baseline_version: string;
}

interface ActiveModelInfo {
  model_version_id: string;
  model_name: string;
  version_label: string;
  model_type: 'expert' | 'statistical' | 'fallback';
  algorithm: string;
  sample_size: number;
  coefficients: Record<string, number>;
  intercept?: number;
}

const CRITERIA_INFO: Record<string, { label: string; desc: string }> = {
  K: { label: 'K (Навыки)', desc: 'Соответствие стека, min и preferred уровней' },
  P: { label: 'P (Проект/домен)', desc: 'Участие в проекте или совпадение домена' },
  T: { label: 'T (Тип задач)', desc: 'Опыт выполнения схожих задач' },
  Q: { label: 'Q (Качество)', desc: 'Оценки по завершённым проектам' },
  A: { label: 'A (Доступность)', desc: 'Загрузка за период и отпуска (0.5 prior без записей)' },
  D: { label: 'D (Сроки)', desc: 'Соблюдение дедлайнов по завершённым задачам' },
};

const STATUS_BADGE: Record<ModelVersion['model_status'], { label: string; className: string }> = {
  active: { label: 'Активная', className: 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30' },
  approved: { label: 'Одобрена', className: 'bg-sky-500/10 text-sky-300 border border-sky-500/30' },
  under_review: { label: 'На проверке (gate)', className: 'bg-amber-500/10 text-amber-300 border border-amber-500/30' },
  archived: { label: 'Архив', className: 'bg-slate-700/40 text-slate-400 border border-slate-600/40' },
  draft: { label: 'Черновик', className: 'bg-slate-800/60 text-slate-400 border border-slate-700/50' },
};

const AUX_STATUS_META: Record<AuxStatus, { label: string; className: string }> = {
  active_ml: { label: 'обученная ML-модель', className: 'text-emerald-300 border-emerald-500/30 bg-emerald-500/10' },
  expert_baseline: { label: 'экспертный baseline (не ML)', className: 'text-amber-300 border-amber-500/30 bg-amber-500/10' },
  under_review: { label: 'на проверке (gate) · работает fallback', className: 'text-amber-300 border-amber-500/30 bg-amber-500/10' },
  heuristic_fallback: { label: 'эвристический fallback (не ML)', className: 'text-slate-300 border-slate-600/50 bg-slate-800/60' },
  unavailable: { label: 'модель недоступна', className: 'text-rose-300 border-rose-500/30 bg-rose-500/10' },
};

export default function ModelRegistryBanner({ onModelChanged }: { onModelChanged?: () => void }) {
  const { user } = useAuth();
  const isAdmin = user?.role === 'ADMIN';

  const [activeModel, setActiveModel] = useState<ActiveModelInfo | null>(null);
  const [effortModel, setEffortModel] = useState<ActiveModelInfo | null>(null);
  const [effortStatus, setEffortStatus] = useState<AuxStatus>('heuristic_fallback');
  const [deadlineModel, setDeadlineModel] = useState<ActiveModelInfo | null>(null);
  const [deadlineStatus, setDeadlineStatus] = useState<AuxStatus>('heuristic_fallback');
  const [warnings, setWarnings] = useState<string[]>([]);
  const [comparisons, setComparisons] = useState<ModelComparison[]>([]);
  const [schemaVersions, setSchemaVersions] = useState<string[]>([]);
  const [selectedAlgo, setSelectedAlgo] = useState<'logistic_regression' | 'catboost'>('logistic_regression');
  const [dbLabel, setDbLabel] = useState<string | null>(null);
  const [versions, setVersions] = useState<ModelVersion[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [training, setTraining] = useState(false);
  const [trainingEffort, setTrainingEffort] = useState(false);
  const [showHistoryModal, setShowHistoryModal] = useState(false);
  const [showAnalyticsModal, setShowAnalyticsModal] = useState(false);
  const [activatingId, setActivatingId] = useState<string | null>(null);
  const [aiStatus, setAiStatus] = useState<{ chat_model?: string; embed_model?: string; available?: boolean } | null>(null);

  useEffect(() => {
    api.get('/ai/status/')
      .then((res) => {
        const d = res.data || {};
        setAiStatus({
          chat_model: d.chat_model || d.model || 'qwen3:4b',
          embed_model: d.embed_model || 'qwen3-embedding:0.6b',
          available: Boolean(d.available ?? d.ollama_available),
        });
      })
      .catch(() => {
        setAiStatus({ chat_model: 'qwen3:4b', embed_model: 'qwen3-embedding:0.6b', available: false });
      });
  }, []);

  const fetchModels = async () => {
    try {
      setLoading(true);
      setLoadError(null);
      const res = await api.get('/matching/staffing-models/');
      setActiveModel(res.data.active_model);
      setEffortModel(res.data.effort_model || null);
      setEffortStatus(res.data.effort_status || (res.data.effort_model ? 'active_ml' : 'heuristic_fallback'));
      setDeadlineModel(res.data.deadline_model || null);
      setDeadlineStatus(res.data.deadline_status || (res.data.deadline_model ? 'active_ml' : 'heuristic_fallback'));
      setWarnings(res.data.active_model_warnings || []);
      setComparisons(res.data.model_comparisons || []);
      setSchemaVersions(res.data.available_schema_versions || []);
      setDbLabel(res.data.db_label || null);
      setVersions(res.data.all_versions || []);
    } catch (e: unknown) {
      const detail = (e as { response?: { data?: { error?: string } } })?.response?.data?.error;
      setLoadError(detail || 'Реестр моделей AI Staffing недоступен.');
      setActiveModel(null);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    api.get('/matching/staffing-models/')
      .then((res) => {
        if (!active) return;
        setActiveModel(res.data.active_model);
        setEffortModel(res.data.effort_model || null);
        setEffortStatus(res.data.effort_status || (res.data.effort_model ? 'active_ml' : 'heuristic_fallback'));
        setDeadlineModel(res.data.deadline_model || null);
        setDeadlineStatus(res.data.deadline_status || (res.data.deadline_model ? 'active_ml' : 'heuristic_fallback'));
        setWarnings(res.data.active_model_warnings || []);
        setComparisons(res.data.model_comparisons || []);
        setSchemaVersions(res.data.available_schema_versions || []);
        setDbLabel(res.data.db_label || null);
        setVersions(res.data.all_versions || []);
        setLoadError(null);
      })
      .catch((e: unknown) => {
        if (!active) return;
        const detail = (e as { response?: { data?: { error?: string } } })?.response?.data?.error;
        setLoadError(detail || 'Реестр моделей AI Staffing недоступен.');
        setActiveModel(null);
      });
    return () => {
      active = false;
    };
  }, []);

  const handleTrain = async () => {
    if (!isAdmin) return;
    setTraining(true);
    try {
      const schemaVersion = schemaVersions.includes('v2.0-asof') ? 'v2.0-asof' : undefined;
      const res = await api.post('/matching/staffing-train/', {
        auto_activate: true,
        class_weight: 'balanced',
        calibrate: true,
        algorithm: selectedAlgo,
        ...(schemaVersion ? { feature_schema_version: schemaVersion } : {}),
      });
      if (res.data.single_class_warning) {
        toast(res.data.single_class_warning, { icon: '⚠️', duration: 8000 });
      }
      if (res.data.gate_passed === false) {
        toast(
          `Модель ${res.data.version_label} (${res.data.algorithm || selectedAlgo}) сохранена как 'under_review': Gate отклонил активацию (ROC-AUC: ${res.data.metrics?.roc_auc ?? 'н/д'}, ECE: ${res.data.metrics?.calibration_ece ?? 'н/д'}).`,
          { icon: '⚠️', duration: 7000 },
        );
      } else {
        toast.success(
          `Обучена и активирована ${res.data.version_label} (ROC-AUC: ${res.data.metrics?.roc_auc ?? 'н/д'}, ECE: ${res.data.metrics?.calibration_ece ?? 'н/д'})`,
          { duration: 5000 },
        );
      }
      await fetchModels();
      onModelChanged?.();
    } catch (e: unknown) {
      const msg = (e as { response?: { data?: { error?: string } } })?.response?.data?.error || 'Ошибка при обучении модели';
      toast.error(msg, { duration: 7000 });
    } finally {
      setTraining(false);
    }
  };

  const handleTrainEffort = async () => {
    if (!isAdmin) return;
    setTrainingEffort(true);
    try {
      const res = await api.post('/matching/staffing-train-effort/', { scope: 'both' });
      const eff = res.data.effort as { status?: string; version_label?: string; error?: string } | undefined;
      const dead = res.data.deadline as { status?: string; version_label?: string; error?: string } | undefined;
      const effOk = eff?.status === 'success';
      const deadOk = dead?.status === 'success';

      if (effOk && deadOk) {
        toast.success(`Обучение завершено: effort=${eff.version_label}, deadline=${dead.version_label}`);
      } else if (!effOk && !deadOk) {
        const reasons = [
          eff?.error ? `effort: ${eff.error}` : 'effort: ошибка',
          dead?.error ? `deadline: ${dead.error}` : 'deadline: ошибка',
        ].join(' | ');
        toast.error(`Обучение не выполнено — ${reasons}`, { duration: 8000 });
      } else {
        const okLabel = effOk ? `effort=${eff?.version_label}` : `deadline=${dead?.version_label}`;
        const failReason = !effOk ? `effort: ${eff?.error || 'ошибка'}` : `deadline: ${dead?.error || 'ошибка'}`;
        toast(`Частичный результат: ${okLabel}; ${failReason}`, { icon: '⚠️', duration: 8000 });
      }
      await fetchModels();
      onModelChanged?.();
    } catch (e: unknown) {
      const msg = (e as { response?: { data?: { error?: string } } })?.response?.data?.error;
      toast.error(msg || 'Не удалось обучить модели трудозатрат и сроков', { duration: 7000 });
    } finally {
      setTrainingEffort(false);
    }
  };

  const handleActivate = async (versionId: string) => {
    if (!isAdmin) return;
    setActivatingId(versionId);
    try {
      await api.post('/matching/staffing-activate/', { model_version_id: versionId });
      toast.success('Модель активирована');
      await fetchModels();
      onModelChanged?.();
    } catch {
      toast.error('Не удалось активировать версию');
    } finally {
      setActivatingId(null);
    }
  };

  if (loading && !activeModel && !loadError) {
    return (
      <div className="bg-slate-800/40 border border-slate-700/60 rounded-xl p-4 animate-pulse flex items-center gap-3">
        <Cpu className="w-5 h-5 text-indigo-400 animate-spin" />
        <span className="text-sm text-slate-300">Загрузка реестра моделей AI Staffing...</span>
      </div>
    );
  }

  if (loadError || !activeModel) {
    return (
      <div className="bg-rose-950/30 border border-rose-500/30 rounded-xl p-4 mb-6 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-start gap-2.5 text-xs text-rose-200">
          <AlertTriangle className="w-4 h-4 text-rose-400 flex-shrink-0 mt-0.5" />
          <div>
            <span className="font-semibold">Модель AI Staffing недоступна:</span>{' '}
            <span>{loadError || 'Активная модель не найдена.'}</span>
            <p className="text-[11px] text-rose-300/80 mt-0.5">
              Используйте режим «Эвристический подбор (веса w₁–w₅)» или инициализируйте схему ai_staffing.
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void fetchModels()}
          className="px-3 py-1.5 rounded-lg text-xs font-medium bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 flex items-center gap-1.5"
        >
          <RefreshCw className="w-3.5 h-3.5" /> Повторить
        </button>
      </div>
    );
  }

  const isStatistical = activeModel.model_type === 'statistical';
  const recMeta = isStatistical ? AUX_STATUS_META.active_ml : AUX_STATUS_META.expert_baseline;
  const effMeta = AUX_STATUS_META[effortStatus] ?? AUX_STATUS_META.heuristic_fallback;
  const deadMeta = AUX_STATUS_META[deadlineStatus] ?? AUX_STATUS_META.heuristic_fallback;

  return (
    <>
      <div className="bg-gradient-to-r from-slate-900 via-indigo-950/40 to-slate-900 border border-indigo-500/30 rounded-xl p-4 shadow-lg mb-6 backdrop-blur-sm">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className={`p-2.5 rounded-lg border ${
              isStatistical
                ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                : 'bg-amber-500/20 border-amber-500/40 text-amber-300'
            }`}>
              {isStatistical ? <Sparkles className="w-6 h-6" /> : <Cpu className="w-6 h-6" />}
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-base font-bold text-white tracking-wide">
                  Реестр моделей подбора:
                </span>
                <span className="text-sm font-semibold text-indigo-300 bg-indigo-500/10 px-2 py-0.5 rounded border border-indigo-500/20">
                  {activeModel.version_label}
                </span>
                <span className={`text-[11px] px-2 py-0.5 rounded-full font-medium border ${recMeta.className}`}>
                  {recMeta.label}
                </span>
                {dbLabel && (
                  <span className="text-[10px] font-mono px-2 py-0.5 rounded border border-slate-700 bg-slate-800/70 text-slate-400">
                    DB: {dbLabel}
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-400 mt-0.5">
                {isStatistical
                  ? `Обучена алгоритмом ${activeModel.algorithm} на ${activeModel.sample_size} исходах задач`
                  : 'Используются фиксированные экспертные веса (weighted sum) — обучение ML ещё не выполнено'}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setShowHistoryModal(true)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-700/80 border border-slate-700 transition"
            >
              <History className="w-3.5 h-3.5 text-slate-400" />
              Версии ({versions.length})
            </button>
            <button
              type="button"
              onClick={() => setShowAnalyticsModal(true)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-indigo-300 hover:text-white bg-indigo-500/10 hover:bg-indigo-500/20 border border-indigo-500/30 transition"
            >
              <BarChart3 className="w-3.5 h-3.5 text-indigo-400" />
              Аналитика
            </button>

            {isAdmin && (
              <>
                <select
                  value={selectedAlgo}
                  onChange={(e) => setSelectedAlgo(e.target.value as 'logistic_regression' | 'catboost')}
                  disabled={training}
                  title="Алгоритм обучения основной модели"
                  className="px-2.5 py-1.5 rounded-lg text-xs font-medium text-slate-200 bg-slate-800/80 border border-slate-700 outline-none focus:border-indigo-500"
                >
                  <option value="logistic_regression">LogReg (balanced)</option>
                  <option value="catboost">CatBoost (balanced)</option>
                </select>
                <button
                  type="button"
                  onClick={() => void handleTrainEffort()}
                  disabled={trainingEffort}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-slate-200 bg-slate-800/80 hover:bg-slate-700/80 border border-slate-700 disabled:opacity-50 transition"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${trainingEffort ? 'animate-spin' : ''}`} />
                  {trainingEffort ? 'Обучение...' : 'Effort/Deadline'}
                </button>
                <button
                  type="button"
                  onClick={() => void handleTrain()}
                  disabled={training}
                  className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-semibold text-white bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 shadow-md shadow-indigo-500/20 disabled:opacity-50 transition"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${training ? 'animate-spin' : ''}`} />
                  {training ? 'Обучение...' : 'Обучить на новых данных'}
                </button>
              </>
            )}
          </div>
        </div>

        {/* Явные статусы вспомогательных моделей и отдельных AI-компонентов */}
        <div className="mt-3 flex flex-wrap gap-2 text-[11px]">
          <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border ${effMeta.className}`}>
            <span className="font-semibold">Трудозатраты (Ridge):</span>
            {effortModel ? `${effortModel.version_label} · ` : ''}{effMeta.label}
          </span>
          <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border ${deadMeta.className}`}>
            <span className="font-semibold">Сроки (LogReg):</span>
            {deadlineModel ? `${deadlineModel.version_label} · ` : ''}{deadMeta.label}
          </span>
          <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border ${
            aiStatus?.available
              ? 'text-cyan-300 border-cyan-500/30 bg-cyan-500/10'
              : 'text-slate-300 border-slate-600/50 bg-slate-800/60'
          }`}>
            <span className="font-semibold">LLM (независимо от ML):</span>
            {aiStatus?.chat_model || 'qwen3:4b'} · {aiStatus?.available ? 'доступна (Ollama)' : 'недоступна (fallback)'}
          </span>
          <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border ${
            aiStatus?.available
              ? 'text-violet-300 border-violet-500/30 bg-violet-500/10'
              : 'text-slate-300 border-slate-600/50 bg-slate-800/60'
          }`}>
            <span className="font-semibold">Embeddings:</span>
            {aiStatus?.embed_model || 'qwen3-embedding:0.6b'}
          </span>
        </div>

        {/* Предупреждения о качестве активной ML-модели */}
        {warnings.length > 0 && (
          <div className="mt-3 space-y-1.5">
            {warnings.map((w, i) => (
              <div key={i} className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                <AlertTriangle className="w-4 h-4 text-amber-400 flex-shrink-0 mt-0.5" />
                <span>{w}</span>
              </div>
            ))}
          </div>
        )}

        {/* Фактические веса активной модели */}
        <div className="mt-3.5 pt-3 border-t border-slate-800/80">
          <div className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider mb-2 flex flex-wrap items-center justify-between gap-2">
            <span>Фактические веса активной модели ({activeModel.version_label}):</span>
            {activeModel.intercept !== undefined && (
              <span className="text-slate-500 font-mono">b₀: {activeModel.intercept.toFixed(3)}</span>
            )}
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-2">
            {Object.entries(CRITERIA_INFO).map(([code, info]) => {
              const weight = activeModel.coefficients[code] ?? 0;
              return (
                <div key={code} className="bg-slate-800/50 border border-slate-700/50 rounded-lg p-2 flex flex-col justify-between" title={info.desc}>
                  <span className="text-[11px] text-slate-400 truncate">{info.label}</span>
                  <div className="flex items-baseline justify-between mt-1">
                    <span className="text-sm font-bold font-mono text-white">
                      {weight >= 0 ? `+${weight.toFixed(3)}` : weight.toFixed(3)}
                    </span>
                    <span className="text-[10px] text-slate-500">{isStatistical ? 'β' : 'w'}</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {showAnalyticsModal && (
        <StaffingAnalyticsModal onClose={() => setShowAnalyticsModal(false)} />
      )}
      {/* Модальное окно истории версий и сравнений */}
      {showHistoryModal && (
        <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-xl max-w-2xl w-full p-5 shadow-2xl overflow-hidden flex flex-col max-h-[85vh]">
            <div className="flex items-center justify-between pb-3 border-b border-slate-800">
              <div className="flex items-center gap-2">
                <History className="w-5 h-5 text-indigo-400" />
                <h3 className="text-base font-bold text-white">Реестр версий моделей (Model Registry)</h3>
              </div>
              <button type="button" onClick={() => setShowHistoryModal(false)} className="text-slate-400 hover:text-white p-1 rounded-lg hover:bg-slate-800">
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="overflow-y-auto my-4 space-y-3 pr-1">
              {versions.map((ver) => {
                const isActive = ver.model_status === 'active';
                const isExp = ver.model_type === 'expert';
                const badge = STATUS_BADGE[ver.model_status] ?? STATUS_BADGE.draft;
                return (
                  <div
                    key={ver.model_version_id}
                    className={`p-3.5 rounded-lg border transition ${
                      isActive
                        ? 'bg-indigo-950/30 border-indigo-500/50 ring-1 ring-indigo-500/20'
                        : 'bg-slate-800/40 border-slate-700/60 hover:border-slate-600'
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-bold text-white">{ver.version_label}</span>
                        <span className={`text-[10px] px-2 py-0.5 rounded-full font-medium ${
                          isExp ? 'bg-amber-500/10 text-amber-300 border border-amber-500/20' : 'bg-indigo-500/10 text-indigo-300 border border-indigo-500/20'
                        }`}>
                          {isExp ? 'Экспертный baseline' : `ML · ${ver.algorithm}`}
                        </span>
                        <span className={`text-[10px] px-2 py-0.5 rounded-full font-semibold flex items-center gap-1 ${badge.className}`}>
                          {isActive && <CheckCircle className="w-3 h-3" />}
                          {badge.label}
                        </span>
                      </div>

                      {!isActive && isAdmin && (
                        <button
                          type="button"
                          onClick={() => void handleActivate(ver.model_version_id)}
                          disabled={activatingId === ver.model_version_id}
                          className="px-2.5 py-1 text-xs font-medium rounded-md bg-slate-700 hover:bg-indigo-600 text-slate-200 hover:text-white transition disabled:opacity-50"
                        >
                          {activatingId === ver.model_version_id ? 'Активация...' : 'Активировать'}
                        </button>
                      )}
                    </div>

                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs text-slate-400 mb-2">
                      <div>Обучено задач: <span className="text-white font-medium">{ver.sample_size}</span></div>
                      <div>ROC-AUC: <span className="text-white font-medium">{ver.metrics.roc_auc != null ? ver.metrics.roc_auc.toFixed(3) : 'н/д'}</span></div>
                      <div>Точность: <span className="text-white font-medium">{ver.metrics.accuracy != null ? `${(ver.metrics.accuracy * 100).toFixed(0)}%` : 'н/д'}</span></div>
                      <div>Brier: <span className="text-white font-medium">{ver.metrics.brier_score != null ? ver.metrics.brier_score.toFixed(3) : 'н/д'}</span></div>
                    </div>

                    <div className="flex flex-wrap gap-1.5 pt-1.5 border-t border-slate-700/40 text-[10px] font-mono">
                      {Object.entries(ver.coefficients).map(([c, val]) => (
                        <span key={c} className="bg-slate-900/60 px-1.5 py-0.5 rounded text-slate-300 border border-slate-700/40">
                          {c}: {val >= 0 ? `+${val.toFixed(2)}` : val.toFixed(2)}
                        </span>
                      ))}
                    </div>
                  </div>
                );
              })}

              {comparisons.length > 0 && (
                <div className="pt-3 border-t border-slate-800 space-y-2">
                  <h4 className="text-xs font-semibold text-slate-300 uppercase tracking-wider">История сравнений (Evaluation Gate)</h4>
                  {comparisons.map((cmp, idx) => (
                    <div key={idx} className="rounded-lg border border-slate-800 bg-slate-950/50 p-2.5 text-[11px] text-slate-300 flex flex-wrap items-center justify-between gap-2">
                      <span>
                        <strong className="text-white">{cmp.candidate_version}</strong> vs {cmp.baseline_version}
                      </span>
                      <span className="font-mono text-slate-400">
                        {cmp.comparison_result}
                        {cmp.metrics_diff?.auc_diff != null ? ` · ΔAUC ${cmp.metrics_diff.auc_diff >= 0 ? '+' : ''}${cmp.metrics_diff.auc_diff}` : ''}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="pt-3 border-t border-slate-800 flex justify-end">
              <button type="button" onClick={() => setShowHistoryModal(false)} className="px-4 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium transition">
                Закрыть
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
