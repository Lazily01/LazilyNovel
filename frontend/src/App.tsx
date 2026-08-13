import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { BookOpenText } from 'lucide-react';
import type { SidebarKey } from './components/Sidebar';
import MangaPanel from './components/MangaPanel';
import HomePage from './components/HomePage';
import WritePage from './components/WritePage';
import NovelWritePage from './components/NovelWritePage';
import AIToolsPage from './components/AIToolsPage';
import GeneralWritePage from './components/GeneralWritePage';
import LabPage from './components/LabPage';
import AnalyzerBookshelf from './components/analyzer/AnalyzerBookshelf';
import AnalyzerDetail from './components/analyzer/AnalyzerDetail';
import VolumeChapterTree from './components/VolumeChapterTree';
import ConfirmDialog from './components/ConfirmDialog';
import UserMenu from './components/UserMenu';
import ApiKeySettingsModal from './components/ApiKeySettingsModal';
import WorkspaceHeader from './components/WorkspaceHeader';
import { createNextChapter, listStories } from './api';
import { useSkin } from './useSkin';
import { useIsMobile } from './hooks/useIsMobile';
import { getGraphStatus } from './lib/api/stories';
import {
  LS_STORY_ID,
  parseChapterNumberHash,
  useStoryNavigation,
} from './hooks/useStoryNavigation';
import { useChapterCRUD } from './hooks/useChapterCRUD';
import { useVolumeCRUD } from './hooks/useVolumeCRUD';
import { useConfirmDialog } from './hooks/useConfirmDialog';

