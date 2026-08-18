import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { motion } from 'motion/react';
import { AlertTriangle, ArrowRight, BookMarked, BookOpen, Clock3, FileText, Flame, Loader2, PenLine, Plus, Sparkles, Upload, type LucideIcon } from 'lucide-react';
import {
  listStories,
  createStory,
  updateStory,
  deleteStory,
  exportStory,
  exportStoryAsMarkdown,
  exportStoryAsTxt,
  importStoryPackage,
  uploadStoryCover,
  mangaThumbUrl,
  getDashboardStats,
  type Story,
  type DashboardStats,
  type CreateStoryPayload,
} from '../api';
import { getGoals, setGoals } from '../lib/api/goals';
import { getGraphStatus, type GraphStatus } from '../lib/api/stories';
import { authStore } from '../lib/auth/authStore';
import Sidebar, { type SidebarKey } from './Sidebar';
import NewStoryDialog from './NewStoryDialog';
import ImportNovelDialog from './ImportNovelDialog';
import ConfirmDialog from './ConfirmDialog';
import AppModal from './shared/AppModal';
import { TrendChart, Heatmap, GoalRing } from './homePage/StatsCharts';
import { Bookshelf, EditTitleModal } from './homePage/Bookshelf';
import { HomeTopBar } from './homePage/HomeTopBar';
import { HomeCreateCard } from './homePage/HomeCreateCard';

interface Props {
  onSelectStory: (story: Story) => void;
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  onOpenGenWrite?: (params: { prompt: string; genre: string; audience: string; length: string }) => void;
}

