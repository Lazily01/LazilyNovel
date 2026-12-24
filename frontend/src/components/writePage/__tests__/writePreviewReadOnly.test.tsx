import { act, render, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { toast } from 'sonner';
import type { EditorInstance } from 'novel';

import WritePage from '../../WritePage';
import { resetAssistantStore, useAssistantStore } from '../assistantStore';
import type { Chapter, Story } from '../../../lib/api';
import { getChapter, listChapters, updateChapterContent } from '../../../lib/api';
import { readDraft } from '../draftStore';
import { getTaskStatus, type AsyncTask } from '../../../lib/api/graph';
import { LS_KEYS } from '../../../lib/persist';

const testState = vi.hoisted(() => ({
  editor: null as EditorInstance | null,
  editorProps: null as {
    onContentSwitched: (chapterId: number) => void;
    onEditorUpdate: (event: { editor: EditorInstance }) => void;
  } | null,
  html: '<p>原稿</p>',
  setHasSelection: vi.fn(),
}));

vi.mock('../WritePageEditor', async () => {
  const { useEffect } = await import('react');
  return {
    default: function FakeWritePageEditor(props: {
      onEditorReady: (editor: EditorInstance | null) => void;
      onContentSwitched: (chapterId: number) => void;
      onEditorUpdate: (event: { editor: EditorInstance }) => void;
    }) {
      testState.editorProps = props;
      useEffect(() => {
        props.onEditorReady(testState.editor);
        return () => props.onEditorReady(null);
      }, [props.onEditorReady]);
      return <div data-testid="editor" />;
    },
  };
});
vi.mock('../AssistantPanels', () => ({ RightAssistant: () => null }));
vi.mock('../AssistantChatPanel', () => ({ textToHtml: (text: string) => `<p>${text}</p>` }));
vi.mock('novel', () => ({}));
vi.mock('../../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/api')>()),
  updateChapterContent: vi.fn(() => new Promise(() => {})),
  listChapters: vi.fn(),
  getChapter: vi.fn(),
}));
vi.mock('../../../lib/api/graph', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/api/graph')>()),
  getTaskStatus: vi.fn(),
}));
vi.mock('../../shared/FactExtractionBanner', () => ({ default: () => null }));
vi.mock('../useWritingRecall', () => ({
  useWritingRecall: () => ({ recall: null, loading: false, reset: vi.fn() }),
}));
vi.mock('../useInlineSuggestion', () => ({
  useInlineSuggestion: () => ({ triggerInlineComplete: vi.fn(), cleanup: vi.fn() }),
}));
vi.mock('../useAICard', () => ({
  useAICard: () => ({
    aiBusy: false, aiCard: null, hasSelection: false,
    setHasSelection: testState.setHasSelection, resetAIState: vi.fn(), handleAI: vi.fn(),
    handleAbortAI: vi.fn(), handleAiCardReplace: vi.fn(),
    handleAiCardInsertAfter: vi.fn(), closeAiCard: vi.fn(),
    ensureTextApiKey: vi.fn(() => true),
  }),
}));
vi.mock('../useCharacterPanelState', () => ({
  useCharacterPanelState: () => ({ characters: [], loading: false, saving: false, reloadCharacters: vi.fn() }),
}));
vi.mock('../useCharacterCRUD', () => ({
  useCharacterCRUD: () => ({
    characters: [], editingCharacter: null, pendingDeleteCharacter: null,
    setPendingDeleteCharacter: vi.fn(), confirmDeleteCharacter: vi.fn(),
  }),
}));
vi.mock('react-resizable-panels', () => ({
  PanelGroup: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Panel: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  PanelResizeHandle: () => null,
}));
vi.mock('../DraftRecoveryBanner', () => ({ default: () => null }));
vi.mock('../FindReplaceDialog', () => ({ default: () => null }));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() } }));

const chapter: Chapter = {
  id: 21, story_id: 131, volume_id: 1, chapter_number: 2,
  title: '第2章', novel_content: '<p>原稿</p>', content_version: 1,
  created_at: '', messages: [],
};
const story = { id: 131, title: '测试作品' } as Story;

