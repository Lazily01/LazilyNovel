/**
 * 短剧改编：选择章节 → AI 改编为标准短剧剧本（SSE 流式输出）。
 */
import { useEffect, useRef, useState } from 'react';
import { Clapperboard, Copy, Download, Loader2, RotateCcw, StopCircle } from 'lucide-react';
import { toast } from 'sonner';
import { convertScript, listChapters, type Chapter } from '../../lib/api';

const SCRIPT_STYLES = ['竖屏短剧', '横屏短剧', '广播剧剧本'] as const;

interface Props {
  storyId: number;
}

export default function ScriptConverter({ storyId }: Props) {
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [loadingChapters, setLoadingChapters] = useState(true);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [style, setStyle] = useState<string>(SCRIPT_STYLES[0]);
  const [episodes, setEpisodes] = useState(1);
  const [output, setOutput] = useState('');
  const [generating, setGenerating] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const outputRef = useRef<HTMLPreElement>(null);

  useEffect(() => {
    setLoadingChapters(true);
    listChapters(storyId)
      .then((chs) => setChapters(chs))
      .catch(() => toast.error('加载章节失败'))
      .finally(() => setLoadingChapters(false));
  }, [storyId]);

  const toggle = (id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const selectAll = () => setSelected(new Set(chapters.map((c) => c.id)));
  const clearAll = () => setSelected(new Set());

  const startConvert = () => {
    if (selected.size === 0) {
      toast.error('请至少选择一个章节');
      return;
    }
    setOutput('');
    setGenerating(true);
    const ids = chapters.filter((c) => selected.has(c.id)).map((c) => c.id);
    abortRef.current = convertScript(
      storyId,
      { chapter_ids: ids, style, max_episodes: episodes },
      (delta) => {
        setOutput((prev) => prev + delta);
        // 自动滚到底部
        requestAnimationFrame(() => {
          outputRef.current?.scrollTo({ top: outputRef.current.scrollHeight });
        });
      },
      () => setGenerating(false),
      (err) => {
        setGenerating(false);
        toast.error(`改编失败：${err}`);
      },
    );
  };

  const stopConvert = () => {
    abortRef.current?.abort();
    setGenerating(false);
  };

  const copyScript = async () => {
    if (!output) return;
    await navigator.clipboard.writeText(output);
    toast.success('剧本已复制');
  };

  const exportTxt = () => {
    if (!output) return;
    const blob = new Blob([output], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = '短剧剧本.txt';
    a.click();
    URL.revokeObjectURL(url);
    toast.success('已导出 .txt');
  };

  return (
    <div className="max-w-4xl mx-auto space-y-5">
      {/* 章节选择 */}
      <section className="rounded-xl border border-stone-200/70 bg-white p-4">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm font-semibold text-stone-800 flex items-center gap-1.5">
            <Clapperboard size={15} className="text-orange-500" />
            选择章节
          </h3>
          <div className="flex gap-2 text-xs">
            <button onClick={selectAll} className="text-stone-500 hover:text-stone-900 transition">全选</button>
            <button onClick={clearAll} className="text-stone-500 hover:text-stone-900 transition">清空</button>
          </div>
        </div>
        {loadingChapters ? (
          <div className="text-xs text-stone-400 py-3">加载章节中…</div>
        ) : chapters.length === 0 ? (
          <div className="text-xs text-stone-400 py-3">这个故事还没有章节，先去写点内容吧。</div>
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2 max-h-48 overflow-y-auto pr-1">
            {chapters.map((ch) => (
              <label
                key={ch.id}
                className={`flex items-center gap-2 rounded-lg border px-2.5 py-2 text-xs cursor-pointer transition select-none ${
                  selected.has(ch.id)
                    ? 'border-orange-300 bg-orange-50/70 text-stone-900'
                    : 'border-stone-200 hover:border-stone-300 text-stone-600'
                }`}
              >
                <input
                  type="checkbox"
                  checked={selected.has(ch.id)}
                  onChange={() => toggle(ch.id)}
                  className="accent-orange-500 w-3.5 h-3.5 shrink-0"
                />
                <span className="truncate">第{ch.chapter_number}章 {ch.title || '未命名'}</span>
              </label>
            ))}
          </div>
        )}
      </section>

      {/* 参数设置 */}
      <section className="rounded-xl border border-stone-200/70 bg-white p-4 flex flex-wrap items-center gap-5">
        <div className="flex items-center gap-2">
          <span className="text-xs font-medium text-stone-600">剧本风格</span>
          <select
            value={style}
            onChange={(e) => setStyle(e.target.value)}
            className="text-xs border border-stone-200 rounded-lg px-2.5 py-1.5 bg-white focus:outline-none focus:ring-2 focus:ring-orange-200"
          >
            {SCRIPT_STYLES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs font-medium text-stone-600">集数</span>
          <select
            value={episodes}
            onChange={(e) => setEpisodes(Number(e.target.value))}
            className="text-xs border border-stone-200 rounded-lg px-2.5 py-1.5 bg-white focus:outline-none focus:ring-2 focus:ring-orange-200"
          >
            {Array.from({ length: 10 }, (_, i) => i + 1).map((n) => (
              <option key={n} value={n}>{n} 集</option>
            ))}
          </select>
        </div>
        <div className="ml-auto flex gap-2">
          {generating ? (
            <button
              onClick={stopConvert}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-medium bg-stone-100 text-stone-700 hover:bg-stone-200 transition"
            >
              <StopCircle size={14} /> 停止
            </button>
          ) : (
            <button
              onClick={startConvert}
              disabled={selected.size === 0}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-semibold bg-orange-500 text-white hover:bg-orange-600 disabled:opacity-40 disabled:cursor-not-allowed transition shadow-sm"
            >
              <Clapperboard size={14} /> 开始改编
            </button>
          )}
          {output && !generating && (
            <button
              onClick={startConvert}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium border border-stone-200 text-stone-600 hover:bg-stone-50 transition"
              title="重新生成"
            >
              <RotateCcw size={13} />
            </button>
          )}
        </div>
      </section>

      {/* 输出区 */}
      {(output || generating) && (
        <section className="rounded-xl border border-stone-200/70 bg-white overflow-hidden">
          <div className="flex items-center justify-between px-4 py-2.5 border-b border-stone-100">
            <span className="text-xs font-medium text-stone-600">
              {generating ? (
                <span className="inline-flex items-center gap-1.5">
                  <Loader2 size={13} className="animate-spin text-orange-500" /> 正在改编…
                </span>
              ) : (
                `改编完成（${output.length} 字）`
              )}
            </span>
            {output && !generating && (
              <div className="flex gap-2">
                <button
                  onClick={copyScript}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs text-stone-600 hover:bg-stone-100 transition"
                >
                  <Copy size={12} /> 复制剧本
                </button>
                <button
                  onClick={exportTxt}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs text-stone-600 hover:bg-stone-100 transition"
                >
                  <Download size={12} /> 导出 .txt
                </button>
              </div>
            )}
          </div>
          <pre
            ref={outputRef}
            className="px-5 py-4 text-[13px] leading-relaxed text-stone-800 whitespace-pre-wrap font-sans max-h-[55vh] overflow-y-auto"
          >
            {output}
            {generating && <span className="inline-block w-1.5 h-4 bg-orange-400 animate-pulse ml-0.5 align-text-bottom" />}
          </pre>
        </section>
      )}
    </div>
  );
}