export default function HomePage({ onSelectStory, onOpenApiKey, onNavigate, onOpenGenWrite }: Props) {
  const [stories, setStories] = useState<Story[]>([]);
  const [loading, setLoading] = useState(true);

  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [showNew, setShowNew] = useState(false);
  const [showImportNovel, setShowImportNovel] = useState(false);
  const [editing, setEditing] = useState<Story | null>(null);
  const [exportingId, setExportingId] = useState<number | null>(null);
  const [importingStory, setImportingStory] = useState(false);
  const [importProgress, setImportProgress] = useState<{ message: string; percent?: number } | null>(null);
  const [uploadingCover, setUploadingCover] = useState<number | null>(null);
  const [pendingDeleteStoryId, setPendingDeleteStoryId] = useState<number | null>(null);

  const [memoryStatus, setMemoryStatus] = useState<GraphStatus | null>(null);
  const [dailyGoal, setDailyGoal] = useState(1000);
  const [showGoalModal, setShowGoalModal] = useState(false);
  const [goalInput, setGoalInput] = useState('1000');
  const goalCelebrated = useRef(false);

  const importFileRef = useRef<HTMLInputElement>(null);
  const coverFileRef = useRef<HTMLInputElement>(null);
  const todayChars = stats?.today_chars ?? 0;

  useEffect(() => {
    const achieved = dailyGoal > 0 && todayChars >= dailyGoal;
    if (achieved && !goalCelebrated.current) {
      goalCelebrated.current = true;
      toast.success('🎉 今日目标已达成！', {
        description: `你已写了 ${todayChars.toLocaleString()} 字，超过目标 ${dailyGoal.toLocaleString()} 字`,
      });
    } else if (!achieved) {
      goalCelebrated.current = false;
    }
  }, [dailyGoal, todayChars]);

  // ── Load data ────────────────────────────────────────
  useEffect(() => {
    (async () => {
      try {
        const [list, statsData, goalData] = await Promise.all([
          listStories(),
          getDashboardStats().catch(() => null),
          getGoals().catch(() => null),
        ]);
        setStories(list);
        setStats(statsData);
        if (goalData) setDailyGoal(goalData.daily_chars_target);
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  useEffect(() => {
    const storyId = stories[0]?.id;
    if (!storyId) {
      setMemoryStatus(null);
      return;
    }
    let active = true;
    getGraphStatus(storyId)
      .then((status) => {
        if (active) setMemoryStatus(status);
      })
      .catch(() => {
        if (active) setMemoryStatus(null);
      });
    return () => {
      active = false;
    };
  }, [stories]);

  // ── Story actions ────────────────────────────────────
  const handleCreate = async (payload: CreateStoryPayload) => {
    const s = await createStory(payload);
    setStories((prev) => [s, ...prev]);
    onSelectStory(s);
  };

  const handleEdit = async (id: number, title: string, desc: string) => {
    const updated = await updateStory(id, { title, description: desc });
    setStories((prev) => prev.map((s) => (s.id === id ? updated : s)));
  };

  const handleDelete = (id: number) => {
    setPendingDeleteStoryId(id);
  };

  const confirmDeleteStory = async () => {
    if (!pendingDeleteStoryId) return;
    const storyId = pendingDeleteStoryId;
    setPendingDeleteStoryId(null);
    // 乐观移除
    setStories((prev) => prev.filter((s) => s.id !== storyId));
    try {
      const result = await deleteStory(storyId);
      if (result.ok) {
        toast.success('已删除作品');
      } else {
        throw new Error('删除未完成，请重试');
      }
    } catch (err: any) {
      toast.error('删除失败', { description: err.message });
      try {
        const list = await listStories();
        setStories(list);
      } catch { /* ignore */ }
    }
  };

  const handleExport = async (s: Story) => {
    setExportingId(s.id);
    try {
      await exportStory(s);
    } catch (err: any) {
      toast.error('导出失败', { description: err.message });
    } finally {
      setExportingId(null);
    }
  };

  const handleExportMd = async (s: Story) => {
    setExportingId(s.id);
    try {
      await exportStoryAsMarkdown(s);
    } catch (err: any) {
      toast.error('导出 Markdown 失败', { description: err.message });
    } finally {
      setExportingId(null);
    }
  };

  const handleExportTxt = async (s: Story) => {
    setExportingId(s.id);
    try {
      await exportStoryAsTxt(s);
    } catch (err: any) {
      toast.error('导出纯文本失败', { description: err.message });
    } finally {
      setExportingId(null);
    }
  };

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setImportingStory(true);
    setImportProgress({ message: '正在准备上传…', percent: 0 });
    try {
      const imported = await importStoryPackage(file, (progress) => {
        setImportProgress({ message: progress.message, percent: progress.percent });
      });
      const list = await listStories();
      setStories(list);
      const fullStory = list.find((s) => s.id === imported.id);
      onSelectStory(fullStory ?? (imported as Story));
    } catch (err: any) {
      toast.error('导入失败', { description: err.message });
    } finally {
      setImportingStory(false);
      setImportProgress(null);
    }
  };

  const handleCoverClick = (storyId: number) => {
    setUploadingCover(storyId);
    coverFileRef.current?.click();
  };

  const handleCoverFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || uploadingCover === null) return;
    const storyId = uploadingCover;
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const b64 = (reader.result as string).split(',')[1];
        const coverPath = await uploadStoryCover(storyId, b64);
        setStories((prev) =>
          prev.map((s) => (s.id === storyId ? { ...s, cover_image: coverPath } : s)),
        );
      } catch (err: any) {
        toast.error('上传封面失败', { description: err.message });
      } finally {
        setUploadingCover(null);
      }
    };
    reader.onerror = () => {
      toast.error('读取封面文件失败');
      setUploadingCover(null);
    };
    reader.readAsDataURL(file);
    e.target.value = '';
  };

  const handleSaveGoal = async () => {
    const val = parseInt(goalInput, 10);
    if (!val || val < 100) { toast.error('目标至少 100 字'); return; }
    try {
      await setGoals({ daily_chars_target: val, enabled: true });
      setDailyGoal(val);
      setShowGoalModal(false);
      toast.success('目标已更新');
    } catch { toast.error('保存失败'); }
  };

  // ── Loading screen ────────────────────────────────────
  if (loading) {
    return (
      <div className="h-screen flex items-center justify-center text-stone-400">
        <div className="flex flex-col items-center gap-3">
          <div className="w-12 h-12 rounded-xl bg-emerald-500 flex items-center justify-center text-white text-xl font-black animate-pulse-soft">
            L
          </div>
          <span className="text-sm">正在打开你的写作工作台…</span>
        </div>
      </div>
    );
  }

  // ── Render ────────────────────────────────────────────
  const totalChars = stats?.total_chars ?? 0;
  const streak = stats?.streak_days ?? 0;
  const storyCount = stats?.story_count ?? stories.length;
  const weeklyTrend = stats?.weekly_trend ?? [];
  const heatmap = stats?.heatmap ?? [];

  const modelBanner = (() => {
    const user = authStore.getState().user;
    if (user?.has_active_text_endpoint) return null;
    if (user === null) return null;
    return (
      <div className="flex items-center gap-3 px-4 sm:px-7 py-3 bg-amber-50/80 border-b border-amber-200/60 text-amber-800">
        <AlertTriangle size={15} className="shrink-0" />
        <div className="flex-1 min-w-0 text-xs leading-relaxed">
          还没有配置文本模型——AI 续写、一致性检查和作品记忆整理都需要它。
        </div>
        <button
          onClick={onOpenApiKey}
          className="shrink-0 px-3 py-1.5 rounded-lg bg-amber-500 text-white text-xs font-medium hover:bg-amber-600 transition"
        >
          去配置
        </button>
      </div>
    );
  })();

  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-2.5 sm:gap-3 p-2.5 sm:p-3">
      <input
        ref={importFileRef}
        type="file"
        accept=".zip,application/zip"
        className="hidden"
        onChange={handleImportFile}
      />
      <input
        ref={coverFileRef}
        type="file"
        accept="image/*"
        className="hidden"
        onChange={handleCoverFile}
      />

      {importProgress && (
        <div className="fixed inset-x-0 top-4 z-[70] mx-auto w-[calc(100%-32px)] max-w-md rounded-xl bg-white border border-stone-200/80 shadow-lg px-4 py-3 animate-fade-in-up">
          <div className="flex items-center gap-2 text-sm text-stone-700 mb-2">
            <Loader2 size={14} className="animate-spin text-emerald-500" />
            {importProgress.message}
          </div>
          <div className="h-1.5 rounded-full bg-stone-100 overflow-hidden">
            <div
              className="h-full bg-emerald-500 transition-all duration-200"
              style={{ width: `${importProgress.percent ?? 100}%` }}
            />
          </div>
        </div>
      )}

      <Sidebar
        active="home"
        onChange={(key) => {
          if (key === 'home') return;
          onNavigate(key);
        }}
        onOpenApiKey={onOpenApiKey}
      />

      <div className="flex-1 flex flex-col min-w-0 rounded-xl bg-[var(--c-surface)] border border-stone-200/80 shadow-sm overflow-hidden">
        {modelBanner}
        <HomeTopBar
          totalChars={totalChars}
          todayChars={todayChars}
          dailyGoal={dailyGoal}
          onCreateStory={() => setShowNew(true)}
          onImportNovel={() => setShowImportNovel(true)}
          onRestoreBackup={() => importFileRef.current?.click()}
          restoringBackup={importingStory}
        />

        <main className="flex-1 overflow-y-auto px-4 sm:px-7 lg:px-10 py-5 sm:py-7 space-y-8">
          {onOpenGenWrite && <HomeCreateCard onStart={onOpenGenWrite} />}
          <ContinueWritingHero
            story={stories[0] ?? null}
            memoryStatus={memoryStatus}
            onSelect={onSelectStory}
            onCreate={() => setShowNew(true)}
            onImport={() => setShowImportNovel(true)}
          />

          <section aria-labelledby="writing-overview-title">
            <div className="mb-3 flex items-end justify-between gap-3">
              <div>
                <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-stone-400">写作概览</div>
                <h2 id="writing-overview-title" className="font-display mt-1 text-base font-bold text-stone-900">今天的节奏</h2>
              </div>
              <button
                onClick={() => { setGoalInput(String(dailyGoal)); setShowGoalModal(true); }}
                className="text-xs font-medium text-stone-500 transition-colors hover:text-emerald-700"
              >
                编辑每日目标
              </button>
            </div>
            <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-5">
              <MetricTile label="今天写了" value={todayChars.toLocaleString()} unit="字" icon={PenLine} accent="emerald" />
              <MetricTile label="累计字数" value={totalChars.toLocaleString()} unit="字" icon={FileText} accent="sky" />
              <MetricTile label="连续创作" value={streak} unit="天" icon={Flame} accent="amber" />
              <MetricTile label="作品数量" value={storyCount} unit="部" icon={BookOpen} accent="violet" />
              <GoalRing
                todayChars={todayChars}
                target={dailyGoal}
                onClick={() => { setGoalInput(String(dailyGoal)); setShowGoalModal(true); }}
              />
            </div>
          </section>

          <Bookshelf
            stories={stories}
            onSelect={onSelectStory}
            onCreate={() => setShowNew(true)}
            onEdit={setEditing}
            onDelete={handleDelete}
            onExport={handleExport}
            onExportMd={handleExportMd}
            onExportTxt={handleExportTxt}
            onCover={handleCoverClick}
            exportingId={exportingId}
          />

          {(weeklyTrend.length > 0 || heatmap.length > 0) && (
            <section aria-labelledby="writing-rhythm-title">
              <div className="mb-3">
                <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-stone-400">写作节奏</div>
                <h2 id="writing-rhythm-title" className="font-display mt-1 text-base font-bold text-stone-900">回看你的创作轨迹</h2>
              </div>
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1.1fr_.9fr]">
                {weeklyTrend.length > 0 && <TrendChart data={weeklyTrend} />}
                {heatmap.length > 0 && <Heatmap data={heatmap} />}
              </div>
            </section>
          )}
        </main>
      </div>

      <NewStoryDialog open={showNew} onClose={() => setShowNew(false)} onCreate={handleCreate} />
      <ImportNovelDialog
        open={showImportNovel}
        onClose={() => setShowImportNovel(false)}
        onImported={(story) => {
          setStories((prev) => [story, ...prev.filter((item) => item.id !== story.id)]);
          onSelectStory(story);
        }}
      />
      <EditTitleModal story={editing} onClose={() => setEditing(null)} onSave={handleEdit} />
      <ConfirmDialog
        open={Boolean(pendingDeleteStoryId)}
        title="删除作品"
        message="确定要删除这部作品吗？所有章节和漫画都会被永久删除。"
        confirmText="删除"
        danger
        onConfirm={confirmDeleteStory}
        onCancel={() => setPendingDeleteStoryId(null)}
      />

      {/* 目标设置：统一使用 AppModal 弹窗体系 */}
      {showGoalModal && (
        <AppModal title="设置每日写作目标" onClose={() => setShowGoalModal(false)} size="lg">
          <div className="p-5">
            <input
              type="number"
              min={100}
              step={100}
              value={goalInput}
              onChange={(e) => setGoalInput(e.target.value)}
              className="w-full rounded-lg border border-stone-200 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-400"
              placeholder="每日目标字数"
              autoFocus
              onKeyDown={(e) => e.key === 'Enter' && handleSaveGoal()}
            />
            <div className="mt-4 flex justify-end gap-2">
              <button onClick={() => setShowGoalModal(false)} className="ghost-button px-3.5 py-1.5 text-xs">取消</button>
              <button onClick={handleSaveGoal} className="brand-button px-4 py-1.5 text-xs">保存</button>
            </div>
          </div>
        </AppModal>
      )}
    </div>
  );
}

