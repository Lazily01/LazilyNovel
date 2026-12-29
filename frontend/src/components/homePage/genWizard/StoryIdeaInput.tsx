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
  try {
    return parseIdeas(raw, count);
  } catch {
    throw new Error('返回的创意格式不完整，原文已保留。模型返回内容如下。\n' + raw.slice(0, 1200));
  }
}

export function parseIdeas(raw: string, count: number): Direction[] {
  function clean(value: string) {
    let result = String(value ?? '').trim()
      .replace(/<\/?br\s*\/?>/gi, ' ')
      .replace(/<\/?(?:p|div|span)[^>]*>/gi, ' ')
      .replace(/\*\*/g, '').replace(/\s{2,}/g, ' ').trim();
    while (result.endsWith('】') && result.split('】').length > result.split('【').length)
      result = result.slice(0, -1).trim();
    // 循环剥离模型可能重复输出的「完整构想。」/「完整构想：」等字面提示前缀
    while (/^完整构想/.test(result)) {
      const next = result.replace(/^完整构想(?=$|[\s。：:．.、，,])(?:\s*[。：:．.、，,]*\s*)/, '').trim();
      if (next === result) break;
      result = next;
    }
    result = result.replace(/^【?方向短名】?\s*[：:｜|]\s*/, '').trim();
    result = result.replace(/\s*【\s*】\s*$/, '').trim();
    // 剥离模型在构想末尾附带的提示词回声注释（仅剥明确的「短名用：XX」「短名：XX」「（短名：XX）」或孤零零的「短名用」尾注，不误伤正文）
    const prev = result;
    result = result.replace(/\s*[（(]\s*(?:短名|标题)(?:\s*用)?\s*[：:][^）)]*[）)]\s*$/, '').trim();
    result = result.replace(/[，,。\s]*短名用(?:[：:][^。！？\s]{0,10})?\s*$/, '').trim();
    if (result.length < 15) result = prev;
    return result;
  }
  function cleanLabel(label: string, idea: string, index: number) {
    const text = clean(label).replace(/^【|】$/g, '').trim();
    if (!text || text === '方向短名' || text === '短名') {
      const derived = idea.split(/[，。！？、；：,!?;:]/)[0]?.slice(0, 6).trim();
      return derived || `方向 ${index + 1}`;
    }
    return text;
  }
  let ideas: Direction[] = [];
  if (/^(?:\[|\{|\x60\x60\x60)/.test(raw.trim())) {
    try {
      const data = extractJsonLoose(raw) as Direction[] | { ideas?: Direction[]; directions?: Direction[] };
      const items = Array.isArray(data) ? data : data.ideas ?? data.directions;
      if (Array.isArray(items)) ideas = items.map(({ label, idea }, i) => {
        const cIdea = clean(idea);
        return { label: cleanLabel(label, cIdea, i), idea: cIdea };
      });
    } catch { /* 损坏的 JSON 不能写入创意。 */ }
  } else {
    const source = raw.replace(/\*\*/g, '').replace(/^(?:#+\s*|[-•]\s*)/gm, '').trim();
    // 过滤模型把提示词里的说明文字原样抄回形成的伪标签（如「【开头，标题后用】」「【格式】」）
    const PROMPT_ECHO_LABELS = new Set(['开头，标题后用', '方向短名完整构想', '格式', '输出格式', '格式要求']);
    const allHeadings = [...source.matchAll(/【([^【】\n]{1,24})】/g)];
    const headings = allHeadings.filter(m => !PROMPT_ECHO_LABELS.has(m[1].trim()) && !m[1].includes('标题后用'));
    if (headings.length) {
      const mapped = headings.map((m, i) => {
        const rawLabel = m[1].trim();
        let rest = source.slice(m.index! + m[0].length, headings[i + 1]?.index)
          .replace(/^\s*[：:｜|】]+/, '')
          .replace(/\s*(?:方向|方案)?[一二三123][.、)）:：]\s*$/, '')
          .replace(/(?:【[^【】]*标题后用[^【】]*】)?\s*结束[。！!.]?\s*$/g, '')
          .trim();
        let label = rawLabel;
        // 模型输出「【方向短名】克隆替身\n完整构想：…」时，真实短名在括号后面第一短行
        if (rawLabel === '方向短名' || rawLabel === '短名') {
          const lines = rest.split('\n');
          const first = lines[0]?.trim() || '';
          if (first && first.length <= 12 && !first.includes('完整构想') && !/[。！？]/.test(first)) {
            label = first;
            rest = lines.slice(1).join('\n').trim();
          }
        }
        const idea = clean(rest);
        return { label: cleanLabel(label, idea, i), rawLabel: label, idea };
      });
      // 模型常把【短名】当成 XML 闭合标签在段尾再写一次（如「…悬念【镜中人】」），
      // 那种闭合标签后面没有正文（或紧跟下一题头），直接过滤掉，避免多切出空段。
      const filtered = mapped.filter((it, i) => {
        const isClosingTag = it.rawLabel === mapped[i - 1]?.rawLabel
          || (it.idea.length < 8 && /^完整构想$/.test(it.idea)) // 已被 clean 剥空的情况 idea 为 ''
          || it.idea.length === 0;
        return !isClosingTag;
      });
      ideas = filtered.slice(0, Math.max(count, filtered.length));
      if (filtered.length === count) ideas = filtered;
    } else {
      const segments = source.split(/(?:^|\n)\s*(?:方向|方案)?[一二三123][.、)）:：]\s*/).filter(v => v.trim());
      // 检测「裸短标题行（2–10字无句读）+ 正文段」模式（模型可能不用【】而直接换行写标题）
      const rawLines = source.split(/\n+/).map(v => v.trim()).filter(Boolean);
      const bareHeaderLines = rawLines.map((l, i) => ({
        l, i,
        isHeader: l.length >= 2 && l.length <= 10 && !/[。！？，、：:；]/.test(l) && !/^(?:方向|方案)[一二三123]?$/.test(l),
      })).filter(x => x.isHeader);
      let built: { label: string; idea: string }[] | null = null;
      if (bareHeaderLines.length === count) {
        const grouped = bareHeaderLines.map((h, idx) => {
          const endLine = bareHeaderLines[idx + 1]?.i ?? rawLines.length;
          const bodyText = rawLines.slice(h.i + 1, endLine).join(' ');
          const idea = clean(bodyText);
          return { label: cleanLabel(h.l, idea, idx), idea };
        });
        if (grouped.every(g => g.idea.length >= 15)) built = grouped;
      }
      if (built) {
        ideas = built;
      } else {
        const lines = segments.length === count ? segments : rawLines;
        ideas = lines.map((v, i) => {
          const m = v.trim().match(/^([^｜|：:\n]{1,20})[｜|：:]([\s\S]+)$/);
          if (m) {
            const idea = clean(m[2]);
            return { label: cleanLabel(m[1], idea, i), idea };
          }
          const idea = v.trim().length >= 15 ? clean(v) : '';
          return { label: cleanLabel(`方向 ${i + 1}`, idea, i), idea };
        });
      }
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
      {error && <p role="alert" className="popup-field-error whitespace-pre-wrap break-words">{error}</p>}
      {directions.length > 0 && <div className="hwz-directions" role="group" aria-label="选择故事方向">
        {directions.map(item => <button type="button" key={item.idea} onClick={() => accept(item.idea)}>
          <strong>{item.label}</strong><span>{item.idea}</span><ChevronRight size={15} />
        </button>)}
      </div>}
    </div>
  );
}