function App() {
  const isMobile = useIsMobile();
  const [skin, setSkin] = useSkin();
  const [skinMenuOpen, setSkinMenuOpen] = useState(false);

  const nav = useStoryNavigation();
  const { confirm, setConfirm, clearConfirm } = useConfirmDialog();
  const [chapterNavOpen, setChapterNavOpen] = useState(true);
  const [apiKeyModalOpen, setApiKeyModalOpen] = useState(false);
  // 已同步到图谱的章节号（用于章节目录标识）
  const [syncedChapters, setSyncedChapters] = useState<Set<number> | undefined>(undefined);

  // 拉取图谱同步状态（章节「已记忆」标识）
  const storyId = nav.story?.id;
  useEffect(() => {
    if (!storyId) {
      setSyncedChapters(undefined);
      return;
    }
    let cancelled = false;
    getGraphStatus(storyId)
      .then((s) => {
        if (!cancelled) setSyncedChapters(new Set(s.synced_chapter_numbers ?? []));
      })
      .catch(() => {
        if (!cancelled) setSyncedChapters(undefined);
      });
    return () => {
      cancelled = true;
    };
  }, [storyId]);

  const ch = useChapterCRUD({
    story: nav.story,
    chapters: nav.chapters,
    volumes: nav.volumes,
    currentIdx: nav.currentIdx,
    currentChapter: nav.currentChapter,
    setChapters: nav.setChapters,
    setCurrentIdx: nav.setCurrentIdx,
    setConfirm,
  });

  const vol = useVolumeCRUD({
    story: nav.story,
    volumes: nav.volumes,
    setVolumes: nav.setVolumes,
    setChapters: nav.setChapters,
    setConfirm,
  });

  // 章节 hash 是可分享的入口：保留当前作品并恢复对应章节。
  // 没有 hash 时仍然进入首页，避免改变原有的打开习惯。
  useEffect(() => {
    const chapterNumber = parseChapterNumberHash();
    if (chapterNumber == null) {
      nav.setView('home');
      nav.finishLoading();
      return;
    }

    let cancelled = false;
    const restoreDeepLink = async () => {
      try {
        const stories = await listStories();
        const savedStoryId = Number(localStorage.getItem(LS_STORY_ID));
        const targetStory = stories.find((story) => story.id === savedStoryId) ?? stories[0];
        if (!targetStory || cancelled) {
          nav.setView('home');
          nav.finishLoading();
          return;
        }
        await nav.enterStory(targetStory, chapterNumber);
      } catch {
        if (!cancelled) {
          nav.setView('home');
          nav.finishLoading();
        }
      }
    };
    void restoreDeepLink();
    return () => {
      cancelled = true;
    };
  }, [nav.enterStory, nav.finishLoading, nav.setView]);

  // ─── 章节导航 UI 组件 ───────────────────────────
  const chapterNav = (
    <VolumeChapterTree
      storyId={nav.story?.id ?? 0}
      volumes={nav.volumes}
      chapters={nav.chapters}
      currentChapterId={nav.currentChapter?.id ?? null}
      collapsed={!chapterNavOpen}
      onToggleCollapse={() => setChapterNavOpen((v) => !v)}
      syncedChapters={syncedChapters}
      onPickChapter={(chapter) => {
        const idx = nav.chapters.findIndex((c) => c.id === chapter.id);
        if (idx >= 0) nav.setCurrentIdx(idx);
      }}
      onCreateVolume={vol.handleCreateVolume}
      onRenameVolume={vol.handleRenameVolume}
      onDeleteVolume={vol.handleDeleteVolume}
      onReorderVolumes={vol.handleReorderVolumes}
      onReorderChapters={ch.handleReorderChapters}
      onCreateChapter={ch.handleCreateChapterInVolume}
      onRenameChapter={ch.handleRenameChapter}
      onDeleteChapter={ch.handleDeleteChapterFromTree}
      creating={ch.creatingChapter}
    />
  );

  const confirmDialogNode = confirm ? (
    <ConfirmDialog
      open
      title={confirm.title}
      message={confirm.message}
      confirmText={confirm.confirmText}
      danger={confirm.danger}
      onConfirm={confirm.onConfirm}
      onCancel={clearConfirm}
    />
  ) : null;

  // 侧边栏导航统一映射（原来每个页面重复 6 遍相同的 if 链）
  const navigate = useCallback((key: SidebarKey) => {
    if (key === 'home') nav.setView('home');
    else if (key === 'novel') nav.setView('novel-write');
    else if (key === 'settings') {
      nav.setView('analyzer');
    }
    else if (key === 'lab') nav.setView('lab');
    else if (key === 'general') nav.setView('general-write');
    else if (key === 'ai') nav.setView('ai-tools');
    else if (key === 'manga') nav.openMangaWorkshop();
  }, [nav]);

  // ─── Loading ──────────────────────────────────────
  if (nav.loading) {
    return (
      <div className="h-screen flex items-center justify-center text-stone-500">
        <div className="flex flex-col items-center gap-3 animate-float-y">
          <div className="w-16 h-16 rounded-[1.35rem] bookmark-button flex items-center justify-center">
            <BookOpenText size={28} className="text-white" />
          </div>
          <span className="text-sm text-[#8a7059]">正在翻开你的手稿…</span>
        </div>
      </div>
    );
  }

  // ─── Home ─────────────────────────────────────────
  if (nav.view === 'home') {
    return (
      <>
        <HomePage
          onSelectStory={nav.enterStory}
          onOpenMangaWorkshop={() => nav.openMangaWorkshop()}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── Novel write page ─────────────────────────────
  if (nav.view === 'novel-write') {
    return (
      <>
        <NovelWritePage
          active="novel"
          onSelectStory={nav.enterStory}
          onOpenMangaWorkshop={() => nav.openMangaWorkshop()}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── Experimental features ─────────────────────────
  if (nav.view === 'lab') {
    return (
      <>
        <LabPage
          onOpenMangaWorkshop={() => nav.openMangaWorkshop()}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── AI Tools page ────────────────────────────────
  if (nav.view === 'ai-tools') {
    return (
      <>
        <AIToolsPage
          active="ai"
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── General write page ───────────────────────────
  if (nav.view === 'general-write') {
    return (
      <>
        <GeneralWritePage
          active="general"
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── Analyzer：作品分析（书架 + 详情，嵌在主应用壳里）──
  if (nav.view === 'analyzer') {
    return (
      <>
        <AnalyzerBookshelf
          onNavigate={navigate}
          onOpenStory={(storyId) => nav.enterAnalyzerDetail(storyId)}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  if (nav.view === 'analyzer-detail' && nav.analyzerStoryId != null) {
    return (
      <>
        <AnalyzerDetail
          storyId={nav.analyzerStoryId}
          onBack={nav.backToAnalyzerList}
          onNavigate={navigate}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── Write view ───────────────────────────────────
  if (nav.view === 'write' && nav.story && nav.currentChapter) {
    return (
      <div className="h-screen flex flex-col text-stone-800 bg-[#f6f4ff] relative">
        <WorkspaceHeader
          isMobile={isMobile}
          story={nav.story}
          currentChapter={nav.currentChapter}
          chaptersCount={nav.chapters.length}
          view={nav.view}
          onGoHome={nav.goHome}
          skin={skin}
          onSkinChange={setSkin}
          skinMenuOpen={skinMenuOpen}
          onToggleSkinMenu={setSkinMenuOpen}
        />
        <main className="flex-1 min-h-0">
          <WritePage
            story={nav.story}
            initialChapter={nav.currentChapter}
            chapterNav={chapterNav}
            chapters={nav.chapters}
            onCreateNextChapter={async () => {
              if (!nav.story) return null;
              try {
                const lastVol = nav.volumes[nav.volumes.length - 1];
                const newCh = await createNextChapter(nav.story.id, lastVol?.id);
                nav.selectChapterById(newCh.id);
                nav.setChapters((prev: any) => [...prev, newCh]);
                return newCh;
              } catch (err: any) {
                toast.error('新建章节失败', { description: err.message });
                return null;
              }
            }}
            onCurrentChapterChange={(chapterId) => {
              const idx = nav.chapters.findIndex((c) => c.id === chapterId);
              if (idx >= 0) nav.setCurrentIdx(idx);
            }}
            onDraftChange={(chapterId, html) => {
              nav.setChapters((prev: any) =>
                prev.map((c: any) => (c.id === chapterId ? { ...c, novel_content: html } : c)),
              );
            }}
            onTitleChange={(chapterId, title) => {
              nav.setChapters((prev: any) =>
                prev.map((c: any) => (c.id === chapterId ? { ...c, title } : c)),
              );
            }}
            onReorderChapters={ch.handleReorderChapters}
            onOpenApiKeySettings={() => setApiKeyModalOpen(true)}
            onGoToSettingsPage={() => nav.story && nav.enterAnalyzerDetail(nav.story.id)}
            // 漫画模式：右侧栏从「分析/设定/AI对话」三 Tab 换成 MangaPanel；
            // 编辑器、章节列表、皮肤、选区气泡、AI 工具完全复用，与小说写作页一脉相承。
            rightPanelOverride={
              nav.mangaMode
                ? ({ chapter }) => (
                    <div className="h-full min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
                      <MangaPanel chapter={chapter} onChapterRefresh={ch.refreshChapter} />
                    </div>
                  )
                : undefined
            }
          />
        </main>
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </div>
    );
  }

  // ─── Editor view（已废弃） ─────────────────────────
  // 旧版漫画工坊用 'editor' view，中间挂 ChatPanel + 右边 MangaPanel，
  // 用户反馈那个中间编辑器"非常割裂"。F1 改造把漫画工坊改为复用 view='write' +
  // mangaMode=true（rightPanelOverride 注入 MangaPanel），整段拼接被删除。
  // 保留以下 fallback 仅用于：万一某处旧调用还在用 setView('editor')，回到首页。
  return (
    <div className="h-screen flex items-center justify-center text-stone-500">
      <button
        onClick={nav.goHome}
        className="px-4 py-2 rounded-lg bg-emerald-500 text-white text-sm hover:bg-emerald-600 transition"
      >
        返回首页
      </button>
    </div>
  );
}

export default App;
