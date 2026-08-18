import { useRef, useState } from 'react';
import { ArrowLeft, Check, ChevronDown, ChevronRight, Loader2, Sparkles, X } from 'lucide-react';
import { toast } from 'sonner';
import {
  genChapterStream,
  genOutlineStream,
  genReviseStream,
} from '../lib/api/chapters';
import { createStory, type CreateStoryPayload } from '../lib/api/stories';
import { upsertGeneralDraft } from '../lib/api/generalDrafts';

const STYLES = ['热血爽文', '细腻文艺', '冷峻克制', '轻松幽默', '古风雅致', '悬疑惊悚'];

interface OutlineChapter { name: string; summary: string }
interface OutlineVolume { volume: string; chapters: OutlineChapter[] }
interface OutlineData {
  title: string;
  style_note: string;
  outline: OutlineVolume[];
}

/** 段落级 diff：标记新增/删除段落。 */
function diffParagraphs(oldText: string, newText: string) {
  const oldPs = oldText.split(/\n{2,}/).map((s) => s.trim()).filter(Boolean);
  const newPs = newText.split(/\n{2,}/).map((s) => s.trim()).filter(Boolean);
  const result: { text: string; kind: 'same' | 'add' | 'del' }[] = [];
  let i = 0;
  let j = 0;
  let changed = false;
  while (i < oldPs.length && j < newPs.length) {
    if (oldPs[i] === newPs[j]) {
      result.push({ text: newPs[j], kind: 'same' });
      i++; j++;
    } else {
      const nextMatch = oldPs.indexOf(newPs[j], i);
      if (nextMatch !== -1 && nextMatch - i <= 3) {
        for (let k = i; k < nextMatch; k++) { result.push({ text: oldPs[k], kind: 'del' }); changed = true; }
        result.push({ text: newPs[j], kind: 'same' });
        i = nextMatch + 1; j++;
      } else {
        result.push({ text: newPs[j], kind: 'add' });
        changed = true; j++;
      }
    }
  }
  for (; i < oldPs.length; i++) { result.push({ text: oldPs[i], kind: 'del' }); changed = true; }
  for (; j < newPs.length; j++) { result.push({ text: newPs[j], kind: 'add' }); changed = true; }
  return { paragraphs: result, changed };
}

interface Msg { role: 'user' | 'ai'; content: string }

interface GenParams { prompt: string; genre: string; audience: string; length: string }

interface Props {
  initialParams: GenParams;
  initialOutline?: { title: string; style_note: string; premise: string; outline: OutlineVolume[] } | null;
  onBack: () => void;
}

type Stage = 'need' | 'outline' | 'writing';

/**
 * AI 写作（三阶段）：
 * need=一句话+选文风 → 生成大纲；outline=确认/编辑大纲 → 开始写正文；writing=逐章写+改稿diff。
 * 传入 initialOutline（向导已确认）时直接进入 outline 阶段。
 */
