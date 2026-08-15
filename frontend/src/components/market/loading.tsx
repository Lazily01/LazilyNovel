/**
 * 市场扫榜的加载动画组件。
 * 风格延续暖纸张 + 翠绿品牌色；动效克制，传达"正在做什么"。
 */
import { useEffect, useState } from 'react';
import { Radar, ScanLine } from 'lucide-react';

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

/**
 * 扫榜雷达动画：雷达扫描圈 + 状态文案逐条推进。
 * steps 依次高亮，全部完成后保持最后一帧直到数据返回。
 */
export function ScanProgress({ steps }: { steps: string[] }) {
  const [idx, setIdx] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => {
      setIdx((i) => Math.min(i + 1, steps.length - 1));
    }, 900);
    return () => clearInterval(timer);
  }, [steps.length]);

  return (
    <div className="flex flex-col items-center justify-center py-24 gap-8 animate-fade-in">
      <div className="relative w-28 h-28">
        {/* 雷达底盘 */}
        <div className="absolute inset-0 rounded-full border border-emerald-200/70" />
        <div className="absolute inset-4 rounded-full border border-emerald-200/50" />
        <div className="absolute inset-8 rounded-full border border-emerald-200/40" />
        <div className="absolute inset-[46px] rounded-full bg-emerald-500/90 shadow-[0_0_24px_rgba(16,185,129,0.35)]" />
        {/* 十字准线 */}
        <div className="absolute left-1/2 top-0 bottom-0 w-px bg-emerald-200/40" />
        <div className="absolute top-1/2 left-0 right-0 h-px bg-emerald-200/40" />
        {/* 扫描扇形（conic 渐变旋转） */}
        <div
          className="absolute inset-0 rounded-full animate-radar-sweep"
          style={{
            background:
              'conic-gradient(from 0deg, rgba(16,185,129,0.55) 0deg, rgba(16,185,129,0.12) 70deg, transparent 100deg)',
          }}
        />
        {/* 中心脉冲 */}
        <div className="absolute inset-0 rounded-full animate-radar-ping bg-emerald-500/20" />
        <Radar
          size={20}
          className="absolute inset-0 m-auto text-white drop-shadow"
          strokeWidth={2.2}
        />
      </div>

      <div className="flex flex-col items-center gap-2.5">
        {steps.map((step, i) => (
          <div
            key={step}
            className={`flex items-center gap-2.5 text-[13px] transition-all duration-500 ${
              i < idx
                ? 'text-stone-400'
                : i === idx
                  ? 'text-emerald-700 font-semibold'
                  : 'text-stone-300'
            }`}
          >
            <span
              className={`w-2 h-2 rounded-full transition-all duration-500 ${
                i < idx ? 'bg-emerald-500' : i === idx ? 'bg-emerald-500 animate-pulse ring-4 ring-emerald-100' : 'bg-stone-200'
              }`}
            />
            {step}
            {i < idx && <ScanLine size={12} className="text-emerald-400" />}
          </div>
        ))}
      </div>

      <style>{`
        @keyframes radar-sweep { to { transform: rotate(360deg); } }
        .animate-radar-sweep { animation: radar-sweep 2.4s linear infinite; }
        @keyframes radar-ping {
          0% { transform: scale(0.6); opacity: 0.7; }
          80%, 100% { transform: scale(1.6); opacity: 0; }
        }
        .animate-radar-ping { animation: radar-ping 1.8s cubic-bezier(0, 0, 0.2, 1) infinite; }
        @keyframes fade-in-up { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
        .animate-fade-in { animation: fade-in-up 0.35s ease-out both; }
      `}</style>
    </div>
  );
}

/**
 * LLM 拆解/生成的进度：翠绿进度条 + 阶段文案轮换。
 */
export function LLMProgress({ steps, intervalMs = 1400 }: { steps: string[]; intervalMs?: number }) {
  const [idx, setIdx] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => setIdx((i) => (i + 1) % steps.length), intervalMs);
    return () => clearInterval(timer);
  }, [steps.length, intervalMs]);

  return (
    <div className="flex flex-col items-center justify-center py-20 gap-7 animate-fade-in">
      <div className="w-64">
        <div className="h-1.5 rounded-full bg-stone-200/80 overflow-hidden">
          <div
            className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-emerald-600 animate-progress-flow"
          />
        </div>
      </div>
      <div className="flex items-center gap-2 text-[13px] text-stone-600 font-medium">
        <span className="flex gap-1">
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-dot [animation-delay:0ms]" />
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-dot [animation-delay:150ms]" />
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-dot [animation-delay:300ms]" />
        </span>
        <span key={idx} className="animate-step-text">{steps[idx]}</span>
      </div>

      <style>{`
        @keyframes progress-flow {
          0% { width: 6%; opacity: 0.85; }
          55% { width: 78%; opacity: 1; }
          100% { width: 96%; opacity: 0.85; }
        }
        .animate-progress-flow { animation: progress-flow 2.2s ease-in-out infinite; }
        @keyframes dot-pulse { 0%, 100% { transform: scale(0.7); opacity: 0.4; } 50% { transform: scale(1); opacity: 1; } }
        .animate-dot { animation: dot-pulse 0.9s ease-in-out infinite; }
        @keyframes step-text-in { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: none; } }
        .animate-step-text { display: inline-block; animation: step-text-in 0.4s ease-out both; }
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
