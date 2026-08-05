import { useState } from 'react';
import { ChevronLeft, ChevronRight, Clock, Sparkles } from 'lucide-react';
import {
  EditorCommand,
  EditorCommandEmpty,
  EditorCommandList,
  EditorContent,
  EditorRoot,
  type EditorInstance,
  type JSONContent,
} from 'novel';
import type { AIAction, Chapter } from '../../api';
import { SelectionAIBubble, type SelectionSnapshot } from '../SelectionAIBubble';
import { AIInlineCard } from '../AIInlineCard';
import { TopBar } from './AssistantPanels';
import ChapterTitleBar from './ChapterTitleBar';
import AutoGraphBuildBanner from './AutoGraphBuildBanner';
import RevisionHistoryPanel from './RevisionHistoryPanel';
import {
  editorExtensions,
  editorProps,
  EditorInstanceBridge,
} from './editorConfig';
import type { AutoGraphBuildState, AutoGraphBuildActions } from './useAutoGraphBuild';

export interface WritePageEditorProps {
  storyId: number;
  currentChapter: Chapter;
  chaptersCount: number;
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
  onAI: (action: AIAction, selectionSnapshot?: SelectionSnapshot) => void;
  onAbortAI: () => void;
  onToggleInlineComplete: () => void;
  onEditorReady: (editor: EditorInstance | null) => void;
  onEditorUpdate: ({ editor }: { editor: EditorInstance }) => void;
  onAiCardReplace: (text: string, range: { from: number; to: number }) => void;
  onAiCardInsertAfter: (text: string, range: { from: number; to: number }) => void;
  onAiCardClose: () => void;
  onTitleCommit: (nextTitle: string) => Promise<void>;
  onChapterNumberCommit: (nextNumber: number) => void;
  prevChapter: Chapter | null;
  nextChapter: Chapter | null;
  onSwitchChapter: (chapterId: number) => void;
  onCreateChapter: () => Promise<void>;
  autoGraphBuild: AutoGraphBuildState & AutoGraphBuildActions;
  /** 跳转独立「设定」页（作品记忆同步入口） */
  onGoToSettings: () => void;
  onAskText: (selection: { text: string; from: number; to: number }) => void;
  editorInstance: EditorInstance | null;
  editorScrollRef: React.MutableRefObject<HTMLElement | null>;
}

export default function WritePageEditor({
  storyId,
  currentChapter,
  chaptersCount,
  aiBusy,
  aiCard,
  hasSelection,
  inlineCompleteEnabled,
  wordCount,
  onAI,
  onAbortAI,
  onToggleInlineComplete,
  onEditorReady,
  onEditorUpdate,
  onAiCardReplace,
  onAiCardInsertAfter,
  onAiCardClose,
  onTitleCommit,
  onChapterNumberCommit,
  prevChapter,
  nextChapter,
  onSwitchChapter,
  onCreateChapter,
  autoGraphBuild,
  onGoToSettings,
  onAskText,
  editorInstance,
  editorScrollRef,
}: WritePageEditorProps) {
  const [showHistory, setShowHistory] = useState(false);

  return (
    <div className="h-full flex flex-col min-w-0 rounded-2xl border border-stone-200/80 shadow-sm overflow-hidden skin-surface">
      <TopBar
        onAI={onAI}
        aiBusy={aiBusy}
        hasSelection={hasSelection}
        onAbortAI={onAbortAI}
        inlineCompleteEnabled={inlineCompleteEnabled}
        onToggleInlineComplete={onToggleInlineComplete}
        wordCount={wordCount}
      />
      {/* 图谱引导横幅 */}
      {!localStorage.getItem(`graphBuilt:${storyId}`) && !localStorage.getItem(`graphDismissed:${storyId}`) && (
        <div className="flex items-center gap-2 px-4 py-2 bg-violet-50 border-b border-violet-100 text-xs text-violet-700 shrink-0">
          <Sparkles size={14} />
          <span>作品记忆待同步：去「设定」页整理角色、关系和伏笔</span>
          <button
            onClick={onGoToSettings}
            className="ml-auto shrink-0 inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-violet-100 text-violet-700 hover:bg-violet-200 transition"
          >
            去设定 →
          </button>
          <button
            onClick={() => localStorage.setItem(`graphDismissed:${storyId}`, '1')}
            className="text-violet-400 hover:text-violet-600 shrink-0"
          >
            ✕
          </button>
        </div>
      )}
      <main ref={editorScrollRef} className="flex-1 overflow-y-auto flex flex-col">
        <AutoGraphBuildBanner state={autoGraphBuild} />
        <div className="w-full max-w-[760px] mx-auto px-6 md:px-12 pt-10 pb-6 flex-1">
          <ChapterTitleBar
            chapterNumber={currentChapter.chapter_number}
            title={currentChapter.title ?? ''}
            maxNumber={chaptersCount}
            onTitleCommit={onTitleCommit}
            onChapterNumberCommit={onChapterNumberCommit}
          />
          <div className="flex items-center justify-end mb-4">
            <button
              onClick={() => setShowHistory(true)}
              className="inline-flex items-center gap-1.5 text-[11px] text-stone-400 hover:text-stone-600 transition"
            >
              <Clock size={13} /> 历史版本
            </button>
          </div>
          <EditorRoot key={currentChapter.id}>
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
        <div className="w-full max-w-[760px] mx-auto px-6 md:px-12 pb-8 pt-4 mt-auto flex items-center justify-between text-xs text-stone-400 border-t border-stone-100">
          <button
            onClick={() => prevChapter && onSwitchChapter(prevChapter.id)}
            disabled={!prevChapter}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg hover:bg-stone-50 hover:text-stone-700 disabled:opacity-30 disabled:cursor-not-allowed transition"
          >
            <ChevronLeft size={13} /> {prevChapter ? `第 ${prevChapter.chapter_number} 话` : '已是第一话'}
          </button>
          <button
            onClick={() => (nextChapter ? onSwitchChapter(nextChapter.id) : onCreateChapter())}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg hover:bg-stone-50 hover:text-emerald-600 transition"
          >
            {nextChapter ? `第 ${nextChapter.chapter_number} 话` : '新建下一话'} <ChevronRight size={13} />
          </button>
        </div>
      </main>
      {showHistory && (
        <RevisionHistoryPanel
          chapterId={currentChapter.id}
          chapterTitle={currentChapter.title ?? `第${currentChapter.chapter_number}章`}
          onClose={() => setShowHistory(false)}
          onRestore={(html) => {
            editorInstance?.commands.setContent(html || '<p></p>', false);
          }}
        />
      )}
    </div>
  );
}
