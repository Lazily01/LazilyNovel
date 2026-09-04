/**
 * 作品分析 · 「藏书阁」（主应用壳内）。
 *
 * v2 设计概念：每部作品的设定集是书架上一本立着的书——
 * 竖排书名书脊（宽度随章节数、高度略参差）、底部鎏金带显示分析进度；
 * 点击书脊把它「抽出来」，下方展开阅读案台：简介、进度环、进入设定集。
 * 再次点击已抽出的书脊 = 直接进入。
 */
import { useCallback, useEffect, useState } from 'react';
import { ArrowRight, BookOpen, Loader2, RefreshCw } from 'lucide-react';
import Sidebar, { type SidebarKey } from '../../components/Sidebar';
import { listNovels, type AnalysisNovel } from '../../lib/api/storyAnalysis';
import '../../components/home/v2/home-v2.css';
import '../world-v2.css';
import { errorMessage } from "../../lib/errors";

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

/** 书脊尺寸：厚度随章节数，高度按 id 略参差（真实书架感） */
function spineSize(novel: AnalysisNovel): { width: number; height: number } {
  const seed = Math.abs(Number(novel.id) || 0);
  const total = novel.total_chapters || 0;
  return {
    width: Math.min(92, Math.max(54, 44 + Math.round(total * 0.9))),
    height: 176 + (seed % 4) * 14,
  };
}

