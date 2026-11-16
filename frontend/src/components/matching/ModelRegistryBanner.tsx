import { useState, useEffect } from 'react';
import { Cpu, RefreshCw, History, CheckCircle, X, Sparkles } from 'lucide-react';
import api from '../../api/client';
import { toast } from 'react-hot-toast';
import { useAuth } from '../../context/AuthContext';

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

const CRITERIA_INFO: Record<string, { label: string; desc: string; color: string }> = {
  K: { label: 'K (Навыки)', desc: 'Соответствие стека и уровней владения', color: 'from-blue-500 to-indigo-500' },
  P: { label: 'P (Проект)', desc: 'Знакомство с проектом и его архитектурой', color: 'from-indigo-500 to-purple-500' },
  T: { label: 'T (Тип задач)', desc: 'Опыт выполнения схожих задач', color: 'from-purple-500 to-pink-500' },
  Q: { label: 'Q (Качество)', desc: 'История сдачи без дефектов и переделок', color: 'from-emerald-500 to-teal-500' },
  A: { label: 'A (Доступность)', desc: 'Текущая загрузка и отсутствие отпусков', color: 'from-amber-500 to-orange-500' },
  D: { label: 'D (Сроки)', desc: 'Точность оценок и соблюдение дедлайнов', color: 'from-cyan-500 to-blue-500' },
};

