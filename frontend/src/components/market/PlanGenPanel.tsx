/** 拍板页「全书规划生成」面板：生成中（轮换文案+可取消）/ 生成结果（概要·圣经·大纲摘要）。
 *
 * 方案B：点「确认清样」直接生成本书规划，页内展示，不遮挡已拍板的设定。
 * 「进入写作页」执行 applyOutline 建书并跳转。
 */
import { BookOpen, Check, Loader2 } from 'lucide-react';
import type { WizardOutline } from '../homePage/genWizard/types';
import { useElapsed } from './loading';

export type PlanGenPhase = 'idle' | 'running' | 'done' | 'error';

interface Props {
  phase: PlanGenPhase;
  /** 轮换 loading 文案 */
  label: string;
  /** 流式累计字符数 */
  chars: number;
  outline: WizardOutline | null;
  entering: boolean;
  /** 失败的真实原因（内容审核拦截/欠费/超时…），区别于笼统的「可调参重试」 */
  errorMessage?: string | null;
  onEnter: () => void;
  onCancel: () => void;
  onRetry: () => void;
}

export default function PlanGenPanel({ phase, label, chars, outline, entering, errorMessage, onEnter, onCancel, onRetry }: Props) {
  // 已用时长（真实计时）：与「已生成 N 字」配对，作者才知道这轮跑多久了
  const elapsed = useElapsed();
  if (phase === 'idle') return null;

  if (phase === 'running') {
    return (
      <div className="mk-plangen running">
        <Loader2 size={16} className="spin" />
        <div className="mk-plangen-label">
          <b>{label}</b>
          <span>
            已生成 {chars.toLocaleString()} 字 · 已用 {elapsed} 秒
            {elapsed >= 60 ? `（约 ${Math.floor(elapsed / 60)} 分钟）` : ''} · 全程无需再填表
          </span>
        </div>
        <button className="mk-plangen-cancel" onClick={onCancel}>取消</button>
      </div>
    );
  }

  if (phase === 'error') {
    return (
      <div className="mk-plangen error">
        <b>生成失败：</b>
        {errorMessage ? <span className="mk-plangen-err-detail">{errorMessage}</span> : null}
        <span className="mk-plangen-err-hint">（已拍板的设定与参数均保留，可调整后重试）</span>
        <button className="hv2-cta mk2-sm" onClick={onRetry}>重试生成</button>
      </div>
    );
  }

  if (!outline) return null;
  const volSummary = outline.outline
    .map((v, i) => {
      const n = v.chapters.length;
      return `第${i + 1}卷 ${v.volume || ''} · ${n} 章`;
    })
    .join(' / ');

  return (
    <div className="mk-plangen done">
      <div className="mk-plangen-head">
        <Check size={16} />
        <b>全书规划已生成 ·</b>
        <span>由清样设定 + 规划参数直接生成，可调整后再建书</span>
      </div>
      <div className="mk-plangen-grid">
        <div className="mk-plangen-item">
          <span className="k">概要</span>
          <p>{outline.premise || '—'}</p>
        </div>
        <div className="mk-plangen-item">
          <span className="k">圣经（人设 · 金手指规则 · 世界规则）</span>
          <p>
            {outline.bible?.protagonist?.name
              ? `主角 ${outline.bible.protagonist.name}：${outline.bible.protagonist.personality ?? ''}`
              : '已生成（进入写作页后可完整查看）'}
          </p>
        </div>
        <div className="mk-plangen-item">
          <span className="k">作品大纲（卷 / 章框架 · 按规划参数自动切分）</span>
          <p>{volSummary || '—'}</p>
        </div>
      </div>
      <button className="hv2-cta mk2-sm" onClick={onEnter} disabled={entering}>
        {entering ? <Loader2 size={14} className="spin" /> : <BookOpen size={14} />}
        进入写作页 →
      </button>
    </div>
  );
}
