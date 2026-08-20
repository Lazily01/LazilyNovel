/** AI 对话会话 API（按故事持久化）。*/
import { request, streamSse } from './client';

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

/**
 * 发消息（SSE 流式返回 AI 回复）。
 * 事件：delta（增量文本）/ done（含完整回复 + suggest_save 兜底保存标记）/ error。
 */
export async function* streamConversationMessage(
  conversationId: number,
  content: string,
  options: { quote?: string; chapterContext?: string } = {},
  signal?: AbortSignal,
): AsyncGenerator<{
  event: 'thinking' | 'tool' | 'delta' | 'chapter_delta' | 'done' | 'error';
  data: string;
  /** done 事件：本轮疑似写了正文但未落库，前端应提示保存 */
  suggestSave?: boolean;
}> {
  for await (const ev of streamSse(`/api/conversations/${conversationId}/messages`, {
    method: 'POST',
    body: {
      content,
      quote: options.quote,
      chapter_context: options.chapterContext,
    },
    signal,
  })) {
    if (ev.event === 'delta') {
      yield { event: 'delta', data: ev.data };
    } else if (ev.event === 'chapter_delta') {
      // 写引擎流式增量：正文实时预览（写入 DB 前），不进对话回复
      let text = ev.data;
      try {
        text = JSON.parse(ev.data).text ?? ev.data;
      } catch {
        /* 兼容纯文本 */
      }
      yield { event: 'chapter_delta', data: text };
    } else if (ev.event === 'thinking') {
      // 首包提示（如"正在思考…"），前端可显示在占位气泡里
      yield { event: 'thinking', data: ev.data };
    } else if (ev.event === 'tool') {
      // 工具调用过程：{status:'start'|'done', name, message, action?, chapter_id?, chapter_number?}
      yield { event: 'tool', data: ev.data };
    } else if (ev.event === 'done') {
      let message = ev.data;
      let suggestSave = false;
      try {
        const obj = JSON.parse(ev.data);
        message = obj.message ?? ev.data;
        suggestSave = Boolean(obj.suggest_save);
      } catch {
        /* 兼容纯文本 */
      }
      yield { event: 'done', data: message, suggestSave };
    } else if (ev.event === 'error') {
      let msg = ev.data;
      try {
        msg = JSON.parse(ev.data).message ?? ev.data;
      } catch {
        /* 兼容纯文本 */
      }
      yield { event: 'error', data: msg };
    }
  }
}
