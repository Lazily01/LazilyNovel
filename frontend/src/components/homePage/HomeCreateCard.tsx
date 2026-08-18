import { useState } from 'react';
import { Sparkles } from 'lucide-react';

const GENRES = ['玄幻', '都市', '言情', '悬疑', '科幻', '仙侠', '历史', '游戏'];
const AUDIENCES = ['男频', '女频', '全频'];
const LENGTHS = ['短篇', '长篇'];

interface Props {
  onStart: (params: { prompt: string; genre: string; audience: string; length: string }) => void;
}

/**
 * 首页一句话创作卡：题材/读者/篇幅标签 + 一句话需求 → 进入 AI 写作界面。
 */
export function HomeCreateCard({ onStart }: Props) {
  const [genre, setGenre] = useState('');
  const [audience, setAudience] = useState('');
  const [length, setLength] = useState('');
  const [prompt, setPrompt] = useState('');

  const onGo = () => {
    if (!prompt.trim() || !genre || !audience || !length) return;
    onStart({ prompt: prompt.trim(), genre, audience, length });
  };

  // 题材+读者+篇幅+输入框文字全部就绪，按钮才可点
  const ready = !!prompt.trim() && !!genre && !!audience && !!length;

  const tag = (label: string, on: boolean, onClick: () => void) => (
    <span
      onClick={onClick}
      className={`cursor-pointer rounded-full border px-3 py-1 text-xs transition ${
        on
          ? 'border-emerald-400 bg-emerald-50 font-semibold text-emerald-700'
          : 'border-stone-200 bg-white text-stone-500 hover:border-emerald-300 hover:text-emerald-600'
      }`}
    >
      {label}
    </span>
  );

  return (
    <div className="mb-6 rounded-2xl border border-stone-200/80 bg-[var(--c-surface,#fdfcf7)] p-6 shadow-[0_1px_3px_rgba(0,0,0,0.03)]">
      <div className="mb-4 flex items-baseline gap-2.5">
        <h2 className="font-display text-lg font-bold text-stone-900">一句话开始创作</h2>
        <span className="text-xs text-stone-400">描述一个念头，AI 先写出第一章，你边看边改</span>
      </div>

      <div className="mb-3.5 flex items-center gap-2.5">
        <span className="w-[52px] shrink-0 text-xs text-stone-400">题材</span>
        <div className="flex flex-wrap gap-1.5">
          {GENRES.map((g) => tag(g, genre === g, () => setGenre(genre === g ? '' : g)))}
          <span className="cursor-pointer rounded-full border border-dashed border-stone-300 px-3 py-1 text-xs text-stone-400 hover:border-emerald-300 hover:text-emerald-600">＋更多</span>
        </div>
      </div>

      <div className="mb-3.5 flex items-center gap-2.5">
        <span className="w-[52px] shrink-0 text-xs text-stone-400">读者</span>
        <div className="flex gap-1.5">
          {AUDIENCES.map((a) => tag(a, audience === a, () => setAudience(audience === a ? '' : a)))}
        </div>
        <span className="ml-4 w-[52px] shrink-0 text-xs text-stone-400">篇幅</span>
        <div className="flex gap-1.5">
          {LENGTHS.map((l) => tag(l, length === l, () => setLength(length === l ? '' : l)))}
        </div>
      </div>

      <div className="mt-4 flex gap-3">
        <textarea
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          maxLength={300}
          placeholder="例：一个被退婚的少年立下三年之约，逆袭成为大陆强者…"
          className="min-h-[140px] flex-1 resize-none rounded-xl border border-stone-200 bg-white px-4 py-3.5 text-sm leading-relaxed text-stone-800 outline-none transition placeholder:text-stone-300 focus:border-emerald-400 focus:ring-2 focus:ring-emerald-100"
        />
        <div className="flex w-[120px] shrink-0 flex-col items-end justify-between">
          <span className="text-[11px] text-stone-300">{prompt.length} / 300</span>
          <button
            onClick={onGo}
            disabled={!ready}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Sparkles size={14} />
            开始写
          </button>
        </div>
      </div>
      <div className="mt-2.5 flex items-center gap-1.5 text-[11px] text-stone-400">
        <span className="h-1 w-1 rounded-full bg-emerald-500" />
        {!ready ? '选好题材、读者、篇幅并填写想法后即可开始' : '生成第一章初稿后进入改稿界面，满意再存为作品'}
      </div>
    </div>
  );
}
