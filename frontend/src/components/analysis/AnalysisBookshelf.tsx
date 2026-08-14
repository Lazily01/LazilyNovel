/**
 * 作品分析 · 书架页（主应用壳内）。
 *
 * 列出主应用的故事（数据来自 analysis /api/analysis/novels，背后读 Postgres），
 * 点击进入该小说的分析详情页。不再整页跳独立 SPA，左侧栏保留。
 *
 * 桌面 only，不搬 analysis 旧书架的上传/导入/备份/排序等阅读向功能。
 */
import { useCallback, useEffect, useState } from 'react';
import { BookOpen, ChevronRight, Loader2, RefreshCw } from 'lucide-react';
import Sidebar, { type SidebarKey } from '../Sidebar';
import { listNovels, type AnalysisNovel } from '../../lib/api/storyAnalysis';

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

  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-2.5 sm:gap-3 p-2.5 sm:p-3">
      <Sidebar active="settings" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
      <main className="flex-1 min-w-0 rounded-xl bg-white border border-stone-200/80 shadow-sm flex flex-col overflow-hidden">
        {/* 顶栏 */}
        <header className="h-16 px-5 border-b border-stone-100 flex items-center justify-between shrink-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-lg bg-emerald-500 flex items-center justify-center text-white shrink-0">
              <BookOpen size={17} />
            </div>
            <div className="min-w-0">
              <div className="font-display text-sm font-bold text-stone-900 truncate">作品分析</div>
              <div className="text-[11px] text-stone-500 truncate">角色 · 关系 · 地图 · 时间线 · 百科</div>
            </div>
          </div>
          <button
            onClick={() => void load()}
            disabled={loading}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs text-stone-600 hover:bg-stone-50 hover:text-stone-900 transition disabled:opacity-50"
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
            刷新
          </button>
        </header>

        {/* 内容 */}
        <div className="flex-1 overflow-y-auto px-5 py-4">
          {loading ? (
            <div className="h-full flex flex-col items-center justify-center gap-3 text-stone-400">
              <Loader2 size={24} className="animate-spin text-emerald-500" />
              <span className="text-sm">正在加载你的小说…</span>
            </div>
          ) : error ? (
            <div className="h-full flex flex-col items-center justify-center gap-2 text-stone-500">
              <span className="text-sm text-red-500">{error}</span>
              <button onClick={() => void load()} className="text-xs text-emerald-600 hover:underline">
                重试
              </button>
            </div>
          ) : novels.length === 0 ? (
            <div className="h-full flex flex-col items-center justify-center gap-2 text-stone-400">
              <BookOpen size={28} strokeWidth={1.5} />
              <span className="text-sm">还没有小说。先在「长篇写作」里导入一本。</span>
            </div>
          ) : (
            <ul className="grid grid-cols-1 lg:grid-cols-2 gap-3">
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

function NovelCard({ novel, onOpen }: { novel: AnalysisNovel; onOpen: () => void }) {
  const progress = Math.round((novel.analysis_progress || 0) * 100);
  const total = novel.total_chapters || 0;
  const updated = novel.updated_at ? new Date(novel.updated_at).toLocaleDateString('zh-CN') : '—';

  return (
    <li>
      <button
        onClick={onOpen}
        className="w-full text-left rounded-xl border border-stone-200/80 bg-white hover:border-emerald-300 hover:shadow-sm transition p-4 flex flex-col gap-2.5 group"
      >
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            <div className="text-sm font-bold text-stone-900 line-clamp-2">{novel.title}</div>
            <div className="mt-1 text-[11px] text-stone-500 flex items-center gap-2">
              <span>{total} 章</span>
              <span className="text-stone-300">·</span>
              <span>更新 {updated}</span>
            </div>
          </div>
          <ChevronRight size={16} className="text-stone-300 group-hover:text-emerald-500 shrink-0 mt-0.5" />
        </div>

        {novel.synopsis && (
          <p className="text-xs leading-relaxed text-stone-500 line-clamp-2">{novel.synopsis}</p>
        )}

        <div className="flex items-center gap-2">
          <div className="flex-1 h-1.5 rounded-full bg-stone-100 overflow-hidden">
            <div
              className="h-full bg-emerald-500 transition-all"
              style={{ width: `${progress}%` }}
            />
          </div>
          <span className="text-[11px] text-stone-500 tabular-nums w-9 text-right">
            {progress}%
          </span>
        </div>

        <div className="flex items-center gap-1.5 text-[11px]">
          {novel.failed_count > 0 && (
            <span className="px-1.5 py-0.5 rounded bg-red-50 text-red-600 font-medium">
              {novel.failed_count} 章失败
            </span>
          )}
          {progress === 0 && (
            <span className="px-1.5 py-0.5 rounded bg-stone-50 text-stone-500 font-medium">未分析</span>
          )}
          {progress > 0 && progress < 100 && (
            <span className="px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700 font-medium">分析中</span>
          )}
          {progress >= 100 && (
            <span className="px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700 font-medium">已完成</span>
          )}
        </div>
      </button>
    </li>
  );
}
