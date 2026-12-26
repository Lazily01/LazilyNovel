import type { Blueprint, BlueprintChapter, BlueprintVolume, ChapterState } from '../../lib/api/blueprint';
import { aiChatStream } from '../../lib/api/chapters';
import { parseSseError } from '../../lib/api/client';
import { extractJsonLoose } from '../../lib/jsonRepair';

export const fields = [
  ['cause', '起因'], ['goal', '主角目标'], ['choice', '关键选择'], ['cost', '付出代价'],
  ['effect', '造成后果'], ['complication', '留下悬念'],
] as const;
export type PlanRow = BlueprintChapter & { number: number; words: number; volume: string; state?: ChapterState["state"] };
export type Revision = {
  chapters: (BlueprintChapter & { number: number; name: string; summary: string })[];
  impacts: string[];
  clues: { index: number; payoff: string; chapter: number }[];
};

export function readPlan(bp: Blueprint, states?: ChapterState[]) {
  const rows = new Map<number, PlanRow>();
  for (const act of bp.acts ?? []) {
    const containers = bp.length_type === 'long' ? [act, ...act.volumes ?? []] : [...act.volumes ?? [], act];
    for (const part of containers) {
      for (const ch of part.chapters ?? []) {
        const n = ch.number;
        if (!n || n < 1) continue;
        const merged = Object.fromEntries(Object.entries(ch).filter(([, v]) => v != null && v !== ''));
        rows.set(n, { ...rows.get(n), ...merged, number: n, volume: part.name || act.name || '', words: 0 });
      }
    }
  }
  const actual = states && new Set<number>();
  const protectedChapters = new Set<number>();
  let drafts = 0;
  for (const c of states ?? []) {
    const item = rows.get(c.number);
    const state = c.state ?? (c.words > 0 ? 'written' : 'empty');
    if (state === 'written') actual?.add(c.number);
    if (state === 'draft') drafts++;
    if (state !== 'empty') protectedChapters.add(c.number);
    rows.set(c.number, { state, volume: '', ...item, number: c.number, words: c.words, name: c.title || item?.name });
  }
  const written = actual?.size ?? bp.progress?.written_chapters ?? 0;
  const last = actual ? Math.max(0, ...actual) : bp.progress?.latest_chapter ?? written;
  const cap = bp.spec?.total_chapters || 0;
  const planned = [...rows.values()].filter(v => storyOf(v)).length;
  let pending = actual ? 1 : bp.progress?.next_chapter ?? last + 1;
  while (actual?.has(pending)) pending++;
  const atEnd = !!cap && pending > cap;
  const next = atEnd ? cap : pending;
  const locked = (n: number) => actual ? protectedChapters.has(n) : n <= last;
  if (!rows.has(next)) rows.set(next, { number: next, volume: '', words: 0 });
  const limit = Math.min(cap || last + 1, last + 20);
  for (let n = last + 1; n <= limit; n++) {
    if (!rows.has(n)) rows.set(n, { number: n, volume: '', words: 0 });
  }
  const list = [...rows.values()].sort((a,b) => a.number - b.number);
  return { rows, list, last, written, drafts, cap, planned, next, locked, atEnd };
}

export function storyOf(c?: BlueprintChapter) {
  return c?.story?.trim() || c?.summary?.trim() || '';
}

/** 指出已规划的剧情和后续揭晓限制的重叠，由作者判断是否真的泄底。 */
export function revealCheck(plan: ReturnType<typeof readPlan>, selected: number, rules: string[], names: string[]) {
  for (const rule of rules) {
    const until = Number(rule.match(/第\s*(\d+)(?:[至到/、~–-]\d+)*\s*章/)?.[1]);
    if (!until || until <= selected || !/提前|揭晓|透露|揭露|泄露|揭示/.test(rule)) continue;
    const key = names.find(n => n.length >= 2 && rule.includes(n) && storyOf(plan.rows.get(selected)).includes(n));
    if (!key) continue;
    const earlier = plan.list.find(c => c.number < selected && storyOf(c).includes(key) &&
      /得知|确认|发现|揭露|认出|真相|告知|透露|揭晓/.test(storyOf(c)));
    if (earlier) return { rule, key, earlier };
  }
}

function fits(range: [number, number] | undefined, n: number) {
  return !!range && range[0] <= n && range[1] >= n;
}

function extend(part: BlueprintVolume, n: number) {
  const [low, high] = part.range ?? [part.chapters?.[0]?.number || n, n];
  part.range = [Math.min(low, n), Math.max(high, n)];
}

