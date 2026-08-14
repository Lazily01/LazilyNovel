/**
 * 作品分析 · 设定书架（主应用壳内）。
 *
 * 设计语言：warm-editorial——暖纸背景、衬线标题、克制描边、无重阴影。
 * 与旧版"工具卡片"不同，这里是杂志式通栏大卡：封面在左、简介居中、进度在右。
 * 简介（synopsis）是卡片的核心，展示 3 行。
 */
import { useCallback, useEffect, useState } from 'react';
import { ArrowRight, BookOpen, Loader2, RefreshCw } from 'lucide-react';
import Sidebar, { type SidebarKey } from '../Sidebar';
import { listNovels, type AnalysisNovel } from '../../lib/api/storyAnalysis';

// 与首页书架同款封面配色（视觉语言统一）
const BOOK_PALETTES = [
  { cover: '#24342d', accent: '#86efac' },
  { cover: '#5b3026', accent: '#fcd34d' },
  { cover: '#263a5a', accent: '#93c5fd' },
  { cover: '#3f4c24', accent: '#d9f99d' },
  { cover: '#463257', accent: '#e9d5ff' },
  { cover: '#5b2930', accent: '#fecaca' },
];

function pickPalette(seed: number) {
  return BOOK_PALETTES[Math.abs(seed) % BOOK_PALETTES.length];
}

function formatUpdated(iso: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  const now = new Date();
  const diffDays = Math.floor((now.getTime() - d.getTime()) / 86400000);
  if (diffDays <= 0) return '今天更新';
  if (diffDays === 1) return '昨天更新';
  if (diffDays < 7) return `${diffDays} 天前更新`;
  return d.toLocaleDateString('zh-CN');
}

interface Props {
  onNavigate: (key: SidebarKey) => void;
  onOpenStory: (storyId: number) => void;
  onOpenApiKey: () => void;
}

export default function AnalysisBookshelf({ onNavigate, onOpenStory, onOpenApiKey }: Props) {
  const [novels, setNovels] = useState<AnalysisNovel[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await listNovels();
      setNovels(rows);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : '加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const analyzedCount = novels.filter((n) => (n.analysis_progress || 0) >= 1).length;

  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-2.5 sm:gap-3 p-2.5 sm:p-3">
      <Sidebar active="settings" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
      <main className="flex-1 min-w-0 rounded-xl bg-[var(--c-surface)] border border-stone-200/80 shadow-sm flex flex-col overflow-hidden">
        {/* 页头：eyebrow + 衬线大标题 + 统计（warm-editorial 排版节奏） */}
        <header className="shrink-0 border-b border-stone-100 px-6 sm:px-8 py-5 flex items-end justify-between gap-4">
          <div className="min-w-0">
            <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-emerald-600">
              设定书架
            </div>
            <h1 className="font-display mt-1 text-2xl font-bold text-stone-900">
              你的作品设定集
            </h1>
            <p className="mt-1.5 max-w-md text-xs leading-relaxed text-stone-500">
              每部作品都是一本设定集：人物、关系、地图、时间线、伏笔，由 AI 逐章整理。
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-3 text-[11px] text-stone-500">
            <span>
              <b className="font-display text-base text-stone-900">{novels.length}</b> 部作品
            </span>
            <span className="text-stone-200">·</span>
            <span>
              <b className="font-display text-base text-emerald-700">{analyzedCount}</b> 部已分析
            </span>
            <button
              onClick={() => void load()}
              disabled={loading}
              title="刷新"
              className="ml-1 flex h-8 w-8 items-center justify-center rounded-lg text-stone-400 transition hover:bg-stone-100 hover:text-stone-700 disabled:opacity-50"
            >
              <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
            </button>
          </div>
        </header>

        {/* 内容 */}
        <div className="flex-1 overflow-y-auto px-6 sm:px-8 py-5">
          {loading ? (
            <div className="h-full flex flex-col items-center justify-center gap-3 text-stone-400">
              <Loader2 size={24} className="animate-spin text-emerald-500" />
              <span className="text-sm">正在整理你的设定集…</span>
            </div>
          ) : error ? (
            <div className="h-full flex flex-col items-center justify-center gap-2 text-stone-500">
              <span className="text-sm text-red-500">{error}</span>
              <button onClick={() => void load()} className="text-xs text-emerald-600 hover:underline">
                重试
              </button>
            </div>
          ) : novels.length === 0 ? (
            <div className="h-full flex flex-col items-center justify-center gap-3 text-stone-400">
              <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-stone-100">
                <BookOpen size={24} strokeWidth={1.5} />
              </div>
              <span className="text-sm">还没有作品。先在「长篇写作」里导入一本。</span>
            </div>
          ) : (
            <ul className="space-y-3">
              {novels.map((n) => (
                <NovelCard key={n.id} novel={n} onOpen={() => onOpenStory(Number(n.id))} />
              ))}
            </ul>
          )}
        </div>
      </main>
    </div>
  );
}

