/**
 * 首页 v2 · 编辑工坊（ATELIER）· 控制台形态
 * 信息优先级（2026-09-07 与作者对齐）：一句话创作栏是首屏第一视觉，
 * 「继续写」压成紧凑条，任务动态与历史建书双栏并排一眼可见，
 * 写作年历收底。空态（无作品）保留大标题引导。
 * 数据与弹窗全部复用 useStoryShelf / 现有 API，不新增后端。
 */
import { useEffect, useState } from 'react';
import { AlertTriangle, ArrowRight, ChevronLeft, ChevronRight, Plus, Upload } from 'lucide-react';
import { fetchDashboardStats, type Story, type DashboardStats } from '../../../lib/api';
import { mangaThumbUrl } from '../../../lib/api/manga';
import { getGraphStatus, type GraphStatus } from '../../../lib/api/stories';
import { authStore } from '../../../lib/auth/authStore';
import { useStoryShelf } from '../../../hooks/useStoryShelf';
import Sidebar, { type SidebarKey } from '../../Sidebar';
import { MaskLine, Reveal } from './fx';
import CreateBar from './CreateBar';
import Almanac from './Almanac';
import TaskTray from './TaskTray';
import HistoryBuild from './HistoryBuild';
import DeskGrid from './DeskGrid';
import './home-v2.css';

interface Props {
  onSelectStory: (story: Story) => void;
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  onOpenGenWrite?: (params: { prompt: string; genre: string; audience: string; length: string }) => void;
}

function greeting(): string {
  const h = new Date().getHours();
  if (h < 5) return '夜深了';
  if (h < 11) return '早上好';
  if (h < 14) return '中午好';
  if (h < 18) return '下午好';
  return '晚上好';
}

