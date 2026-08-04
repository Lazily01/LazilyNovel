/** AI 对话会话 API（按故事持久化）。*/
import { request } from './client';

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

/** 发消息并返回 AI 回复 */
export function sendConversationMessage(
  conversationId: number,
  content: string,
  options: { quote?: string; chapterContext?: string } = {},
): Promise<ConversationMessage> {
  return request(`/api/conversations/${conversationId}/messages`, {
    method: 'POST',
    body: {
      content,
      quote: options.quote,
      chapter_context: options.chapterContext,
    },
    timeoutMs: 180_000,
  });
}
