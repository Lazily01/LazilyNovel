/**
 * WritePage — 小说写作主战场（壳组件）。
 *
 * 核心逻辑已拆分到 hooks：
 * - useInlineSuggestion: 内联智能补全
 * - useChapterSwitch: 章节切换 + 自动保存
 * - useAICard: AI 卡片交互（选区动作 / 续写）
 * - useCharacterCRUD: 角色 CRUD + 图谱同步
 *
 * 本文件只做：组合 hooks → 计算 derived → 渲染布局。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { Sparkles } from 'lucide-react';
import { type EditorInstance } from 'novel';
import { Panel, PanelGroup } from 'react-resizable-panels';
import {
  createNextChapter,
  listChapters,
  updateChapterMeta,
  type Chapter,
  type Story,
} from '../api';
import ResizeBar from '../components/ResizeBar';
import ConfirmDialog from '../components/ConfirmDialog';
import { RightAssistant } from './writePage/AssistantPanels';
import { CharacterListEditorPanel, CharacterEditPanel } from './writePage/CharacterPanels';
import WritePageEditor from './writePage/WritePageEditor';
import { type WriteMode } from './writePage/types';
import { useAssistantUIState } from './writePage/useAssistantUIState';
import { useAutoGraphBuild } from './writePage/useAutoGraphBuild';
import { useCharacterPanelState } from './writePage/useCharacterPanelState';
import { useInlineSuggestion } from './writePage/useInlineSuggestion';
import { useChapterSwitch } from './writePage/useChapterSwitch';
import { useAICard } from './writePage/useAICard';
import { useCharacterCRUD } from './writePage/useCharacterCRUD';
import { useInlineCompleteToggle } from '../hooks/useInlineCompleteToggle';
import { useAIWriter } from '../hooks/useAIWriter';

interface Props {
  story: Story;
  initialChapter: Chapter;
  chapterNav?: React.ReactNode;
  chapters?: Chapter[];
  onCreateNextChapter?: () => Promise<Chapter | null>;
  onCurrentChapterChange?: (chapterId: number) => void;
  onDraftChange?: (chapterId: number, html: string) => void;
  onTitleChange?: (chapterId: number, title: string) => void;
  onReorderChapters?: (next: Chapter[]) => void;
  onOpenApiKeySettings?: () => void;
  rightPanelOverride?: (ctx: { chapter: Chapter | null }) => React.ReactNode;
}

export default function WritePage({
  story,
  initialChapter,
  chapterNav,
  chapters: chaptersProp,
  onCreateNextChapter,
  onCurrentChapterChange,
  onDraftChange,
  onTitleChange,
  onReorderChapters,
  onOpenApiKeySettings,
  rightPanelOverride,
}: Props) {
  // ── Chapter state ──
  const [chaptersFallback, setChaptersFallback] = useState<Chapter[]>([]);
  const chapters = chaptersProp ?? chaptersFallback;
  const chaptersRef = useRef(chapters);
  chaptersRef.current = chapters;
  const setChapters = setChaptersFallback;
  const [currentId, setCurrentId] = useState<number>(initialChapter.id);
  const currentIdRef = useRef<number>(initialChapter.id);
  useEffect(() => { currentIdRef.current = currentId; }, [currentId]);

  // ── UI state ──
  const assistantUI = useAssistantUIState();
  const { aiAssistantOpen, setAiAssistantOpen, mobileAIOpen, setMobileAIOpen } = assistantUI;
  const [writeMode, setWriteMode] = useState<WriteMode>('chapter');
  const autoGraphBuild = useAutoGraphBuild(story.id);
  const [wordCount, setWordCount] = useState(0);
  const [inlineCompleteEnabled, setInlineCompleteEnabled] = useInlineCompleteToggle();
  const [missingKeyDialog, setMissingKeyDialog] = useState<boolean>(false);

  // ── Editor refs ──
  const editorRef = useRef<EditorInstance | null>(null);
  const syncSelectionRef = useRef<() => void>(() => {});
  const [editorInstance, setEditorInstance] = useState<EditorInstance | null>(null);
  const lastPMSelectionRef = useRef<{ from: number; to: number } | null>(null);
  const aiWriter = useAIWriter(() => editorRef.current);
  const initialContentHTML = useRef<string>(initialChapter.novel_content ?? '');
  const editorScrollRef = useRef<HTMLElement>(null);

  // ── Ask quote ──
  const [pendingAskQuote, setPendingAskQuote] = useState<{
    text: string; from: number; to: number; capturedAt: number;
  } | null>(null);

  // ── Hooks ──
  const onMissingKey = useCallback(() => setMissingKeyDialog(true), []);

  const { triggerInlineComplete, cleanup: inlineCleanup } = useInlineSuggestion({
    editorRef,
    enabled: inlineCompleteEnabled,
    onMissingKey,
    onDisable: () => setInlineCompleteEnabled(false),
  });

  const aiCard = useAICard({ editorRef, lastPMSelectionRef, aiWriter, onMissingKey });

  const onBeforeSwitch = useCallback(() => {
    inlineCleanup();
    aiCard.resetAIState();
  }, [inlineCleanup, aiCard.resetAIState]);

  const { debouncedSave, switchChapter } = useChapterSwitch({
    editorRef, chaptersRef, currentIdRef, initialContentHTML, editorScrollRef,
    setCurrentId, setChapters, setWordCount,
    onBeforeSwitch,
    autoGraphBuild,
    onDraftChange,
    onCurrentChapterChange,
    externalChapterId: initialChapter.id,
  });

  const characterPanel = useCharacterPanelState(initialChapter.story_id);
  const characterCRUD = useCharacterCRUD({ characterPanel, setWriteMode, storyId: story.id });

  // ── Load chapters ──
  useEffect(() => {
    if (chaptersProp) return;
    listChapters(story.id).then(setChaptersFallback).catch(() => setChaptersFallback([initialChapter]));
  }, [story.id, initialChapter, chaptersProp]);

  // ── Editor callbacks ──
  const handleEditorUpdate = useCallback(({ editor }: { editor: EditorInstance }) => {
    editorRef.current = editor;
    const html = editor.getHTML();
    debouncedSave(currentIdRef.current, html);
    const plainText = editor.getText();
    setWordCount(plainText.replace(/\s+/g, '').length);
    triggerInlineComplete(editor);
  }, [debouncedSave, triggerInlineComplete]);

  const handleEditorReady = useCallback((editor: EditorInstance | null) => {
    const prev = editorRef.current;
    if (prev && prev !== editor) { prev.off('selectionUpdate', syncSelectionRef.current); }
    editorRef.current = editor;
    setEditorInstance(editor);
    if (!editor) return;
    const initialPlainText = editor.getText();
    setWordCount(initialPlainText.replace(/\s+/g, '').length);
    const syncSelection = () => {
      const { from, to, empty } = editor.state.selection;
      aiCard.setHasSelection(!empty);
      if (!empty) lastPMSelectionRef.current = { from, to };
    };
    syncSelectionRef.current = syncSelection;
    syncSelection();
    editor.on('selectionUpdate', syncSelection);
  }, [aiCard.setHasSelection]);

  // ── Chapter actions ──
  const handleCreateChapter = async () => {
    if (onCreateNextChapter) {
      const chapter = await onCreateNextChapter();
      if (chapter) await switchChapter(chapter.id);
      return;
    }
    try {
      const chapter = await createNextChapter(story.id);
      setChapters((prev) => [...prev, chapter]);
      await switchChapter(chapter.id);
    } catch (error: unknown) {
      toast.error('新建章节失败', { description: error instanceof Error ? error.message : '未知错误' });
    }
  };

  const handleTitleCommit = useCallback(async (nextTitle: string) => {
    const cid = currentIdRef.current;
    onTitleChange?.(cid, nextTitle);
    try { await updateChapterMeta(cid, { title: nextTitle }); }
    catch (err: unknown) { toast.error('保存标题失败', { description: err instanceof Error ? err.message : '未知错误' }); }
  }, [onTitleChange]);

  const handleChapterNumberCommit = useCallback((nextNumber: number) => {
    const cid = currentIdRef.current;
    const currentChapter = chapters.find((c) => c.id === cid);
    if (!currentChapter || nextNumber === currentChapter.chapter_number) return;
    const sorted = [...chapters].sort((a, b) => a.chapter_number - b.chapter_number);
    const target = sorted.find((c) => c.id === cid);
    if (!target) return;
    const without = sorted.filter((c) => c.id !== cid);
    const insertIdx = Math.max(0, Math.min(nextNumber - 1, without.length));
    without.splice(insertIdx, 0, target);
    const rebased = without.map((c, i) => ({ ...c, chapter_number: i + 1 }));
    onReorderChapters?.(rebased);
  }, [chapters, onReorderChapters]);

  // ── Derived ──
  const currentIndex = chapters.findIndex((c) => c.id === currentId);
  const prevChapter = currentIndex > 0 ? chapters[currentIndex - 1] : null;
  const nextChapter = currentIndex >= 0 && currentIndex < chapters.length - 1 ? chapters[currentIndex + 1] : null;
  const currentChapter = currentIndex >= 0 ? chapters[currentIndex] : initialChapter;

  // ── RightPanel props ──
  const rightPanelProps = {
    collapsed: false,
    onToggle: (() => {}) as () => void,
    onOpenCharacterList: characterCRUD.handleOpenCharacterList,
    onCharactersDiscovered: characterCRUD.handleCharactersDiscovered,
    storyId: story.id,
    storyTitle: story.title,
    storyDescription: story.description ?? undefined,
    storyGenre: story.genre ?? undefined,
    storyEra: story.era ?? undefined,
    getChapterContent: () => { const ed = editorRef.current; return ed ? ed.getText() : ''; },
  };

  const fullRightPanelProps = {
    ...rightPanelProps,
    currentChapterId: currentChapter?.id ?? null,
    currentChapterTitle: currentChapter?.title ?? undefined,
    currentVolumeId: currentChapter?.volume_id ?? null,
    chaptersCount: chapters.length,
    pendingAskQuote,
    onAskQuoteConsumed: () => setPendingAskQuote(null),
    onReplaceSentence: (original: string, suggestion: string) => {
      const ed = editorRef.current;
      if (!ed) return;
      let found = false;
      ed.state.doc.descendants((node, nodePos) => {
        if (found) return false;
        if (node.isText && node.text) {
          const localIdx = node.text.indexOf(original);
          if (localIdx !== -1) {
            const start = nodePos + localIdx;
            ed.chain().focus().deleteRange({ from: start, to: start + original.length }).insertContentAt(start, suggestion).run();
            found = true;
            return false;
          }
        }
      });
      if (!found) toast.error('未找到原文，请手动替换');
      else toast.success('已替换');
    },
  };

  return (
    <div className="h-full text-stone-800 pr-3 pb-3 pl-3 pt-3">
      <PanelGroup direction="horizontal" autoSaveId="lazilynovel.write.layout.v1" className="h-full">
        {chapterNav ? (
          <>
            <Panel defaultSize={16} minSize={12} maxSize={28} className="hidden md:block">
              {chapterNav}
            </Panel>
            <ResizeBar />
          </>
        ) : null}

        <Panel minSize={30} className="px-3">
          {writeMode === 'characters' ? (
            <CharacterListEditorPanel
              characters={characterCRUD.characters}
              onAddCharacter={characterCRUD.handleAddCharacter}
              onGenerateCharacter={characterCRUD.handleGenerateCharacter}
              onEditCharacter={characterCRUD.handleEditCharacter}
              onDeleteCharacter={characterCRUD.handleDeleteCharacter}
              onBack={characterCRUD.handleBackToChapter}
              onReload={() => { void characterPanel.reloadCharacters(); }}
              loading={characterPanel.loading}
              saving={characterPanel.saving}
              generatingRole={characterCRUD.generatingRole}
            />
          ) : writeMode === 'characterEdit' && characterCRUD.editingCharacter ? (
            <CharacterEditPanel
              character={characterCRUD.editingCharacter}
              onBack={characterCRUD.handleBackToCharacterList}
              onSave={characterCRUD.handleSaveCharacter}
              saving={characterPanel.saving}
            />
          ) : (
            <WritePageEditor
              storyId={story.id}
              currentChapter={currentChapter}
              chaptersCount={chapters.length}
              aiBusy={aiCard.aiBusy}
              aiCard={aiCard.aiCard}
              hasSelection={aiCard.hasSelection}
              inlineCompleteEnabled={inlineCompleteEnabled}
              wordCount={wordCount}
              onAI={aiCard.handleAI}
              onAbortAI={aiCard.handleAbortAI}
              onToggleInlineComplete={() => {
                if (!inlineCompleteEnabled && !aiCard.ensureTextApiKey()) return;
                setInlineCompleteEnabled((v) => !v);
              }}
              onEditorReady={handleEditorReady}
              onEditorUpdate={handleEditorUpdate}
              onAiCardReplace={aiCard.handleAiCardReplace}
              onAiCardInsertAfter={aiCard.handleAiCardInsertAfter}
              onAiCardClose={aiCard.closeAiCard}
              onTitleCommit={handleTitleCommit}
              onChapterNumberCommit={handleChapterNumberCommit}
              prevChapter={prevChapter}
              nextChapter={nextChapter}
              onSwitchChapter={switchChapter}
              onCreateChapter={handleCreateChapter}
              autoGraphBuild={autoGraphBuild}
              onAskText={(selection) => {
                if (!aiAssistantOpen) setAiAssistantOpen(true);
                setPendingAskQuote({ text: selection.text, from: selection.from, to: selection.to, capturedAt: Date.now() });
              }}
              editorInstance={editorInstance}
              editorScrollRef={editorScrollRef}
            />
          )}
        </Panel>

        {aiAssistantOpen ? (
          <>
            <ResizeBar />
            <Panel defaultSize={20} minSize={14} maxSize={36}>
              {rightPanelOverride ? (
                rightPanelOverride({ chapter: currentChapter })
              ) : (
                <RightAssistant {...fullRightPanelProps} collapsed={false} onToggle={() => setAiAssistantOpen(false)} />
              )}
            </Panel>
          </>
        ) : (
          rightPanelOverride ? null : (
            <RightAssistant {...rightPanelProps} collapsed onToggle={() => setAiAssistantOpen(true)} />
          )
        )}
      </PanelGroup>

      {/* Mobile AI overlay */}
      <div className="xl:hidden">
        {!mobileAIOpen && (
          <button
            onClick={() => setMobileAIOpen(true)}
            className="fixed bottom-6 right-6 z-40 flex h-12 w-12 items-center justify-center rounded-full bg-violet-600 text-white shadow-lg hover:bg-violet-700 transition"
            title="AI 助手"
          >
            <Sparkles size={22} />
          </button>
        )}
        {mobileAIOpen && (
          <div className="fixed inset-0 z-50 bg-white flex flex-col">
            <div className="flex items-center justify-between px-4 py-3 border-b border-stone-200 shrink-0">
              <h2 className="text-sm font-semibold text-stone-800">AI 助手</h2>
              <button onClick={() => setMobileAIOpen(false)} className="text-stone-400 hover:text-stone-600">✕</button>
            </div>
            <div className="flex-1 overflow-y-auto">
              {rightPanelOverride ? (
                rightPanelOverride({ chapter: currentChapter })
              ) : (
                <RightAssistant {...fullRightPanelProps} collapsed={false} onToggle={() => setMobileAIOpen(false)} />
              )}
            </div>
          </div>
        )}
      </div>

      <ConfirmDialog
        open={Boolean(characterCRUD.pendingDeleteCharacter)}
        title="删除角色"
        message={characterCRUD.pendingDeleteCharacter ? `确认删除角色「${characterCRUD.pendingDeleteCharacter.name}」吗？删除后当前页面不会保留这个角色。` : ''}
        confirmText="删除"
        danger
        onConfirm={characterCRUD.confirmDeleteCharacter}
        onCancel={() => characterCRUD.setPendingDeleteCharacter(null)}
      />
      <ConfirmDialog
        open={missingKeyDialog}
        title="尚未配置文本模型"
        message={
          <span>
            AI 功能需要先在「API 设置」里添加并激活一个文本模型端点。
            <br />
            支持任何 OpenAI 兼容服务（DeepSeek / 通义千问 / 火山豆包 / 自建网关 / Ollama 等）。
            <br />
            点击「去设置」打开 API Key 设置弹窗。
          </span>
        }
        confirmText="去设置"
        cancelText="稍后"
        onConfirm={() => { setMissingKeyDialog(false); onOpenApiKeySettings?.(); }}
        onCancel={() => setMissingKeyDialog(false)}
      />
    </div>
  );
}
