import { useEffect } from 'react';
import { AlertTriangle } from 'lucide-react';

interface Props {
  open: boolean;
  title?: string;
  message: React.ReactNode;
  confirmText?: string;
  cancelText?: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/**
 * 通用确认弹窗：替代浏览器原生 confirm()，与项目设计语言一致。
 * 使用方式：通过 useConfirm() Hook 或直接受控渲染。
 */
export default function ConfirmDialog({
  open,
  title = '请确认',
  message,
  confirmText = '确定',
  cancelText = '取消',
  danger = false,
  onConfirm,
  onCancel,
}: Props) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCancel();
      else if (e.key === 'Enter') onConfirm();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onCancel, onConfirm]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center bg-black/30 backdrop-blur-[2px] p-4"
      onClick={onCancel}
    >
      <div
        role="dialog"
        aria-modal="true"
        className="w-full max-w-sm rounded-2xl bg-white border border-stone-200 shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-5 pt-5 pb-3 flex items-start gap-3">
          <div
            className={`shrink-0 w-9 h-9 rounded-full flex items-center justify-center ${
              danger ? 'bg-rose-50 text-rose-500' : 'bg-amber-50 text-amber-500'
            }`}
          >
            <AlertTriangle size={18} />
          </div>
          <div className="flex-1 min-w-0">
            <div className="text-sm font-bold text-stone-900">{title}</div>
            <div className="mt-1.5 text-xs text-stone-600 leading-relaxed break-words">
              {message}
            </div>
          </div>
        </div>
        <div className="px-5 pb-4 pt-2 flex items-center justify-end gap-2">
          <button
            onClick={onCancel}
            className="h-8 px-4 rounded-lg text-xs font-medium text-stone-600 hover:bg-stone-100 transition"
          >
            {cancelText}
          </button>
          <button
            autoFocus
            onClick={onConfirm}
            className={`h-8 px-4 rounded-lg text-xs font-semibold text-white transition ${
              danger
                ? 'bg-rose-500 hover:bg-rose-600'
                : 'bg-emerald-500 hover:bg-emerald-600'
            }`}
          >
            {confirmText}
          </button>
        </div>
      </div>
    </div>
  );
}
