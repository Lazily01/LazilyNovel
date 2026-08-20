/**
 * 五阶段创作工作流 API（创作材料 + AI 生成）。
 */
import { request } from './client';

export type CraftKind = 'confirmation' | 'dna' | 'beats' | 'progress';

export interface CraftDoc {
  story_id: number;
  kind: CraftKind;
  title: string;
  content: string;
  updated_at: string;
}

export function fetchCraftDoc(storyId: number, kind: CraftKind): Promise<CraftDoc> {
  return request(`/api/stories/${storyId}/craft/${kind}`);
}

export function saveCraftDoc(storyId: number, kind: CraftKind, content: string): Promise<CraftDoc> {
  return request(`/api/stories/${storyId}/craft/${kind}`, {
    method: 'PUT',
    body: { kind, content },
  });
}

/** AI 一键生成创作材料（角色 DNA / 情绪节拍表），返回 Markdown 文本（不落库） */
export function generateCraftDoc(storyId: number, kind: 'dna' | 'beats'): Promise<{ content: string }> {
  return request(`/api/stories/${storyId}/craft/${kind}/generate`, {
    method: 'POST',
    body: {},
    timeoutMs: 300_000,
  });
}
