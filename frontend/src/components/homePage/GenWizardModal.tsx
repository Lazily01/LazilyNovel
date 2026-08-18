import { useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Loader2, Sparkles, X } from 'lucide-react';
import { toast } from 'sonner';
import { genOutlineStream } from '../../lib/api/chapters';

const STYLES = ['热血爽文', '细腻文艺', '冷峻克制', '轻松幽默', '古风雅致', '悬疑惊悚'];
const VIEWPOINTS = ['第一人称', '第三人称'];
const WORD_COUNTS = [1500, 2000, 3000];
const GENRES = ['玄幻', '都市', '言情', '悬疑', '科幻', '仙侠', '历史', '游戏'];
const AUDIENCES = ['男频', '女频', '全频'];
const LENGTHS = ['短篇', '长篇'];

export interface WizardOutline {
  title: string;
  style_note: string;
  premise: string;
  outline: { volume: string; chapters: { name: string; summary: string }[] }[];
}

interface Props {
  open: boolean;
  initialPrompt?: string;
  genre: string;
  audience: string;
  length: string;
  onClose: () => void;
  onConfirm: (outline: WizardOutline) => void;
}

/**
 * AI 写作向导弹窗（两步）：
 * Step1 说需求：一句话 + 5要素（主角/开头落点/文风/视角/字数，全部可选）
 * Step2 看概要：AI 先给开篇概要+大纲，用户确认或提调整意见重新生成
 */
