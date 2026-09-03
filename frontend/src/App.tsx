import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { BookOpenText } from 'lucide-react';
import type { SidebarKey } from './components/Sidebar';
import HomeV2 from './components/home/v2/HomeV2';
import { GenWizardModal } from './components/homePage/GenWizardModal';
import WritePage from './components/WritePage';
import WriteHubPage from './components/WriteHubPage';
import LabPage from './components/LabPage';
import MarketFlow from './components/market/MarketFlow';
import WorkflowPage from './components/craft/WorkflowPage';
import AnalysisBookshelf from './analysis/pages/AnalysisBookshelf';
import VolumeChapterTree from './components/VolumeChapterTree';
import ConfirmDialog from './components/ConfirmDialog';
import UserMenu from './components/UserMenu';
import ApiKeySettingsModal from './components/ApiKeySettingsModal';
import WorkspaceHeader from './components/WorkspaceHeader';
import { createNextChapter, listChapters } from './lib/api';
import { markStoryDraft } from './lib/api/storyDrafts';
import { errorMessage } from './lib/errors';
import { LS_KEYS, lsGetString, lsSetJSON, lsSetString } from './lib/persist';
import { applyOutline } from './lib/api/chapters';
import { getStory } from './lib/api/stories';
import { useSkin } from './useSkin';
import { useIsMobile } from './hooks/useIsMobile';
import { getGraphStatus } from './lib/api/stories';
import {
  useStoryNavigation,
} from './hooks/useStoryNavigation';
import { useChapterCRUD } from './hooks/useChapterCRUD';
import { useVolumeCRUD } from './hooks/useVolumeCRUD';
import { useConfirmDialog } from './hooks/useConfirmDialog';

