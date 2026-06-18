import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { Activity, BookOpen, FileText, Flame, Loader2, PenLine, TrendingUp } from 'lucide-react';
import {
  listStories,
  createStory,
  updateStory,
  deleteStory,
  exportStory,
  importStoryPackage,
  uploadStoryCover,
  getDashboardStats,
  getAnnouncements,
  type Story,
  type DashboardStats,
  type AnnouncementsPayload,
  type CreateStoryPayload,
} from '../api';
import Sidebar, { type SidebarKey } from './Sidebar';
import NewStoryDialog from './NewStoryDialog';
import ConfirmDialog from './ConfirmDialog';
import { StatCard, TrendChart, Heatmap } from './homePage/StatsCharts';
import { Bookshelf, EditTitleModal } from './homePage/Bookshelf';
import { RightRail } from './homePage/RightRail';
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
  const [announcements, setAnnouncements] = useState<AnnouncementsPayload | null>(null);
  const [annLoading, setAnnLoading] = useState(true);

  const [showNew, setShowNew] = useState(false);
  const [editing, setEditing] = useState<Story | null>(null);
  const [exportingId, setExportingId] = useState<number | null>(null);
  const [importingStory, setImportingStory] = useState(false);
  const [importProgress, setImportProgress] = useState<{ message: string; percent?: number } | null>(null);
  const [uploadingCover, setUploadingCover] = useState<number | null>(null);
  const [pendingDeleteStoryId, setPendingDeleteStoryId] = useState<number | null>(null);

  const [activeNav, setActiveNav] = useState<SidebarKey>('home');

  const importFileRef = useRef<HTMLInputElement>(null);
  const coverFileRef = useRef<HTMLInputElement>(null);

  // ── Load data ────────────────────────────────────────
  useEffect(() => {
    (async () => {
      try {
        const [list, statsData, ann] = await Promise.all([
          listStories(),
          getDashboardStats().catch(() => null),
          getAnnouncements().catch(() => null),
        ]);
        setStories(list);
        setStats(statsData);
        setAnnouncements(ann);
      } finally {
        setLoading(false);
        setAnnLoading(false);
      }
    })();
  }, []);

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
  const todayChars = stats?.today_chars ?? 0;
  const streak = stats?.streak_days ?? 0;
  const storyCount = stats?.story_count ?? stories.length;
  const weeklyTrend = stats?.weekly_trend ?? [];
  const heatmap = stats?.heatmap ?? [];

  return (
    <div className="h-screen flex bg-[#f6f4ff] text-stone-800 gap-3 p-3">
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
        active={activeNav}
        onChange={(key) => {
          if (key === 'novel') {
            onNavigate('novel');
            return;
          }
          if (key === 'manga') {
            onOpenMangaWorkshop();
            return;
          }
          setActiveNav(key);
        }}
        onOpenApiKey={onOpenApiKey}
      />

      <div className="flex-1 flex flex-col min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
        <HomeTopBar
          totalChars={totalChars}
          todayChars={todayChars}
          onImport={() => importFileRef.current?.click()}
          importing={importingStory}
        />

        <main className="flex-1 overflow-y-auto px-6 py-6 space-y-5">
          {/* 数据概况 + 走势图 */}
          <div className="grid grid-cols-12 gap-4">
            <div className="col-span-12 lg:col-span-5 grid grid-cols-2 gap-3 content-start">
              <StatCard
                label="累计字数"
                value={totalChars.toLocaleString()}
                unit="字"
                icon={PenLine}
              />
              <StatCard
                label="今日字数"
                value={todayChars.toLocaleString()}
                unit="字"
                hint="数据接口已留好"
                icon={TrendingUp}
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

      <RightRail data={announcements} loading={annLoading} />

      <NewStoryDialog open={showNew} onClose={() => setShowNew(false)} onCreate={handleCreate} />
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
    </div>
  );
}
