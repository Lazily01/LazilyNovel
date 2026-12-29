import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useChatSend } from '../useChatSend';
import {
  getConversation,
  getLatestConversationTurn,
  listConversations,
  startConversationTurn,
  streamConversationTurn,
  streamConversationTurnLive,
  type ConversationTurn,
} from '../../../../lib/api/conversations';
import { createNextChapter, deleteChapter, getChapter, listChapters, saveChapterContent } from '../../../../lib/api/chapters';

vi.mock('../../../../lib/api/conversations', () => ({
  createConversation: vi.fn(),
  getConversation: vi.fn(),
  getLatestConversationTurn: vi.fn(),
  listConversations: vi.fn(),
  startConversationTurn: vi.fn(),
  stopConversationTurn: vi.fn(),
  streamConversationTurn: vi.fn(),
  streamConversationTurnLive: vi.fn(),
  isActiveConversationTurn: (turn: { status: string }) => turn.status === 'running',
}));
vi.mock('../../../../lib/api/chapters', () => ({
  createNextChapter: vi.fn(),
  deleteChapter: vi.fn(),
  getChapter: vi.fn(), listChapters: vi.fn(),
  listChapterRevisions: vi.fn(),
  restoreChapterRevision: vi.fn(),
  saveChapterContent: vi.fn(),
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() } }));

const runningTurn = {
  id: 7, conversation_id: 5, request_id: 'req', content: '写第2章',
  status: 'running', stop_requested: false, reply: '', chapter_preview: '',
  tool_events: [], suggest_save: false, error: null,
  created_at: '', updated_at: '',
} as const;

function options() {
  return {
    storyId: 131,
    getActiveConvId: () => 5,
    getQuote: () => null,
    onQuoteSent: vi.fn(),
    onWriteStart: vi.fn(),
    onWriteDelta: vi.fn(),
    onWriteEnd: vi.fn(),
    setMessages: vi.fn(),
    setConversations: vi.fn(),
    setActiveConvId: vi.fn(),
  };
}

async function* interruptedWrite() {
  yield { event: 'tool', data: JSON.stringify({ name: 'write_chapter', status: 'start', chapter_number: 2 }) };
  yield { event: 'chapter_delta', data: '未完成的正文' };
  yield { event: 'error', data: '任务中断' };
}

async function* completedWrite() {
  yield { event: 'tool', data: JSON.stringify({ name: 'write_chapter', status: 'start', chapter_number: 2 }) };
  yield { event: 'chapter_delta', data: '完整正文' };
  yield {
    event: 'tool',
    data: JSON.stringify({ name: 'write_chapter', status: 'done', chapter_number: 2, chapter_id: 21, action: 'rewrite' }),
  };
  yield { event: 'done', data: '写完了' };
}