/**
 * 杂志式通栏大卡：封面在左、简介居中、进度在右。
 * warm-editorial 规格：大圆角、1px 描边、无重阴影，hover 才轻抬升。
 */
function NovelCard({ novel, onOpen }: { novel: AnalysisNovel; onOpen: () => void }) {
  const progress = Math.round((novel.analysis_progress || 0) * 100);
  const total = novel.total_chapters || 0;
  const palette = pickPalette(Number(novel.id) || 0);

  return (
    <li>
      <button
        onClick={onOpen}
        className="group flex w-full items-stretch gap-4 sm:gap-5 rounded-2xl border border-stone-200/80 bg-[var(--c-surface)] p-4 sm:p-5 text-left transition-all duration-200 hover:-translate-y-0.5 hover:border-emerald-300 hover:shadow-[0_12px_28px_-12px_rgba(24,39,32,0.15)] focus:outline-none focus:ring-2 focus:ring-emerald-200"
      >
        {/* 左：封面块 */}
        <div
          className="relative w-[72px] sm:w-[88px] shrink-0 self-stretch min-h-[128px] overflow-hidden rounded-xl"
          style={{ background: palette.cover }}
        >
          <div className="absolute inset-x-2.5 top-3.5 h-px opacity-60" style={{ background: palette.accent }} />
          <div className="absolute inset-x-2.5 top-6 h-px opacity-30" style={{ background: palette.accent }} />
          <div
            className="flex h-full items-center justify-center p-3 text-center text-3xl font-black"
            style={{ color: palette.accent }}
          >
            {novel.title.slice(0, 1)}
          </div>
          <div className="absolute inset-x-0 bottom-0 h-1" style={{ background: palette.accent }} />
        </div>

        {/* 中：标题 + 简介（核心） */}
        <div className="min-w-0 flex-1 self-center">
          <div className="flex items-center gap-2.5">
            <h3 className="font-display truncate text-base sm:text-lg font-bold text-stone-900">
              {novel.title}
            </h3>
            {progress >= 100 && (
              <span className="shrink-0 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
                已整理
              </span>
            )}
            {progress > 0 && progress < 100 && (
              <span className="shrink-0 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-700">
                整理中
              </span>
            )}
          </div>
          {novel.synopsis ? (
            <p className="mt-2 text-[13px] leading-relaxed text-stone-600 line-clamp-3">
              {novel.synopsis}
            </p>
          ) : (
            <p className="mt-2 text-[13px] italic leading-relaxed text-stone-400 line-clamp-1">
              分析完成后可生成作品简介
            </p>
          )}
          <div className="mt-2.5 flex items-center gap-2.5 text-[11px] text-stone-400">
            <span>{total} 章</span>
            <span className="text-stone-200">·</span>
            <span>{formatUpdated(novel.updated_at)}</span>
            {novel.failed_count > 0 && (
              <>
                <span className="text-stone-200">·</span>
                <span className="text-red-500">{novel.failed_count} 章失败</span>
              </>
            )}
          </div>
        </div>

        {/* 右：进度环 + 进入 */}
        <div className="flex w-[92px] shrink-0 flex-col items-center justify-center gap-2 self-center">
          <ProgressRing progress={progress} />
          <span className="text-[10px] text-stone-400">{progress}%</span>
          <span className="inline-flex items-center gap-1 rounded-lg bg-emerald-50 px-2.5 py-1 text-[11px] font-medium text-emerald-700 transition-colors group-hover:bg-emerald-500 group-hover:text-white">
            进入
            <ArrowRight size={11} />
          </span>
        </div>
      </button>
    </li>
  );
}

/** 进度环（SVG，warm-editorial 克制的装饰） */
function ProgressRing({ progress }: { progress: number }) {
  const R = 20;
  const CIRC = 2 * Math.PI * R;
  const offset = CIRC * (1 - progress / 100);
  return (
    <svg viewBox="0 0 48 48" className="h-12 w-12 -rotate-90">
      <circle cx="24" cy="24" r={R} fill="none" stroke="#f0ece2" strokeWidth="4" />
      <circle
        cx="24"
        cy="24"
        r={R}
        fill="none"
        stroke={progress >= 100 ? '#10b981' : '#34d399'}
        strokeWidth="4"
        strokeLinecap="round"
        strokeDasharray={CIRC}
        strokeDashoffset={offset}
        className="transition-all duration-500"
      />
    </svg>
  );
}
