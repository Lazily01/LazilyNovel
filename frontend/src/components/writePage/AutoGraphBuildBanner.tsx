import { CheckCircle2, Loader2 } from 'lucide-react';
import { useAutoGraphBuild } from './useAutoGraphBuild';

/**
 * 自动图谱构建进度条。
 * 写完一章切走时自动增量灌入图谱，顶部显示进度。
 * 不阻塞、不打断；完成后显示"已更新"3 秒消失。
 */
export default function AutoGraphBuildBanner({
  state,
}: {
  state: ReturnType<typeof useAutoGraphBuild>;
}) {
  if (!state.building && !state.justDone) return null;
  if (state.building) {
    return (
      <div className="w-full max-w-[760px] mx-auto px-6 md:px-12 pt-3">
        <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-2 flex items-center gap-2">
          <Loader2 size={12} className="animate-spin text-emerald-600 shrink-0" />
          <span className="text-[11px] text-emerald-900 flex-1 min-w-0 truncate">
            {state.message || '正在更新作品记忆…'}
          </span>
          <span className="text-[10px] text-emerald-700/70 tabular-nums shrink-0">{state.progress}%</span>
        </div>
        <div className="mt-1 h-0.5 bg-emerald-100 rounded-full overflow-hidden">
          <div
            className="h-full bg-emerald-500 transition-all"
            style={{ width: `${Math.max(2, state.progress)}%` }}
          />
        </div>
      </div>
    );
  }
  // justDone
  return (
    <div className="w-full max-w-[760px] mx-auto px-6 md:px-12 pt-3">
      <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-1.5 flex items-center gap-1.5 justify-center">
        <CheckCircle2 size={11} className="text-emerald-600" />
        <span className="text-[11px] text-emerald-800">作品记忆已更新</span>
      </div>
    </div>
  );
}