/** 封面渐变：与首页精装书同一组（hv2-c0..c5），按 id 稳定取色 */
function coverClass(seed: number): string {
  return `hv2-c${Math.abs(seed) % 6}`;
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
  /** 当前抽出来的那本书（案台上展示） */
  const [sel, setSel] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await listNovels();
      setNovels(rows);
    } catch (e: unknown) {
      setError(errorMessage(e, '加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // 默认抽出第一本，让案台不空着
  useEffect(() => {
    if (!sel && novels.length > 0) setSel(String(novels[0].id));
  }, [novels, sel]);

  const analyzedCount = novels.filter((n) => (n.analysis_progress || 0) >= 1).length;
  const current = novels.find((n) => String(n.id) === sel) ?? null;

  const handleSpineClick = (novel: AnalysisNovel) => {
    const id = String(novel.id);
    if (sel === id) onOpenStory(Number(novel.id));
    else setSel(id);
  };

  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-2.5 sm:gap-3 p-2.5 sm:p-3">
      <Sidebar active="world" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
      <main className="hv2-shell flex-1 min-w-0 rounded-2xl border border-[var(--c-border)] shadow-sm flex flex-col overflow-hidden">
        <div className="hv2-noise" />
        <div className="hv2-orb hv2-orb-a" />
        <div className="hv2-orb hv2-orb-b" />

        {/* 页头 */}
        <header className="ws2-head">
          <div className="min-w-0">
            <div className="ws2-eyebrow">世界观 · 藏书阁</div>
            <h1 className="ws2-h1">你的设定藏书阁</h1>
            <p className="ws2-sub">
              每部作品都是一本设定集：人物、关系、地图、时间线、伏笔，由 AI 逐章整理。点一下书脊，把它抽出来翻翻。
            </p>
          </div>
          <div className="ws2-counts">
            <span>
              <b>{novels.length}</b> 部藏书
            </span>
            <span className="sep">·</span>
            <span className="done">
              <b>{analyzedCount}</b> 部已整理
            </span>
            <button
              onClick={() => void load()}
              disabled={loading}
              title="刷新"
              className="ws2-refresh"
            >
              <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
            </button>
          </div>
        </header>

        {/* 内容 */}
        <div className="ws2-body">
          {loading ? (
            <div className="ws2-state">
              <Loader2 size={24} className="animate-spin" style={{ color: 'var(--c-brand-hover)' }} />
              <span>正在整理你的藏书…</span>
            </div>
          ) : error ? (
            <div className="ws2-state">
              <span className="err-txt">{error}</span>
              <button onClick={() => void load()} className="retry">
                重试
              </button>
            </div>
          ) : novels.length === 0 ? (
            <div className="ws2-state">
              <div className="ic">
                <BookOpen size={24} strokeWidth={1.5} />
              </div>
              <span>书架还空着。先在「长篇写作」里导入一本。</span>
            </div>
          ) : (
            <>
              {/* 书架 */}
              <div className="ws2-shelf">
                {novels.map((n, i) => (
                  <Spine
                    key={n.id}
                    novel={n}
                    delay={i * 60}
                    active={String(n.id) === sel}
                    onClick={() => handleSpineClick(n)}
                  />
                ))}
                {/* 虚位以待：暗示书架还能添新书 */}
                <div className="ws2-slot" style={{ animationDelay: `${novels.length * 60}ms` }}>
                  <div className="ws2-ghost">虚位以待</div>
                  <div className="ws2-shadow" />
                </div>
              </div>

              {/* 阅读案台：抽出来的那本书 */}
              {current && (
                <ReadingDesk
                  key={String(current.id)}
                  novel={current}
                  onOpen={() => onOpenStory(Number(current.id))}
                />
              )}
            </>
          )}
        </div>
      </main>
    </div>
  );
}

/** 一本立着的书：竖排书名 + 鎏金进度带 + 落地投影 */
function Spine({
  novel,
  delay,
  active,
  onClick,
}: {
  novel: AnalysisNovel;
  delay: number;
  active: boolean;
  onClick: () => void;
}) {
  const progress = Math.round((novel.analysis_progress || 0) * 100);
  const { width, height } = spineSize(novel);

  return (
    <div className={`ws2-slot ${active ? 'on' : ''}`} style={{ animationDelay: `${delay}ms` }}>
      <button
        onClick={onClick}
        className={`ws2-spine ${coverClass(Number(novel.id) || 0)}`}
        style={{ width, height }}
        title={active ? `进入《${novel.title}》` : `抽出《${novel.title}》看看`}
      >
        <span className="ws2-spine-eb">设定集</span>
        <span className="ws2-spine-t">{novel.title}</span>
        <span className="ws2-spine-pct">{progress}%</span>
        <span
          className={`ws2-spine-band ${progress >= 100 ? 'full' : ''}`}
          style={{ width: `${Math.max(progress, 4)}%` }}
        />
      </button>
      <div className="ws2-shadow" />
    </div>
  );
}

/** 阅读案台： synopsis + 进度环 + 进入设定集 */
function ReadingDesk({ novel, onOpen }: { novel: AnalysisNovel; onOpen: () => void }) {
  const progress = Math.round((novel.analysis_progress || 0) * 100);
  const total = novel.total_chapters || 0;

  return (
    <div className="ws2-desk">
      <div className="ws2-desk-info">
        <div className="ws2-desk-eb">正在案头 · 抽出翻阅</div>
        <div className="ws2-desk-trow">
          <h3 className="ws2-desk-title">{novel.title}</h3>
          {progress >= 100 && <span className="ws2-pill done">已整理</span>}
          {progress > 0 && progress < 100 && <span className="ws2-pill part">整理中</span>}
        </div>
        {novel.synopsis ? (
          <p className="ws2-desk-syn">{novel.synopsis}</p>
        ) : (
          <p className="ws2-desk-syn empty">分析完成后可生成作品简介</p>
        )}
        <div className="ws2-desk-meta">
          <span>{total} 章</span>
          <span className="sep">·</span>
          <span>{formatUpdated(novel.updated_at)}</span>
          {novel.failed_count > 0 && (
            <>
              <span className="sep">·</span>
              <span className="err">{novel.failed_count} 章失败</span>
            </>
          )}
        </div>
      </div>
      <div className="ws2-desk-side">
        <ProgressRing progress={progress} />
        <span className="ws2-pct">整理进度 {progress}%</span>
        <button onClick={onOpen} className="ws2-go">
          进入设定集
          <ArrowRight size={12} />
        </button>
      </div>
    </div>
  );
}

/** 进度环（SVG）：整理中为琥珀，整理完转品牌绿 */
function ProgressRing({ progress }: { progress: number }) {
  const R = 20;
  const CIRC = 2 * Math.PI * R;
  const offset = CIRC * (1 - progress / 100);
  return (
    <svg viewBox="0 0 48 48" className="ws2-ring h-12 w-12 -rotate-90">
      <circle cx="24" cy="24" r={R} fill="none" style={{ stroke: '#ece5d4' }} strokeWidth="4" />
      <circle
        cx="24"
        cy="24"
        r={R}
        fill="none"
        style={{ stroke: progress >= 100 ? 'var(--c-brand)' : 'var(--hv2-amber)' }}
        strokeWidth="4"
        strokeLinecap="round"
        strokeDasharray={CIRC}
        strokeDashoffset={offset}
      />
    </svg>
  );
}