export default function ModelRegistryBanner({ onModelChanged }: { onModelChanged?: () => void }) {
  const { user } = useAuth();
  const isAdmin = user?.role === 'ADMIN';

  const [activeModel, setActiveModel] = useState<ActiveModelInfo | null>(null);
  const [versions, setVersions] = useState<ModelVersion[]>([]);
  const [loading, setLoading] = useState(false);
  const [training, setTraining] = useState(false);
  const [showHistoryModal, setShowHistoryModal] = useState(false);
  const [activatingId, setActivatingId] = useState<string | null>(null);

  const fetchModels = async () => {
    try {
      setLoading(true);
      const res = await api.get('/matching/staffing-models/');
      setActiveModel(res.data.active_model);
      setVersions(res.data.all_versions || []);
    } catch (e: any) {
      console.error('Failed to load staffing models:', e);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchModels();
  }, []);

  const handleTrain = async () => {
    if (!isAdmin) {
      toast.error('Обучение моделей доступно только администратору.');
      return;
    }
    setTraining(true);
    try {
      const res = await api.post('/matching/staffing-train/', { auto_activate: true });
      if (res.data.gate_passed === false) {
        toast(
          `Модель ${res.data.version_label} обучена, но автоактивация отклонена Model Evaluation Gate: ROC-AUC (${res.data.metrics?.roc_auc}) ниже активной модели. Модель сохранена как 'under_review'.`,
          { icon: '⚠️', duration: 7000 }
        );
      } else {
        toast.success(
          `Обучена и активирована новая модель ${res.data.version_label}! ROC-AUC: ${res.data.metrics?.roc_auc ?? 'н/д'}`,
          { duration: 5000 }
        );
      }
      await fetchModels();
      if (onModelChanged) onModelChanged();
    } catch (e: any) {
      const msg = e.response?.data?.error || 'Ошибка при обучении модели';
      toast.error(msg);
    } finally {
      setTraining(false);
    }
  };

  const handleActivate = async (versionId: string) => {
    if (!isAdmin) {
      toast.error('Управление версиями моделей доступно только администратору.');
      return;
    }
    setActivatingId(versionId);
    try {
      await api.post('/matching/staffing-activate/', { model_version_id: versionId });
      toast.success('Модель успешно активирована!');
      await fetchModels();
      if (onModelChanged) onModelChanged();
    } catch (e: any) {
      toast.error('Не удалось активировать версию');
    } finally {
      setActivatingId(null);
    }
  };

  if (!activeModel && loading) {
    return (
      <div className="bg-slate-800/40 border border-slate-700/60 rounded-xl p-4 animate-pulse flex items-center gap-3">
        <Cpu className="w-5 h-5 text-indigo-400 animate-spin" />
        <span className="text-sm text-slate-300">Загрузка интеллектуальной модели подбора...</span>
      </div>
    );
  }

  if (!activeModel) return null;

  const isStatistical = activeModel.model_type === 'statistical';

  return (
    <>
      <div className="bg-gradient-to-r from-slate-900 via-indigo-950/40 to-slate-900 border border-indigo-500/30 rounded-xl p-4 shadow-lg mb-6 backdrop-blur-sm">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className={`p-2.5 rounded-lg border ${
              isStatistical 
                ? 'bg-indigo-500/20 border-indigo-500/40 text-indigo-300' 
                : 'bg-amber-500/20 border-amber-500/40 text-amber-300'
            }`}>
              {isStatistical ? <Sparkles className="w-6 h-6 animate-pulse" /> : <Cpu className="w-6 h-6" />}
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-base font-bold text-white tracking-wide">
                  Интеллектуальная модель подбора:
                </span>
                <span className="text-sm font-semibold text-indigo-300 bg-indigo-500/10 px-2 py-0.5 rounded border border-indigo-500/20">
                  {activeModel.version_label}
                </span>
                <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                  isStatistical 
                    ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30' 
                    : 'bg-amber-500/10 text-amber-400 border border-amber-500/30'
                }`}>
                  {isStatistical ? 'Статистическая ML (обученная)' : 'Экспертная модель'}
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-0.5">
                {isStatistical
                  ? `Веса рассчитаны логистической регрессией на основе ${activeModel.sample_size} завершённых задач`
                  : 'Используются базовые экспертные веса до накопления достаточной выборки'}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={() => setShowHistoryModal(true)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-700/80 border border-slate-700 transition"
              title="История версий и откат"
            >
              <History className="w-3.5 h-3.5 text-slate-400" />
              Версии ({versions.length})
            </button>

            {isAdmin && (
              <button
                onClick={handleTrain}
                disabled={training}
                className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-semibold text-white bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 shadow-md shadow-indigo-500/20 disabled:opacity-50 transition"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${training ? 'animate-spin' : ''}`} />
                {training ? 'Обучение...' : 'Обучить на новых данных'}
              </button>
            )}
          </div>
        </div>

        {/* Текущие веса K, P, T, Q, A, D */}
        <div className="mt-3.5 pt-3 border-t border-slate-800/80">
          <div className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider mb-2 flex items-center justify-between">
            <span>Адаптивные веса критериев влияния на успех проекта:</span>
            {activeModel.intercept !== undefined && (
              <span className="text-slate-500 font-mono">b₀ (свободный член): {activeModel.intercept.toFixed(3)}</span>
            )}
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-2">
            {Object.entries(CRITERIA_INFO).map(([code, info]) => {
              const weight = activeModel.coefficients[code] ?? 0;
              return (
                <div 
                  key={code}
                  className="bg-slate-800/50 border border-slate-700/50 rounded-lg p-2 flex flex-col justify-between"
                  title={info.desc}
                >
                  <span className="text-[11px] text-slate-400 truncate">{info.label}</span>
                  <div className="flex items-baseline justify-between mt-1">
                    <span className="text-sm font-bold font-mono text-white">
                      {weight >= 0 ? `+${weight.toFixed(3)}` : weight.toFixed(3)}
                    </span>
                    <span className="text-[10px] text-slate-500">β</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {/* Модальное окно истории версий и отката */}
      {showHistoryModal && (
        <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-xl max-w-2xl w-full p-5 shadow-2xl overflow-hidden flex flex-col max-h-[85vh]">
            <div className="flex items-center justify-between pb-3 border-b border-slate-800">
              <div className="flex items-center gap-2">
                <History className="w-5 h-5 text-indigo-400" />
                <h3 className="text-base font-bold text-white">Реестр версий моделей (Model Registry)</h3>
              </div>
              <button 
                onClick={() => setShowHistoryModal(false)}
                className="text-slate-400 hover:text-white p-1 rounded-lg hover:bg-slate-800"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="overflow-y-auto my-4 space-y-3 pr-1">
              {versions.map((ver) => {
                const isActive = ver.model_status === 'active';
                const isExp = ver.model_type === 'expert';
                return (
                  <div 
                    key={ver.model_version_id}
                    className={`p-3.5 rounded-lg border transition ${
                      isActive 
                        ? 'bg-indigo-950/30 border-indigo-500/50 ring-1 ring-indigo-500/20' 
                        : 'bg-slate-800/40 border-slate-700/60 hover:border-slate-600'
                    }`}
                  >
                    <div className="flex items-center justify-between mb-2">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-bold text-white">{ver.version_label}</span>
                        <span className={`text-[10px] px-2 py-0.5 rounded-full font-medium ${
                          isExp 
                            ? 'bg-amber-500/10 text-amber-300 border border-amber-500/20' 
                            : 'bg-indigo-500/10 text-indigo-300 border border-indigo-500/20'
                        }`}>
                          {isExp ? 'Экспертная' : 'Статистическая ML'}
                        </span>
                        {isActive && (
                          <span className="text-[10px] bg-emerald-500/10 text-emerald-400 border border-emerald-500/30 px-2 py-0.5 rounded-full font-semibold flex items-center gap-1">
                            <CheckCircle className="w-3 h-3" /> Активная
                          </span>
                        )}
                      </div>

                      {!isActive && isAdmin && (
                        <button
                          onClick={() => handleActivate(ver.model_version_id)}
                          disabled={activatingId === ver.model_version_id}
                          className="px-2.5 py-1 text-xs font-medium rounded-md bg-slate-700 hover:bg-indigo-600 text-slate-200 hover:text-white transition disabled:opacity-50"
                        >
                          {activatingId === ver.model_version_id ? 'Активация...' : 'Активировать (откат)'}
                        </button>
                      )}
                    </div>

                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs text-slate-400 mb-2">
                      <div>Обучено задач: <span className="text-white font-medium">{ver.sample_size}</span></div>
                      <div>ROC-AUC: <span className="text-white font-medium">{ver.metrics.roc_auc ? ver.metrics.roc_auc.toFixed(3) : 'н/д'}</span></div>
                      <div>Точность: <span className="text-white font-medium">{ver.metrics.accuracy ? `${(ver.metrics.accuracy * 100).toFixed(0)}%` : 'н/д'}</span></div>
                      <div>Brier: <span className="text-white font-medium">{ver.metrics.brier_score ? ver.metrics.brier_score.toFixed(3) : 'н/д'}</span></div>
                    </div>

                    {/* Мини-сетка коэффициентов */}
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
            </div>

            <div className="pt-3 border-t border-slate-800 flex justify-end">
              <button
                onClick={() => setShowHistoryModal(false)}
                className="px-4 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium transition"
              >
                Закрыть
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
