/** AI 对话会话 API（按故事持久化）。*/
import { ApiError, request } from './client';

export interface ConversationSummary {
  id: number;
  story_id: number;
  title: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationMessage {
  id: number;
  role: 'user' | 'assistant';
  content: string;
  quote: string | null;
  created_at: string;
}

export interface ConversationDetail {
  id: number;
  story_id: number;
  title: string;
  messages: ConversationMessage[];
}

export interface ConversationTurn {
  id: number;
  conversation_id: number;
  request_id: string;
  content: string;
  status: 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'interrupted';
  stop_requested: boolean;
  reply: string;
  chapter_preview: string;
  tool_events: Array<{
    status?: string;
    name?: string;
    message?: string;
    action?: 'create' | 'append' | 'rewrite' | 'revise' | 'fill';
    chapter_id?: number;
    chapter_number?: number;
    report?: string;
    draft?: { chapter_number: number; text: string; reason?: string };
  }>;
  suggest_save: boolean;
  error: string | null;
  created_at: string;
  updated_at: string;
}

/** 提交后由服务端持有模型任务；requestId 用于网络重试去重。 */
export function startConversationTurn(
  conversationId: number,
  content: string,
  options: { quote?: string; chapterContext?: string; endpointId?: number; chapterNumber?: number },
  requestId: string,
  signal?: AbortSignal,
): Promise<ConversationTurn> {
  return request(`/api/conversations/${conversationId}/turns`, {
    method: 'POST',
    body: {
      request_id: requestId,
      endpoint_id: options.endpointId,
      content,
      quote: options.quote,
      chapter_context: options.chapterContext,
      chapter_number: options.chapterNumber,
    },
    signal,
  });
}

export function getLatestConversationTurn(conversationId: number): Promise<ConversationTurn | null> {
  return request(`/api/conversations/${conversationId}/latest-turn`);
}

export async function getConversationTurn(
  turnId: number, signal?: AbortSignal, since?: string,
): Promise<ConversationTurn | null> {
  return (await request<ConversationTurn | undefined>(`/api/conversation-turns/${turnId}`, {
    signal, query: { since },
  })) ?? null;
}

export function stopConversationTurn(turnId: number): Promise<ConversationTurn> {
  return request(`/api/conversation-turns/${turnId}/stop`, { method: 'POST' });
}

export function isActiveConversationTurn(turn: ConversationTurn): boolean {
  return turn.status === 'pending' || turn.status === 'running';
}

function waitForPoll(signal: AbortSignal, ms: number): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(signal.reason ?? new DOMException('Aborted', 'AbortError'));
      return;
    }
    const timer = globalThis.setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      globalThis.clearTimeout(timer);
      reject(signal.reason ?? new DOMException('Aborted', 'AbortError'));
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

/** 快照轮询可在页面重挂后重新附着；网络抖动不会重新提交模型请求。 */
export async function* observeConversationTurn(
  initial: ConversationTurn,
  signal: AbortSignal,
  onConnectionChange?: (reconnecting: boolean) => void,
): AsyncGenerator<ConversationTurn> {
  let turn = initial;
  let reconnecting = false;
  yield turn;
  while (isActiveConversationTurn(turn)) {
    await waitForPoll(signal, reconnecting ? 2000 : 1200);
    try {
      const next = await getConversationTurn(turn.id, signal, turn.updated_at);
      if (reconnecting) {
        reconnecting = false;
        onConnectionChange?.(false);
      }
      if (next && (next.updated_at !== turn.updated_at || next.status !== turn.status)) {
        turn = next;
        yield turn;
      }
    } catch (err) {
      if (signal.aborted) throw err;
      if (err instanceof ApiError && err.status >= 400 && err.status < 500) throw err;
      if (!reconnecting) {
        reconnecting = true;
        onConnectionChange?.(true);
      }
    }
  }
}

/** 故事的全部会话（按更新时间倒序） */
export function listConversations(storyId: number): Promise<ConversationSummary[]> {
  return request(`/api/stories/${storyId}/conversations`);
}

/** 新建会话（「+新对话」） */
export function createConversation(
  storyId: number,
  title?: string,
): Promise<ConversationSummary> {
  return request(`/api/stories/${storyId}/conversations`, {
    method: 'POST',
    body: title ? { title } : {},
  });
}

/** 会话详情（含全部消息） */
export function getConversation(conversationId: number): Promise<ConversationDetail> {
  return request(`/api/conversations/${conversationId}`);
}

/** 删除会话 */
export function deleteConversation(conversationId: number): Promise<{ ok: true }> {
  return request(`/api/conversations/${conversationId}`, { method: 'DELETE' });
}

export interface ConversationTurnEvent {
  event: 'thinking' | 'tool' | 'delta' | 'reply_snapshot' | 'chapter_delta' | 'done' | 'error' | 'cancelled';
  data: string;
  suggestSave?: boolean;
}

/** 将可恢复的服务端快照转换为原有聊天事件，页面重进也能从头还原过程。 */
export async function* streamConversationTurn(
  initial: ConversationTurn,
  signal: AbortSignal,
  onConnectionChange?: (reconnecting: boolean) => void,
): AsyncGenerator<ConversationTurnEvent> {
  let reply = '';
  let chapterPreview = '';
  let seenTools = 0;
  yield { event: 'thinking', data: '' };
  for await (const turn of observeConversationTurn(initial, signal, onConnectionChange)) {
    if (turn.tool_events.length < seenTools) seenTools = 0;
    const freshTools = turn.tool_events.slice(seenTools);
    seenTools = turn.tool_events.length;
    for (const tool of freshTools.filter((item) => item.status === 'start')) {
      if (tool.name === 'write_chapter') chapterPreview = '';
      yield { event: 'tool', data: JSON.stringify(tool) };
    }
    if (turn.chapter_preview !== chapterPreview) {
      const added = turn.chapter_preview.startsWith(chapterPreview)
        ? turn.chapter_preview.slice(chapterPreview.length)
        : turn.chapter_preview;
      chapterPreview = turn.chapter_preview;
      if (added) yield { event: 'chapter_delta', data: added };
    }
    for (const tool of freshTools.filter((item) => item.status !== 'start')) {
      yield { event: 'tool', data: JSON.stringify(tool) };
    }
    if (turn.reply !== reply) {
      if (turn.reply.startsWith(reply)) {
        yield { event: 'delta', data: turn.reply.slice(reply.length) };
      } else {
        yield { event: 'reply_snapshot', data: turn.reply };
      }
      reply = turn.reply;
    }
    if (turn.status === 'succeeded') {
      yield { event: 'done', data: turn.reply, suggestSave: turn.suggest_save };
    } else if (turn.status === 'cancelled') {
      yield { event: 'cancelled', data: turn.reply };
    } else if (turn.status === 'failed' || turn.status === 'interrupted') {
      yield { event: 'error', data: turn.error || '生成中断，请核对章节后重试' };
    }
  }
}
