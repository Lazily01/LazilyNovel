/** 生成中的进度块（规划 Tab 与材料 Tab 共用，消除重复 JSX）。

进度语义（2026-09 统一口径）：
- 有真实总量的流（短剧五件套，后端 progress 落库）传 `progress`，显示百分比条；
- 无真实总量的流（全书规划）传 `indeterminate`，绝不显示假百分比——
  只显示两态（连接中/生成中）+ 真实字数 + 已用时。
*/
import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';

interface Props {
  title: string;
  hint: string;
  /** 0-100，仅当后端有真实进度时传 */
  progress?: number;
  /** 无真实总量时传 true：显示流动条 + 已用时，不显示百分比 */
  indeterminate?: boolean;
  onAbort?: () => void;
  abortLabel?: string;
}

function fmtElapsed(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return m > 0 ? `${m} 分 ${s} 秒` : `${s} 秒`;
}

export function ProgressBlock({ title, hint, progress, indeterminate, onAbort, abortLabel }: Props) {
  const pct = progress === undefined ? undefined : Math.round(Math.min(progress, 100));
  const starting = pct !== undefined && pct < 5;
  // 两个调用口径等价：显式 indeterminate（“本流没有真实总量”），
  // 或后端压根没上报进度（不传 progress）。两者都不允许显示假百分比。
  const showIndeterminate = indeterminate === true || pct === undefined;
  // 已用时：挂载即计时，长任务（1-3 分钟）里给用户一个时间锚点
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const t = window.setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => window.clearInterval(t);
  }, []);

  return (
    <div className="flex flex-col items-center justify-center py-20 text-center">
      <Loader2 size={28} className="mb-4 animate-spin text-emerald-500" />
      {title && <div className="font-display text-base font-bold text-stone-800">{title}</div>}
      <p className="mt-2 text-xs text-stone-400">{hint}</p>
      <div className="mt-6 w-full max-w-sm">
        {showIndeterminate ? (
          <div className="h-2 w-full overflow-hidden rounded-full bg-stone-100">
            <div className="indeterminate-bar h-full w-1/3 rounded-full bg-gradient-to-r from-emerald-400 to-emerald-500" />
          </div>
        ) : (
          <div className="h-2 w-full overflow-hidden rounded-full bg-stone-100">
            <div
              className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-emerald-500 transition-all duration-700"
              style={{ width: `${starting ? 0 : Math.max(4, pct)}%` }}
            />
          </div>
        )}
        <div className="mt-1.5 text-[11px] font-medium text-stone-400">
          {showIndeterminate
            ? `已用时 ${fmtElapsed(elapsed)}`
            : starting ? '正在构思中…' : `已完成 ${pct}%`}
        </div>
      </div>
      {onAbort && (
        <button type="button" className="hv2-ghost mt-6" onClick={onAbort}>
          {abortLabel ?? '取消生成'}
        </button>
      )}
    </div>
  );
}
