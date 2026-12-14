import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import WritePageEditor from '../WritePageEditor';
import type { Chapter } from '../../../lib/api';

vi.mock('novel', () => ({
  EditorRoot: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  EditorContent: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  EditorCommand: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  EditorCommandEmpty: () => null,
  EditorCommandList: () => null,
}));
vi.mock('../../SelectionAIBubble', () => ({ SelectionAIBubble: () => null }));
vi.mock('../../AIInlineCard', () => ({ AIInlineCard: () => null }));
vi.mock('../AssistantPanels', () => ({ TopBar: () => null }));
vi.mock('../ChapterTitleBar', () => ({ default: () => null }));
vi.mock('../RevisionHistoryPanel', () => ({ default: () => null }));
vi.mock('../editorConfig', () => ({
  editorExtensions: [],
  editorProps: {},
  EditorInstanceBridge: () => null,
}));
vi.mock('../../../lib/api/styleSample', () => ({
  tuneStoryStyle: vi.fn(),
  getStoryStyle: vi.fn().mockResolvedValue({ constraint: {} }),
}));

function makeChapter(chapterNumber: number, content = ''): Chapter {
  return {
    id: 100 + chapterNumber,
    story_id: 42,
    volume_id: null,
    chapter_number: chapterNumber,
    title: `第${chapterNumber}章`,
    novel_content: content,
    created_at: '',
    messages: [],
  };
}

function renderEditor(chapterNumber: number, overrides: Partial<React.ComponentProps<typeof WritePageEditor>> = {}) {
  const onStartChapter = vi.fn();
  const onBatchWriteFirstThree = vi.fn();
  const scrollRef = { current: null };
  render(
    <WritePageEditor
      storyId={42}
      currentChapter={makeChapter(chapterNumber)}
      chaptersCount={3}
      unit="章"
      aiBusy={null}
      aiCard={null}
      hasSelection={false}
      inlineCompleteEnabled={false}
      wordCount={0}
      saveState="saved"
      onAI={vi.fn()}
      onStartChapter={onStartChapter}
      onBatchWriteFirstThree={onBatchWriteFirstThree}
      onAbortAI={vi.fn()}
      onToggleInlineComplete={vi.fn()}
      onEditorReady={vi.fn()}
      onEditorUpdate={vi.fn()}
      onAiCardReplace={vi.fn()}
      onAiCardInsertAfter={vi.fn()}
      onAiCardClose={vi.fn()}
      onTitleCommit={vi.fn().mockResolvedValue(undefined)}
      onChapterNumberCommit={vi.fn()}
      prevChapter={null}
      nextChapter={null}
      onSwitchChapter={vi.fn()}
      onCreateChapter={vi.fn().mockResolvedValue(undefined)}
      onAskText={vi.fn()}
      editorInstance={null}
      editorScrollRef={scrollRef}
      {...overrides}
    />,
  );
  return { onStartChapter, onBatchWriteFirstThree };
}

describe('WritePageEditor 空白章开写引导', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('第 1 章空白时展示「写第 1 章」与「连写前 3 章」并触发对应回调', () => {
    const { onStartChapter, onBatchWriteFirstThree } = renderEditor(1);

    fireEvent.click(screen.getByRole('button', { name: '写第 1 章' }));
    expect(onStartChapter).toHaveBeenCalledWith(1);

    fireEvent.click(screen.getByRole('button', { name: '连写前 3 章' }));
    expect(onBatchWriteFirstThree).toHaveBeenCalledTimes(1);
  });

  it('后续第 4 章空白时展示「写第 4 章」，不重复显示「连写前 3 章」', () => {
    const { onStartChapter } = renderEditor(4);

    fireEvent.click(screen.getByRole('button', { name: '写第 4 章' }));
    expect(onStartChapter).toHaveBeenCalledWith(4);
    expect(screen.queryByRole('button', { name: '连写前 3 章' })).not.toBeInTheDocument();
  });

  it('有正文（wordCount > 0）或正在后台连写（startBusy）时不显示空白章卡片', () => {
    renderEditor(1, { wordCount: 500 });
    expect(screen.queryByRole('button', { name: '写第 1 章' })).not.toBeInTheDocument();

    renderEditor(1, { wordCount: 0, startBusy: true });
    expect(screen.queryByRole('button', { name: '写第 1 章' })).not.toBeInTheDocument();
  });
});
