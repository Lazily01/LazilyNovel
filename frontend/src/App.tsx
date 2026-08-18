import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { BookOpenText } from 'lucide-react';
import type { SidebarKey } from './components/Sidebar';
import HomePage from './components/HomePage';
import { GenWizardModal } from './components/homePage/GenWizardModal';
import WritePage from './components/WritePage';
import WriteHubPage from './components/WriteHubPage';
import LabPage from './components/LabPage';
import MarketFlow from './components/market/MarketFlow';
import WorkflowPage from './components/craft/WorkflowPage';
import AnalysisBookshelf from './components/analysis/AnalysisBookshelf';
import AnalysisDetail from './components/analysis/AnalysisDetail';
import VolumeChapterTree from './components/VolumeChapterTree';
import ConfirmDialog from './components/ConfirmDialog';
import UserMenu from './components/UserMenu';
import ApiKeySettingsModal from './components/ApiKeySettingsModal';
import WorkspaceHeader from './components/WorkspaceHeader';
import { createNextChapter, listStories } from './api';
import { applyOutline, genChapterStream, listChapters, saveChapterContent } from './lib/api/chapters';
import { getStory } from './lib/api/stories';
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

  // 侧边栏导航统一映射
  const navigate = useCallback((key: SidebarKey) => {
    if (key === 'home') nav.setView('home');
    else if (key === 'write') nav.setView('write-hub');
    else if (key === 'market') nav.setView('market');
    else if (key === 'world') nav.setView('analysis');
    else if (key === 'lab') nav.setView('lab');
  }, [nav]);

  // AI 写作：向导弹窗（说需求→看概要→确认）→ 落地真实作品 → 进入写作页
  type WizardOutline = import('./components/homePage/GenWizardModal').WizardOutline;
  const [genWizard, setGenWizard] = useState<{ prompt: string; genre: string; audience: string; length: string } | null>(null);

  const handleOutlineConfirm = async (outline: WizardOutline) => {
    const w = genWizard;
    setGenWizard(null);
    if (!w) return;
    toast.info('正在创建作品并撰写第一章初稿…');
    try {
      const { story_id } = await applyOutline({
        title: outline.title,
        style_note: outline.style_note,
        premise: outline.premise,
        genre: w.genre,
        audience: w.audience,
        length: w.length,
        outline: outline.outline,
      });
      // 生成第一章初稿
      let acc = '';
      for await (const ev of genChapterStream({
        title: outline.title,
        style_note: outline.style_note,
        outline_json: JSON.stringify(outline.outline),
        chapter_index: 0,
        audience: w.audience,
        genre: w.genre,
      })) {
        if (ev.event === 'delta' && ev.data) acc += ev.data;
      }
      const cleaned = acc.replace(/^【标题】\s*[^\n【】]+\n*/m, '').trim();
      const chapters = await listChapters(story_id);
      if (chapters[0] && cleaned) {
        await saveChapterContent(chapters[0].id, cleaned, chapters[0].title ?? undefined);
      }
      const story = await getStory(story_id);
      toast.success(`《${story.title}》已创建，第一章初稿就位`);
      nav.enterStory(story);
    } catch {
      toast.error('创建失败，请重试');
    }
  };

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
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
          onOpenGenWrite={(p) => setGenWizard(p)}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
        {genWizard && (
          <GenWizardModal
            open
            initialPrompt={genWizard.prompt}
            genre={genWizard.genre}
            audience={genWizard.audience}
            length={genWizard.length}
            onClose={() => setGenWizard(null)}
            onConfirm={handleOutlineConfirm}
          />
        )}
      </>
    );
  }

  // ─── Write hub：写作（长篇 / 短篇 / AI 写作） ──
  if (nav.view === 'write-hub') {
    return (
      <>
        <WriteHubPage
          onSelectStory={nav.enterStory}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
          onOpenWorkflow={nav.enterWorkflow}
          onOpenGenWrite={(p) => setGenWizard(p)}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
        {genWizard && (
          <GenWizardModal
            open
            initialPrompt={genWizard.prompt}
            genre={genWizard.genre}
            audience={genWizard.audience}
            length={genWizard.length}
            onClose={() => setGenWizard(null)}
            onConfirm={handleOutlineConfirm}
          />
        )}
      </>
    );
  }

  // ─── Lab：实验室（漫画 / TTS / 短剧 等实验功能） ──
  if (nav.view === 'lab') {
    return (
      <>
        <LabPage
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── Market：市场扫榜（扫榜 → 拆解 → 新书设定 → 一键建书） ──
  if (nav.view === 'market') {
    return (
      <>
        <MarketFlow
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
          onStoryCreated={(story) => {
            nav.enterWorkflow(story);
          }}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── Workflow：六阶段创作工作流（故事级） ──
  if (nav.view === 'workflow' && nav.story) {
    return (
      <>
        <WorkflowPage
          story={nav.story}
          onBack={nav.backToNovelWrite}
          onOpenWriter={() => {
            const s = nav.story;
            if (s) void nav.enterStory(s);
          }}
          onOpenWorld={() => nav.story && nav.enterAnalysisDetail(nav.story.id)}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── Analysis：作品分析（书架 + 详情，嵌在主应用壳里）──
  if (nav.view === 'analysis') {
    return (
      <>
        <AnalysisBookshelf
          onNavigate={navigate}
          onOpenStory={(storyId) => nav.enterAnalysisDetail(storyId)}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  if (nav.view === 'analysis-detail' && nav.analysisStoryId != null) {
    return (
      <>
        <AnalysisDetail
          storyId={nav.analysisStoryId}
          onBack={nav.backToAnalysisList}
          onNavigate={navigate}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onOpenChapter={(storyId, chapter) => nav.enterStoryFromAnalysis(storyId, chapter)}
          onOpenWorkflow={async (storyId) => {
            try {
              const stories = await listStories();
              const target = stories.find((s) => s.id === storyId);
              if (target) nav.enterWorkflow(target);
            } catch {
              /* 找不到故事则留在世界观页 */
            }
          }}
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
      <div className="h-screen flex flex-col text-stone-800 bg-[var(--c-bg)] relative">
        <WorkspaceHeader
          isMobile={isMobile}
          story={nav.story}
          currentChapter={nav.currentChapter}
          chaptersCount={nav.chapters.length}
          view={nav.view}
          onGoHome={nav.goHome}
          onOpenWorld={() => nav.story && nav.enterAnalysisDetail(nav.story.id)}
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
            onGoToSettingsPage={() => nav.story && nav.enterAnalysisDetail(nav.story.id)}
          />
        </main>
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </div>
    );
  }

  // 未知 view 兜底回首页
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
