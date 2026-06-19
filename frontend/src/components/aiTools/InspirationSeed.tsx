/**
 * 灵感种子：关键词 → 剧情雏形 → 完整大纲。
 *
 * 三阶段流式：
 * 1. 用户输入关键词/题材
 * 2. AI 给 3 个剧情雏形（核心冲突 + 一句话摘要）
 * 3. 用户选一个 → AI 展开为完整大纲（开端/发展/高潮/结局）
 *
 * 复用 streamAIAssist 端点。
 */
import { useRef, useState } from 'react';
import { Lightbulb, ChevronRight, Loader2, StopCircle, Copy, RotateCcw } from 'lucide-react';
import { toast } from 'sonner';
import { streamAIAssist } from '../../api';

type Stage = 'input' | 'seeds' | 'outline';

interface Seed {
  /** 一句话摘要 */
  title: string;
  /** 核心冲突 + 卖点 */
  detail: string;
}

function buildSeedPrompt(keywords: string, genre: string): string {
  return [
    `根据以下关键词构思 3 个不同方向的小说剧情雏形。`,
    `关键词：${keywords.trim()}`,
    `题材偏好：${genre.trim() || '不限'}`,
    '',
    '严格输出格式（必须用「===SEED===」分隔，不要任何额外解释）：',
    '===SEED===',
    '标题：（一句话剧情摘要，不超过 25 字）',
    '核心冲突：（这个故事的主要矛盾，2-3 句话）',
    '===SEED===',
    '标题：…',
    '核心冲突：…',
    '===SEED===',
    '标题：…',
    '核心冲突：…',
  ].join('\n');
}

function buildOutlinePrompt(keywords: string, seedTitle: string, seedDetail: string): string {
  return [
    `请基于以下剧情雏形展开为完整大纲。`,
    `关键词：${keywords.trim()}`,
    `剧情摘要：${seedTitle}`,
    `核心冲突：${seedDetail}`,
    '',
    '严格输出格式（不要任何额外解释，按四幕结构）：',
    '## 开端',
    '（主角处境、世界观、引发事件，3-5 句话）',
    '## 发展',
    '（主要冲突的层层升级，关键转折点，5-8 句话）',
    '## 高潮',
    '（最大对决，主角面临的核心抉择，3-5 句话）',
    '## 结局',
    '（结果与余韵，伏笔回收，2-4 句话）',
  ].join('\n');
}

function parseSeeds(raw: string): Seed[] {
  // 用 ===SEED=== 分块；缺失时尝试启发式分段（== 或 三 - 或空行 + "标题"）
  let chunks = raw.split(/===SEED===/g).map((s) => s.trim()).filter(Boolean);
  if (chunks.length < 2) {
    // fallback：按"标题："出现位置切
    const idxs: number[] = [];
    const re = /(?:^|\n)\s*\*?\*?标题[：:]/g;
    let m;
    while ((m = re.exec(raw)) != null) idxs.push(m.index);
    if (idxs.length >= 2) {
      chunks = idxs.map((idx, i) => raw.slice(idx, idxs[i + 1] ?? raw.length).trim());
    }
  }
  return chunks
    .map((chunk) => {
      const titleMatch = chunk.match(/标题[：:]\s*(.+?)(?:\n|$)/);
      const detailMatch = chunk.match(/核心冲突[：:]\s*([\s\S]+?)$/);
      const title = titleMatch?.[1]?.trim() ?? '';
      const detail = detailMatch?.[1]?.trim() ?? chunk.replace(titleMatch?.[0] ?? '', '').trim();
      if (!title && !detail) return null;
      return { title: title || '（未命名雏形）', detail };
    })
    .filter((x): x is Seed => x !== null);
}

