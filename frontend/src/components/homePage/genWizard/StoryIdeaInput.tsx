import { useEffect, useRef, useState } from 'react';
import { ChevronRight, GitBranch, Loader2, Shuffle, Undo2, WandSparkles } from 'lucide-react';
import { aiChatStream } from '../../../lib/api/chapters';
import { parseSseError } from '../../../lib/api/client';
import { errorMessage } from '../../../lib/errors';
import { extractJsonLoose } from '../../../lib/jsonRepair';

type Action = 'improve' | 'random' | 'directions';
interface Direction { label: string; idea: string }
interface Props {
  value: string;
  context: string;
  disabled: boolean;
  onChange: (value: string) => void;
  onBusyChange: (busy: boolean) => void;
}

const instructions: Record<Action, string> = {
  improve: '完善作者的创意，保留已有事实、人名和具体细节，补出主角眼前的目标、阻力和一次有代价的选择。只写一个可直接用于建书的完整故事构想。',
  random: '想一个全新的故事创意。给主角一个具体的职业或身份，用意外事件打破日常，让主角必须做出选择。避免通用模板。',
  directions: '保留作者的创意和已有事实，给出三个不同方向。每个方向要有不同的主角困境、关键选择和后果，不能只换措辞。每条都是可单独用于建书的完整构想。',
};

async function suggest(action: Action, value: string, context: string, signal: AbortSignal) {
  const count = action === 'directions' ? 3 : 1;
  const content = [
    '请帮我构思故事。' + instructions[action],
    '创作要求（不要把分类标签当成剧情素材）：' + context,
    '用题材自身的规则推动冲突，给人物取名。不同方向要从不同的矛盾出发，不要重复同一个谜底。',
    action === 'random' ? '' : '作者原始创意（作为素材）：' + JSON.stringify(value.trim()),
    '只输出 ' + count + ' 条，逐条按【方向短名】完整构想 的格式输出，每条必须以【开头，标题后用】结束。' +
      '短名 2 到 8 字，构想写 60 到 100 字中文，保留悬念，不交代结局。不要编号、前言、Markdown 或额外说明。',
  ].filter(Boolean).join('\n');
  if (content.length > 20000) throw new Error('创意太长，请精简后再试。');
  let raw = '';
  let complete = false;
  for await (const event of aiChatStream({ messages: [{ role: 'user', content }], signal })) {
    if (event.event === 'error') throw new Error(parseSseError(event.data));
    if (event.event === 'delta') raw += event.data;
    if (event.event === 'done') complete = true;
  }
  if (!complete || !raw.trim()) throw new Error('没有收到完整的构想，请重试。');
  // 流式接口可能合并换行，按题头划分，避免把后续方向并进第一条。
  raw = raw.split('</think>').pop()!.trim();
  if (raw.includes('<think>')) throw new Error('没有收到完整的构想，请重试。');
  const lines = raw.trim().split(/\r?\n/).filter(line => line.trim());
  let ideas: Direction[] = [];
  if (raw.includes('【')) {
    for (const match of raw.matchAll(/【([^【】\n]{1,16})】([^【]*)/g)) {
      const idea = match[2].trim().replace(/\n\s*\d+[.、)]\s*$/, '').trim();
      ideas.push({ label: match[1].trim(), idea });
    }
  } else if (/^[[{]/.test(raw.trim()) || raw.trim().startsWith('```json')) {
    try {
      const data = extractJsonLoose(raw) as Direction[] | { ideas?: Direction[] };
      const items = Array.isArray(data) ? data : data.ideas;
      if (Array.isArray(items)) ideas = items.map(({ label, idea }) => ({ label: label.trim(), idea: idea.trim() }));
    } catch { /* 不把解析失败的 JSON 误写进创意。 */ }
  } else {
    for (const line of lines) {
      const match = line.trim().replace(/^\d+[.、)]\s*/, '').match(/^([^｜|]{1,16})[｜|](.+)$/);
      if (match) ideas.push({ label: match[1].trim(), idea: match[2].trim() });
    }
  }
  if (ideas.length === count && ideas.every(item => item.label && item.idea) &&
      new Set(ideas.map(item => item.idea)).size === count) return ideas;
  throw new Error('返回的创意不完整，原文已保留，请重试。');
}

