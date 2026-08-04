import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { Activity, AlertTriangle, ArrowRight, BookMarked, BookOpen, FileText, Flame, Loader2, PenLine, Plus, Upload } from 'lucide-react';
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
import { StatCard, TrendChart, Heatmap, GoalRing } from './homePage/StatsCharts';
import { Bookshelf, EditTitleModal } from './homePage/Bookshelf';
import { HomeTopBar } from './homePage/HomeTopBar';

interface Props {
  onSelectStory: (story: Story) => void;
  onOpenMangaWorkshop: () => void;
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
}

export default function HomePage({ onSelectStory, onOpenMangaWorkshop, onOpenApiKey, onNavigate }: Props) {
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
      // 验证后端确实删除成功
      if (result.ok) {
        toast.success('已删除作品');
      } else {
        throw new Error('删除未完成，请重试');
      }
    } catch (err: any) {
      toast.error('删除失败', { description: err.message });
      // 删除失败则重新拉取列表，恢复真实状态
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
      onSelectStory(imported);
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

  // 未配置文本模型时的引导横幅（AI 写作 / 作品记忆都依赖模型）
  const modelBanner = (() => {
    const user = authStore.getState().user;
    if (user?.has_active_text_endpoint) return null;
    if (user === null) return null; // /me 尚未返回，避免误报
    return (
      <div className="flex items-center gap-3 px-6 py-3 bg-amber-50/80 border-b border-amber-200/60 text-amber-800">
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
    <div className="h-screen flex flex-col md:flex-row bg-[#f6f4ff] text-stone-800 gap-3 p-3">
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
        <div className="fixed inset-x-0 top-4 z-[70] mx-auto w-[calc(100%-32px)] max-w-md rounded-2xl bg-white border border-stone-200/80 shadow-lg px-4 py-3 animate-fade-in-up">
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
          if (key === 'novel') {
            onNavigate('novel');
            return;
          }
          if (key === 'manga') {
            onOpenMangaWorkshop();
            return;
          }
          if (key === 'lab' || key === 'general' || key === 'ai') {
            onNavigate(key);
            return;
          }
        }}
        onOpenApiKey={onOpenApiKey}
      />

      <div className="flex-1 flex flex-col min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
        {modelBanner}
        <HomeTopBar
          totalChars={totalChars}
          todayChars={todayChars}
          onImportNovel={() => setShowImportNovel(true)}
          onRestoreBackup={() => importFileRef.current?.click()}
          restoringBackup={importingStory}
        />

        <main className="flex-1 overflow-y-auto px-6 py-6 space-y-5">
          {stories[0] ? (
            <section className="-mx-6 -mt-6 px-6 py-4 border-b border-stone-100 bg-stone-50/70 flex flex-col sm:flex-row sm:items-center gap-3">
              <div className="w-9 h-9 rounded-lg bg-emerald-50 text-emerald-700 flex items-center justify-center shrink-0">
                <BookMarked size={17} />
              </div>
              <div className="min-w-0 flex-1">
                <div className="text-[11px] font-medium text-stone-500">作品记忆</div>
                <div className="text-sm font-bold text-stone-900 truncate">{stories[0].title}</div>
                <div className="mt-0.5 text-[11px] text-stone-500">
                  {memoryStatus?.built
                    ? `${memoryStatus.character_count} 位角色 · ${memoryStatus.foreshadowing_count} 条伏笔 · ${memoryStatus.total_entities} 项记忆`
                    : '待同步'}
                </div>
              </div>
              <button
                onClick={() => onSelectStory(stories[0])}
                className="brand-button inline-flex items-center justify-center gap-1.5 px-4 py-2 text-xs shrink-0"
              >
                继续写作
                <ArrowRight size={13} />
              </button>
            </section>
          ) : (
            <section className="-mx-6 -mt-6 px-6 py-5 border-b border-stone-100 bg-stone-50/70 flex flex-col sm:flex-row sm:items-center gap-3">
              <div className="min-w-0 flex-1">
                <div className="text-[11px] font-medium text-emerald-700">开始第一部作品</div>
                <h2 className="mt-0.5 text-base font-bold text-stone-900">导入已有长篇，或从第一章开始</h2>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <button
                  onClick={() => setShowImportNovel(true)}
                  className="brand-button inline-flex items-center gap-1.5 px-4 py-2 text-xs"
                >
                  <Upload size={13} />
                  导入长篇
                </button>
                <button
                  onClick={() => setShowNew(true)}
                  className="ghost-button inline-flex items-center gap-1.5 px-4 py-2 text-xs"
                >
                  <Plus size={13} />
                  新建作品
                </button>
              </div>
            </section>
          )}

          {/* 数据概况 + 走势图 */}
          <div className="grid grid-cols-12 gap-4">
            <div className="col-span-12 lg:col-span-5 grid grid-cols-2 gap-3 content-start">
              <StatCard
                label="累计字数"
                value={totalChars.toLocaleString()}
                unit="字"
                icon={PenLine}
              />
              <GoalRing
                todayChars={todayChars}
                target={dailyGoal}
                onClick={() => { setGoalInput(String(dailyGoal)); setShowGoalModal(true); }}
              />
              <StatCard
                label="连续创作"
                value={streak}
                unit="天"
                icon={Flame}
              />
              <StatCard
                label="作品数量"
                value={storyCount}
                unit="部"
                icon={BookOpen}
              />
              <StatCard
                label="章节总数"
                value={stats?.chapter_count ?? 0}
                unit="章"
                icon={FileText}
              />
              <StatCard
                label="平均每天"
                value={streak > 0 ? Math.round(totalChars / Math.max(streak, 1)).toLocaleString() : '—'}
                unit="字"
                icon={Activity}
              />
            </div>
            <div className="col-span-12 lg:col-span-7">
              <TrendChart data={weeklyTrend} className="h-full" />
            </div>
          </div>

          {/* 书架 + 热力图 左右各占一半 */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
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
            <Heatmap data={heatmap} />
          </div>

          <div className="text-center text-xs text-stone-400 py-4">
            更多数据维度即将开放 · 期待你的写作旅程 ✏️
          </div>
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

      {/* 目标设置弹窗 */}
      {showGoalModal && (
        <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/30" onClick={() => setShowGoalModal(false)}>
          <div className="bg-white rounded-2xl p-6 w-80 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <h3 className="text-sm font-bold text-stone-800 mb-3">设置每日写作目标</h3>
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
              <button onClick={() => setShowGoalModal(false)} className="px-3 py-1.5 text-xs text-stone-500 hover:text-stone-700">取消</button>
              <button onClick={handleSaveGoal} className="brand-button px-4 py-1.5 text-xs">保存</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