export default function GenWritePage({ initialParams, initialOutline, onBack }: Props) {
  const [stage, setStage] = useState<Stage>(initialOutline ? 'outline' : 'need');

  // need 阶段
  const [prompt, setPrompt] = useState(initialParams.prompt);
  const [style, setStyle] = useState('');
  const [outlining, setOutlining] = useState(false);
  const outlineAccRef = useRef('');

  // outline 阶段
  const [outline, setOutline] = useState<OutlineData | null>(initialOutline ?? null);
  const [expandedVol, setExpandedVol] = useState<Set<number>>(new Set([0]));

  // writing 阶段
  const [chapterIndex, setChapterIndex] = useState(0);
  const [draft, setDraft] = useState('');
  const [proposed, setProposed] = useState('');
  const [diff, setDiff] = useState<{ paragraphs: { text: string; kind: string }[]; changed: boolean } | null>(null);
  const [writing, setWriting] = useState(false);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [instruction, setInstruction] = useState('');
  const [history, setHistory] = useState<{ role: string; content: string }[]>([]);
  const abortRef = useRef<AbortController | null>(null);

  const flatChapters = outline ? outline.outline.flatMap((v) => v.chapters) : [];
  const currentChapter = flatChapters[chapterIndex];

  // ── 阶段1：生成大纲 ──
  const onGenOutline = async () => {
    const p = prompt.trim();
    if (!p || outlining) return;
    setOutlining(true);
    setOutline(null);
    outlineAccRef.current = '';
    setMessages([]);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      let acc = '';
      for await (const ev of genOutlineStream({
        prompt: p,
        genre: initialParams.genre,
        audience: initialParams.audience,
        length: initialParams.length,
        style,
        protagonist: '',
        opening: '',
        title: '',
        viewpoint: '',
        word_count: 0,
        adjust: '',
        signal: ctrl.signal,
      })) {
        if (ev.event === 'delta' && ev.data) {
          acc += ev.data;
        }
      }
      const start = acc.indexOf('{');
      const end = acc.lastIndexOf('}');
      if (start === -1 || end <= start) throw new Error('大纲解析失败');
      const data = JSON.parse(acc.slice(start, end + 1)) as OutlineData;
      setOutline(data);
      setStage('outline');
      setExpandedVol(new Set([0]));
      toast.success('大纲已生成，确认后开始写正文');
    } catch (e: unknown) {
      toast.error('大纲生成失败，请重试');
    } finally {
      setOutlining(false);
    }
  };

  // ── 阶段3：写指定章 ──
  const onWriteChapter = async (idx: number) => {
    if (!outline || writing) return;
    setWriting(true);
    setDraft('');
    setProposed('');
    setDiff(null);
    setChapterIndex(idx);
    setMessages([{ role: 'ai', content: `开始写第 ${idx + 1} 章「${flatChapters[idx]?.name || ''}」…` }]);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      let acc = '';
      for await (const ev of genChapterStream({
        title: outline.title,
        style_note: outline.style_note,
        outline_json: JSON.stringify(outline.outline),
        chapter_index: idx,
        audience: initialParams.audience,
        genre: initialParams.genre,
        signal: ctrl.signal,
      })) {
        if (ev.event === 'delta' && ev.data) {
          acc += ev.data;
          setProposed(acc);
        }
      }
      const cleaned = acc.replace(/^【标题】\s*[^\n【】]+\n*/m, '').trim();
      setDraft(cleaned);
      setProposed('');
      setMessages((m) => [...m, { role: 'ai', content: `第 ${idx + 1} 章初稿完成。不满意直接说修改意见。` }]);
    } catch (e: unknown) {
      if ((e as Error).name !== 'AbortError') toast.error('写章失败，请重试');
    } finally {
      setWriting(false);
    }
  };

  const onRevise = async () => {
    const inst = instruction.trim();
    if (!inst || writing || !draft) return;
    setWriting(true);
    setInstruction('');
    setMessages((m) => [...m, { role: 'user', content: inst }]);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      let acc = '';
      for await (const ev of genReviseStream({
        title: outline?.title || '', content: draft, instruction: inst, history, signal: ctrl.signal,
      })) {
        if (ev.event === 'delta' && ev.data) {
          acc += ev.data;
          setProposed(acc);
        }
      }
      const cleaned = acc.replace(/^【标题】\s*[^\n【】]+\n*/m, '').trim();
      setProposed(cleaned);
      setDiff(diffParagraphs(draft, cleaned));
      setMessages((m) => [...m, { role: 'ai', content: '已按你的意见重写，改动在右侧高亮。' }]);
    } catch (e: unknown) {
      if ((e as Error).name !== 'AbortError') toast.error('改稿失败，请重试');
    } finally {
      setWriting(false);
    }
  };

  const onAccept = () => {
    setDraft(proposed);
    setDiff(null);
    setProposed('');
    setHistory((h) => [...h.slice(-4),
      { role: 'user', content: `修改意见：${messages[messages.length - 1]?.content || ''}` },
      { role: 'assistant', content: proposed.slice(0, 800) }]);
    toast.success('已接受这次修改');
  };

  const onReject = () => {
    setDiff(null);
    setProposed('');
  };

  const onSaveShort = async () => {
    if (!draft) return;
    try {
      await upsertGeneralDraft('gen-write', {
        title: outline?.title || 'AI 写作',
        content_html: draft.split(/\n{2,}/).map((p) => `<p>${p}</p>`).join(''),
      });
      toast.success('已存为短篇');
    } catch {
      toast.error('保存失败');
    }
  };

  const onSaveLong = async () => {
    if (!draft) return;
    try {
      const payload: CreateStoryPayload = {
        title: outline?.title || '未命名故事',
        description: draft.slice(0, 200),
        genre: initialParams.genre || '其他',
      };
      const story = await createStory(payload);
      toast.success(`已存为长篇《${story.title}》，在写作页继续`);
      onBack();
    } catch {
      toast.error('保存失败');
    }
  };

  const display = diff ? diff.paragraphs : draft.split(/\n{2,}/).filter(Boolean).map((p) => ({ text: p, kind: 'same' }));

  // ── 渲染：need 阶段 ──
  if (stage === 'need') {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 p-4" onClick={onBack}>
        <div className="w-full max-w-xl rounded-2xl border border-stone-200 bg-[var(--c-surface,#fdfcf7)] p-8 shadow-2xl" onClick={(e) => e.stopPropagation()}>
          <div className="mb-6 flex items-center justify-between">
            <h1 className="font-display text-lg font-bold text-stone-900">AI 写作</h1>
            <button onClick={onBack} className="text-stone-400 transition hover:text-stone-700"><ArrowLeft size={16} /></button>
          </div>
          <div className="mb-2 text-xs font-medium text-stone-400">用一句话描述你想写的故事</div>
          <textarea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            autoFocus
            placeholder="例：一个被退婚的少年立下三年之约，逆袭成为大陆强者…"
            className="min-h-[120px] w-full resize-none rounded-xl border border-stone-200 bg-white px-4 py-3.5 text-sm leading-relaxed text-stone-800 outline-none transition placeholder:text-stone-300 focus:border-emerald-400 focus:ring-2 focus:ring-emerald-100"
          />
          <div className="mb-1 mt-5 text-xs font-medium text-stone-400">选一个文风</div>
          <div className="flex flex-wrap gap-1.5">
            {STYLES.map((s) => (
              <span
                key={s}
                onClick={() => setStyle(style === s ? '' : s)}
                className={`cursor-pointer rounded-full border px-3 py-1 text-xs transition ${
                  style === s
                    ? 'border-emerald-400 bg-emerald-50 font-semibold text-emerald-700'
                    : 'border-stone-200 bg-white text-stone-500 hover:border-emerald-300'
                }`}
              >
                {s}
              </span>
            ))}
            <span className="px-1 py-1 text-xs text-stone-400">（可不选）</span>
          </div>
          <button
            onClick={onGenOutline}
            disabled={!prompt.trim() || outlining}
            className="mt-6 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 py-3 text-sm font-semibold text-white transition hover:bg-emerald-700 disabled:opacity-40"
          >
            {outlining ? <><Loader2 size={15} className="animate-spin" /> 正在生成大纲…</> : <><Sparkles size={15} /> 生成大纲</>}
          </button>
          <div className="mt-3 text-center text-[11px] text-stone-400">先出书名+章节大纲，你确认后再逐章写正文</div>
        </div>
      </div>
    );
  }

  // ── 渲染：outline 阶段 ──
  if (stage === 'outline' && outline) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 p-4" onClick={onBack}>
        <div className="flex h-[88vh] w-full max-w-3xl flex-col rounded-2xl border border-stone-200 bg-[var(--c-surface,#fdfcf7)] shadow-2xl" onClick={(e) => e.stopPropagation()}>
          <div className="flex h-14 shrink-0 items-center gap-3 border-b border-stone-200 px-5">
            <button onClick={() => setStage('need')} className="text-stone-400 transition hover:text-stone-700"><ArrowLeft size={15} /></button>
            <span className="text-sm font-semibold text-stone-900">确认大纲</span>
            <span className="ml-auto text-xs text-stone-400">不满意可返回修改需求重新生成</span>
          </div>
          <div className="flex-1 overflow-y-auto px-6 py-6">
            <div className="mb-5 text-center">
              <h2 className="font-display text-xl font-bold text-stone-900">{outline.title}</h2>
              <p className="mt-1.5 text-xs text-stone-400">文风：{outline.style_note || '未指定'}</p>
            </div>
            <div className="space-y-3">
              {outline.outline.map((vol, vi) => {
                const open = expandedVol.has(vi);
                return (
                  <div key={vi} className="overflow-hidden rounded-lg border border-stone-200 bg-white">
                    <button
                      onClick={() => setExpandedVol((prev) => { const n = new Set(prev); if (n.has(vi)) n.delete(vi); else n.add(vi); return n; })}
                      className="flex w-full items-center gap-2 px-4 py-3 text-left"
                    >
                      {open ? <ChevronDown size={15} className="text-stone-400" /> : <ChevronRight size={15} className="text-stone-400" />}
                      <span className="text-sm font-semibold text-stone-900">{vol.volume}</span>
                      <span className="ml-auto text-xs text-stone-400">{vol.chapters.length} 章</span>
                    </button>
                    {open && (
                      <ol className="border-t border-stone-100 px-4 py-3">
                        {vol.chapters.map((ch, ci) => (
                          <li key={ci} className="flex items-start gap-2.5 py-1.5">
                            <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded bg-stone-100 text-[10px] font-medium text-stone-500">
                              {ci + 1}
                            </span>
                            <div className="min-w-0">
                              <div className="text-[13px] font-medium text-stone-800">{ch.name}</div>
                              <div className="text-xs text-stone-400">{ch.summary}</div>
                            </div>
                          </li>
                        ))}
                      </ol>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
          <div className="shrink-0 border-t border-stone-200 p-4">
            <button
              onClick={() => { setStage('writing'); void onWriteChapter(0); }}
              className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 py-3 text-sm font-semibold text-white transition hover:bg-emerald-700"
            >
              <Sparkles size={15} /> 大纲没问题，开始写正文
            </button>
          </div>
        </div>
      </div>
    );
  }

  // ── 渲染：writing 阶段（大弹窗） ──
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 p-4" onClick={onBack}>
      <div className="flex h-[92vh] w-full max-w-7xl gap-3 rounded-2xl bg-[var(--c-bg,#f6f2e9)] p-3 text-stone-800" onClick={(e) => e.stopPropagation()}>
      {/* 左：对话+章导航 */}
      <div className="flex w-[360px] shrink-0 flex-col rounded-xl border border-stone-200 bg-[var(--c-surface-soft,#f4efe4)] shadow-sm">
        <div className="flex h-12 shrink-0 items-center gap-2 border-b border-stone-200 bg-white px-4">
          <button onClick={() => setStage('outline')} className="text-stone-400 transition hover:text-stone-700"><ArrowLeft size={15} /></button>
          <span className="h-2 w-2 rounded-full bg-emerald-500" />
          <span className="truncate text-sm font-semibold text-stone-900">{outline?.title}</span>
        </div>
        {/* 章节导航 */}
        <div className="flex shrink-0 gap-1 overflow-x-auto border-b border-stone-200 bg-white px-2 py-2">
          {flatChapters.map((ch, i) => (
            <button
              key={i}
              onClick={() => { if (i !== chapterIndex) void onWriteChapter(i); }}
              className={`shrink-0 rounded-md px-2.5 py-1 text-[11px] transition ${
                i === chapterIndex ? 'bg-emerald-600 font-semibold text-white' : 'bg-stone-100 text-stone-500 hover:bg-stone-200'
              }`}
            >
              {i + 1}.{ch.name}
            </button>
          ))}
        </div>
        <div className="flex-1 space-y-3 overflow-y-auto p-4">
          {currentChapter && (
            <div className="rounded-lg border border-stone-200 bg-white px-3 py-2 text-xs text-stone-500">
              <b className="text-stone-700">{currentChapter.name}</b>：{currentChapter.summary}
            </div>
          )}
          {messages.map((m, i) => (
            <div
              key={i}
              className={`text-[13px] leading-relaxed ${
                m.role === 'user'
                  ? 'rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-emerald-900'
                  : 'rounded-lg border border-stone-200 bg-white px-3 py-2 text-stone-600'
              }`}
            >
              {m.content}
            </div>
          ))}
          {writing && (
            <div className="rounded-lg border border-stone-200 bg-white px-3 py-2 text-[13px] text-stone-400">
              <Loader2 size={12} className="mr-1.5 inline animate-spin" />
              正在写第 {chapterIndex + 1} 章（2000-3000字，约1-2分钟）…
            </div>
          )}
        </div>
        <div className="flex gap-2 border-t border-stone-200 bg-white p-3">
          <input
            value={instruction}
            onChange={(e) => setInstruction(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && onRevise()}
            placeholder="提修改意见，如：结尾太仓促，打脸再爽一点"
            className="flex-1 rounded-lg border border-stone-200 px-3 py-2 text-[13px] outline-none transition focus:border-emerald-400"
          />
          <button
            onClick={onRevise}
            disabled={!instruction.trim() || writing}
            className="rounded-lg bg-emerald-600 px-4 text-[13px] text-white transition hover:bg-emerald-700 disabled:opacity-40"
          >
            发送
          </button>
        </div>
      </div>

      {/* 右：文档 */}
      <div className="flex min-w-0 flex-1 flex-col rounded-xl border border-stone-200 bg-white shadow-sm">
        <div className="flex h-12 shrink-0 items-center gap-3 border-b border-stone-200 px-5">
          <span className="font-display text-sm font-bold text-stone-900">第 {chapterIndex + 1} 章 · {currentChapter?.name}</span>
          <span className="ml-auto flex gap-2">
            <button onClick={onSaveShort} disabled={!draft} className="rounded-lg border border-stone-200 px-3 py-1.5 text-xs text-stone-500 transition hover:bg-stone-50 disabled:opacity-40">存为短篇</button>
            <button onClick={onSaveLong} disabled={!draft} className="rounded-lg border border-stone-200 px-3 py-1.5 text-xs text-stone-500 transition hover:bg-stone-50 disabled:opacity-40">存为长篇</button>
          </span>
        </div>
        <div className="flex-1 overflow-y-auto px-10 py-7">
          <div className="mx-auto max-w-[640px] font-display text-[15px] leading-[2.1] text-stone-800">
            {display.map((p, i) => (
              <p
                key={i}
                className={`mb-2.5 indent-[2em] ${
                  p.kind === 'add' ? 'rounded bg-emerald-100' : p.kind === 'del' ? 'rounded bg-red-100 line-through' : ''
                }`}
              >
                {p.text}
              </p>
            ))}
          </div>
          {diff && diff.changed && (
            <div className="sticky bottom-3 mx-auto mt-5 flex w-fit items-center gap-2 rounded-full bg-stone-900 px-4 py-2 shadow-xl">
              <button onClick={onAccept} className="flex items-center gap-1.5 rounded-full bg-white px-4 py-1.5 text-xs font-semibold text-stone-900 transition hover:bg-stone-100">
                <Check size={13} /> 接受这次修改
              </button>
              <button onClick={onReject} className="flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs text-stone-300 transition hover:text-white">
                <X size={13} /> 拒绝
              </button>
            </div>
          )}
        </div>
      </div>
      </div>
    </div>
  );
}
