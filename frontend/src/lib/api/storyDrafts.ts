/** 历史建书：创作快照(市场候选/一句话规划)存取。 */
import { request } from './client';

export type StoryDraftKind = 'market_candidates' | 'market_dissect' | 'gen_wizard';

export interface StoryDraftItem {
  id: number;
  kind: StoryDraftKind;
  title: string;
  story_id: number | null;
  status: 'pending' | 'created' | 'discarded';
  created_at: string;
  updated_at: string;
}

export interface StoryDraftPayload {
  [key: string]: unknown;
}

export function saveStoryDraft(payload: {
  kind: StoryDraftKind;
  title: string;
  payload: StoryDraftPayload;
}): Promise<StoryDraftItem> {
  return request('/api/story-drafts', { method: 'POST', body: payload });
}

export function listStoryDrafts(kind?: StoryDraftKind): Promise<StoryDraftItem[]> {
  const q = kind ? `?kind=${kind}` : '';
  return request(`/api/story-drafts${q}`);
}

export function getStoryDraft(id: number): Promise<StoryDraftItem & { payload: StoryDraftPayload }> {
  return request(`/api/story-drafts/${id}`);
}

export function markStoryDraft(
  id: number,
  body: { status: 'created' | 'discarded'; story_id?: number | null },
): Promise<StoryDraftItem> {
  return request(`/api/story-drafts/${id}`, { method: 'PATCH', body });
}