function todayLabel(): string {
  const d = new Date();
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日 · 周${'日一二三四五六'[d.getDay()]}`;
}

export default function HomeV2({ onSelectStory, onOpenApiKey, onNavigate, onOpenGenWrite }: Props) {
  const shelf = useStoryShelf(onSelectStory);
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [memoryStatus, setMemoryStatus] = useState<GraphStatus | null>(null);

  useEffect(() => {
    fetchDashboardStats()
      .then(setStats)
      .catch((err) => { console.warn('[home] 写作统计加载失败（年历将显示 0）:', err); });
  }, []);

  useEffect(() => {
    const storyId = shelf.stories[0]?.id;
    if (!storyId) {
      setMemoryStatus(null);
      return;
    }
    let active = true;
    getGraphStatus(storyId)
      .then((status) => { if (active) setMemoryStatus(status); })
      .catch((err) => { console.warn('[home] 记忆状态加载失败:', err); if (active) setMemoryStatus(null); });
    return () => { active = false; };
  }, [shelf.stories]);

  if (shelf.loading) {
    return (
      <div className="h-screen flex items-center justify-center text-stone-400">
        <div className="flex flex-col items-center gap-3">
          <div className="w-12 h-12 rounded-xl bg-emerald-500 flex items-center justify-center text-white text-xl font-black animate-pulse-soft">
            懒
          </div>
          <span className="text-sm">正在打开你的写作工作台…</span>
        </div>
      </div>
    );
  }

  const user = authStore.getState().user;
  const needKey = user !== null && !user?.has_active_text_endpoint;
  const latest = shelf.stories[0] ?? null;

  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-2.5 sm:gap-3 p-2.5 sm:p-3">
      <Sidebar
        active="home"
        onChange={(key) => {
          if (key === 'home') return;
          onNavigate(key);
        }}
        onOpenApiKey={onOpenApiKey}
      />

      <div className="hv2-shell flex-1 flex flex-col min-w-0 rounded-xl overflow-hidden">
        <div className="hv2-noise" aria-hidden="true" />
        <div className="hv2-orb hv2-orb-a" aria-hidden="true" />
        <div className="hv2-orb hv2-orb-b" aria-hidden="true" />

        {needKey && (
          <div className="hv2-keybar">
            <AlertTriangle size={14} className="shrink-0" />
            <span className="flex-1 min-w-0">还没有配置文本模型——AI 续写、一致性检查和作品记忆整理都需要它。</span>
            <button onClick={onOpenApiKey}>去配置</button>
          </div>
        )}

        <div className="hv2-top">
          <span className="hv2-date">{todayLabel()}</span>
        </div>

        <main className="hv2-main">
          {/* 一句话创作：首屏第一视觉 */}
          {onOpenGenWrite && <CreateBar onLaunch={onOpenGenWrite} />}

          {/* 继续写：紧凑条（空态时显示大标题引导） */}
          <Reveal delay={20}>
            {latest ? (
              <ContinueStrip
                stories={shelf.stories}
                memoryStatus={memoryStatus}
                onSelect={onSelectStory}
                onCreate={() => shelf.openNew()}
              />
            ) : (
              <EmptyHero onCreate={() => shelf.openNew()} onImport={shelf.openImport} />
            )}
          </Reveal>

          {/* 我的书桌：全部作品卡墙（进度/记忆/状态一眼扫完） */}
          <DeskGrid stories={shelf.stories} refreshKey={memoryStatus ? 1 : 0} onSelect={onSelectStory} />

          {/* 任务动态 | 历史建书：双栏并排 */}
          <div className="hv2-cols">
            <TaskTray
              stories={shelf.stories}
              refreshKey={memoryStatus ? 1 : 0}
              onOpenMarket={() => onNavigate('market')}
              onOpenGenWrite={() => onOpenGenWrite?.({ prompt: '', genre: '', audience: '', length: '' })}
            />
            <HistoryBuild
              onOpenStory={onSelectStory}
              onNavigate={onNavigate}
              onOpenGenWrite={() => onOpenGenWrite?.({ prompt: '', genre: '', audience: '', length: '' })}
            />
          </div>

          <Almanac stats={stats} storyCount={stats?.story_count ?? shelf.stories.length} />
        </main>
      </div>

      {shelf.dialogs}
    </div>
  );
}

// ─── 继续写：紧凑条（封面缩略 + 书名 + 元信息 + 行动） ────

function ContinueStrip({
  stories,
  memoryStatus,
  onSelect,
  onCreate,
}: {
  stories: Story[];
  memoryStatus: GraphStatus | null;
  onSelect: (s: Story) => void;
  onCreate: () => void;
}) {
  const [idx, setIdx] = useState(0);
  const story = stories[Math.min(idx, stories.length - 1)];
  const coverUrl = story.cover_image ? mangaThumbUrl(story.cover_image, 160) : null;

  return (
    <section className="hv2-strip" aria-label="继续写作">
      <button className="hv2-strip-cover" onClick={() => onSelect(story)} title="进入作品">
        {coverUrl ? (
          <img src={coverUrl} alt={story.title} />
        ) : (
          <span className={`hv2-strip-cover-fallback hv2-c${story.id % 6}`}>{story.title.slice(0, 2)}</span>
        )}
      </button>
      <div className="hv2-strip-main">
        <div className="hv2-strip-greet">{greeting()}，继续写</div>
        <h1 className="hv2-strip-title">
          <MaskLine>《{story.title}》</MaskLine>
        </h1>
        <div className="hv2-strip-meta">
          <span className={`hv2-chip ${memoryStatus?.built ? '' : 'wait'}`}>
            {memoryStatus?.built
              ? `已记住 ${memoryStatus.character_count} 位角色 · ${memoryStatus.foreshadowing_count} 条伏笔`
              : '作品记忆待同步'}
          </span>
          {story.chapter_count !== undefined && (
            <span>
              {story.chapter_count} 章
              {story.total_words !== undefined && ` · ${(story.total_words / 10000).toFixed(1)} 万字`}
            </span>
          )}
          {story.genre && <span>{story.genre}</span>}
        </div>
      </div>
      <div className="hv2-strip-actions">
        <button className="hv2-cta beam" onClick={() => onSelect(story)}>
          进入作品 <ArrowRight size={15} />
        </button>
        <button className="hv2-ghost" onClick={onCreate}>
          <Plus size={14} /> 新建
        </button>
        {stories.length > 1 && (
          <div className="hv2-strip-nav">
            <button
              className="hv2-book-nav-btn"
              onClick={() => setIdx((i) => Math.max(0, i - 1))}
              disabled={idx === 0}
              title="上一本"
            >
              <ChevronLeft size={13} />
            </button>
            <span className="hv2-book-pos">{idx + 1}/{stories.length}</span>
            <button
              className="hv2-book-nav-btn"
              onClick={() => setIdx((i) => Math.min(stories.length - 1, i + 1))}
              disabled={idx === stories.length - 1}
              title="下一本"
            >
              <ChevronRight size={13} />
            </button>
          </div>
        )}
      </div>
    </section>
  );
}

// ─── 空态引导（无作品时） ────

function EmptyHero({ onCreate, onImport }: { onCreate: () => void; onImport: () => void }) {
  return (
    <section className="hv2-hero" aria-label="开始创作">
      <div className="hv2-hero-l">
        <div className="hv2-eyebrow">从这里开始</div>
        <h1 className="hv2-h1">
          <MaskLine>每个好故事，</MaskLine>
          <MaskLine delay={120}>
            都始于 <em>一句话</em>。
          </MaskLine>
        </h1>
        <p className="hv2-sub">导入已有的长篇，或者从一句灵感开始。懒人写作会替你记住角色、伏笔和每一次修改。</p>
        <div className="hv2-hero-actions">
          <button className="hv2-cta" onClick={onCreate}>
            <Plus size={15} /> 新建作品
          </button>
          <button className="hv2-ghost" onClick={onImport}>
            <Upload size={14} /> 导入长篇
          </button>
        </div>
      </div>
    </section>
  );
}
