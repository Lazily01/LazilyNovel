import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { EditorInstance } from 'novel';

import { updateChapterContent } from '../../../api';
import { useChapterSwitch } from '../useChapterSwitch';

vi.mock('../../../api', () => ({
  updateChapterContent: vi.fn(() => Promise.resolve()),
}));

const chapters = [
  { id: 1, story_id: 10, volume_id: 1, chapter_number: 1, title: '第一章', novel_content: '<p>old</p>', created_at: '', messages: [], images: [] },
  { id: 2, story_id: 10, volume_id: 1, chapter_number: 2, title: '第二章', novel_content: '<p>next</p>', created_at: '', messages: [], images: [] },
];

function createOptions(html = '<p></p>') {
  const editor = {
    getHTML: () => html,
    getText: () => 'next',
    commands: { setContent: vi.fn(), focus: vi.fn() },
  };
  return {
    editorRef: { current: editor as unknown as EditorInstance },
    chaptersRef: { current: chapters },
    currentIdRef: { current: 1 },
    initialContentHTML: { current: '<p>old</p>' },
    editorScrollRef: { current: null },
    setCurrentId: vi.fn(),
    setChapters: vi.fn(),
    setWordCount: vi.fn(),
    onBeforeSwitch: vi.fn(),
    autoGraphBuild: { triggerChapterBuild: vi.fn() },
    onDraftChange: vi.fn(),
    onCurrentChapterChange: vi.fn(),
    externalChapterId: 1,
  };
}

describe('useChapterSwitch', () => {
  beforeEach(() => vi.clearAllMocks());

  it('persists an empty document before switching chapters', () => {
    const options = createOptions();
    const { result } = renderHook(() => useChapterSwitch(options));

    act(() => result.current.switchChapter(2));

    expect(updateChapterContent).toHaveBeenCalledWith(1, '<p></p>');
    expect(options.onDraftChange).toHaveBeenCalledWith(1, '<p></p>');
  });

  it('uses a keepalive request for the final unmount save', () => {
    const options = createOptions('<p>latest</p>');
    const { unmount } = renderHook(() => useChapterSwitch(options));

    unmount();

    expect(updateChapterContent).toHaveBeenCalledWith(1, '<p>latest</p>', { keepalive: true });
  });
});