// ─── 继续写作 Hero ────────────────────────────────────

function ContinueWritingHero({
  story,
  memoryStatus,
  onSelect,
  onCreate,
  onImport,
}: {
  story: Story | null;
  memoryStatus: GraphStatus | null;
  onSelect: (s: Story) => void;
  onCreate: () => void;
  onImport: () => void;
}) {
  if (!story) {
    return (
      <motion.section
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.35, ease: 'easeOut' }}
        className="rounded-xl border border-stone-200 bg-[#f7f8f5] p-5 sm:p-8"
      >
        <div className="flex flex-col gap-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <div className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-emerald-700">
              <PenLine size={13} /> 从这里开始
            </div>
            <h2 className="font-display mt-2 text-xl font-bold text-stone-900">建立你的第一部作品</h2>
            <p className="mt-2 max-w-lg text-sm leading-6 text-stone-500">导入已有长篇，或者从一个新故事开始。你的写作空间会记住角色、伏笔和每一次修改。</p>
          </div>
          <div className="flex shrink-0 flex-wrap gap-2">
            <button
              onClick={onCreate}
              className="brand-button inline-flex items-center gap-1.5 px-4 py-2.5 text-xs"
            >
              <Plus size={13} /> 新建作品
            </button>
            <button
              onClick={onImport}
              className="ghost-button inline-flex items-center gap-1.5 px-4 py-2.5 text-xs"
            >
              <Upload size={13} /> 导入长篇
            </button>
          </div>
        </div>
      </motion.section>
    );
  }

  return (
    <motion.section
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, ease: 'easeOut' }}
      className="relative overflow-hidden rounded-xl bg-[#17221e] text-white shadow-[0_12px_30px_rgba(24,39,32,0.12)]"
      aria-labelledby="continue-writing-title"
    >
      <div className="relative grid lg:grid-cols-[minmax(0,1fr)_220px]">
        <div className="min-w-0 p-5 sm:p-7 lg:p-8">
          <div className="flex flex-wrap items-center gap-2 text-[11px] font-medium text-emerald-300">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-2.5 py-1">
              <Sparkles size={12} /> 最近工作
            </span>
            {story.genre && <span className="text-emerald-100/60">{story.genre}</span>}
          </div>
          <h2 id="continue-writing-title" className="font-display mt-4 max-w-2xl text-xl sm:text-2xl font-bold leading-tight tracking-normal">
            继续写《{story.title}》
          </h2>
          <p className="mt-3 max-w-xl text-sm leading-6 text-stone-300 line-clamp-2">
            {story.description || '从最近一次停下的地方继续，把故事写下去。'}
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-2 text-[11px] text-stone-400">
            <span className="inline-flex items-center gap-1.5">
              <BookMarked size={13} className="text-emerald-300" />
              {memoryStatus?.built
                ? `${memoryStatus.character_count} 位角色 · ${memoryStatus.foreshadowing_count} 条伏笔`
                : '作品记忆待同步'}
            </span>
            {story.chapter_count !== undefined && (
              <span className="inline-flex items-center gap-1.5">
                <FileText size={13} className="text-emerald-300" />
                {story.chapter_count} 章
                {story.total_words !== undefined && ` · ${(story.total_words / 10000).toFixed(1)} 万字`}
              </span>
            )}
            <span className="inline-flex items-center gap-1.5">
              <Clock3 size={13} className="text-amber-300" /> 最近打开的作品
            </span>
          </div>
          <button
            onClick={() => onSelect(story)}
            className="mt-6 inline-flex items-center gap-2 rounded-lg bg-white px-3.5 py-2.5 text-xs font-semibold text-stone-900 transition-colors hover:bg-emerald-50"
          >
            进入作品
            <ArrowRight size={14} />
          </button>
        </div>
        <div className="hidden lg:flex items-center justify-center border-l border-white/10 bg-white/[0.03] p-7">
          <div className="w-full max-w-[152px]">
            <div className="aspect-[3/4] overflow-hidden rounded-lg border border-white/15 bg-[#2d453b] shadow-2xl">
              {story.cover_image ? (
                <img
                  src={mangaThumbUrl(story.cover_image, 480) ?? ''}
                  alt=""
                  className="h-full w-full object-cover"
                  loading="eager"
                />
              ) : (
                <div className="flex h-full items-center justify-center p-5 text-center text-4xl font-black text-emerald-200/70">
                  {story.title.slice(0, 1)}
                </div>
              )}
            </div>
            <div className="mt-3 truncate text-center text-[11px] font-medium text-stone-300">{story.title}</div>
          </div>
        </div>
      </div>
    </motion.section>
  );
}

