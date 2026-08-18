import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowLeft, Check, Loader2, X } from 'lucide-react';
import { toast } from 'sonner';
import {
  genDraftStream,
  genReviseStream,
} from '../lib/api/chapters';
import { createStory, type CreateStoryPayload } from '../lib/api/stories';
import { upsertGeneralDraft } from '../lib/api/generalDrafts';

/** 段落级 diff：标记新增/删除段落。 */
function diffParagraphs(oldText: string, newText: string): {
  paragraphs: { text: string; kind: 'same' | 'add' | 'del' }[];
  changed: boolean;
} {
  const oldPs = oldText.split(/\n{2,}/).map((s) => s.trim()).filter(Boolean);
  const newPs = newText.split(/\n{2,}/).map((s) => s.trim()).filter(Boolean);
  const result: { text: string; kind: 'same' | 'add' | 'del' }[] = [];
  let i = 0;
  let j = 0;
  let changed = false;
  while (i < oldPs.length && j < newPs.length) {
    if (oldPs[i] === newPs[j]) {
      result.push({ text: newPs[j], kind: 'same' });
      i++;
      j++;
    } else {
      // 找 newPs[j] 在 oldPs 剩余中的位置（删除段）
      const nextMatch = oldPs.indexOf(newPs[j], i);
      if (nextMatch !== -1 && nextMatch - i <= 3) {
        for (let k = i; k < nextMatch; k++) {
          result.push({ text: oldPs[k], kind: 'del' });
          changed = true;
        }
        result.push({ text: newPs[j], kind: 'same' });
        i = nextMatch + 1;
        j++;
      } else {
        result.push({ text: newPs[j], kind: 'add' });
        changed = true;
        j++;
      }
    }
  }
  for (; i < oldPs.length; i++) {
    result.push({ text: oldPs[i], kind: 'del' });
    changed = true;
  }
  for (; j < newPs.length; j++) {
    result.push({ text: newPs[j], kind: 'add' });
    changed = true;
  }
  return { paragraphs: result, changed };
}

interface Msg {
  role: 'user' | 'ai';
  content: string;
}

interface GenParams {
  prompt: string;
  genre: string;
  audience: string;
  length: string;
}

interface Props {
  initialParams: GenParams;
  onBack: () => void;
}

/**
 * AI 写作界面：左对话（需求→改稿指令）+ 右文档（流式成稿 + diff 确认）。
 */
