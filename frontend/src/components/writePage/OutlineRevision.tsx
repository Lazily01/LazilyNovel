import { useEffect, useRef, useState } from 'react';
import { Check, Loader2, Sparkles } from 'lucide-react';
import type { Blueprint } from '../../lib/api/blueprint';
import { errorMessage } from '../../lib/errors';
import AppModal from '../shared/AppModal';
import { applyPlan, fields, propose, storyOf, type readPlan, type Revision } from './outlineDesk';

type Props = {
  bp: Blueprint;
  plan: ReturnType<typeof readPlan>;
  start: number;
  manual: boolean;
  onClose: () => void;
  save: (next: Blueprint) => Promise<boolean>;
};

export default function OutlineRevision({ bp, plan, start, manual, onClose, save }: Props) {
  const current = plan.rows.get(start);
  const [name, setName] = useState(current?.name || '');
  const [summary, setSummary] = useState(storyOf(current));
  const [idea, setIdea] = useState('');
  let max = 1;
  while (max < 5 && (!plan.cap || start + max <= plan.cap) && !plan.locked(start + max)) max++;
  const [count, setCount] = useState(Math.min(3, max));
  const [draft, setDraft] = useState<Revision>();
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const ctrl = useRef<AbortController | null>(null);
  useEffect(() => () => ctrl.current?.abort(), []);
  const run = async () => {
    if (ctrl.current) return;
    const request = new AbortController();
    ctrl.current = request;
    setError('');
    setBusy(true);
    try {
      const result = await propose(bp, plan, start, count, idea.trim(), request.signal);
      if (request.signal.aborted) return;
      applyPlan(bp, result, plan.locked);
      setDraft(result);
    } catch (err) {
      if (!request.signal.aborted) setError(errorMessage(err));
    } finally {
      if (ctrl.current === request) {
        ctrl.current = null;
        setBusy(false);
      }
    }
  };

  const commit = async () => {
    setSaving(true);
    try {
      const changes = draft ?? {
        chapters: [{ number: start, name: name.trim(), summary: summary.trim() }], impacts: [], clues: [],
      };
      if (await save(applyPlan(bp, changes, plan.locked))) onClose();
    } catch (err) {
      setError(errorMessage(err));
    } finally { setSaving(false); }
  };
  return <AppModal title={manual ? '修改第 ' + start + ' 章章纲' : draft ? '核对推演结果' : '试改后续走向'}
    description={'从第 ' + start + ' 章开始，只修改计划。已写正文和此前章节保持不变。'}
    size="2xl" className="od-pop" closeDisabled={saving} onClose={onClose}
    footer={<div className="od-actions">
      <button className="popup-secondary" disabled={saving} onClick={() => draft ? setDraft(undefined) : onClose()}>
        {draft ? '返回修改要求' : busy ? '停止推演' : '取消'}
      </button>
      {draft || manual
        ? <button className="popup-primary" disabled={saving || (manual && (!summary.trim() || !name.trim()))} onClick={commit}>
          <Check size={15}/>{draft ? '确认采用' : '保存章纲'}
        </button>
        : <button className="popup-primary" disabled={busy || !idea.trim()} onClick={run}>
          {busy ? <Loader2 size={15} className="animate-spin"/> : <Sparkles size={15}/>}{busy ? '正在推演…' : '生成对照稿'}
        </button>}
    </div>}>
    <div className="od-editor">
      {manual ? <>
        <label>章名<input autoFocus value={name} maxLength={100} onChange={ev => setName(ev.target.value)}/></label>
        <label>本章剧情<textarea value={summary} rows={6} maxLength={600} onChange={ev => setSummary(ev.target.value)}/></label>
        <p>同步更新本章摘要和写作提示。已填写的设计卡保留，可在更多工具中调整。</p>
      </> : !draft ? <>
        <label>你想让故事怎么走？
          <textarea autoFocus rows={4} maxLength={1800} disabled={busy} value={idea} onChange={ev => setIdea(ev.target.value)}
            placeholder="写下想保留的情节、想改变的命运，或一个新的转折…"/>
        </label>
        <label>推演范围
          <select value={count} disabled={busy} onChange={ev => setCount(Number(ev.target.value))}>
            {Array.from({length: max}, (_,i) => <option key={i} value={i+1}>第 {start}{i ? '–'+(start+i) : ''} 章</option>)}
          </select>
        </label>
        <p>使用当前对话模型推演。可先对比再决定，放弃不会保存修改。</p>
      </> : <>
        {draft.chapters.map(c => {
          const prior = plan.rows.get(c.number);
          return <section className="od-delta" key={c.number}>
            <strong>第 {c.number} 章 {c.name}</strong>
            <p>原 {prior?.name} {storyOf(prior) || '尚未规划'}</p>
            <p className="od-new">改 {c.summary}</p>
            <details><summary>对比因果与选择</summary>
              {fields.map(([key,label]) => <p key={key}>{label} {prior?.[key] || '未设'} → {c[key]}</p>)}
            </details>
          </section>;
        })}
        {draft.clues.map(c => {
          const old = bp.foreshadowing?.[c.index];
          return <section key={c.index} className="od-delta"><strong>伏笔 · {old?.seed}</strong>
            <p>原 第 {old?.payoff_chapter || '待定'} 章 {old?.payoff}</p>
            <p className="od-new">改 第 {c.chapter} 章 {c.payoff}</p>
          </section>;
        })}
        <strong>采用后需要核对</strong>
        {draft.impacts.map((v,i) => <p key={i}>{v}</p>)}
        <p>仅保存以上章纲、因果和所列伏笔。人物档案、完整故事与原设计卡不会自动改写。</p>
      </>}
      {error && <p role="alert">{error}</p>}
    </div>
  </AppModal>;
}
