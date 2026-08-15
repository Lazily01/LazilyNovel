/**
 * 六阶段创作工作流 API（创作材料 + 分层润色）。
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

export interface RevisionResult {
  html: string;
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

export function runLayeredRevision(payload: {
  storyId: number;
  html: string;
  layers: string[];
}): Promise<RevisionResult> {
  return request(`/api/stories/${payload.storyId}/craft/revision`, {
    method: 'POST',
    body: { html: payload.html, layers: payload.layers },
    timeoutMs: 300_000,
  });
}