// ─── 指标卡 ──────────────────────────────────────────

type MetricAccent = 'emerald' | 'sky' | 'amber' | 'violet';

const METRIC_ACCENTS: Record<MetricAccent, { icon: string; value: string }> = {
  emerald: { icon: 'bg-emerald-50 text-emerald-600', value: 'text-emerald-700' },
  sky: { icon: 'bg-sky-50 text-sky-600', value: 'text-sky-700' },
  amber: { icon: 'bg-amber-50 text-amber-600', value: 'text-amber-700' },
  violet: { icon: 'bg-violet-50 text-violet-600', value: 'text-violet-700' },
};

function MetricTile({
  label,
  value,
  unit,
  icon: Icon,
  accent,
}: {
  label: string;
  value: string | number;
  unit: string;
  icon: LucideIcon;
  accent: MetricAccent;
}) {
  const colors = METRIC_ACCENTS[accent];

  return (
    <motion.div
      whileHover={{ y: -2 }}
      transition={{ duration: 0.16 }}
      className="min-w-0 rounded-xl border border-stone-200/80 bg-white p-3 sm:p-3.5"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-[11px] font-medium text-stone-500">{label}</span>
        <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${colors.icon}`}>
          <Icon size={14} />
        </span>
      </div>
      <div className="mt-3 flex items-baseline gap-1">
        <span className={`truncate text-xl font-bold tabular-nums ${colors.value}`}>{value}</span>
        <span className="shrink-0 text-[11px] text-stone-400">{unit}</span>
      </div>
    </motion.div>
  );
}