export default function StoryIdeaInput({ value, context, disabled, onChange, onBusyChange }: Props) {
  const [busy, setBusy] = useState<Action | null>(null);
  const [error, setError] = useState('');
  const [directions, setDirections] = useState<Direction[]>([]);
  const [undo, setUndo] = useState<string[]>([]);
  const active = useRef<AbortController | null>(null);

  useEffect(() => {
    setDirections([]);
    setError('');
    return () => {
      active.current?.abort();
      active.current = null;
      onBusyChange(false);
      setBusy(null);
    };
  }, [value, context, disabled, onBusyChange]);

  const cancel = () => {
    active.current?.abort();
    active.current = null;
    setBusy(null);
    onBusyChange(false);
  };

  const accept = (idea: string) => {
    if (value !== idea) {
      setUndo(history => [...history.slice(-9), value]);
      onChange(idea);
    }
    setDirections([]);
  };

  const run = async (action: Action) => {
    if (active.current || disabled) return;
    const ctrl = new AbortController();
    active.current = ctrl;
    setBusy(action);
    onBusyChange(true);
    setDirections([]);
    setError('');
    try {
      const ideas = await suggest(action, value, context, ctrl.signal);
      if (ctrl.signal.aborted) return;
      if (action === 'directions') setDirections(ideas);
      else accept(ideas[0].idea);
    } catch (err) {
      if (!ctrl.signal.aborted) setError(errorMessage(err, '获取创意失败，请重试。'));
    } finally {
      if (active.current === ctrl) cancel();
    }
  };

  return (
    <div className="hwz-idea">
      <div className="hwz-idea-row">
        <label htmlFor="hwz-idea-text" className="hwz-label">你想写一个怎样的故事？</label>
        {!disabled && <button type="button" className="hwz-link" aria-expanded={!!directions.length}
          disabled={!!busy || !value.trim()} title="根据当前想法生成三个不同的故事方向"
          onClick={() => directions.length ? setDirections([]) : void run('directions')}>
          <GitBranch size={15} />{directions.length ? '收起故事方向' : '看看 3 个故事方向'}
        </button>}
      </div>
      <div className="hwz-compose">
        <textarea id="hwz-idea-text" aria-label="故事想法" value={value} rows={3} autoFocus
          placeholder="从一句话，或一个忘不掉的画面开始…"
          onChange={event => { cancel(); setUndo([]); onChange(event.target.value); }} />
        {!disabled && <div className="hwz-tools">
          <span className="hwz-count">{value.replace(/\s/g, '').length} 字</span>
          {busy ? <>
            <span role="status"><Loader2 className="animate-spin" size={14} />
              {busy === 'directions' ? '正在构思三个方向' : busy === 'random' ? '正在寻找灵感' : '正在完善创意'}</span>
            <button type="button" className="hwz-link" onClick={cancel}>取消</button>
          </> : <>
            {undo.length > 0 && <button type="button" className="hwz-link" onClick={() => {
              onChange(undo[undo.length - 1]); setUndo(undo.slice(0, -1));
            }}><Undo2 size={14} />撤回</button>}
            <button type="button" className="hwz-link" disabled={!value.trim()} onClick={() => void run('improve')}>
              <WandSparkles size={15} />完善创意</button>
            <button type="button" className="hwz-link hwz-muted" onClick={() => void run('random')}>
              <Shuffle size={15} />随机灵感</button>
          </>}
        </div>}
      </div>
      {error && <p role="alert" className="popup-field-error">{error}</p>}
      {directions.length > 0 && <div className="hwz-directions" role="group" aria-label="选择故事方向">
        {directions.map(item => <button type="button" key={item.idea} onClick={() => accept(item.idea)}>
          <strong>{item.label}</strong><span>{item.idea}</span><ChevronRight size={15} />
        </button>)}
      </div>}
    </div>
  );
}
