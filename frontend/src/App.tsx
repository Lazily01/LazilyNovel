import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { ChevronLeft, ChevronRight, Plus, BookOpenText, Trash2, MessageSquare, Image } from 'lucide-react';
import ChatPanel from './components/ChatPanel';
import MangaPanel from './components/MangaPanel';
import HomePage from './components/HomePage';
import WritePage from './components/WritePage';
import NovelWritePage from './components/NovelWritePage';
import AIToolsPage from './components/AIToolsPage';
import GeneralWritePage from './components/GeneralWritePage';
import VolumeChapterTree from './components/VolumeChapterTree';
import ResizeBar from './components/ResizeBar';
import ConfirmDialog from './components/ConfirmDialog';
import UserMenu from './components/UserMenu';
import ApiKeySettingsModal from './components/ApiKeySettingsModal';
import WorkspaceHeader from './components/WorkspaceHeader';
import { PanelGroup, Panel } from 'react-resizable-panels';
import { createNextChapter } from './api';
import { useSkin } from './useSkin';
import { useIsMobile } from './hooks/useIsMobile';
import {
  useStoryNavigation,
} from './hooks/useStoryNavigation';
import { useChapterCRUD } from './hooks/useChapterCRUD';
import { useVolumeCRUD } from './hooks/useVolumeCRUD';
import { useConfirmDialog } from './hooks/useConfirmDialog';

type MobileTab = 'chat' | 'manga';

