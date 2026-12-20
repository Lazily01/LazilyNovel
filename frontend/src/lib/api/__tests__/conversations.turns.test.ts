import { describe, expect, it, vi } from 'vitest';
import {
  observeConversationTurn,
  streamConversationTurn,
  type ConversationTurn,
} from '../conversations';

function makeTurn(overrides: Partial<ConversationTurn> = {}): ConversationTurn {
  return {
    id: 7,
    conversation_id: 3,
    request_id: '123e4567-e89b-12d3-a456-426614174000',
    content: '写下一章',
    status: 'running',
    stop_requested: false,
    reply: '',
    chapter_preview: '',
    tool_events: [],
    suggest_save: false,
    error: null,
    created_at: '2026-09-26T10:00:00',
    updated_at: '2026-09-26T10:00:00',
    ...overrides,
  };
}

describe('可恢复对话轮次', () => {
  it('重新进入时按顺序还原正文预览和落库工具事件，不重新提交 POST', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const turn = makeTurn({
      status: 'succeeded',
      reply: '第 4 章已写完',
      chapter_preview: '正文内容',
      tool_events: [
        { status: 'start', name: 'write_chapter', chapter_number: 4 },
        { status: 'done', name: 'write_chapter', chapter_number: 4, chapter_id: 9, action: 'create' },
      ],
    });
    const events = [];
    for await (const event of streamConversationTurn(turn, new AbortController().signal)) events.push(event);
    expect(events.map((event) => event.event)).toEqual([
      'thinking', 'tool', 'chapter_delta', 'tool', 'delta', 'done',
    ]);
    expect(events[2].data).toBe('正文内容');
    expect(fetchSpy).not.toHaveBeenCalled();
    fetchSpy.mockRestore();
  });

  it('轮询失败后只重新 GET 同一任务，恢复后得到终态', async () => {
    vi.useFakeTimers();
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockResolvedValueOnce(new Response(JSON.stringify(makeTurn({
        status: 'succeeded', reply: '完成', updated_at: '2026-09-26T10:00:02',
      })), { status: 200, headers: { 'content-type': 'application/json' } }));
    const changes: boolean[] = [];
    const snapshots: ConversationTurn[] = [];
    const observed = (async () => {
      for await (const snapshot of observeConversationTurn(
        makeTurn(), new AbortController().signal, (value) => changes.push(value),
      )) snapshots.push(snapshot);
    })();
    await vi.advanceTimersByTimeAsync(1200);
    await vi.advanceTimersByTimeAsync(2000);
    await observed;
    expect(changes).toEqual([true, false]);
    expect(snapshots.map((snapshot) => snapshot.status)).toEqual(['running', 'succeeded']);
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(fetchSpy.mock.calls.every(([url]) => String(url).includes('/conversation-turns/7?since='))).toBe(true);
    fetchSpy.mockRestore();
    vi.useRealTimers();
  });
});