export function applyPlan(original: Blueprint, change: Revision, locked: (n: number) => boolean): Blueprint {
  const bp = structuredClone(original);
  const cap = bp.spec?.total_chapters;
  const long = bp.length_type === 'long';
  const acts = bp.acts ??= [];
  for (const patch of change.chapters) {
    const n = patch.number;
    if (!Number.isInteger(n) || locked(n) || (cap && n > cap)) throw new Error('只能调整未写且在目标范围内的章节');
    const owns = (v: BlueprintVolume) => v.chapters?.some(c => c.number === n);
    if (!acts.length) acts.push({ name: '正文', volume_id: crypto.randomUUID() });
    const act = acts.find(a => owns(a) || a.volumes?.some(owns)) ??
      acts.find(a => fits(a.range,n)) ?? acts[acts.length-1];
    extend(act,n);
    const vols = act.volumes ??= [];
    if (long && !vols.length) vols.push({ name: act.name, volume_id: act.volume_id, chapters: act.chapters ?? [] });
    const vol = vols.find(owns) ?? vols.find(v => fits(v.range,n)) ?? vols.at(-1);
    const targets: BlueprintVolume[] = long ? [vol!] : vol ? [act, vol] : [act];
    const id = targets.map(p => p.chapters?.find(c => c.number === n)?.chapter_id).find(Boolean) ?? crypto.randomUUID();
    for (const part of targets) {
      extend(part,n);
      const nodes = part.chapters ??= [];
      let c = nodes.find(ch => ch.number === n);
      if (!c) {
        c = { number: n, chapter_id: id };
        nodes.push(c);
        nodes.sort((a,b) => (a.number || 0) - (b.number || 0));
      }
      // 正文引擎优先读 story，不能只更新可见的 summary。
      Object.assign(c, patch, { chapter_id: id, story: patch.summary });
    }
  }
  const plan = readPlan(bp);
  if (bp.spec) Object.assign(bp.spec, { planned_chapters: plan.planned });
  for (const patch of change.clues) {
    const clue = bp.foreshadowing?.[patch.index];
    if (!clue || ['resolved','dropped'].includes(clue.status || '') ||
      !change.chapters.some(c => c.number === patch.chapter) || patch.chapter < (clue.setup_chapter || 0)) {
      throw new Error('伏笔回收位置无效，请重新推演');
    }
    clue.payoff = patch.payoff;
    clue.payoff_chapter = patch.chapter;
    clue.payoff_chapter_id = plan.rows.get(patch.chapter)?.chapter_id || '';
  }
  return bp;
}

export function parseRevision(raw: string, start: number, count: number): Revision {
  const data = extractJsonLoose(raw) as Record<string, unknown>;
  const required = (v: unknown) => {
    if (typeof v !== 'string' || !v.trim()) throw new Error('推演内容不完整，请重试');
    return v.trim();
  };
  if (!Array.isArray(data?.chapters) || data.chapters.length !== count) throw new Error('推演章数不完整，未修改大纲');
  const chapters = data.chapters.map((c, i) => {
    if (c?.number !== start+i) throw new Error('推演章号超出选择范围，未修改大纲');
    const item = { number: start+i, name: required(c.name), summary: required(c.summary) } as Revision['chapters'][number];
    for (const [key] of fields) item[key] = required(c[key]);
    return item;
  });
  const clues = Array.isArray(data.clues) ? data.clues.map(f => {
    if (!Number.isInteger(f?.index) || !Number.isInteger(f?.chapter)) throw new Error('推演中的伏笔编号无效');
    return { index: f.index as number, chapter: f.chapter as number, payoff: required(f.payoff) };
  }) : [];
  return { chapters, clues, impacts: Array.isArray(data.impacts) ? data.impacts.map(required) : [] };
}

export async function propose(bp: Blueprint, plan: ReturnType<typeof readPlan>, start: number,
  count: number, instruction: string, signal: AbortSignal) {
  const end = start+count-1;
  const context = {
    主线: bp.premise, 总章数: plan.cap, 最早未完成章: plan.next,
    人物: bp.characters_state?.slice(0,12).map(p => [p.name,p.role,p.state]),
    规则: bp.rules, 禁止提前: bp.progress?.forbidden, 能力: bp.ability_state,
    章纲: plan.list.filter(c => c.number >= start-3 && c.number <= end+2)
      .map(c => [c.number,c.name,storyOf(c).slice(0,450)]),
    伏笔: bp.foreshadowing?.map((f,index) => ({index,seed:f.seed,payoff:f.payoff,chapter:f.payoff_chapter,status:f.status})).slice(0,30),
  };
  const content = [
    '按作者要求试改小说后续。先前已写的事实和范围外章节不可重写，说明对人物、伏笔、结局和后续衔接的影响。',
    '作者要求：'+instruction, '仅输出第 '+start+' 至 '+end+' 章，章号连续。每章摘要不超过150字，六项因果各一句。',
    '只返回 JSON 对象 {"chapters":[{"number":章号,"name":"章名","summary":"章纲","cause":"起因","goal":"目标","choice":"选择","cost":"代价","effect":"结果","complication":"新麻烦"}],"impacts":["需核对事项"],"clues":[{"index":原伏笔编号,"chapter":范围内的回收章号,"payoff":"回收方式"}]}。',
    '仅列出必须调整的未回收伏笔，无需调整则 clues 为空数组。不要发明编号。',
    JSON.stringify(context),
  ].join('\n');
  if (content.length > 20000) throw new Error('设定太长，请缩短要求或改为手动修改章纲');
  let raw = '';
  for await (const ev of aiChatStream({ messages: [{role:'user',content}], signal })) {
    if (ev.event === 'error') throw new Error(parseSseError(ev.data));
    if (ev.event === 'delta') raw += ev.data;
    if (ev.event === 'done') return parseRevision(raw, start, count);
  }
  throw new Error('推演中断，原大纲未变');
}