function App() {
  const isMobile = useIsMobile();
  const [skin, setSkin] = useSkin();
  const [skinMenuOpen, setSkinMenuOpen] = useState(false);
  const routerNavigate = useNavigate();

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

  // 写作页专注模式（提升到此：顶栏按钮 + 写作页共用），偏好持久化
  const [writeFocus, setWriteFocus] = useState(() => lsGetString(LS_KEYS.focusMode) === '1');
  const toggleWriteFocus = useCallback(() => {
    setWriteFocus((v) => {
      const next = !v;
      lsSetString(LS_KEYS.focusMode, next ? '1' : '0');
      return next;
    });
  }, []);
  useEffect(() => {
    if (!writeFocus) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') toggleWriteFocus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [writeFocus, toggleWriteFocus]);

  // 目录面板查找替换落库后：刷新章节列表；若改到了正在编辑的章，重载编辑器
  const [editorReloadSignal, setEditorReloadSignal] = useState(0);
  const handleReplaceApplied = useCallback(async (touchedChapterIds: number[]) => {
    if (!nav.story) return;
    try {
      const chs = await listChapters(nav.story.id);
      nav.setChapters(chs);
    } catch {
      /* 刷新失败不阻塞替换主流程 */
    }
    if (touchedChapterIds.includes(nav.currentChapter?.id ?? -1)) {
      setEditorReloadSignal((k) => k + 1);
    }
  }, [nav]);

  const vol = useVolumeCRUD({
    story: nav.story,
    volumes: nav.volumes,
    setVolumes: nav.setVolumes,
    setChapters: nav.setChapters,
    setConfirm,
  });

  // ─── 章节导航 UI 组件 ───────────────────────────
  const chapterNav = (
    <VolumeChapterTree
      storyId={nav.story?.id ?? 0}
      volumes={nav.volumes}
      chapters={nav.chapters}
      unit={nav.story?.length_type === 'script' ? '集' : '章'}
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
      onReplaceApplied={handleReplaceApplied}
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
  type WizardScriptOutline = import('./components/homePage/GenWizardModal').WizardScriptOutline;
  const [genWizard, setGenWizard] = useState<{ prompt: string; genre: string; audience: string; length: string } | null>(null);

  const handleOutlineConfirm = async (
    outline: WizardOutline,
    materials: { dna: string; beats: string } | null,
    scriptOutline?: WizardScriptOutline,
    scriptStoryId?: number,
  ) => {
    const w = genWizard;
    setGenWizard(null);
    if (!w) return;
    // 短剧：作品在向导里已秒建（createScript），骨架已落盘——直接进入写作页并驱动写第1集
    if (w.length === '短剧' || scriptOutline) {
      if (scriptStoryId == null) return;
      const story = await getStory(scriptStoryId);
      lsSetJSON(LS_KEYS.pendingChatGen, {
        storyId: scriptStoryId,
        message: '请撰写第1集剧本正文：直接调 write_chapter(1) 写第1集。',
      });
      await nav.enterStory(story, 1);
      return;
    }
    // 创建作品（创作材料已在向导里生成预览过，直接提交，不重复生成）
    const loadingId = toast.loading('正在创建作品…');
    try {
      const { story_id } = await applyOutline({
        title: outline.title,
        style_note: outline.style_note,
        premise: outline.premise,
        genre: w.genre,
        audience: w.audience,
        length: w.length,
        outline: outline.outline,
        bible: outline.bible ?? {},
        dna: materials?.dna ?? '',
        beats: materials?.beats ?? '',
      });
      const story = await getStory(story_id);
      // 一句话规划云端快照：确认建书后标记 created
      try {
        const did = window.localStorage.getItem('lazilynovel.genWizardDraftId');
        if (did) {
          await markStoryDraft(Number(did), { status: 'created', story_id });
          window.localStorage.removeItem('lazilynovel.genWizardDraftId');
        }
      } catch {
        /* 标记失败不影响建书 */
      }
      toast.dismiss(loadingId);
      // 写入待生成任务：进入写作页后自动打开 AI 对话，由对话 agent 调度
      // write_chapter 写作引擎写第1章；之后章节由作者在对话里手动指挥
      lsSetJSON(LS_KEYS.pendingChatGen, {
        storyId: story_id,
        message: '请按作品大纲撰写第1章正文：先调 get_story_outline 查看大纲，然后调 plan_chapter 规划本章节拍，再调 write_chapter 工具写第1章。',
      });
      await nav.enterStory(story, 1);
    } catch {
      toast.dismiss(loadingId);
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
        <HomeV2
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

  // ─── Lab：实验室（漫画 / 有声书 / 短剧 + 世界观实验） ──
  if (nav.view === 'lab') {
    return (
      <>
        <LabPage
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
          onOpenWorldExp={(storyId, tab) => routerNavigate(`/world/${storyId}?tab=${tab}`)}
          onOpenScriptStory={(storyId) => {
            void (async () => {
              try {
                const story = await getStory(storyId);
                await nav.enterStory(story, 1);
              } catch {
                toast.error('打开剧本作品失败');
              }
            })();
          }}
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
            // 建书即写：圣经/蓝图/材料已由后台补全(spawn)，直接进写作页，不再走旧工作流
            nav.enterStory(story);
          }}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── Workflow：五阶段创作工作流（故事级） ──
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
          onGoChapter={(num) => {
            const ch = nav.chapters.find((c) => c.chapter_number === num);
            if (ch) nav.selectChapterById(ch.id);
          }}
          skin={skin}
          onSkinChange={setSkin}
          skinMenuOpen={skinMenuOpen}
          onToggleSkinMenu={setSkinMenuOpen}
          focus={writeFocus}
          onToggleFocus={toggleWriteFocus}
        />
        <main className="flex-1 min-h-0">
          <WritePage
            story={nav.story}
            initialChapter={nav.currentChapter}
            chapterNav={chapterNav}
            chapters={nav.chapters}
            unit={nav.story?.length_type === 'script' ? '集' : '章'}
            focusMode={writeFocus}
            onToggleFocus={toggleWriteFocus}
            onCreateNextChapter={async () => {
              if (!nav.story) return null;
              try {
                const lastVol = nav.volumes[nav.volumes.length - 1];
                const newCh = await createNextChapter(nav.story.id, lastVol?.id);
                nav.selectChapterById(newCh.id);
                nav.setChapters((prev) => [...prev, newCh]);
                return newCh;
              } catch (err) {
                toast.error('新建章节失败', { description: errorMessage(err) });
                return null;
              }
            }}
            onCurrentChapterChange={(chapterId) => {
              const idx = nav.chapters.findIndex((c) => c.id === chapterId);
              if (idx >= 0) nav.setCurrentIdx(idx);
            }}
            onDraftChange={(chapterId, html) => {
              nav.setChapters((prev) =>
                prev.map((c) => (c.id === chapterId ? { ...c, novel_content: html } : c)),
              );
            }}
            onTitleChange={(chapterId, title) => {
              nav.setChapters((prev) =>
                prev.map((c) => (c.id === chapterId ? { ...c, title } : c)),
              );
            }}
            onReorderChapters={ch.handleReorderChapters}
            onOpenApiKeySettings={() => setApiKeyModalOpen(true)}
            onGoToSettingsPage={() => nav.story && nav.enterAnalysisDetail(nav.story.id)}
            reloadSignal={editorReloadSignal}
            onOpenWorkflow={() => {
              if (nav.story) nav.enterWorkflow(nav.story);
            }}
            onChaptersChanged={async () => {
              // AI 对话通过工具写入新章节后，重新拉取章节列表刷新目录
              if (!nav.story) return;
              try {
                const chs = await listChapters(nav.story.id);
                nav.setChapters(chs);
              } catch {
                /* 刷新失败不阻塞对话主流程 */
              }
            }}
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
