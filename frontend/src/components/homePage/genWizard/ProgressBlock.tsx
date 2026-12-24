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

/** 全书规划的生成中视图（2026-09-25 重设计，替代孤零零的 spinner）。

与 ProgressBlock 的分工：短剧骨架有后端落库的真实百分比，走 ProgressBlock；
规划流没有真实总量，这里只显示**真实信号步骤**（连接 → 首字 → 撰写 → 解析落盘，
全部来自 progress/字数的真实跳变，不伪造百分比）+ 已输出字数主指标 + 用时锚点。

按钮语义分家（此前混在一起）：
- 转入后台 = 关弹窗不中止（与 ✕ 同义），任务在后台跑完自动落盘；
- 取消生成 = 真正中止，花钱操作，需两次点击确认（防误触）。
*/
export function PlanProgress({
  chars,
  parsed,
  stage,
  stageLabel,
  onBackground,
  onCancel,
  background = false,
  startedAt,
}: {
  chars: number;
  /** 流已结束、正在解析/落盘（progress ≥ 95 的真实跳变） */
  parsed: boolean;
  /** 分阶段建书真实阶段（premise/characters/rules_audit/outline） */
  stage?: string;
  stageLabel?: string;
  /** 不传则不显示「转入后台」——宿主页面本身没有可转的后台（如市场扫榜） */
  onBackground?: () => void;
  onCancel?: () => void;
  background?: boolean;
  /** 任务真实开始时间戳：切页面回来组件重挂载时，用时接着算而不是从 0 开始 */
  startedAt?: number;
}) {
  const [elapsed, setElapsed] = useState(() =>
    startedAt ? Math.max(0, Math.floor((Date.now() - startedAt) / 1000)) : 0,
  );
  // 两段式确认：第一次点只是武装（3 秒内再点才真取消），防止误触白花已生成的钱
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    const t0 = startedAt ?? Date.now();
    setElapsed(Math.max(0, Math.floor((Date.now() - t0) / 1000)));
    const t = window.setInterval(
      () => setElapsed(Math.max(0, Math.floor((Date.now() - t0) / 1000))),
      1000,
    );
    return () => window.clearInterval(t);
  }, [startedAt]);
  useEffect(() => {
    if (!armed) return;
    const t = window.setTimeout(() => setArmed(false), 3000);
    return () => window.clearTimeout(t);
  }, [armed]);

  const started = chars > 0;
  const stagedOrder = ['premise', 'characters', 'rules_audit', 'outline'];
  const stageIdx = stage ? stagedOrder.indexOf(stage) : -1;
  const steps: Array<{ label: string; state: 'done' | 'doing' | 'todo' }> =
    stageIdx >= 0 && !parsed
      ? [
          { label: '定调故事前提', state: stageIdx > 0 || started ? 'done' : 'doing' },
          { label: '设计核心人物卡', state: stageIdx > 1 || started ? 'done' : stageIdx === 1 ? 'doing' : 'todo' },
          { label: '自检硬规则与矛盾', state: stageIdx > 2 || started ? 'done' : stageIdx === 2 ? 'doing' : 'todo' },
          { label: '生成首批章纲与校验', state: started ? 'done' : stageIdx === 3 ? 'doing' : 'todo' },
          { label: '解析 & 落盘', state: 'todo' },
        ]
      : [
          { label: '连接模型', state: started || stageIdx >= 0 ? 'done' : 'doing' },
          {
            label: started ? `撰写规划正文（已 ${chars.toLocaleString()} 字）` : (stageLabel || '等待首字输出'),
            state: parsed ? 'done' : started ? 'doing' : 'todo',
          },
          { label: '解析 & 落盘', state: parsed ? 'doing' : 'todo' },
        ];

  return (
    <div className="flex flex-col items-center justify-center py-16 text-center">
      {background && (
        <div className="mb-4 flex items-center gap-2 rounded-full border border-emerald-200 bg-emerald-50 px-4 py-1.5 text-xs font-medium text-emerald-700" role="status">
          <span className="relative flex h-2 w-2">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
          </span>
          后台仍在生成
        </div>
      )}
      <ul className="w-full max-w-sm text-left">
        {steps.map((s) => (
          <li key={s.label} className="flex items-center gap-3 py-2 text-[13.5px]">
            <span className="flex h-[18px] w-[18px] flex-none items-center justify-center">
              {s.state === 'done' && (
                <span className="flex h-[18px] w-[18px] items-center justify-center rounded-full bg-emerald-100 text-emerald-600">
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round"><path d="M20 6 9 17l-5-5" /></svg>
                </span>
              )}
              {s.state === 'doing' && (
                <span className="relative flex h-[18px] w-[18px] items-center justify-center">
                  <span className="absolute h-2 w-2 animate-ping rounded-full bg-emerald-400 opacity-75" />
                  <span className="h-2 w-2 rounded-full bg-emerald-500" />
                </span>
              )}
              {s.state === 'todo' && <span className="h-[14px] w-[14px] rounded-full border-[1.5px] border-dashed border-stone-300" />}
            </span>
            <span className={s.state === 'todo' ? 'text-stone-400' : 'text-stone-700'}>{s.label}</span>
          </li>
        ))}
      </ul>
      <div className="mt-5 flex w-full max-w-sm items-baseline justify-between border-t border-stone-200/70 pt-4">
        <div className="font-display text-3xl font-semibold tabular-nums text-stone-800">
          {chars.toLocaleString()}
          <span className="ml-1 text-sm font-normal text-stone-400">字已输出</span>
        </div>
        <div className="text-xs tabular-nums text-stone-400">已用时 {fmtElapsed(elapsed)} · 通常 1–3 分钟</div>
      </div>
      <div className="mt-7 flex w-full max-w-sm items-center gap-2">
        {onBackground && (
          <button type="button" className="hv2-ghost" onClick={onBackground}>
            {background ? '返回工作台' : '转入后台'}
          </button>
        )}
        {onCancel && (
          <button
            type="button"
            className={`hv2-ghost ml-auto ${armed ? 'text-red-600' : 'text-stone-400'}`}
            onClick={() => (armed ? onCancel() : setArmed(true))}
          >
            {armed ? '再点一次确认取消（已生成部分不退）' : '取消生成'}
          </button>
        )}
      </div>
    </div>
  );
}
