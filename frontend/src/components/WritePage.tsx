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
import { Sparkles, Loader2 } from 'lucide-react';
import { type EditorInstance } from 'novel';
import { genChapterStream, saveChapterContent } from '../lib/api/chapters';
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
import { useWritingRecall } from './writePage/useWritingRecall';
import CharacterSnapshotPopover from './writePage/CharacterSnapshotPopover';
import { CharacterListEditorPanel, CharacterEditPanel } from './writePage/CharacterPanels';
import WritePageEditor from './writePage/WritePageEditor';
import { type WriteMode } from './writePage/types';
import type { SaveState } from './writePage/types';
import { useAssistantUIState } from './writePage/useAssistantUIState';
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
  /** 跳转到独立「设定」页（走向预测的同步记忆引导用） */
  onGoToSettingsPage?: () => void;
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
  onGoToSettingsPage,
}: Props) {
  // ── Chapter state ──
  const [chaptersFallback, setChaptersFallback] = useState<Chapter[]>([]);
  const chapters = chaptersProp ?? chaptersFallback;
  const setChapters = setChaptersFallback;
  const [currentId, setCurrentId] = useState<number>(initialChapter.id);
  const currentIdRef = useRef<number>(initialChapter.id);
  useEffect(() => { currentIdRef.current = currentId; }, [currentId]);

  // ── UI state ──
  const assistantUI = useAssistantUIState();
  const { aiAssistantOpen, setAiAssistantOpen, mobileAIOpen, setMobileAIOpen } = assistantUI;
  const [writeMode, setWriteMode] = useState<WriteMode>('chapter');
  const [wordCount, setWordCount] = useState(0);
  const [saveState, setSaveState] = useState<SaveState>('saved');
  const [inlineCompleteEnabled, setInlineCompleteEnabled] = useInlineCompleteToggle();
  const [missingKeyDialog, setMissingKeyDialog] = useState<boolean>(false);

  // ── Editor refs ──
  const editorRef = useRef<EditorInstance | null>(null);
  const syncSelectionRef = useRef<() => void>(() => {});
  const [editorInstance, setEditorInstance] = useState<EditorInstance | null>(null);
  const lastPMSelectionRef = useRef<{ from: number; to: number } | null>(null);
  const getEditor = useCallback(() => editorRef.current, []);

  // ── AI 向导待生成任务：进入写作页后流式撰写第一章 ──
  const [pendingGenStatus, setPendingGenStatus] = useState<'' | 'writing' | 'done' | 'error'>('');
  const pendingGenRef = useRef(false);
  useEffect(() => {
    if (pendingGenRef.current || !editorInstance) return;
    const raw = localStorage.getItem('lazilynovel.pendingGen');
    if (!raw) return;
    let task: { storyId: number; title: string; style_note: string; outline_json: string; audience: string; genre: string };
    try {
      task = JSON.parse(raw);
    } catch {
      localStorage.removeItem('lazilynovel.pendingGen');
      return;
    }
    if (task.storyId !== story.id) return;
    pendingGenRef.current = true;
    localStorage.removeItem('lazilynovel.pendingGen');
    setPendingGenStatus('writing');

    void (async () => {
      let acc = '';
      try {
        for await (const ev of genChapterStream({
          title: task.title,
          style_note: task.style_note,
          outline_json: task.outline_json,
          chapter_index: 0,
          audience: task.audience,
          genre: task.genre,
        })) {
          if (ev.event !== 'delta' || !ev.data) continue;
          acc += ev.data;
          // 段落空行 → <p>，保持分行分段
          const cleaned = acc.replace(/^【标题】\s*[^\n【】]+\n*/m, '').trim();
          const html = cleaned
            ? cleaned.split(/\n{2,}/).map((p) => `<p>${p.trim().replace(/\n/g, '<br>')}</p>`).join('')
            : '<p></p>';
          // 用 editorRef 取最新实例：流式期间编辑器可能重挂载，闭包实例会失效
          const ed = editorRef.current;
          if (ed) ed.commands.setContent(html, false);
        }
        // 显式保存：流式 setContent 依赖 debouncedSave 不可靠
        const finalHtml = acc
          ? acc.replace(/^【标题】\s*[^\n【】]+\n*/m, '').trim()
              .split(/\n{2,}/).map((p) => `<p>${p.trim().replace(/\n/g, '<br>')}</p>`).join('')
          : '';
        if (finalHtml && currentIdRef.current) {
          try {
            await saveChapterContent(currentIdRef.current, finalHtml, undefined, { keepalive: true });
          } catch { /* 保存失败不阻塞 */ }
        }
        setPendingGenStatus('done');
        toast.success('第一章初稿已生成，可继续修改或让 AI 续写');
      } catch {
        setPendingGenStatus('error');
        toast.error('第一章生成中断，可点击「续写正文」继续');
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editorInstance, story.id]);
  const aiWriter = useAIWriter(getEditor);
  const editorScrollRef = useRef<HTMLElement>(null);

  // ── Ask quote ──
  const [pendingAskQuote, setPendingAskQuote] = useState<{
    text: string; from: number; to: number; capturedAt: number;
  } | null>(null);

  // ── 角色现状快照（编辑器选中角色名 → 查状态） ──
  const [snapshotName, setSnapshotName] = useState<string | null>(null);

  // ── Hooks ──
  const onMissingKey = useCallback(() => setMissingKeyDialog(true), []);

  const { triggerInlineComplete, cleanup: inlineCleanup } = useInlineSuggestion({
    editorRef,
    enabled: inlineCompleteEnabled,
    onMissingKey,
    onDisable: () => setInlineCompleteEnabled(false),
  });

  const aiCard = useAICard({ editorRef, lastPMSelectionRef, aiWriter, onMissingKey });

  const { recall: writingRecall, loading: recallLoading, reset: resetRecall } = useWritingRecall({
    editor: editorInstance,
    storyId: story.id,
  });

  const onBeforeSwitch = useCallback(() => {
    inlineCleanup();
    aiCard.resetAIState();
    resetRecall();
  }, [inlineCleanup, aiCard.resetAIState, resetRecall]);

  const { debouncedSave, switchChapter } = useChapterSwitch({
    editorRef, currentIdRef, editorScrollRef,
    setCurrentId, setChapters,
    onBeforeSwitch,
    onDraftChange,
    onCurrentChapterChange,
    onSaveStateChange: setSaveState,
    externalChapterId: initialChapter.id,
  });

  const characterPanel = useCharacterPanelState(initialChapter.story_id);
  const characterCRUD = useCharacterCRUD({ characterPanel, setWriteMode, storyId: story.id });

  // ── Load chapters ──
  useEffect(() => {
    if (chaptersProp) return;
    listChapters(story.id).then(setChaptersFallback).catch(() => setChaptersFallback([initialChapter]));
  }, [story.id, initialChapter, chaptersProp]);

  // ── Derived ──
  const currentIndex = chapters.findIndex((c) => c.id === currentId);
  const prevChapter = currentIndex > 0 ? chapters[currentIndex - 1] : null;
  const nextChapter = currentIndex >= 0 && currentIndex < chapters.length - 1 ? chapters[currentIndex + 1] : null;
  const currentChapter = currentIndex >= 0 ? chapters[currentIndex] : initialChapter;
  // 编辑器当前归属章节：自动保存以此为保存目标，不用滞后的 currentIdRef
  // （切章瞬间 ref 还是旧章节，会把新内容存进旧章节）。
  const activeChapterId = currentChapter?.id ?? initialChapter.id;

  // ── Editor callbacks ──
  const handleEditorUpdate = useCallback(({ editor }: { editor: EditorInstance }) => {
    // 重挂载窗口内旧编辑器可能迟发 update，其内容已由 performSwitch 显式保存；
    // 只处理当前活编辑器，避免旧内容被存进新章节。
    if (editor !== editorRef.current) return;
    editorRef.current = editor;
    const html = editor.getHTML();
    setSaveState('saving');
    debouncedSave(activeChapterId, html);
    const plainText = editor.getText();
    setWordCount(plainText.replace(/\s+/g, '').length);
    if (aiCard.aiBusy) return;  // L7：AI 续写插入 chunk 时不触发内联补全，避免并发请求
    triggerInlineComplete(editor);
  }, [debouncedSave, triggerInlineComplete, aiCard.aiBusy, activeChapterId]);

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

  const handleTitleInput = useCallback((nextTitle: string) => {
    const cid = currentIdRef.current;
    onTitleChange?.(cid, nextTitle);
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

  // ── RightPanel props ──
  // getChapterContent 用 useCallback 稳定引用：避免下游（如自动一致性检查 effect）
  // 把它放进依赖数组后，每次按键重渲染都重跑 effect、清掉延时，导致检查永不触发。
  // 只读 editorRef.current（ref），空依赖安全。
  const getChapterContent = useCallback(() => {
    const ed = editorRef.current;
    return ed ? ed.getText() : '';
  }, []);
  const rightPanelProps = {
    collapsed: false,
    onToggle: (() => {}) as () => void,
    storyId: story.id,
    getChapterContent,
  };

  const fullRightPanelProps = {
    ...rightPanelProps,
    onGoToSettings: onGoToSettingsPage,
    currentChapterId: currentChapter?.id ?? null,
    currentChapterNumber: currentChapter?.chapter_number ?? null,
    pendingAskQuote,
    onAskQuoteConsumed: () => setPendingAskQuote(null),
    recall: writingRecall,
    recallLoading,
    onRecallCharacter: (name: string) => setSnapshotName(name),
  };

  return (
    <div className="h-full text-stone-800 pr-3 pb-3 pl-3 pt-3">
      <PanelGroup direction="horizontal" autoSaveId="lazilynovel.write.layout.v2" className="h-full">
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
            <>
              {pendingGenStatus === 'writing' && (
                <div className="mb-2 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
                  <Loader2 size={13} className="animate-spin" />
                  AI 正在撰写第一章初稿，文字会实时出现在下方…
                </div>
              )}
              <WritePageEditor
                currentChapter={currentChapter}
                chaptersCount={chapters.length}
                aiBusy={aiCard.aiBusy}
              aiCard={aiCard.aiCard}
              hasSelection={aiCard.hasSelection}
              inlineCompleteEnabled={inlineCompleteEnabled}
              wordCount={wordCount}
              saveState={saveState}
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
              onTitleInput={handleTitleInput}
              onChapterNumberCommit={handleChapterNumberCommit}
              prevChapter={prevChapter}
              nextChapter={nextChapter}
              onSwitchChapter={switchChapter}
              onCreateChapter={handleCreateChapter}
              onAskText={(selection) => {
                if (!aiAssistantOpen) setAiAssistantOpen(true);
                setPendingAskQuote({ text: selection.text, from: selection.from, to: selection.to, capturedAt: Date.now() });
              }}
              onCheckCharacter={(name) => setSnapshotName(name)}
              editorInstance={editorInstance}
              editorScrollRef={editorScrollRef}
            />
            </>
          )}
        </Panel>

        {aiAssistantOpen ? (
          <>
            <ResizeBar />
            <Panel defaultSize={24} minSize={18} maxSize={36} className="min-w-0">
              <RightAssistant {...fullRightPanelProps} collapsed={false} onToggle={() => setAiAssistantOpen(false)} />
            </Panel>
          </>
        ) : (
          <RightAssistant {...rightPanelProps} collapsed onToggle={() => setAiAssistantOpen(true)} />
        )}
      </PanelGroup>

      {/* Mobile AI overlay */}
      <div className="lg:hidden">
        {!mobileAIOpen && (
          <button
            onClick={() => setMobileAIOpen(true)}
            className="fixed bottom-6 right-6 z-40 flex h-12 w-12 items-center justify-center rounded-full bg-emerald-600 text-white shadow-lg hover:bg-emerald-700 transition"
            title="AI 助手"
          >
            <Sparkles size={22} />
          </button>
        )}
        {mobileAIOpen && (
          <div className="fixed inset-0 z-50 bg-white">
            <RightAssistant {...fullRightPanelProps} collapsed={false} mobile onToggle={() => setMobileAIOpen(false)} />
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

      {/* 角色现状快照弹层（编辑器选中角色名触发） */}
      {snapshotName && (
        <CharacterSnapshotPopover
          storyId={story.id}
          name={snapshotName}
          onClose={() => setSnapshotName(null)}
        />
      )}
    </div>
  );
}