function makeEditor(): EditorInstance {
  const editor = {
    isEditable: true,
    isDestroyed: false,
    setEditable: vi.fn((value: boolean) => { editor.isEditable = value; }),
    getHTML: () => testState.html,
    getText: () => testState.html.replace(/<[^>]*>/g, ''),
    state: { selection: { from: 1, to: 1, empty: true } },
    commands: { setContent: vi.fn() },
    on: vi.fn(), off: vi.fn(),
  };
  return editor as unknown as EditorInstance;
}

describe('WritePage AI stream editor lock', () => {
  beforeEach(() => {
    localStorage.clear();
    resetAssistantStore();
    vi.clearAllMocks();
    testState.html = '<p>原稿</p>';
    testState.editor = makeEditor();
    testState.editorProps = null;
    vi.mocked(listChapters).mockResolvedValue([{ ...chapter, chapter_number: 1, novel_content: '' }]);
    vi.mocked(getChapter).mockResolvedValue({ ...chapter, chapter_number: 1, novel_content: '' });
  });

  it('locks the existing chapter before streaming and unlocks after a no-preview end', () => {
    render(<WritePage story={story} initialChapter={chapter} chapters={[chapter]} />);
    const actions = useAssistantStore.getState().actions;

    act(() => actions.onWriteStart?.(2));
    expect(testState.editor?.isEditable).toBe(false);

    act(() => actions.onWriteEnd?.(true));
    expect(testState.editor?.isEditable).toBe(true);
  });

  it('keeps the original chapter editable when AI is creating an as-yet unknown chapter', () => {
    render(<WritePage story={story} initialChapter={chapter} chapters={[chapter]} />);
    const actions = useAssistantStore.getState().actions;

    act(() => actions.onWriteStart?.(3));
    act(() => actions.onWriteDelta?.('新章正文'));
    expect(testState.editor?.isEditable).toBe(true);

    act(() => actions.onWriteEnd?.(true));
    expect(testState.editor?.isEditable).toBe(true);
  });

  it('holds the lock after a partial preview until the server content replaces it', () => {
    render(<WritePage story={story} initialChapter={chapter} chapters={[chapter]} />);
    const actions = useAssistantStore.getState().actions;

    act(() => actions.onWriteStart?.(2));
    act(() => actions.onWriteDelta?.('半截正文'));
    act(() => actions.onWriteEnd?.(true));
    expect(testState.editor?.isEditable).toBe(false);

    act(() => testState.editorProps?.onContentSwitched(21));
    expect(testState.editor?.isEditable).toBe(true);
  });

  it('flushes unsaved author typing into a local draft before locking an existing chapter', () => {
    render(<WritePage story={story} initialChapter={chapter} chapters={[chapter]} />);
    testState.html = '<p>原稿，作者刚敲下的句子</p>';
    act(() => testState.editorProps?.onEditorUpdate({ editor: testState.editor! }));
    expect(updateChapterContent).not.toHaveBeenCalled();

    act(() => useAssistantStore.getState().actions.onWriteStart?.(2));

    expect(updateChapterContent).toHaveBeenCalledWith(21, testState.html, {
      keepalive: undefined, baseVersion: 1,
    });
    expect(readDraft(21)?.html).toBe(testState.html);
    expect(testState.editor?.isEditable).toBe(false);
  });

  it('keeps one batch poll across directory updates and handles each new chapter only once', async () => {
    vi.useFakeTimers();
    try {
      localStorage.setItem(LS_KEYS.pendingBatchWrite, JSON.stringify({
        storyId: story.id, taskId: 'batch-131', count: 3,
      }));
      const progress = (written: number[], status: AsyncTask['status'] = 'processing'): AsyncTask => ({
        task_id: 'batch-131', task_type: 'batch_write', progress: 0, message: '',
        status, progress_detail: { written_chapters: written, target_count: 3 },
      });
      vi.mocked(getTaskStatus)
        .mockResolvedValueOnce(progress([1, 2]))
        .mockResolvedValueOnce(progress([1, 2]))
        .mockResolvedValueOnce(progress([1, 2, 3]))
        .mockResolvedValueOnce(progress([1, 2, 3], 'completed'));

      const first = vi.fn();
      const latest = vi.fn();
      const page = (refresh: () => void) => (
        <WritePage story={story} initialChapter={chapter} chapters={[chapter]} onChaptersChanged={refresh} />
      );
      const advance = async (ms: number) => {
        await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
      };
      const view = render(page(first));
      await advance(0);
      expect(first).toHaveBeenCalledWith(expect.objectContaining({ chapterNumber: 2 }));
      // App 刷新目录时会传入新回调，不能因此从头消费历史进度。
      view.rerender(page(latest));
      await advance(0);
      expect(getTaskStatus).toHaveBeenCalledTimes(1);
      await advance(2500);
      expect(latest).not.toHaveBeenCalled();
      expect(toast.info).toHaveBeenCalledTimes(1);

      await advance(2500);
      expect(latest).toHaveBeenCalledWith(expect.objectContaining({ chapterNumber: 3 }));
      await advance(5000);
      expect(latest).toHaveBeenCalledTimes(1);
      expect(getTaskStatus).toHaveBeenCalledTimes(4);
      expect(toast.success).toHaveBeenCalledTimes(1);
      expect(localStorage.getItem(LS_KEYS.pendingBatchWrite)).toBeNull();
    } finally {
      vi.mocked(getTaskStatus).mockReset();
      vi.useRealTimers();
    }
  });

  it('waits for bootstrap completion and resumes the pending first-chapter request after remount', async () => {
    const pending = new Promise<never>(() => {});
    vi.mocked(getTaskStatus).mockReturnValueOnce(pending).mockResolvedValueOnce({
      status: 'completed',
    } as Awaited<ReturnType<typeof getTaskStatus>>);
    localStorage.setItem('lazilynovel.pendingChatGen', JSON.stringify({
      storyId: 131, message: '请写第1章正文', planningTaskId: 'bootstrap-131',
    }));

    const first = render(<WritePage story={story} initialChapter={chapter} chapters={[chapter]} />);
    await waitFor(() => expect(getTaskStatus).toHaveBeenCalledWith('bootstrap-131'));
    expect(useAssistantStore.getState().autoSendChat).toBeNull();
    first.unmount();

    render(<WritePage story={story} initialChapter={chapter} chapters={[chapter]} />);
    await waitFor(() => expect(useAssistantStore.getState().autoSendChat).toBe('请写第1章正文'));
    expect(localStorage.getItem('lazilynovel.pendingChatGen')).toBeNull();
    expect(getTaskStatus).toHaveBeenCalledTimes(2);
  });

  it('drops the pending write after bootstrap fails', async () => {
    vi.mocked(getTaskStatus).mockResolvedValue({
      status: 'failed', error: '规划模型返回空章纲',
    } as Awaited<ReturnType<typeof getTaskStatus>>);
    localStorage.setItem('lazilynovel.pendingChatGen', JSON.stringify({
      storyId: 131, message: '请写第1章正文', planningTaskId: 'bootstrap-failed',
    }));

    render(<WritePage story={story} initialChapter={chapter} chapters={[chapter]} />);
    await waitFor(() => expect(localStorage.getItem('lazilynovel.pendingChatGen')).toBeNull());
    expect(useAssistantStore.getState().autoSendChat).toBeNull();
  });

  it('does not auto-write a first chapter the author filled while planning ran', async () => {
    vi.mocked(getTaskStatus).mockResolvedValue({
      status: 'completed',
    } as Awaited<ReturnType<typeof getTaskStatus>>);
    vi.mocked(getChapter).mockResolvedValue({
      ...chapter, chapter_number: 1, novel_content: '<p>作者已经写好首章</p>',
    });
    localStorage.setItem('lazilynovel.pendingChatGen', JSON.stringify({
      storyId: 131, message: '请写第1章正文', planningTaskId: 'bootstrap-done',
    }));

    render(<WritePage story={story} initialChapter={chapter} chapters={[chapter]} />);
    await waitFor(() => expect(localStorage.getItem('lazilynovel.pendingChatGen')).toBeNull());
    expect(useAssistantStore.getState().autoSendChat).toBeNull();
  });
});
