import { useState } from 'react';
import { X, Award } from 'lucide-react';
import api from '../../api/client';
import { toast } from 'react-hot-toast';

interface TaskAcceptanceModalProps {
  task: {
    id: number;
    name: string;
    estimated_hours?: number;
    assigned_to_name?: string;
  };
  isOpen: boolean;
  onClose: () => void;
  onSuccess: (accepted: boolean, comment: string) => void | Promise<void>;
}

export default function TaskAcceptanceModal({
  task,
  isOpen,
  onClose,
  onSuccess,
}: TaskAcceptanceModalProps) {
  const [accepted, setAccepted] = useState(true);
  const [qualityScore, setQualityScore] = useState(90);
  const [criticalDefects, setCriticalDefects] = useState(0);
  const [totalDefects, setTotalDefects] = useState(0);
  const [reworkCount, setReworkCount] = useState(0);
  const [actualHours, setActualHours] = useState(task.estimated_hours || 8);
  const [comment, setComment] = useState('');
  const [submitting, setSubmitting] = useState(false);

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    try {
      // 1. Фиксация исхода в схеме ai_staffing для будущего обучения моделей
      await api.post('/matching/staffing-outcome/', {
        task_id: task.id,
        accepted,
        quality_score: qualityScore,
        critical_defects: criticalDefects,
        total_defects: totalDefects,
        rework_count: reworkCount,
        actual_effort_hours: actualHours,
        comment: comment.trim(),
      });

      toast.success(
        accepted
          ? 'Результат приёмки зафиксирован в аналитической базе!'
          : 'Возврат на доработку зафиксирован в аналитической базе!'
      );
      await onSuccess(accepted, comment.trim());
      onClose();
    } catch (e: any) {
      console.error('Failed to record outcome:', e);
      toast.error('Не удалось сохранить результаты приёмки');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-slate-900 border border-slate-700 rounded-xl max-w-lg w-full p-6 shadow-2xl overflow-hidden animate-in fade-in zoom-in-95 duration-150">
        <div className="flex items-center justify-between pb-3 border-b border-slate-800">
          <div className="flex items-center gap-2">
            <Award className="w-5 h-5 text-indigo-400" />
            <h3 className="text-base font-bold text-white">Приёмка задачи и оценка качества</h3>
          </div>
          <button 
            onClick={onClose}
            className="text-slate-400 hover:text-white p-1 rounded-lg hover:bg-slate-800"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <p className="text-xs text-slate-400 mt-2 mb-4">
          Задача: <span className="font-semibold text-slate-200">«{task.name}»</span>
          {task.assigned_to_name && ` (Исполнитель: ${task.assigned_to_name})`}.
          <br />
          Данные приёмки будут использованы AI-системой для адаптивного обучения весов подбора.
        </p>

        <form onSubmit={handleSubmit} className="space-y-4">
          {/* Статус приёмки */}
          <div className="flex items-center gap-4 bg-slate-800/40 p-3 rounded-lg border border-slate-700/50">
            <span className="text-xs font-medium text-slate-300">Решение:</span>
            <label className="flex items-center gap-1.5 cursor-pointer text-xs">
              <input
                type="radio"
                name="accepted"
                checked={accepted}
                onChange={() => setAccepted(true)}
                className="text-indigo-600 focus:ring-indigo-500"
              />
              <span className="text-emerald-400 font-semibold">Принята</span>
            </label>
            <label className="flex items-center gap-1.5 cursor-pointer text-xs">
              <input
                type="radio"
                name="accepted"
                checked={!accepted}
                onChange={() => setAccepted(false)}
                className="text-rose-600 focus:ring-rose-500"
              />
              <span className="text-rose-400 font-semibold">Отклонена / На доработку</span>
            </label>
          </div>

          {/* Оценка качества */}
          <div>
            <div className="flex justify-between text-xs mb-1">
              <span className="text-slate-300 font-medium">Оценка качества выполнения:</span>
              <span className="font-bold font-mono text-indigo-400">{qualityScore}%</span>
            </div>
            <input
              type="range"
              min="0"
              max="100"
              value={qualityScore}
              onChange={(e) => setQualityScore(Number(e.target.value))}
              className="w-full accent-indigo-500 cursor-pointer"
            />
          </div>

          {/* Дефекты и переделки */}
          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Критические баги</label>
              <input
                type="number"
                min="0"
                value={criticalDefects}
                onChange={(e) => setCriticalDefects(Math.max(0, Number(e.target.value)))}
                className="w-full bg-slate-800 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Всего дефектов</label>
              <input
                type="number"
                min="0"
                value={totalDefects}
                onChange={(e) => setTotalDefects(Math.max(0, Number(e.target.value)))}
                className="w-full bg-slate-800 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Возвратов на доработку</label>
              <input
                type="number"
                min="0"
                value={reworkCount}
                onChange={(e) => setReworkCount(Math.max(0, Number(e.target.value)))}
                className="w-full bg-slate-800 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white"
              />
            </div>
          </div>

          {/* Фактические трудозатраты */}
          <div>
            <label className="block text-xs text-slate-300 mb-1">Фактические часы (план: {task.estimated_hours || 8} ч)</label>
            <input
              type="number"
              step="0.5"
              min="0.5"
              value={actualHours}
              onChange={(e) => setActualHours(Number(e.target.value))}
              className="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-white"
            />
          </div>

          {/* Комментарий */}
          <div>
            <label className="block text-xs text-slate-300 mb-1">Комментарий приёмки</label>
            <textarea
              rows={2}
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              placeholder="Код прошёл review, требования соблюдены..."
              className="w-full bg-slate-800 border border-slate-700 rounded-lg p-2.5 text-xs text-white placeholder-slate-500 resize-none"
            />
          </div>

          <div className="pt-3 border-t border-slate-800 flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-medium transition"
            >
              Отмена
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold shadow-md disabled:opacity-50 transition"
            >
              {submitting ? 'Сохранение...' : 'Подтвердить и закрыть задачу'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
