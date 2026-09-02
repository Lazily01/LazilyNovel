/** 生成中的进度块（规划 Tab 与材料 Tab 共用，消除重复 JSX）。 */
import { Loader2 } from 'lucide-react';

interface Props {
  title: string;
  hint: string;
  progress: number;
  onAbort?: () => void;
  abortLabel?: string;
}

export function ProgressBlock({ title, hint, progress, onAbort, abortLabel }: Props) {
  const pct = Math.round(Math.min(progress, 100));
  const starting = pct < 5;
  return (
    <div className="flex flex-col items-center justify-center py-20 text-center">
      <Loader2 size={28} className="mb-4 animate-spin text-emerald-500" />
      {title && <div className="font-display text-base font-bold text-stone-800">{title}</div>}
      <p className="mt-2 text-xs text-stone-400">{hint}</p>
      <div className="mt-6 w-full max-w-sm">
        <div className="h-2 w-full overflow-hidden rounded-full bg-stone-100">
          <div
            className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-emerald-500 transition-all duration-700"
            style={{ width: `${starting ? 0 : Math.max(4, pct)}%` }}
          />
        </div>
        <div className="mt-1.5 text-[11px] font-medium text-stone-400">
          {starting ? '正在构思中…' : `已完成 ${pct}%`}
        </div>
      </div>
      {onAbort && (
        <button type="button" className="hv2-ghost mt-6" onClick={onAbort}>
          {abortLabel ?? '返回修改需求'}
        </button>
      )}
    </div>
  );
}
