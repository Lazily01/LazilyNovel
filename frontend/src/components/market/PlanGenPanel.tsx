/** 拍板页「全书规划生成」面板：生成中（轮换文案+可取消）/ 生成结果（概要·圣经·大纲摘要）。
 *
 * 方案B：点「确认清样」直接生成本书规划，页内展示，不遮挡已拍板的设定。
 * 「进入写作页」执行 applyOutline 建书并跳转。
 */
import { BookOpen, Loader2 } from 'lucide-react';
import type { WizardOutline } from '../homePage/genWizard/types';
import { PlanProgress } from '../homePage/genWizard/ProgressBlock';
import PlanResultView, { type PlanMeta } from '../homePage/genWizard/PlanResultView';

export type PlanGenPhase = 'idle' | 'running' | 'done' | 'error';

/** 与一口气建书（GenWizardModal）同一档：建书后自动连续写前 N 章 */
const AUTO_WRITE_COUNTS = [0, 1, 2, 3, 4, 5] as const;

interface Props {
  phase: PlanGenPhase;
  /** 流式累计字符数 */
  chars: number;
  outline: WizardOutline | null;
  entering: boolean;
  /** 任务开始时间戳（切页面回来仍按真实耗时算，不从 0 重新计） */
  startedAt?: number;
  /** 书目头补充事实（题材/读者/视角/平台/每章字数）：与一句话建书同一套规划审阅视图 */
  meta?: PlanMeta;
  /** 失败的真实原因（内容审核拦截/欠费/超时…），区别于笼统的「可调参重试」 */
  errorMessage?: string | null;
  /** 后台预生成的创作材料（角色DNA · 情绪节拍表）：与一口气同一套提示 */
  materials?: { dna: string; beats: string } | null;
  /** 建书后自动连续写前 N 章 */
  autoWriteCount?: number;
  onAutoWriteChange?: (count: number) => void;
  /** 允许在确认建书前就地轻改规划字段（书名 / 冲突 / 人物 / 章节） */
  onUpdateOutline?: (next: WizardOutline) => void;
  onEnter: () => void;
  onCancel: () => void;
  onRetry: () => void;
  /** 「转入后台」：市场页没有弹窗，切到工作台即等于转后台（任务不中断） */
  onBackground?: () => void;
  /** 生成完成后想改参数重来：回到拍板态（候选与参数条重新出现） */
  onBackToEdit?: () => void;
}

export default function PlanGenPanel({ phase, chars, outline, entering, startedAt, meta, errorMessage, materials, autoWriteCount = 1, onAutoWriteChange, onUpdateOutline, onEnter, onCancel, onRetry, onBackground, onBackToEdit }: Props) {
  if (phase === 'idle') return null;

  if (phase === 'running') {
    // 与一句话建书（GenWizardModal）共用同一个 PlanProgress：
    // 连接模型 → 等待首字 → 撰写正文 → 解析落盘，全部是真实信号，不伪造百分比。
    return (
      <div className="mk-plangen mk-plangen-progress">
        <div className="mk-plangen-progress-head">
          <b>正在生成全书规划</b>
          <p>连接、输出与落盘进度实时显示，切页面不会中断</p>
        </div>
        <PlanProgress
          chars={chars}
          parsed={false}
          startedAt={startedAt}
          onBackground={onBackground}
          onCancel={onCancel}
        />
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

  // 与一句话建书共用同一个「全书规划」审阅视图（PlanResultView）：
  // 这本书讲什么 → 完整故事 → 主线推进 → 核心人物 → 展开完整规划。
  return (
    <div className="mk-plangen done mk-plan-review">
      <header className="mk-plan-review-head">
        <h3>全书规划</h3>
        <p>核对规划后，再开始写作。生成中的任务可以转入后台。</p>
      </header>
      <PlanResultView outline={outline} meta={meta} materials={materials} onUpdateOutline={onUpdateOutline} />
      {/* 材料状态：扫榜此前把 planMats 只塞进建书请求，界面上一个字都不显示，
          和一口气的「已就绪 / 正在预生成」完全对不上。 */}
      <span className="hwz-foot-stat mk-plangen-mats">
        {(materials?.dna || materials?.beats) ? (
          <>
            <i className="dot" />
            <span className="txt">创作材料已就绪（角色DNA · 情绪节拍表），展开完整规划可查看</span>
          </>
        ) : (
          <>
            <Loader2 size={13} className="spin" />
            <span className="txt">正在后台预生成创作材料——可随时点「进入写作页」，未完部分由服务端自动补齐</span>
          </>
        )}
      </span>
      <div className="mk-plangen-actions">
        {onAutoWriteChange && (
          <div className="hwz-auto-write" role="group" aria-label="建书后自动写作范围">
            <span className="hwz-auto-write-label">开写</span>
            {AUTO_WRITE_COUNTS.map((count) => (
              <button
                key={count}
                type="button"
                aria-pressed={autoWriteCount === count}
                aria-label={count === 0 ? '仅建书' : `写前${count}章`}
                title={count === 0 ? '仅建书不代写正文，直接进第 1 章手动开写' : `建书后自动连续写作前 ${count} 章`}
                disabled={entering}
                onClick={() => onAutoWriteChange(count)}
              >
                {count === 0 ? '仅建书' : `${count}章`}
              </button>
            ))}
          </div>
        )}
        {onBackToEdit && (
          <button className="mk-plangen-ghost" onClick={onBackToEdit} disabled={entering}>
            返回修改参数
          </button>
        )}
        <button className="hv2-cta mk2-sm" onClick={onEnter} disabled={entering}>
          {entering ? <Loader2 size={14} className="spin" /> : <BookOpen size={14} />}
          {autoWriteCount === 0 ? '仅建书，进入写作页 →' : '进入写作页 →'}
        </button>
      </div>
    </div>
  );
}
