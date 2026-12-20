/** 分析问答会话（自原 client.ts 拆分）。 */

import type {
  AnalysisChatMessage,
  Conversation,
} from "../types"
import { apiFetch } from "./_base"

export function fetchConversations(
  novelId: string,
): Promise<{ conversations: Conversation[] }> {
  return apiFetch(`/novels/${novelId}/conversations`)
}

export function createConversation(
  novelId: string,
  title?: string,
): Promise<Conversation> {
  return apiFetch(`/novels/${novelId}/conversations`, {
    method: "POST",
    body: JSON.stringify({ title: title ?? "新对话" }),
  })
}

export function deleteConversation(
  conversationId: string,
): Promise<{ ok: boolean }> {
  return apiFetch(`/conversations/${conversationId}`, { method: "DELETE" })
}

export function fetchMessages(
  conversationId: string,
): Promise<{ messages: AnalysisChatMessage[]; conversation: Conversation }> {
  return apiFetch(`/conversations/${conversationId}/messages`)
}

// ── Encyclopedia ─────────────────────────────
