import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { EditorInstance } from 'novel';
import { ApiError, updateChapterContent, type Chapter } from '../../../lib/api';
import { resetVersions } from '../contentVersions';
import { readDraft } from '../draftStore';
import { useChapterSwitch } from '../useChapterSwitch';

vi.mock('../../../lib/api', async (original) => ({
  ...await original<typeof import('../../../lib/api')>(), updateChapterContent: vi.fn(),
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), dismiss: vi.fn() } }));

beforeEach(() => {
  localStorage.clear(); resetVersions(); vi.clearAllMocks();
  vi.mocked(updateChapterContent).mockRejectedValue(new Error('offline'));
});

function harness() {
  let html = '<p>original</p>';
  const onSaveStateChange = vi.fn();
  const options = {
    editorRef: { current: { getHTML: () => html } as EditorInstance }, currentIdRef: { current: 1 },
    editorContentChapterIdRef: { current: 1 }, editorScrollRef: { current: null },
    setCurrentId: vi.fn(), setChapters: vi.fn(), onBeforeSwitch: vi.fn(),
    onSaveStateChange, hasAIEditorPreview: () => false, externalChapterId: 1,
    chapters: [{ id: 1, story_id: 10, volume_id: null, chapter_number: 1, title: 'chapter', novel_content: html,
      content_version: 7, created_at: '', messages: [] } as Chapter],
  };
  const hook = renderHook(() => useChapterSwitch(options));
  return { ...hook, onSaveStateChange, edit(next: string) {
    html = next;
    act(() => { hook.result.current.debouncedSave(1, html); void hook.result.current.debouncedSave.flush(); });
  } };
}

it('keeps the newer draft after an older success followed by an offline save and page exit', async () => {
  let resolveFirst!: (value: { ok: true; saved_at: string; content_version: number }) => void;
  const first = new Promise<{ ok: true; saved_at: string; content_version: number }>(resolve => { resolveFirst = resolve; });
  vi.mocked(updateChapterContent).mockImplementationOnce(() => first);
  const h = harness();
  h.edit('<p>A</p>'); h.edit('<p>A plus new words</p>');
  await act(async () => { resolveFirst({ ok: true, saved_at: '', content_version: 8 }); await first; });
  expect(readDraft(1)?.html).toBe('<p>A plus new words</p>');
  expect(readDraft(1)?.baseVersion).toBe(8);
  expect(h.onSaveStateChange.mock.calls.map(([state]) => state)).not.toContain('saved');
  await act(async () => { window.dispatchEvent(new Event('pagehide')); });
  expect(updateChapterContent).toHaveBeenCalledTimes(3);
  h.unmount();
  expect(readDraft(1)?.html).toBe('<p>A plus new words</p>');
});

it('keeps exit-time content while an older request is still pending', async () => {
  let resolveFirst!: (value: { ok: true; saved_at: string; content_version: number }) => void;
  const first = new Promise<{ ok: true; saved_at: string; content_version: number }>(resolve => { resolveFirst = resolve; });
  vi.mocked(updateChapterContent).mockImplementationOnce(() => first);
  const h = harness(); h.edit('<p>A</p>'); h.edit('<p>B</p>');
  act(() => { window.dispatchEvent(new Event('pagehide')); });
  expect(readDraft(1)?.html).toBe('<p>B</p>');
  await act(async () => { resolveFirst({ ok: true, saved_at: '', content_version: 8 }); await first; });
  expect(readDraft(1)?.html).toBe('<p>B</p>');
  h.unmount();
});

it('a rejected blank save cannot clear the nonblank draft queued behind it', async () => {
  let rejectFirst!: (error: Error) => void;
  const first = new Promise<never>((_, reject) => { rejectFirst = reject; });
  vi.mocked(updateChapterContent).mockImplementationOnce(() => first);
  const h = harness(); h.edit('<p></p>'); h.edit('<p>recovered text</p>');
  await act(async () => { rejectFirst(new ApiError(400, 'bad_request', 'blank', { reason: 'blank_content' })); await first.catch(() => {}); });
  expect(readDraft(1)?.html).toBe('<p>recovered text</p>');
  h.unmount();
});