export function GenWizardModal({
  open,
  initialPrompt = '',
  genre: initialGenre,
  audience: initialAudience,
  length: initialLength,
  onClose,
  onConfirm,
}: Props) {
  const [step, setStep] = useState<1 | 2>(1);

  // Step1 表单
  const [prompt, setPrompt] = useState(initialPrompt);
  const [genre, setGenre] = useState(initialGenre);
  const [audience, setAudience] = useState(initialAudience);
  const [length, setLength] = useState(initialLength);
  const [protagonist, setProtagonist] = useState('');
  const [bookTitle, setBookTitle] = useState('');
  const [style, setStyle] = useState('');
  const [viewpoint, setViewpoint] = useState('');
  const [wordCount, setWordCount] = useState(0);

  // 题材+读者+篇幅+输入框文字全部就绪，下一步才可点
  const ready = !!prompt.trim() && !!genre && !!audience && !!length;

  // Step2 概要
  const [outline, setOutline] = useState<WizardOutline | null>(null);
  const [adjust, setAdjust] = useState('');
  const [generating, setGenerating] = useState(false);
  const [expandedVol, setExpandedVol] = useState<Set<number>>(new Set());
  const abortRef = useRef<AbortController | null>(null);

  if (!open) return null;

  const genOutline = async (adjustText: string) => {
    setGenerating(true);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      let acc = '';
      for await (const ev of genOutlineStream({
        prompt,
        genre,
        audience,
        length,
        style,
        protagonist,
        opening: '',
        title: bookTitle,
        viewpoint,
        word_count: wordCount,
        adjust: adjustText,
        signal: ctrl.signal,
      })) {
        if (ev.event === 'delta' && ev.data) acc += ev.data;
      }
      const start = acc.indexOf('{');
      const end = acc.lastIndexOf('}');
      if (start === -1 || end <= start) throw new Error('概要解析失败');
      const data = JSON.parse(acc.slice(start, end + 1)) as WizardOutline;
      setOutline(data);
      setExpandedVol(new Set([0]));
      setStep(2);
      setAdjust('');
    } catch {
      toast.error('概要生成失败，请重试');
    } finally {
      setGenerating(false);
    }
  };

  const onNext = () => {
    if (!ready) return;
    void genOutline('');
  };

  const onAdjust = () => {
    if (!adjust.trim()) return;
    void genOutline(adjust.trim());
  };

  const tag = (label: string | number, on: boolean, onClick: () => void) => (
    <span
      onClick={onClick}
      className={`cursor-pointer rounded-full border px-3 py-1 text-xs transition ${
        on
          ? 'border-emerald-400 bg-emerald-50 font-semibold text-emerald-700'
          : 'border-stone-200 bg-white text-stone-500 hover:border-emerald-300'
      }`}
    >
      {label}
    </span>
  );

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 p-4" onClick={onClose}>
      <div
        className="flex max-h-[86vh] w-full max-w-2xl flex-col rounded-2xl border border-stone-200 bg-[var(--c-surface,#fdfcf7)] shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex h-14 shrink-0 items-center gap-3 border-b border-stone-200 px-5">
          <span className="text-sm font-semibold text-stone-900">
            {step === 1 ? 'AI 写作向导 · 说说你的想法' : '确认概要'}
          </span>
          <button onClick={onClose} className="ml-auto text-stone-400 transition hover:text-stone-700">
            <X size={16} />
          </button>
        </div>

        {/* ── Step1：需求表单 ── */}
        {step === 1 && (
          <>
            <div className="flex-1 space-y-4 overflow-y-auto px-6 py-5">
              <div>
                <div className="mb-1.5 text-xs font-medium text-stone-400">
                  一句话描述你想写的故事 <span className="text-red-400">*</span>
                </div>
                <textarea
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  autoFocus
                  placeholder="例：一个被退婚的少年立下三年之约，逆袭成为大陆强者…"
                  className="min-h-[84px] w-full resize-none rounded-xl border border-stone-200 bg-white px-4 py-3 text-sm leading-relaxed text-stone-800 outline-none transition placeholder:text-stone-300 focus:border-emerald-400 focus:ring-2 focus:ring-emerald-100"
                />
              </div>

              <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
                <div className="flex items-center gap-1.5">
                  <span className="text-xs text-stone-400">题材<span className="text-red-400">*</span></span>
                  {GENRES.slice(0, 6).map((g) => tag(g, genre === g, () => setGenre(genre === g ? '' : g)))}
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-xs text-stone-400">读者<span className="text-red-400">*</span></span>
                  {AUDIENCES.map((a) => tag(a, audience === a, () => setAudience(audience === a ? '' : a)))}
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-xs text-stone-400">篇幅<span className="text-red-400">*</span></span>
                  {LENGTHS.map((l) => tag(l, length === l, () => setLength(length === l ? '' : l)))}
                </div>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <div className="mb-1.5 text-xs font-medium text-stone-400">主角（可选）</div>
                  <input
                    value={protagonist}
                    onChange={(e) => setProtagonist(e.target.value)}
                    placeholder="15岁落魄少年萧炎，修为尽失，不甘又压抑"
                    className="w-full rounded-lg border border-stone-200 bg-white px-3 py-2 text-[13px] outline-none transition placeholder:text-stone-300 focus:border-emerald-400"
                  />
                </div>
                <div>
                  <div className="mb-1.5 text-xs font-medium text-stone-400">书名（可选）</div>
                  <input
                    value={bookTitle}
                    onChange={(e) => setBookTitle(e.target.value)}
                    placeholder="如：退婚之后：三年之约"
                    className="w-full rounded-lg border border-stone-200 bg-white px-3 py-2 text-[13px] outline-none transition placeholder:text-stone-300 focus:border-emerald-400"
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
                <div className="flex items-center gap-2">
                  <span className="text-xs text-stone-400">文风</span>
                  {STYLES.slice(0, 4).map((s) => tag(s, style === s, () => setStyle(style === s ? '' : s)))}
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-stone-400">视角</span>
                  {VIEWPOINTS.map((v) => tag(v, viewpoint === v, () => setViewpoint(viewpoint === v ? '' : v)))}
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-stone-400">每章字数</span>
                  {WORD_COUNTS.map((w) => tag(w, wordCount === w, () => setWordCount(wordCount === w ? 0 : w)))}
                </div>
              </div>
              <div className="text-[11px] text-stone-300">填得越具体，AI 写得越准。只填一句话也能跑。</div>
            </div>
            <div className="shrink-0 border-t border-stone-200 p-4">
              <button
                onClick={onNext}
                disabled={!ready || generating}
                className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 py-3 text-sm font-semibold text-white transition hover:bg-emerald-700 disabled:opacity-40"
              >
                {generating ? <><Loader2 size={15} className="animate-spin" /> 正在生成概要…</> : <>下一步</>}
              </button>
            </div>
          </>
        )}

        {/* ── Step2：概要确认 ── */}
        {step === 2 && outline && (
          <>
            <div className="flex-1 space-y-4 overflow-y-auto px-6 py-5">
              <div className="text-center">
                <h3 className="font-display text-lg font-bold text-stone-900">{outline.title}</h3>
                <p className="mt-1 text-xs text-stone-400">文风：{outline.style_note || '未指定'}</p>
              </div>
              <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 px-4 py-3">
                <div className="mb-1 text-xs font-semibold text-emerald-700">开篇概要</div>
                <p className="text-[13px] leading-relaxed text-stone-700">{outline.premise}</p>
              </div>
              <div className="space-y-2">
                {outline.outline.map((vol, vi) => {
                  const open = expandedVol.has(vi);
                  return (
                    <div key={vi} className="overflow-hidden rounded-lg border border-stone-200 bg-white">
                      <button
                        onClick={() => setExpandedVol((prev) => { const n = new Set(prev); if (n.has(vi)) n.delete(vi); else n.add(vi); return n; })}
                        className="flex w-full items-center gap-2 px-3.5 py-2.5 text-left"
                      >
                        {open ? <ChevronDown size={14} className="text-stone-400" /> : <ChevronRight size={14} className="text-stone-400" />}
                        <span className="text-[13px] font-semibold text-stone-900">{vol.volume}</span>
                        <span className="ml-auto text-[11px] text-stone-400">{vol.chapters.length} 章</span>
                      </button>
                      {open && (
                        <ol className="border-t border-stone-100 px-4 py-2.5">
                          {vol.chapters.map((ch, ci) => (
                            <li key={ci} className="flex items-start gap-2 py-1">
                              <span className="mt-0.5 flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded bg-stone-100 text-[10px] text-stone-500">{ci + 1}</span>
                              <div>
                                <span className="text-xs font-medium text-stone-800">{ch.name}</span>
                                <span className="ml-1.5 text-[11px] text-stone-400">{ch.summary}</span>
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
            <div className="shrink-0 space-y-2.5 border-t border-stone-200 p-4">
              <div className="flex gap-2">
                <input
                  value={adjust}
                  onChange={(e) => setAdjust(e.target.value)}
                  placeholder="想调整的地方，如：主角换成女的，开头改成雨夜退婚"
                  className="flex-1 rounded-lg border border-stone-200 px-3 py-2 text-[13px] outline-none transition focus:border-emerald-400"
                />
                <button
                  onClick={onAdjust}
                  disabled={!adjust.trim() || generating}
                  className="rounded-lg border border-stone-200 px-4 text-[13px] text-stone-600 transition hover:bg-stone-50 disabled:opacity-40"
                >
                  {generating ? <Loader2 size={13} className="animate-spin" /> : '重新生成'}
                </button>
              </div>
              <button
                onClick={() => onConfirm(outline)}
                className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 py-3 text-sm font-semibold text-white transition hover:bg-emerald-700"
              >
                <Sparkles size={15} /> 没问题，开始写正文
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