function App() {
  const isMobile = useIsMobile();
  const [skin, setSkin] = useSkin();
  const [skinMenuOpen, setSkinMenuOpen] = useState(false);

  const nav = useStoryNavigation();
  const { confirm, setConfirm, clearConfirm } = useConfirmDialog();
  const [mobileTab, setMobileTab] = useState<MobileTab>('chat');
  const [chapterNavOpen, setChapterNavOpen] = useState(true);
  const [apiKeyModalOpen, setApiKeyModalOpen] = useState(false);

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

  // 刷新直接进首页，不做 session 恢复
  useEffect(() => {
    nav.setView('home');
    nav.finishLoading();
  }, []);


  const refreshCurrentChapter = async () => {
    if (!nav.currentChapter) return;
    ch.refreshChapter(nav.currentChapter.id);
  };

  // ─── 章节导航 UI 组件 ───────────────────────────
  const chapterNav = (
    <VolumeChapterTree
      volumes={nav.volumes}
      chapters={nav.chapters}
      currentChapterId={nav.currentChapter?.id ?? null}
      collapsed={!chapterNavOpen}
      onToggleCollapse={() => setChapterNavOpen((v) => !v)}
      onPickChapter={(chapter) => {
        const idx = nav.chapters.findIndex((c) => c.id === chapter.id);
        if (idx >= 0) nav.setCurrentIdx(idx);
      }}
      onCreateVolume={vol.handleCreateVolume}
      onRenameVolume={vol.handleRenameVolume}
      onDeleteVolume={vol.handleDeleteVolume}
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
          onNavigate={(key) => {
            if (key === 'novel') nav.setView('novel-write');
            if (key === 'general') nav.setView('general-write');
            if (key === 'ai') nav.setView('ai-tools');
            if (key === 'manga') nav.openMangaWorkshop();
          }}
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
          onNavigate={(key) => {
            if (key === 'home') nav.setView('home');
            if (key === 'general') nav.setView('general-write');
            if (key === 'ai') nav.setView('ai-tools');
            if (key === 'manga') nav.openMangaWorkshop();
          }}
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
          onNavigate={(key) => {
            if (key === 'home') nav.setView('home');
            if (key === 'novel') nav.setView('novel-write');
            if (key === 'general') nav.setView('general-write');
            if (key === 'manga') nav.openMangaWorkshop();
          }}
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
          onNavigate={(key) => {
            if (key === 'home') nav.setView('home');
            if (key === 'novel') nav.setView('novel-write');
            if (key === 'ai') nav.setView('ai-tools');
            if (key === 'manga') nav.openMangaWorkshop();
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
                nav.setChapters((prev: any) => {
                  const next = [...prev, newCh];
                  nav.setCurrentIdx(next.length - 1);
                  return next;
                });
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
          />
        </main>
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </div>
    );
  }

  // ─── Editor view ──────────────────────────────────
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
      <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
      {confirmDialogNode}
      <UserMenu />

      {isMobile && (
        <div className="relative z-10 flex border-b border-stone-200 shrink-0 bg-white">
          <button
            onClick={() => setMobileTab('chat')}
            className={`flex-1 flex items-center justify-center gap-1.5 py-3 text-xs font-semibold transition-all ${
              mobileTab === 'chat' ? 'text-emerald-700 border-b-2 border-emerald-500 bg-emerald-50' : 'text-stone-500 hover:text-stone-900'
            }`}
          >
            <MessageSquare size={14} />对话
          </button>
          <button
            onClick={() => setMobileTab('manga')}
            className={`flex-1 flex items-center justify-center gap-1.5 py-3 text-xs font-semibold transition-all ${
              mobileTab === 'manga' ? 'text-emerald-700 border-b-2 border-emerald-500 bg-emerald-50' : 'text-stone-500 hover:text-stone-900'
            }`}
          >
            <Image size={14} />漫画
          </button>
        </div>
      )}

      {isMobile && nav.chapters.length > 0 && (
        <div className="relative z-10 flex gap-1.5 overflow-x-auto border-b border-stone-200 bg-white px-3 py-2.5 shrink-0">
          {nav.chapters.map((chapter, idx) => (
            <button
              key={chapter.id}
              onClick={() => nav.setCurrentIdx(idx)}
              className={`shrink-0 rounded-full px-3.5 py-1.5 text-xs font-medium transition-all ${
                chapter.id === nav.currentChapter?.id ? 'bg-emerald-500 text-white shadow-sm scale-105' : 'bg-stone-100 text-stone-500 hover:text-stone-900 hover:bg-stone-200'
              }`}
            >
              第 {chapter.chapter_number} 话
            </button>
          ))}
        </div>
      )}

      {isMobile ? (
        <main className="relative z-10 flex-1 min-h-0">
          <div className={`h-full ${mobileTab === 'chat' ? '' : 'hidden'}`}>
            <ChatPanel chapter={nav.currentChapter} onMessageSent={refreshCurrentChapter} onChapterRefresh={ch.refreshChapter} onGoToManga={() => setMobileTab('manga')} />
          </div>
          <div className={`h-full ${mobileTab === 'manga' ? '' : 'hidden'}`}>
            <MangaPanel chapter={nav.currentChapter} onChapterRefresh={ch.refreshChapter} />
          </div>
        </main>
      ) : (
        <main className="relative z-10 flex-1 min-h-0 pt-3 pb-3 pl-3 pr-3">
          <PanelGroup direction="horizontal" autoSaveId="lazilynovel.manga.layout.v1" className="h-full">
            {chapterNavOpen ? (
              <>
                <Panel defaultSize={16} minSize={12} maxSize={28} className="hidden md:block">{chapterNav}</Panel>
                <ResizeBar />
              </>
            ) : chapterNav}
            <Panel defaultSize={42} minSize={25} className="px-3">
              <div className="h-full min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
                <ChatPanel chapter={nav.currentChapter} onMessageSent={refreshCurrentChapter} onChapterRefresh={ch.refreshChapter} />
              </div>
            </Panel>
            <ResizeBar />
            <Panel defaultSize={42} minSize={25}>
              <div className="h-full min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden">
                <MangaPanel chapter={nav.currentChapter} onChapterRefresh={ch.refreshChapter} />
              </div>
            </Panel>
          </PanelGroup>
        </main>
      )}

      {isMobile && (
        <footer className="relative z-10 h-16 border-t border-stone-200 flex items-center justify-center gap-2 md:gap-4 shrink-0 bg-white px-2">
          <button
            onClick={() => nav.currentIdx > 0 && nav.setCurrentIdx(nav.currentIdx - 1)}
            disabled={nav.currentIdx === 0}
            className="flex items-center gap-1 px-3 md:px-5 py-2 text-sm font-medium rounded-lg border border-stone-200 bg-white text-stone-600 hover:bg-stone-50 disabled:opacity-30 disabled:cursor-not-allowed transition-all shadow-sm"
          >
            <ChevronLeft size={16} />{!isMobile && '上一话'}
          </button>
          <button
            onClick={ch.handleDelete}
            disabled={!nav.currentChapter}
            className="flex items-center gap-1.5 px-3 py-2 text-sm font-medium rounded-lg bg-rose-50 hover:bg-rose-100 text-rose-500 disabled:opacity-30 disabled:cursor-not-allowed transition-all shadow-sm"
          >
            <Trash2 size={14} />
          </button>
          <div className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-stone-50 border border-stone-200">
            {nav.chapters.map((chapter, i) => (
              <button
                key={chapter.id}
                onClick={() => nav.setCurrentIdx(i)}
                className={`rounded-full transition-all ${i === nav.currentIdx ? 'w-5 h-2 bg-emerald-500 shadow-sm' : 'w-2 h-2 bg-stone-300 hover:bg-stone-400'}`}
              />
            ))}
          </div>
          <button
            onClick={ch.handleNext}
            disabled={ch.creatingChapter}
            className="flex items-center gap-1 px-4 md:px-6 py-2 text-sm font-semibold rounded-lg bg-emerald-500 text-white disabled:opacity-40 disabled:cursor-not-allowed transition-all hover:bg-emerald-600"
          >
            {nav.currentIdx === nav.chapters.length - 1 ? (
              <><Plus size={16} />{ch.creatingChapter ? '新建…' : (isMobile ? '新建' : '下一话（新建）')}</>
            ) : (
              <>{!isMobile && '下一话'}<ChevronRight size={16} /></>
            )}
          </button>
        </footer>
      )}
    </div>
  );
}

export default App;
