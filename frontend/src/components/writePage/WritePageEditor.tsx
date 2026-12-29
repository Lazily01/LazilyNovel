import { EmptyChapterPlan } from './ChapterPlan';
import { useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Clock, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import {
  EditorCommand,
  EditorCommandEmpty,
  EditorCommandList,
  EditorContent,
  EditorRoot,
  type EditorInstance,
  type JSONContent,
} from 'novel';
import type { AIAction, Chapter } from '../../lib/api';
import { SelectionAIBubble, type SelectionSnapshot } from '../SelectionAIBubble';
import { AIInlineCard } from '../AIInlineCard';
import { TopBar } from './AssistantPanels';
import ChapterTitleBar from './ChapterTitleBar';
import FirstChapterVibeBar from './FirstChapterVibeBar';
import RevisionHistoryPanel from './RevisionHistoryPanel';
import {
  editorExtensions,
  editorProps,
  EditorInstanceBridge,
} from './editorConfig';
import type { SaveState } from './types';

export interface WritePageEditorProps {
  storyId?: number;
  currentChapter: Chapter;
  chaptersCount: number;
  /** 计数单位：小说「章」，剧本「集」 */
  unit?: string;
  aiBusy: AIAction | null;
  aiCard: {
    action: AIAction;
    selectedText: string;
    context: string;
    range: { from: number; to: number };
    anchorRect: { top: number; left: number; width: number };
  } | null;
  hasSelection: boolean;
  inlineCompleteEnabled: boolean;
  wordCount: number;
  saveState: SaveState;
  onAI: (action: AIAction, selectionSnapshot?: SelectionSnapshot) => void;
  /** 空章点击「开始写第 1 章」：走对话写作链路，按当前作品文风生成正文 */
  onStartFirstChapter?: () => void;
  /** 空章点击「写第 N 章」：适用于任意空白章节 */
  showChapterPlan?: boolean;
  onStartChapter?: (chapterNumber: number) => void;
  /** 第 1 章为空时连写前 3 章（顺序写 1~3 章） */
  onBatchWriteFirstThree?: () => void;
  /** 后台已有批量连写等任务在进行时暂时禁用空白章开写按钮 */
  startBusy?: boolean;
  /** 空章等待后台档案收尾或准备落笔时的安静内嵌提示（一旦出字自动隐藏） */
  inlineWaitText?: string | null;
  /** 顶栏右侧极简连写状态徽章（不遮挡工具栏按钮） */
  batchStatus?: {
    label: string;
    cancelling?: boolean;
    onStop?: () => void;
  } | null;
  vibeVisible?: boolean;
  onVibeConfirmed?: () => void;
  onApplyVibeToChapter?: (ruleText: string) => void;
  onOpenReplace?: () => void;
  onAbortAI: () => void;
  onToggleInlineComplete: () => void;
  onEditorReady: (editor: EditorInstance | null) => void;
  onEditorUpdate: ({ editor }: { editor: EditorInstance }) => void;
  /** 切章 setContent 成功（emitUpdate=false 不触发 onUpdate）：
   *  父级借此重算字数，避免字数停留在上一章。 */
  beforeRestore?: () => Promise<boolean>;
  onHistoryRestored?: (id: number, html: string) => void;
  onContentSwitched?: (chapterId: number) => void;
  onAiCardReplace: (text: string, range: { from: number; to: number }) => void;
  onAiCardInsertAfter: (text: string, range: { from: number; to: number }) => void;
  onAiCardClose: () => void;
  onTitleCommit: (nextTitle: string) => Promise<void>;
  onTitleInput?: (nextTitle: string) => void;
  onChapterNumberCommit: (nextNumber: number) => void;
  prevChapter: Chapter | null;
  nextChapter: Chapter | null;
  onSwitchChapter: (chapterId: number) => void;
  onCreateChapter: () => Promise<void>;
  onAskText: (selection: { text: string; from: number; to: number }) => void;
  /** 选中角色名 → 查角色现状快照（2-6 字中文选中时选区气泡显示「查状态」） */
  onCheckCharacter?: (name: string) => void;
  editorInstance: EditorInstance | null;
  editorScrollRef: React.MutableRefObject<HTMLElement | null>;
  /** AI 写入当前章节后，外层 +1 强制重挂载编辑器（加载服务器最新内容） */
  reloadKey?: number;
  /** 从举证审稿点击「定位原文」触发的引用高亮 */
  highlightQuote?: { text: string; nonce: number } | null;
  onHighlightConsumed?: () => void;
}

export default function WritePageEditor({
  storyId,
  currentChapter,
  chaptersCount,
  unit = '章',
  aiBusy,
  aiCard,
  hasSelection,
  inlineCompleteEnabled,
  wordCount,
  saveState,
  onAI,
  onStartFirstChapter,
  showChapterPlan,
  onStartChapter,
  onBatchWriteFirstThree,
  startBusy = false,
  inlineWaitText = null,
  batchStatus = null,
  vibeVisible = false,
  onVibeConfirmed,
  onApplyVibeToChapter,
  onOpenReplace,
  onAbortAI,
  onToggleInlineComplete,
  onEditorReady,
  onEditorUpdate,
  onContentSwitched,
  beforeRestore,
  onHistoryRestored,
  onAiCardReplace,
  onAiCardInsertAfter,
  onAiCardClose,
  onTitleCommit,
  onTitleInput,
  onChapterNumberCommit,
  prevChapter,
  nextChapter,
  onSwitchChapter,
  onCreateChapter,
  onAskText,
  onCheckCharacter,
  editorInstance,
  editorScrollRef,
  reloadKey = 0,
  highlightQuote,
  onHighlightConsumed,
}: WritePageEditorProps) {
  const [showHistory, setShowHistory] = useState(false);

  // 章节切换：EditorRoot 不再随章节 id 重挂载（tiptap 初始化 ~1s，会阻塞整个
  // App commit——连续切章明显卡顿）。实例复用，内容用 setContent 切换：
  // emitUpdate=false 不触发 onUpdate，避免以错误章节 id 保存。
  const lastContentChapterIdRef = useRef<number | null>(null);
  useEffect(() => {
    const editor = editorInstance;
    if (!editor) return;
    if (lastContentChapterIdRef.current === currentChapter.id) return;
    lastContentChapterIdRef.current = currentChapter.id;
    try {
      editor.commands.setContent(
        (currentChapter.novel_content ?? '<p></p>') as unknown as JSONContent,
        false,
      );
      onContentSwitched?.(currentChapter.id);
    } catch {
      /* setContent 失败不阻塞渲染（旧内容仍在，可手动切回） */
    }
  }, [editorInstance, currentChapter.id, currentChapter.novel_content, onContentSwitched]);

  // 举证审稿「定位原文」：按 textblock 拼接全文并映射 ProseMirror 位置，选中并滚到视野中央
  useEffect(() => {
    if (!highlightQuote || !editorInstance || editorInstance.isDestroyed) return;
    const needle = highlightQuote.text.trim();
    if (!needle) {
      onHighlightConsumed?.();
      return;
    }
    let foundFrom = -1;
    let foundTo = -1;
    editorInstance.state.doc.descendants((node, pos) => {
      if (foundFrom !== -1) return false;
      if (!node.isTextblock) return true;
      const text = node.textContent;
      const idx = text.indexOf(needle);
      if (idx !== -1) {
        foundFrom = pos + 1 + idx;
        foundTo = foundFrom + needle.length;
        return false;
      }
      return false;
    });
    if (foundFrom !== -1 && foundTo > foundFrom) {
      try {
        editorInstance.commands.focus();
        editorInstance.commands.setTextSelection({ from: foundFrom, to: foundTo });
        const domAt = editorInstance.view.domAtPos(foundFrom);
        const targetEl = domAt.node instanceof HTMLElement ? domAt.node : domAt.node.parentElement;
        targetEl?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      } catch {
        /* 定位滚动失败不阻塞编辑 */
      }
    } else {
      toast.info('未在当前正文中找到该原句，可能已编辑改动');
    }
    onHighlightConsumed?.();
  }, [highlightQuote, editorInstance, onHighlightConsumed]);

  return (
    <div className="h-full flex flex-col min-w-0 rounded-xl border border-[var(--c-border)] shadow-[var(--hv2-shadow-2)] overflow-hidden skin-surface">
      <TopBar
        onAI={onAI}
        onOpenReplace={onOpenReplace}
        aiBusy={aiBusy}
        hasSelection={hasSelection}
        onAbortAI={onAbortAI}
        inlineCompleteEnabled={inlineCompleteEnabled}
        onToggleInlineComplete={onToggleInlineComplete}
        wordCount={wordCount}
        saveState={saveState}
        batchStatus={batchStatus}
      />
      <main ref={editorScrollRef} className="wp2-paper flex-1 overflow-y-auto flex flex-col">
        <div className="w-full max-w-[760px] mx-auto px-6 md:px-12 pt-10 pb-6 flex-1">
          <ChapterTitleBar
            key={currentChapter.id}
            chapterNumber={currentChapter.chapter_number}
            title={currentChapter.title ?? ''}
            maxNumber={chaptersCount}
            unit={unit}
            onTitleCommit={onTitleCommit}
            onTitleInput={onTitleInput}
            onChapterNumberCommit={onChapterNumberCommit}
          />
          {wordCount === 0 && inlineWaitText && (
            <div className="wp-inline-wait" role="status">
              <Loader2 size={15} className="animate-spin shrink-0 text-[var(--c-brand)]" />
              <span>{inlineWaitText}</span>
            </div>
          )}
          {wordCount === 0 && !startBusy && !inlineWaitText && (showChapterPlan && storyId != null ? (
            <EmptyChapterPlan storyId={storyId} chapterNumber={currentChapter.chapter_number}
              disabled={!!aiBusy} onBatch={onBatchWriteFirstThree} />
          ) : (
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--c-brand-soft)] bg-[var(--c-brand-faint)] px-4 py-3">
              <div className="min-w-0">
                <div className="text-sm font-medium text-[var(--c-text)]">这一{unit}还没有正文</div>
                <div className="mt-0.5 text-xs text-[var(--c-text-soft)]">
                  {currentChapter.chapter_number === 1
                    ? `可直接写本${unit}，或连写前 3 ${unit}再一起看开篇节奏与文风。`
                    : `选中的文风与前文记忆会在本${unit}开写时应用。`}
                </div>
              </div>
              <div className="flex shrink-0 flex-wrap items-center gap-2">
                {currentChapter.chapter_number === 1 && onBatchWriteFirstThree && (
                  <button
                    type="button"
                    onClick={onBatchWriteFirstThree}
                    disabled={Boolean(aiBusy)}
                    className="rounded-md border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-1.5 text-xs font-medium text-[var(--c-text)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand)] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    连写前 3 {unit}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    if (onStartChapter) onStartChapter(currentChapter.chapter_number);
                    else if (currentChapter.chapter_number === 1 && onStartFirstChapter) onStartFirstChapter();
                    else onAI('continue');
                  }}
                  disabled={Boolean(aiBusy)}
                  className="rounded-md bg-[var(--c-brand)] px-3 py-1.5 text-xs font-medium text-white disabled:cursor-not-allowed disabled:opacity-50"
                >
                  写第 {currentChapter.chapter_number} {unit}
                </button>
              </div>
            </div>
          ))}
          {storyId != null && currentChapter.chapter_number === 1 && (
            <FirstChapterVibeBar
              storyId={storyId}
              visible={Boolean(vibeVisible)}
              onConfirmed={() => onVibeConfirmed?.()}
              onApplyToFirstChapter={onApplyVibeToChapter}
            />
          )}
          <div className="flex items-center justify-end mb-4">
            <button
              onClick={() => setShowHistory(true)}
              className="wp2-hist"
            >
              <Clock size={13} /> 历史版本
            </button>
          </div>
          <EditorRoot key={`editor:${reloadKey}`}>
            <EditorContent
              extensions={editorExtensions}
              initialContent={(currentChapter.novel_content ?? '<p></p>') as unknown as JSONContent}
              onUpdate={onEditorUpdate}
              editorProps={editorProps}
            >
              <EditorInstanceBridge onEditor={onEditorReady} />
              <EditorCommand className="z-50 h-auto max-h-[330px] w-72 overflow-y-auto rounded-lg border border-stone-200 bg-white shadow-lg p-1">
                <EditorCommandEmpty className="px-3 py-2 text-xs text-stone-400">没有匹配的命令</EditorCommandEmpty>
                <EditorCommandList />
              </EditorCommand>
            </EditorContent>
          </EditorRoot>
          <SelectionAIBubble
            editor={editorInstance}
            busy={Boolean(aiBusy) || Boolean(aiCard)}
            onAction={(action, selection) => onAI(action, selection)}
            onAsk={(selection) => onAskText(selection)}
            onCheckCharacter={onCheckCharacter}
          />
          {aiCard && (
            <AIInlineCard
              action={aiCard.action}
              selectedText={aiCard.selectedText}
              context={aiCard.context}
              range={aiCard.range}
              anchorRect={aiCard.anchorRect}
              onReplace={onAiCardReplace}
              onInsertAfter={onAiCardInsertAfter}
              onClose={onAiCardClose}
            />
          )}
        </div>

        {/* 翻页栏 */}
        <div className="wp2-pagebar w-full max-w-[760px] mx-auto px-6 md:px-12 pb-8 pt-4 mt-auto flex items-center justify-between text-xs">
            <button
              onClick={() => prevChapter && onSwitchChapter(prevChapter.id)}
              disabled={!prevChapter}
              className="wp2-page-btn"
            >
              <ChevronLeft size={13} /> {prevChapter ? `第 ${prevChapter.chapter_number} ${unit}` : `已是第一${unit}`}
            </button>
            <button
              onClick={() => (nextChapter ? onSwitchChapter(nextChapter.id) : onCreateChapter())}
              className="wp2-page-btn go"
            >
              {nextChapter ? `第 ${nextChapter.chapter_number} ${unit}` : `新建下一${unit}`} <ChevronRight size={13} />
            </button>
          </div>
      </main>
      {showHistory && (
        <RevisionHistoryPanel
          chapterId={currentChapter.id}
          chapterTitle={currentChapter.title ?? `第${currentChapter.chapter_number}章`}
          onClose={() => setShowHistory(false)}
          beforeRestore={beforeRestore}
          onRestore={(html) => onHistoryRestored?.(currentChapter.id, html)}
        />
      )}
    </div>
  );
}