describe('useChatSend write-preview cleanup', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(startConversationTurn).mockResolvedValue(runningTurn as never);
    vi.mocked(getLatestConversationTurn).mockResolvedValue(runningTurn as never);
    vi.mocked(streamConversationTurn).mockImplementation(interruptedWrite as never);
    vi.mocked(streamConversationTurnLive).mockImplementation((async function* (
      turn: ConversationTurn,
      signal: AbortSignal,
      onConnectionChange?: (reconnecting: boolean) => void,
    ) {
      yield* streamConversationTurn(turn, signal, onConnectionChange);
    }) as never);
    vi.mocked(getConversation).mockResolvedValue({ id: 5, story_id: 131, title: '', messages: [] });
    vi.mocked(listConversations).mockResolvedValue([]);
    vi.mocked(deleteChapter).mockResolvedValue({ ok: true });
  });

  it('cleans up a send stream that ends without a write_chapter terminal tool event', async () => {
    const callbacks = options();
    const { result } = renderHook(() => useChatSend(callbacks));

    await act(async () => { await result.current.send('写第2章'); });

    expect(callbacks.onWriteStart).toHaveBeenCalledWith(2);
    expect(callbacks.onWriteDelta).toHaveBeenCalledWith('未完成的正文');
    expect(callbacks.onWriteEnd).toHaveBeenCalledWith(true);
  });

  it('cleans up a resumed stream that ends without a write_chapter terminal tool event', async () => {
    const callbacks = options();
    const { result } = renderHook(() => useChatSend(callbacks));

    await act(async () => { await result.current.resume(5, []); });

    expect(callbacks.onWriteStart).toHaveBeenCalledWith(2);
    expect(callbacks.onWriteEnd).toHaveBeenCalledWith(true);
  });

  it('ends a normally completed write once without rolling back its preview', async () => {
    vi.mocked(streamConversationTurn).mockImplementation(completedWrite as never);
    const callbacks = options();
    const { result } = renderHook(() => useChatSend(callbacks));

    await act(async () => { await result.current.send('写第2章'); });

    expect(callbacks.onWriteEnd).toHaveBeenCalledTimes(1);
    expect(callbacks.onWriteEnd).toHaveBeenCalledWith();
  });

  it('retains the rejected final draft and blocks adoption into another chapter', async () => {
    vi.mocked(streamConversationTurn).mockImplementation(async function* () {
      yield { event: 'tool', data: JSON.stringify({ name: 'write_chapter', status: 'start', chapter_number: 4 }) };
      yield { event: 'chapter_delta', data: '初稿预览' };
      yield { event: 'tool', data: JSON.stringify({ name: 'write_chapter', status: 'failed', draft: { chapter_number: 4, text: '最佳最终草稿' } }) };
      yield { event: 'done', data: '未写入，草稿已保留' };
    } as never);
    const callbacks = { ...options(), currentChapterId: 31, currentChapterNumber: 3, onChaptersChanged: vi.fn() };
    const { result } = renderHook(() => useChatSend(callbacks));
    await act(async () => { await result.current.send('只写新第4章，不改前3章'); });
    const draft = result.current.artifacts[0];
    expect(draft).toMatchObject({ kind: 'draft', text: '最佳最终草稿', targetChapterNumber: 4 });
    expect(callbacks.onWriteEnd).toHaveBeenCalledWith(true);
    expect(callbacks.onChaptersChanged).not.toHaveBeenCalled();
    await act(async () => { await result.current.handleAppendToCurrent(draft.id); });
    expect(saveChapterContent).not.toHaveBeenCalled();
    expect(result.current.artifacts).toHaveLength(1);
  });

  it('restores a retained draft from a terminal latest-turn without posting or generating', async () => {
    vi.mocked(getLatestConversationTurn).mockResolvedValue({ ...runningTurn, status: 'succeeded', tool_events: [
      { name: 'write_chapter', status: 'failed', draft: { chapter_number: 4, text: '持久化最佳稿', reason: '字数=2809，要求3100~3500，未写入正文' } },
    ] } as never);
    const { result } = renderHook(() => useChatSend(options()));
    await act(async () => { await result.current.resume(5, []); });
    await act(async () => { await result.current.resume(5, []); });
    expect(result.current.artifacts).toHaveLength(1);
    expect(result.current.artifacts[0]).toMatchObject({ kind: 'draft', text: '持久化最佳稿', targetChapterNumber: 4, reason: '字数=2809，要求3100~3500，未写入正文' });
    expect(startConversationTurn).not.toHaveBeenCalled();
    expect(streamConversationTurn).not.toHaveBeenCalled();
  });

  it('writes a targeted draft to its own chapter instead of creating a new chapter', async () => {
    vi.mocked(getLatestConversationTurn).mockResolvedValue({ ...runningTurn, status: 'failed', tool_events: [
      { name: 'write_chapter', status: 'failed', draft: { chapter_number: 4, text: '第4集正文' } },
    ] } as never);
    const { result } = renderHook(() => useChatSend(options()));
    await act(async () => { await result.current.resume(5, []); });
    const id = result.current.artifacts[0].id;
    vi.mocked(listChapters).mockResolvedValue([{ id: 44, chapter_number: 4, novel_content: '' }] as never);
    vi.mocked(getChapter).mockResolvedValue({ id: 44, chapter_number: 4, novel_content: '<p></p>', content_version: 1 } as never);
    vi.mocked(saveChapterContent).mockResolvedValue({ content_version: 2 } as never);
    await act(async () => { await result.current.handleWriteToChapter(id); });
    expect(createNextChapter).not.toHaveBeenCalled();
    expect(saveChapterContent).toHaveBeenCalledWith(44, '<p>第4集正文</p>', undefined, { baseVersion: 1 });
    expect(result.current.artifacts).toHaveLength(0);
  });

  it('blocks handleSaveNew for drafts that belong to an existing chapter', async () => {
    vi.mocked(getLatestConversationTurn).mockResolvedValue({ ...runningTurn, status: 'failed', tool_events: [
      { name: 'write_chapter', status: 'failed', draft: { chapter_number: 4, text: '不可丢失' } },
    ] } as never);
    const { result } = renderHook(() => useChatSend(options()));
    await act(async () => { await result.current.resume(5, []); });
    const id = result.current.artifacts[0].id;
    await act(async () => { await result.current.handleSaveNew(id); });
    expect(createNextChapter).not.toHaveBeenCalled();
    expect(result.current.artifacts).toHaveLength(1);
  });
});
