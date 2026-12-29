import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useChatSend } from '../useChatSend';
import {
  createConversation, getConversation, getLatestConversationTurn, listConversations,
  startConversationTurn, stopConversationTurn, streamConversationTurn, streamConversationTurnLive,
  type ConversationDetail, type ConversationSummary, type ConversationTurn,
} from '../../../../lib/api/conversations';

vi.mock('../../../../lib/api/conversations', () => ({
  createConversation: vi.fn(), getConversation: vi.fn(), getLatestConversationTurn: vi.fn(),
  listConversations: vi.fn(), startConversationTurn: vi.fn(), stopConversationTurn: vi.fn(),
  streamConversationTurn: vi.fn(),
  streamConversationTurnLive: vi.fn(),
  isActiveConversationTurn: (turn: ConversationTurn) => turn.status === 'running',
}));
vi.mock('../../../../lib/api/chapters', () => ({
  createNextChapter: vi.fn(), deleteChapter: vi.fn(), getChapter: vi.fn(), listChapters: vi.fn(),
  listChapterRevisions: vi.fn(), restoreChapterRevision: vi.fn(), saveChapterContent: vi.fn(),
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const conversation: ConversationSummary = {
  id: 5, story_id: 131, title: '测试会话', message_count: 0, created_at: '', updated_at: '',
};
const turn: ConversationTurn = {
  id: 7, conversation_id: 5, request_id: 'req', content: '核对人物',
  status: 'running', stop_requested: false, reply: '', chapter_preview: '', tool_events: [],
  suggest_save: false, error: null, created_at: '', updated_at: '',
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

function options(activeConvId: number | null = 5) {
  return {
    storyId: 131, currentChapterNumber: 1,
    getActiveConvId: () => activeConvId,
    getQuote: () => ({ text: '要核对的原文', from: 0, to: 7, capturedAt: 0 }),
    getEndpointId: () => 10,
    getChapterContent: () => '第1章编辑器快照',
    onQuoteSent: vi.fn(), onMessageAccepted: vi.fn(),
    setMessages: vi.fn(), setConversations: vi.fn(), setActiveConvId: vi.fn(),
  };
}

describe('useChatSend 章节与异步请求归属', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(createConversation).mockResolvedValue(conversation);
    vi.mocked(startConversationTurn).mockResolvedValue(turn);
    vi.mocked(stopConversationTurn).mockResolvedValue({ ...turn, status: 'cancelled' });
    vi.mocked(getLatestConversationTurn).mockResolvedValue(null);
    vi.mocked(getConversation).mockResolvedValue({ ...conversation, messages: [] });
    vi.mocked(listConversations).mockResolvedValue([]);
    vi.mocked(streamConversationTurn).mockImplementation(async function* () {
      yield { event: 'done', data: '核对完成' };
    });
    vi.mocked(streamConversationTurnLive).mockImplementation((async function* (
      turn: ConversationTurn,
      signal: AbortSignal,
      onConnectionChange?: (reconnecting: boolean) => void,
    ) {
      yield* streamConversationTurn(turn, signal, onConnectionChange);
    }) as never);
  });

  it('首次发送在会话创建期间也只接受一次', async () => {
    const created = deferred<ConversationSummary>();
    vi.mocked(createConversation).mockReturnValue(created.promise);
    const callbacks = options(null);
    const { result } = renderHook(() => useChatSend(callbacks));
    let first!: Promise<boolean>;
    await act(async () => { first = result.current.send('核对人物'); });

    await act(async () => { expect(await result.current.send('第二次发送')).toBe(false); });
    expect(createConversation).toHaveBeenCalledTimes(1);
    await act(async () => { created.resolve(conversation); await first; });
    expect(startConversationTurn).toHaveBeenCalledTimes(1);
  });

  it('章号、正文和模型在发送时一起固定，后续发送使用切换后的章节', async () => {
    const created = deferred<ConversationSummary>();
    vi.mocked(createConversation).mockReturnValue(created.promise);
    const callbacks = options(null);
    let currentText = '第1章编辑器快照';
    let currentEndpoint = 10;
    callbacks.getChapterContent = () => currentText;
    callbacks.getEndpointId = () => currentEndpoint;
    const { result, rerender } = renderHook(({ chapter }) => useChatSend({
      ...callbacks, currentChapterNumber: chapter,
    }), { initialProps: { chapter: 1 } });
    let sending!: Promise<boolean>;
    await act(async () => { sending = result.current.send('核对人物'); });
    currentText = '第3章编辑器快照';
    currentEndpoint = 20;
    rerender({ chapter: 3 });
    await act(async () => { created.resolve(conversation); await sending; });
    expect(startConversationTurn).toHaveBeenLastCalledWith(5, '核对人物', expect.objectContaining({
      chapterNumber: 1, chapterContext: '第1章编辑器快照', endpointId: 10,
    }), expect.any(String), expect.any(AbortSignal));

    await act(async () => { await result.current.send('核对新章节'); });
    expect(startConversationTurn).toHaveBeenLastCalledWith(5, '核对新章节', expect.objectContaining({
      chapterNumber: 3, chapterContext: '第3章编辑器快照', endpointId: 20,
    }), expect.any(String), expect.any(AbortSignal));
  });

  it('新建会话失败后释放发送锁，并保留未发送的引用与草稿', async () => {
    vi.mocked(createConversation).mockRejectedValueOnce(new Error('服务不可用'));
    const callbacks = options(null);
    const { result } = renderHook(() => useChatSend(callbacks));
    await act(async () => { expect(await result.current.send('保留这条草稿')).toBe(false); });
    expect(result.current.sending).toBe(false);
    expect(callbacks.onQuoteSent).not.toHaveBeenCalled();
    expect(callbacks.onMessageAccepted).not.toHaveBeenCalled();
    await act(async () => { await result.current.send('重试草稿'); });
    expect(startConversationTurn).toHaveBeenCalledTimes(1);
  });

  it('提交失败后保留引用，只有服务器接收后才清空引用', async () => {
    vi.mocked(startConversationTurn).mockRejectedValueOnce(Object.assign(new Error('拒绝'), { status: 400 }));
    const callbacks = options();
    const { result } = renderHook(() => useChatSend(callbacks));
    await act(async () => { await result.current.send('核对人物'); });
    expect(callbacks.onQuoteSent).not.toHaveBeenCalled();
    expect(callbacks.onMessageAccepted).not.toHaveBeenCalled();
    await act(async () => { await result.current.send('再次核对'); });
    expect(callbacks.onQuoteSent).toHaveBeenCalledTimes(1);
    expect(callbacks.onMessageAccepted).toHaveBeenCalledWith('再次核对');
  });

  it('切走后返回的新建会话不能污染当前会话或开始旧模型任务', async () => {
    const created = deferred<ConversationSummary>();
    vi.mocked(createConversation).mockReturnValue(created.promise);
    const callbacks = options(null);
    const { result, rerender } = renderHook(({ storyId }) => useChatSend({ ...callbacks, storyId }), {
      initialProps: { storyId: 131 },
    });
    let sending!: Promise<boolean>;
    await act(async () => { sending = result.current.send('旧作品的问题'); });
    act(() => result.current.reset());
    rerender({ storyId: 132 });
    await act(async () => { created.resolve(conversation); expect(await sending).toBe(false); });
    expect(callbacks.setActiveConvId).not.toHaveBeenCalled();
    expect(callbacks.setConversations).not.toHaveBeenCalled();
    expect(startConversationTurn).not.toHaveBeenCalled();
  });

  it('旧请求的会话列表刷新不能覆盖切换后的作品', async () => {
    const listed = deferred<ConversationSummary[]>();
    vi.mocked(listConversations).mockReturnValue(listed.promise);
    const callbacks = options();
    const { result, rerender } = renderHook(({ storyId }) => useChatSend({ ...callbacks, storyId }), {
      initialProps: { storyId: 131 },
    });
    let sending!: Promise<boolean>;
    await act(async () => { sending = result.current.send('旧作品问题'); });
    await waitFor(() => expect(listConversations).toHaveBeenCalled());
    act(() => result.current.reset());
    rerender({ storyId: 132 });
    await act(async () => { listed.resolve([conversation]); expect(await sending).toBe(false); });
    expect(callbacks.setConversations).not.toHaveBeenCalled();
  });

  it('恢复查询的消息刷新不能覆盖后来重新打开的同一会话', async () => {
    const detail = deferred<ConversationDetail>();
    vi.mocked(getLatestConversationTurn).mockResolvedValue({ ...turn, status: 'succeeded' });
    vi.mocked(getConversation).mockReturnValue(detail.promise);
    const callbacks = options();
    const { result } = renderHook(() => useChatSend(callbacks));
    let resuming!: Promise<void>;
    await act(async () => { resuming = result.current.resume(5, []); });
    await waitFor(() => expect(getConversation).toHaveBeenCalled());
    act(() => result.current.reset());
    await act(async () => {
      detail.resolve({ ...conversation, messages: [{
        id: 1, role: 'assistant', content: '旧消息', quote: null, created_at: '',
      }] });
      await resuming;
    });
    expect(callbacks.setMessages).not.toHaveBeenCalled();
  });

  it('提交返回前停止，会在拿到服务器任务号后停止准确的一轮', async () => {
    const accepted = deferred<ConversationTurn>();
    vi.mocked(startConversationTurn).mockReturnValue(accepted.promise);
    vi.mocked(streamConversationTurn).mockImplementation(async function* () {
      yield { event: 'cancelled', data: '' };
    });
    const callbacks = options();
    const { result } = renderHook(() => useChatSend(callbacks));
    let sending!: Promise<boolean>;
    await act(async () => { sending = result.current.send('核对人物'); });
    act(() => result.current.stop());
    await act(async () => { accepted.resolve(turn); expect(await sending).toBe(false); });
    expect(stopConversationTurn).toHaveBeenCalledExactlyOnceWith(7);
    expect(result.current.sending).toBe(false);
  });

  it('收到任务号后停止，立刻终止本地流并释放输入框', async () => {
    const opened = deferred<AbortSignal>();
    vi.mocked(startConversationTurn).mockResolvedValue(turn);
    vi.mocked(stopConversationTurn).mockResolvedValue({ ...turn, status: 'cancelled' });
    vi.mocked(streamConversationTurnLive).mockImplementationOnce(async function* (_, signal) {
      opened.resolve(signal);
      yield { event: 'delta', data: '正在回复' };
      if (!signal.aborted) await new Promise<void>(resolve => signal.addEventListener('abort', () => resolve(), {once: true}));
    });
    const { result } = renderHook(() => useChatSend(options()));
    let sending!: Promise<boolean>;
    await act(async () => { sending = result.current.send('检查最新稿'); });
    const signal = await opened.promise;
    await act(async () => {
      result.current.stop();
      expect(signal.aborted).toBe(true);
      expect(await sending).toBe(false);
    });
    expect(result.current.sending).toBe(false);
    expect(stopConversationTurn).toHaveBeenCalledWith(turn.id);
  });
});
