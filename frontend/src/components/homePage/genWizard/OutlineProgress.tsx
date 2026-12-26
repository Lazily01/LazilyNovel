import { useEffect, useState } from 'react';
import { BookOpen, Check, ChevronDown, Clock3, Loader2 } from 'lucide-react';
import type { PlanPreview } from './wizardPlanRun';
import './outline-progress.css';

const steps = [
  ['premise', '梳理故事前提', '正在梳理主角的处境、目标和必须做出的选择。'],
  ['characters', '设计核心人物', '正在整理主要人物的关系和动机。'],
  ['rules_audit', '核对设定与矛盾', '正在核对故事设定、人物身份和时间线。'],
  ['outline', '编排章节大纲', '正在安排每章的冲突、选择和后果。'],
  ['saving', '整理并保存方案', '正在整理完整方案。'],
];

export function OutlineClock({ startedAt }: { startedAt: number }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  if (!startedAt) return null;
  const seconds = Math.max(0, Math.floor((now - startedAt) / 1000));
  return <div className="hwz-time">
    <Clock3 size={15} />
    已用时 {seconds >= 60 && Math.floor(seconds / 60) + ' 分 '}{seconds % 60} 秒
    {seconds < 180 && <span>通常 1–3 分钟</span>}
  </div>;
}

export function OutlineActions({ background, onBackground, onCancel }: {
  background: boolean;
  onBackground: () => void;
  onCancel: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  if (confirming) return <div className="hwz-run-actions">
    <span role="status">确认停止本次生成？已提交的创意会保留。</span>
    <button type="button" className="popup-secondary" onClick={() => setConfirming(false)}>继续生成</button>
    <button type="button" className="popup-danger" onClick={onCancel}>确认取消</button>
  </div>;
  return <div className="hwz-run-actions">
    <span>可以先回工作台。保持网页打开，生成会在后台继续。</span>
    {!background && <button type="button" className="popup-skip" onClick={() => setConfirming(true)}>取消生成</button>}
    <button type="button" className="popup-primary" onClick={onBackground}>
      {background ? '返回工作台' : '转入后台'}
    </button>
  </div>;
}

interface Props {
  stage: string;
  preview: PlanPreview;
  prompt: string;
  style: string;
  platform: string;
  words: number;
  chars: number;
  background: boolean;
}

export default function OutlineProgress({ stage, preview, prompt, style, platform, words, chars, background }: Props) {
  const [expanded, setExpanded] = useState(false);
  const current = steps.findIndex(([key]) => key === stage);
  const started = current >= 0;
  const people = Array.isArray(preview.people) ? preview.people : [];
  const chapters = Array.isArray(preview.chapters) ? preview.chapters : [];
  const hasPreview = !!preview.premise;
  const fallback = chars ? '正在整理故事和章节。' : '等待模型返回首批内容';
  const status = background ? '后台仍在生成' : !started ? fallback :
    stage === 'outline' && chapters.length ? '正在对照人物与设定，检查章节之间的衔接。' : steps[current][2];
  return (
    <div className="hwz-run">
      <aside>
        <div className="hwz-run-heading">
          <strong>生成进度</strong>
          {started && <span>第 {current + 1} 步，共 {steps.length} 步</span>}
        </div>
        <ol>
          {(started ? steps : [['connect', '连接模型'], ['draft', chars ? '撰写规划正文' : '生成故事规划'], ['save', '整理并保存方案']])
            .map(([key, name], index) => {
              const position = started ? current : chars ? 1 : 0;
              const active = position === index;
              return <li key={key} aria-current={active ? 'step' : undefined} className={index < position ? 'done' : ''}>
                <i>{index < position ? <Check size={14} /> : index + 1}</i>
                {name}{active && <Loader2 size={14} className="animate-spin" />}
              </li>;
            })}
        </ol>
        <strong>写作设定</strong>
        <dl>
          {platform && <div><dt>目标平台</dt><dd>{platform}</dd></div>}
          <div><dt>写作文风</dt><dd>{style || '不指定'}</dd></div>
          <div><dt>章节长度</dt><dd>每章 {words.toLocaleString()} 字</dd></div>
          {typeof preview.ruleCount === 'number' && preview.ruleCount > 0 &&
            <div><dt>故事设定</dt><dd>{preview.ruleCount} 条规则</dd></div>}
        </dl>
      </aside>
      <article>
        <div className="hwz-run-heading">
          <strong><BookOpen size={15} />{hasPreview ? '已生成的内容' : '本次创意'}</strong>
          {hasPreview && <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
            {expanded ? '收起原始想法' : '查看原始想法'}<ChevronDown size={14} />
          </button>}
        </div>
        {(!hasPreview || expanded) && <p className="hwz-run-source">{prompt}</p>}
        {hasPreview && <div>
          {preview.title && <h3>{preview.title}</h3>}
          <p>{preview.premise}</p>
          {preview.core_conflict && preview.core_conflict !== preview.premise &&
            <p className="hwz-run-hook">{preview.core_conflict}</p>}
        </div>}
        {people.length > 0 && <section>
          <strong>核心人物</strong>
          {people.map((person, index) => <div key={index} className="hwz-run-person">
            <span aria-hidden="true">{person.name.slice(0, 1)}</span>
            <div><b>{person.name}</b><small>{person.role}</small></div>
            <div>{person.goal}</div>
          </div>)}
        </section>}
        {chapters.length > 0 && <section>
          <strong>开篇章纲</strong>
          {chapters.map((chapter, i) => <p key={i} className="hwz-run-chapter">
            <b>{chapter.name || '第 ' + (i + 1) + ' 章'}</b>{' '}{chapter.summary}
          </p>)}
        </section>}
        <div className="hwz-run-status" role="status">
          <Loader2 size={15} className="animate-spin" />
          <span>{status}</span>
          {!started && chars > 0 && <small>{chars.toLocaleString()}字已输出</small>}
        </div>
      </article>
    </div>
  );
}
