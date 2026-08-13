/**
 * 首页统计图表区：StatCard（卡片）+ TrendChart（折线）+ Heatmap（热力图）。
 * 这三个组件都接收纯数据 props，无任何业务副作用，可独立测试。
 */
import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Target, TrendingUp } from 'lucide-react';

interface StatCardProps {
  label: string;
  value: string | number;
  unit?: string;
  hint?: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
}

export function StatCard({ label, value, unit, hint, icon: Icon }: StatCardProps) {
  return (
    <div className="surface px-4 py-3.5">
      <div className="flex items-center justify-between mb-2.5 gap-2">
        <span className="text-xs font-medium text-stone-500 whitespace-nowrap truncate">{label}</span>
        <Icon size={14} className="text-stone-400 shrink-0" />
      </div>
      <div className="flex items-baseline gap-1">
        <span className="text-2xl font-black text-stone-900 tabular-nums">{value}</span>
        {unit && <span className="text-xs text-stone-500">{unit}</span>}
      </div>
      {hint && <div className="mt-1 text-[11px] text-stone-400">{hint}</div>}
    </div>
  );
}

interface TrendChartProps {
  data: { date: string; chars: number }[];
  className?: string;
}

export function TrendChart({ data, className = '' }: TrendChartProps) {
  const formatted = data.map((d) => ({ ...d, label: d.date.slice(5).replace('-', '/') }));
  const total = data.reduce((s, x) => s + x.chars, 0);
  const hasActivity = data.some((point) => point.chars > 0);
  return (
    <div className={`surface flex min-h-[220px] flex-col p-4 sm:p-5 ${className}`}>
      <div className="flex items-center justify-between mb-3 shrink-0">
        <div>
          <div className="text-xs font-medium text-stone-500">近 7 天字数</div>
          <div className="mt-1 flex items-baseline gap-1">
            <span className="text-2xl font-black text-stone-900 tabular-nums">{total.toLocaleString()}</span>
            <span className="text-xs text-stone-500">字</span>
          </div>
        </div>
        <span className="text-[11px] text-stone-400 inline-flex items-center gap-1">
          <TrendingUp size={11} /> 写作趋势
        </span>
      </div>
      <div className="flex min-h-[140px] flex-1 items-center">
        {hasActivity ? (
          <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 640, height: 140 }}>
            <AreaChart data={formatted} margin={{ top: 8, right: 4, bottom: 0, left: -24 }}>
              <defs>
                <linearGradient id="chartGreen" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#10b981" stopOpacity={0.3} />
                  <stop offset="100%" stopColor="#10b981" stopOpacity={0} />
                </linearGradient>
              </defs>
              <XAxis dataKey="label" tickLine={false} axisLine={false} tick={{ fontSize: 10, fill: '#a1a1aa' }} />
              <YAxis tickLine={false} axisLine={false} tick={{ fontSize: 10, fill: '#a1a1aa' }} width={32} />
              <Tooltip
                cursor={{ stroke: '#e7e5e4', strokeWidth: 1 }}
                contentStyle={{
                  background: '#fff',
                  border: '1px solid #e7e5e4',
                  borderRadius: 8,
                  fontSize: 12,
                  padding: '6px 10px',
                }}
                labelStyle={{ color: '#52525b' }}
                formatter={(v) => [`${Number(v).toLocaleString()} 字`, '']}
              />
              <Area type="monotone" dataKey="chars" stroke="#10b981" strokeWidth={2} fill="url(#chartGreen)" />
            </AreaChart>
          </ResponsiveContainer>
        ) : (
          <div className="w-full rounded-lg bg-stone-50 py-8 text-center text-xs text-stone-400">最近 7 天还没有写作记录</div>
        )}
      </div>
    </div>
  );
}

interface HeatmapProps {
  data: { date: string; chars: number }[];
}

export function Heatmap({ data }: HeatmapProps) {
  // 7 行 × 13 列 = 91 天（取最近 90 天）
  const cells = data.slice(-91);
  const maxChars = Math.max(1, ...cells.map((c) => c.chars));

  function intensity(chars: number) {
    if (chars <= 0) return 'bg-stone-100';
    const ratio = chars / maxChars;
    if (ratio < 0.25) return 'bg-emerald-200';
    if (ratio < 0.5) return 'bg-emerald-300';
    if (ratio < 0.75) return 'bg-emerald-400';
    return 'bg-emerald-500';
  }

  return (
    <div className="surface p-5">
      <div className="flex items-center justify-between mb-4">
        <div>
          <div className="text-xs font-medium text-stone-500">写作热力</div>
          <div className="mt-1 text-sm text-stone-700">最近 90 天的码字密度</div>
        </div>
        <div className="flex items-center gap-1 text-[10px] text-stone-400">
          <span>少</span>
          <span className="w-2 h-2 rounded-[2px] bg-stone-100" />
          <span className="w-2 h-2 rounded-[2px] bg-emerald-200" />
          <span className="w-2 h-2 rounded-[2px] bg-emerald-300" />
          <span className="w-2 h-2 rounded-[2px] bg-emerald-400" />
          <span className="w-2 h-2 rounded-[2px] bg-emerald-500" />
          <span>多</span>
        </div>
      </div>
      <div className="overflow-x-auto">
        <div className="grid grid-flow-col gap-[2px]" style={{ gridTemplateRows: 'repeat(7, 10px)' }}>
          {cells.map((cell, idx) => (
            <div
              key={idx}
              title={`${cell.date} · ${cell.chars} 字`}
              className={`w-2.5 h-2.5 rounded-[2px] ${intensity(cell.chars)} transition-all hover:scale-125`}
            />
          ))}
        </div>
      </div>
    </div>
  );
}

// ─── 目标进度环 ─────────────────────────────────────
interface GoalRingProps {
  todayChars: number;
  target: number;
  onClick?: () => void;
}

export function GoalRing({ todayChars, target, onClick }: GoalRingProps) {
  const progress = target > 0 ? Math.min(todayChars / target, 1) : 0;
  const reached = target > 0 && todayChars >= target;
  const R = 34;
  const CIRC = 2 * Math.PI * R;
  const offset = CIRC * (1 - progress);

  return (
    <button
      onClick={onClick}
      className="surface flex min-h-[166px] cursor-pointer flex-col items-center justify-center gap-1 px-3 py-3.5 transition-shadow hover:shadow-md"
      title="点击修改目标"
    >
      <div className="relative h-[68px] w-[68px]">
        <svg viewBox="0 0 80 80" className="h-full w-full -rotate-90">
          <circle cx="40" cy="40" r={R} fill="none" stroke="#e7e5e4" strokeWidth="7" />
          <circle
            cx="40" cy="40" r={R} fill="none"
            stroke={reached ? '#10b981' : '#f59e0b'}
            strokeWidth="7"
            strokeLinecap="round"
            strokeDasharray={CIRC}
            strokeDashoffset={offset}
            className="transition-all duration-500"
          />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <Target size={12} className={reached ? 'text-emerald-500' : 'text-amber-500'} />
          <span className="mt-0.5 text-[11px] font-bold text-stone-700">
            {Math.round(progress * 100)}%
          </span>
        </div>
      </div>
      <span className="text-[10px] text-stone-500">
        {todayChars.toLocaleString()} / {target.toLocaleString()} 字
      </span>
      {reached && <span className="text-[10px] text-emerald-600 font-medium">✓ 已达标</span>}
    </button>
  );
}