export default function GenWritePage({ initialParams, onBack }: Props) {
  const [title, setTitle] = useState('');
  const [draft, setDraft] = useState(''); // 当前已接受的版本
  const [proposed, setProposed] = useState(''); // AI 建议的新版本（待确认）
  const [diff, setDiff] = useState<{ paragraphs: { text: string; kind: string }[]; changed: boolean } | null>(null);
  const [generating, setGenerating] = useState(false);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [instruction, setInstruction] = useState('');
  const [history, setHistory] = useState<{ role: string; content: string }[]>([]);
  const abortRef = useRef<AbortController | null>(null);
  const startedRef = useRef(false);
  const genreRef = useRef(initialParams.genre);

  // 进入页面自动开始生成（带 prompt 参数）
  const startGenerate = useCallback(async (prompt: string, genre: string, audience: string, length: string) => {
    setGenerating(true);
    setDraft('');
    setProposed('');
    setDiff(null);
    setMessages([{ role: 'user', content: prompt }]);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      let acc = '';
      for await (const ev of genDraftStream({
        prompt, genre, audience, length, signal: ctrl.signal,
      })) {
        if (ev.event === 'title' && ev.data) {
          setTitle(ev.data);
        } else if (ev.event === 'delta' && ev.data) {
          acc += ev.data;
          setProposed(acc);
        }
      }
      // 清理【标题】前缀残留
      const cleaned = acc.replace(/^【标题】\s*[^\n【】]+\n*/m, '').trim();
      setProposed(cleaned);
      if (cleaned) {
        setDraft(cleaned);
        setDiff(null);
        setMessages((m) => [...m, { role: 'ai', content: '第一章初稿完成，看看右侧正文。不满意直接说修改意见。' }]);
      }
    } catch (e: unknown) {
      if ((e as Error).name !== 'AbortError') toast.error('生成失败，请重试');
    } finally {
      setGenerating(false);
    }
  }, []);

  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;
    if (initialParams.prompt) {
      void startGenerate(
        initialParams.prompt,
        initialParams.genre,
        initialParams.audience,
        initialParams.length,
      );
    } else {
      setMessages([{ role: 'ai', content: '用一句话告诉我你想写什么，我直接开写。' }]);
    }
  }, [initialParams, startGenerate]);

  const onRevise = async () => {
    const inst = instruction.trim();
    if (!inst || generating) return;
    // 尚无初稿时：第一次发送 = 一句话需求 → 生成初稿
    if (!draft) {
      setInstruction('');
      await startGenerate(inst, genreRef.current, initialParams.audience, initialParams.length);
      return;
    }
    setGenerating(true);
    setInstruction('');
    setMessages((m) => [...m, { role: 'user', content: inst }]);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      let acc = '';
      for await (const ev of genReviseStream({
        title, content: draft, instruction: inst, history, signal: ctrl.signal,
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
      setGenerating(false);
    }
  };

  const onAccept = () => {
    setDraft(proposed);
    setDiff(null);
    setProposed('');
    setHistory((h) => [...h.slice(-4), { role: 'user', content: `修改意见：${messages[messages.length - 1]?.content || ''}` }, { role: 'assistant', content: proposed.slice(0, 800) }]);
    toast.success('已接受这次修改');
  };

  const onReject = () => {
    setDiff(null);
    setProposed('');
    toast.info('已拒绝，继续提新意见');
  };

  const onSaveShort = async () => {
    if (!draft) return;
    try {
      await upsertGeneralDraft('gen-write', {
        title: title || 'AI 写作',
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
        title: title || '未命名故事',
        description: draft.slice(0, 200),
        genre: genreRef.current || '其他',
      };
      const story = await createStory(payload);
      toast.success(`已存为长篇《${story.title}》，在写作页继续`);
      onBack();
    } catch {
      toast.error('保存失败');
    }
  };

  const display = diff ? diff.paragraphs : draft.split(/\n{2,}/).filter(Boolean).map((p) => ({ text: p, kind: 'same' }));

  return (
    <div className="flex h-screen gap-3 bg-[var(--c-bg,#f6f2e9)] p-3 text-stone-800">
      {/* 左：对话 */}
      <div className="flex w-[380px] shrink-0 flex-col rounded-xl border border-stone-200 bg-[var(--c-surface-soft,#f4efe4)] shadow-sm">
        <div className="flex h-12 shrink-0 items-center gap-2 border-b border-stone-200 bg-white px-4">
          <button onClick={onBack} className="text-stone-400 transition hover:text-stone-700">
            <ArrowLeft size={15} />
          </button>
          <span className="h-2 w-2 rounded-full bg-emerald-500" />
          <span className="text-sm font-semibold text-stone-900">AI 写作助手</span>
        </div>
        <div className="flex-1 space-y-3 overflow-y-auto p-4">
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
          {generating && (
            <div className="rounded-lg border border-stone-200 bg-white px-3 py-2 text-[13px] text-stone-400">
              <Loader2 size={12} className="mr-1.5 inline animate-spin" />
              正在写…
            </div>
          )}
        </div>
        <div className="flex gap-2 border-t border-stone-200 bg-white p-3">
          <input
            value={instruction}
            onChange={(e) => setInstruction(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && onRevise()}
            placeholder={draft ? '提修改意见，如：结尾太仓促，打脸再爽一点' : '用一句话描述你要写的东西…'}
            className="flex-1 rounded-lg border border-stone-200 px-3 py-2 text-[13px] outline-none transition focus:border-emerald-400"
          />
          <button
            onClick={onRevise}
            disabled={!instruction.trim() || generating}
            className="rounded-lg bg-emerald-600 px-4 text-[13px] text-white transition hover:bg-emerald-700 disabled:opacity-40"
          >
            {draft ? '发送' : '开始写'}
          </button>
        </div>
      </div>

      {/* 右：文档 */}
      <div className="flex min-w-0 flex-1 flex-col rounded-xl border border-stone-200 bg-white shadow-sm">
        <div className="flex h-12 shrink-0 items-center gap-3 border-b border-stone-200 px-5">
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="作品标题"
            className="font-display flex-1 bg-transparent text-sm font-bold text-stone-900 outline-none"
          />
          <button onClick={onSaveShort} disabled={!draft} className="rounded-lg border border-stone-200 px-3 py-1.5 text-xs text-stone-500 transition hover:bg-stone-50 disabled:opacity-40">
            存为短篇
          </button>
          <button onClick={onSaveLong} disabled={!draft} className="rounded-lg border border-stone-200 px-3 py-1.5 text-xs text-stone-500 transition hover:bg-stone-50 disabled:opacity-40">
            存为长篇
          </button>
        </div>
        <div className="flex-1 overflow-y-auto px-10 py-7">
          <div className="mx-auto max-w-[640px] font-display text-[15px] leading-[2.1] text-stone-800">
            <h2 className="mb-5 text-center text-[21px] font-bold tracking-wide">{title || '…'}</h2>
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
  );
}
