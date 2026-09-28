import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useChatSend } from '../useChatSend';
import {
  getConversation,
  getLatestConversationTurn,
  listConversations,
  startConversationTurn,
  streamConversationTurn,
} from '../../../../lib/api/conversations';

vi.mock('../../../../lib/api/conversations', () => ({
  createConversation: vi.fn(),
  getConversation: vi.fn(),
  getLatestConversationTurn: vi.fn(),
  listConversations: vi.fn(),
  startConversationTurn: vi.fn(),
  stopConversationTurn: vi.fn(),
  streamConversationTurn: vi.fn(),
  isActiveConversationTurn: (turn: { status: string }) => turn.status === 'running',
}));
vi.mock('../../../../lib/api/chapters', () => ({
  createNextChapter: vi.fn(),
  deleteChapter: vi.fn(),
  listChapterRevisions: vi.fn(),
  restoreChapterRevision: vi.fn(),
  saveChapterContent: vi.fn(),
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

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
    vi.mocked(getConversation).mockResolvedValue({ id: 5, story_id: 131, title: '', messages: [] });
    vi.mocked(listConversations).mockResolvedValue([]);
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
});
