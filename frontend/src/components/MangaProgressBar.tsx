/**
 * 漫画生成进度条 + 错误提示。
 * 都是纯展示组件，所有状态由 MangaPanel 主体计算后传入。
 */
import { Loader2, Square } from 'lucide-react';

interface ProgressProps {
  visible: boolean;
  statusMsg: string;
  current: number;
  total: number;
  stalled: boolean;
  stallSeconds: number;
  onAbort: () => void;
}

export function MangaProgressBar({
  visible,
  statusMsg,
  current,
  total,
  stalled,
  stallSeconds,
  onAbort,
}: ProgressProps) {
  if (!visible) return null;
  const safeTotal = Math.max(1, total);
  const ratio = Math.max(current / safeTotal, 0.02);

  return (
    <div className="px-5 py-4 border-b border-stone-200 bg-white">
      <div className="flex items-center justify-between text-xs mb-3 gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-stone-700 font-semibold truncate">{statusMsg}</span>
          {stalled && (
            <span
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-100 text-amber-600 text-[10px] font-medium whitespace-nowrap animate-pulse"
              title="图片服务响应较慢，正在继续等待（上游可能在排队）"
            >
              <Loader2 size={10} className="animate-spin" />
              等待中 {stallSeconds}s
            </span>
          )}
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button
            onClick={onAbort}
            className="flex items-center gap-1 px-3 py-1 text-[11px] font-medium rounded-full bg-rose-100 hover:bg-rose-200 text-rose-500 border border-rose-200 transition"
            title="停止生成漫画"
          >
            <Square size={10} />
            停止
          </button>
          <span className="text-emerald-600 font-mono font-bold">{Math.round((current / safeTotal) * 100)}%</span>
        </div>
      </div>
      <div className="w-full h-3 bg-stone-100 rounded-full overflow-hidden relative shadow-inner">
        <div
          className="h-full rounded-full transition-all duration-700 ease-out relative overflow-hidden"
          style={{
            width: `${ratio * 100}%`,
            background: 'linear-gradient(90deg, #10b981, #34d399, #6ee7b7)',
            boxShadow: '0 0 14px rgba(16, 185, 129, 0.28)',
          }}
        >
          <div
            className="absolute inset-0 animate-[barbershop_1s_linear_infinite]"
            style={{
              backgroundImage:
                'repeating-linear-gradient(115deg, transparent, transparent 8px, rgba(255,255,255,0.35) 8px, rgba(255,255,255,0.35) 16px)',
            }}
          />
        </div>
      </div>
      <div className="flex justify-between mt-2 text-[10px] text-slate-400">
        {Array.from({ length: total }, (_, i) => (
          <span key={i} className={i < current ? 'text-emerald-600 font-bold' : ''}>
            {i + 1}
          </span>
        ))}
      </div>
    </div>
  );
}

export function MangaErrorBanner({ message }: { message: string | null | undefined }) {
  if (!message) return null;
  return (
    <div className="mx-3 md:mx-5 mt-3 px-4 py-3 rounded-2xl bg-rose-100/80 backdrop-blur border border-rose-200 text-rose-600 text-sm flex items-start gap-2">
      <span className="shrink-0 mt-0.5 text-base">⚠️</span>
      <div>
        <div className="font-semibold mb-0.5">生成出错</div>
        <div className="text-xs text-rose-500">{message}</div>
      </div>
    </div>
  );
}