export default function InspirationSeed() {
  const [stage, setStage] = useState<Stage>('input');
  const [keywords, setKeywords] = useState('');
  const [genre, setGenre] = useState('');
  const [seedsRaw, setSeedsRaw] = useState('');
  const [outlineText, setOutlineText] = useState('');
  const [busy, setBusy] = useState(false);
  const [activeSeed, setActiveSeed] = useState<Seed | null>(null);
  const ctrlRef = useRef<AbortController | null>(null);

  const seeds = parseSeeds(seedsRaw);

  const generateSeeds = () => {
    if (!keywords.trim()) {
      toast.info('先输入关键词');
      return;
    }
    setSeedsRaw('');
    setOutlineText('');
    setStage('seeds');
    setBusy(true);
    let collected = '';
    const ctrl = streamAIAssist({
      action: 'continue',
      text: buildSeedPrompt(keywords, genre),
      onDelta: (d) => {
        collected += d;
        setSeedsRaw(collected);
      },
      onDone: () => {
        setBusy(false);
        ctrlRef.current = null;
      },
      onError: (msg) => {
        setBusy(false);
        ctrlRef.current = null;
        toast.error('生成失败', { description: msg });
      },
    });
    ctrlRef.current = ctrl;
  };

  const expandToOutline = (seed: Seed) => {
    setActiveSeed(seed);
    setOutlineText('');
    setStage('outline');
    setBusy(true);
    let collected = '';
    const ctrl = streamAIAssist({
      action: 'continue',
      text: buildOutlinePrompt(keywords, seed.title, seed.detail),
      onDelta: (d) => {
        collected += d;
        setOutlineText(collected);
      },
      onDone: () => {
        setBusy(false);
        ctrlRef.current = null;
      },
      onError: (msg) => {
        setBusy(false);
        ctrlRef.current = null;
        toast.error('生成失败', { description: msg });
      },
    });
    ctrlRef.current = ctrl;
  };

  const stop = () => {
    ctrlRef.current?.abort();
    ctrlRef.current = null;
    setBusy(false);
  };

  const reset = () => {
    stop();
    setSeedsRaw('');
    setOutlineText('');
    setActiveSeed(null);
    setStage('input');
  };

  const copy = async (text: string, label = '已复制') => {
    if (!text.trim()) return;
    try {
      await navigator.clipboard.writeText(text.trim());
      toast.success(label);
    } catch {
      toast.error('复制失败');
    }
  };

  return (
    <div className="h-full flex flex-col gap-4 px-2 pb-4">
      {/* 输入区 */}
      <div className="rounded-2xl border border-stone-200 bg-stone-50/50 p-5">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <Lightbulb size={16} className="text-emerald-600" />
            <h2 className="text-sm font-bold text-stone-800">灵感种子</h2>
            <span className="text-[10px] text-stone-400">关键词 → 雏形 → 完整大纲</span>
          </div>
          {stage !== 'input' && (
            <button
              onClick={reset}
              className="inline-flex items-center gap-1 text-xs text-stone-500 hover:text-stone-900 transition"
            >
              <RotateCcw size={11} /> 重新开始
            </button>
          )}
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="text-xs font-medium text-stone-500 mb-1 block">
              关键词 <span className="text-rose-500">*</span>
            </label>
            <input
              type="text"
              value={keywords}
              onChange={(e) => setKeywords(e.target.value)}
              placeholder="如：失忆、双胞胎、海上灯塔"
              disabled={stage !== 'input'}
              className="w-full text-sm px-3 py-2 rounded-lg border border-stone-200 bg-white outline-none focus:border-emerald-400 focus:ring-2 focus:ring-emerald-200/40 disabled:opacity-60"
            />
          </div>
          <div>
            <label className="text-xs font-medium text-stone-500 mb-1 block">题材偏好（可选）</label>
            <input
              type="text"
              value={genre}
              onChange={(e) => setGenre(e.target.value)}
              placeholder="如：悬疑、奇幻、爱情"
              disabled={stage !== 'input'}
              className="w-full text-sm px-3 py-2 rounded-lg border border-stone-200 bg-white outline-none focus:border-emerald-400 focus:ring-2 focus:ring-emerald-200/40 disabled:opacity-60"
            />
          </div>
        </div>

        {stage === 'input' && (
          <button
            onClick={generateSeeds}
            disabled={!keywords.trim()}
            className="mt-4 inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium bg-emerald-500 hover:bg-emerald-600 text-white disabled:opacity-30 disabled:cursor-not-allowed transition"
          >
            <Lightbulb size={14} /> 生成 3 个剧情雏形
          </button>
        )}
      </div>

      {/* 雏形列表 */}
      {(stage === 'seeds' || stage === 'outline') && (
        <div>
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-semibold text-stone-700">剧情雏形</h3>
            {busy && stage === 'seeds' && (
              <button
                onClick={stop}
                className="inline-flex items-center gap-1 text-xs text-rose-600 hover:text-rose-700"
              >
                <StopCircle size={12} /> 停止
              </button>
            )}
          </div>
          {seeds.length === 0 && busy && (
            <div className="text-center text-stone-400 py-6 inline-flex w-full items-center justify-center gap-2">
              <Loader2 size={14} className="animate-spin" /> AI 正在构思…
            </div>
          )}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
            {seeds.map((seed, i) => {
              const isActive = activeSeed?.title === seed.title;
              return (
                <button
                  key={`${seed.title}-${i}`}
                  onClick={() => !busy && expandToOutline(seed)}
                  disabled={busy}
                  className={`text-left rounded-xl border p-4 transition ${
                    isActive
                      ? 'border-emerald-300 bg-emerald-50 ring-2 ring-emerald-200/60'
                      : 'border-stone-200 bg-white hover:border-emerald-300 hover:shadow-sm'
                  } ${busy ? 'opacity-70 cursor-not-allowed' : ''}`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="text-xs font-semibold text-stone-500">雏形 {i + 1}</div>
                    {!busy && <ChevronRight size={12} className="text-stone-400" />}
                  </div>
                  <div className="mt-2 text-sm font-bold text-stone-900 leading-snug">{seed.title}</div>
                  <div className="mt-2 text-xs text-stone-600 leading-relaxed line-clamp-4">{seed.detail}</div>
                </button>
              );
            })}
          </div>
          {seeds.length > 0 && !busy && stage === 'seeds' && (
            <div className="mt-3 text-[11px] text-stone-400 text-center">点击任一雏形展开为完整大纲</div>
          )}
        </div>
      )}

      {/* 大纲区 */}
      {stage === 'outline' && activeSeed && (
        <div className="flex-1 min-h-0 flex flex-col">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-semibold text-stone-700">「{activeSeed.title}」 完整大纲</h3>
            <div className="flex items-center gap-3">
              {busy ? (
                <button
                  onClick={stop}
                  className="inline-flex items-center gap-1 text-xs text-rose-600 hover:text-rose-700"
                >
                  <StopCircle size={12} /> 停止
                </button>
              ) : (
                outlineText.trim() && (
                  <button
                    onClick={() => copy(outlineText, '大纲已复制')}
                    className="inline-flex items-center gap-1 text-xs text-stone-600 hover:text-stone-900"
                  >
                    <Copy size={12} /> 复制大纲
                  </button>
                )
              )}
            </div>
          </div>
          <div className="flex-1 overflow-y-auto rounded-2xl border border-stone-200 bg-white p-5">
            {!outlineText && busy && (
              <div className="text-center text-stone-400 inline-flex w-full items-center justify-center gap-2">
                <Loader2 size={14} className="animate-spin" /> 正在展开大纲…
              </div>
            )}
            {outlineText && (
              <pre className="whitespace-pre-wrap text-sm text-stone-800 leading-relaxed font-sans">
                {outlineText}
              </pre>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
