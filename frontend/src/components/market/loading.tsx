/**
 * 市场扫榜的加载动画组件。
 * 风格延续暖纸张 + 翠绿品牌色；动效克制，传达"正在做什么"。
 * 进度一律真实：单次 LLM/接口请求拿不到真实进度时用 HonestProgress（真实计时），
 * 不伪造百分比、不循环假文案。
 */
import { useEffect, useState } from 'react';

/** 按钮内小 spinner */
export function Spinner({ size = 14 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      className="animate-spin"
      aria-hidden
    >
      <circle cx="12" cy="12" r="10" stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" />
      <path
        d="M12 2a10 10 0 0 1 10 10"
        stroke="currentColor"
        strokeWidth="3"
        strokeLinecap="round"
      />
    </svg>
  );
}

/** 真实已用秒数（挂在组件上就每秒自增；卸载即停）。
 *
 * startedAt：任务真正的开始时间戳。切页面回来组件会重新挂载，
 * 不传就等于「刚跑了 2 秒」——明明已经跑了 10 秒，进度看着像倒退。
 */
export function useElapsed(startedAt?: number): number {
  const [elapsed, setElapsed] = useState(() =>
    startedAt ? Math.max(0, Math.floor((Date.now() - startedAt) / 1000)) : 0,
  );
  useEffect(() => {
    const t0 = startedAt ?? Date.now();
    setElapsed(Math.max(0, Math.floor((Date.now() - t0) / 1000)));
    const timer = setInterval(
      () => setElapsed(Math.max(0, Math.floor((Date.now() - t0) / 1000))),
      1000,
    );
    return () => clearInterval(timer);
  }, [startedAt]);
  return elapsed;
}

/**
 * 诚实进度：单次 LLM 请求无法得知真实进度时，不伪造百分比/不循环文案，
 * 只显示「正在做什么」+ 真实已用时长。
 *
 * compact：贴在骨架屏/列表上方用的一行版（不占满整屏，避免两个加载指示打架）。
 */
export function HonestProgress({ text, compact = false }: { text: string; compact?: boolean }) {
  const elapsed = useElapsed();

  if (compact) {
    return (
      <div className="flex items-center gap-2 px-1 py-2 text-[12px] text-stone-600">
        <Spinner size={13} />
        <span className="font-medium">{text}</span>
        <span className="text-[11px] text-stone-400 tabular-nums">已进行 {elapsed} 秒</span>
      </div>
    );
  }

  return (
    <div className="flex flex-col items-center justify-center py-20 gap-6 animate-fade-in">
      <Spinner size={22} />
      <div className="flex flex-col items-center gap-2">
        <div className="text-[13.5px] text-stone-700 font-medium">{text}</div>
        <div className="text-[11.5px] text-stone-400 font-variant-numeric tabular-nums">
          已进行 {elapsed} 秒{elapsed >= 60 ? `（约 ${Math.floor(elapsed / 60)} 分钟）` : ''}
        </div>
      </div>
      <style>{`
        @keyframes fade-in-up { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
        .animate-fade-in { animation: fade-in-up 0.35s ease-out both; }
      `}</style>
    </div>
  );
}

/** 表格骨架屏（shimmer） */
export function SkeletonTable({ rows = 8 }: { rows?: number }) {
  return (
    <div className="space-y-0 animate-fade-in" aria-label="加载中">
      {Array.from({ length: rows }).map((_, i) => (
        <div
          key={i}
          className="flex items-center gap-4 px-3 py-3.5 border-b border-stone-100 animate-shimmer-row"
          style={{ animationDelay: `${i * 60}ms` }}
        >
          <div className="w-6 h-4 rounded bg-stone-200/80" />
          <div className="flex-1 space-y-1.5">
            <div className="h-3.5 rounded bg-stone-200/80" style={{ width: `${62 - (i % 3) * 8}%` }} />
            <div className="h-2.5 rounded bg-stone-100" style={{ width: '32%' }} />
          </div>
          <div className="w-14 h-3.5 rounded bg-stone-100" />
          <div className="w-12 h-3.5 rounded bg-stone-100" />
          <div className="w-10 h-3.5 rounded bg-stone-100" />
        </div>
      ))}
      <style>{`
        @keyframes shimmer-row { from { opacity: 0.35; } to { opacity: 1; } }
        .animate-shimmer-row { animation: shimmer-row 0.9s ease-in-out infinite alternate; }
      `}</style>
    </div>
  );
}

/** 候选卡片骨架屏（3 张 shimmer 卡片） */
export function SkeletonCandidates() {
  return (
    <div className="grid grid-cols-1 md:grid-cols-3 gap-5 animate-fade-in">
      {[0, 1, 2].map((i) => (
        <div
          key={i}
          className="rounded-xl border border-stone-200 bg-white p-5 animate-shimmer-card"
          style={{ animationDelay: `${i * 120}ms` }}
        >
          <div className="h-4 w-16 rounded bg-emerald-100 mb-4" />
          <div className="h-5 w-3/4 rounded bg-stone-200/80 mb-2" />
          <div className="h-3.5 w-full rounded bg-stone-100 mb-4" />
          <div className="h-3 w-full rounded bg-stone-100 mb-2" />
          <div className="h-3 w-5/6 rounded bg-stone-100 mb-2" />
          <div className="h-3 w-2/3 rounded bg-stone-100 mb-4" />
          <div className="border-t border-dashed border-stone-200 pt-3 space-y-2">
            <div className="h-3 w-4/5 rounded bg-stone-100" />
            <div className="h-3 w-3/5 rounded bg-stone-100" />
          </div>
        </div>
      ))}
      <style>{`
        @keyframes shimmer-card { from { opacity: 0.4; } to { opacity: 1; } }
        .animate-shimmer-card { animation: shimmer-card 1s ease-in-out infinite alternate; }
      `}</style>
    </div>
  );
}
