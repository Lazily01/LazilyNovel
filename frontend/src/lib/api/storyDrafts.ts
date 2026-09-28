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

/** 补充/覆盖云端快照内容（花过 token 的产物必须落云端，不能只存浏览器本地）。
 * status 缺省发 pending（快照在建书前始终是 pending）；不带的字段后端不改动。 */
export function updateStoryDraft(
  id: number,
  body: { payload?: StoryDraftPayload; title?: string; status?: 'pending' | 'created' | 'discarded'; story_id?: number | null },
): Promise<StoryDraftItem> {
  return request(`/api/story-drafts/${id}`, {
    method: 'PATCH',
    body: { status: body.status ?? 'pending', ...(body.payload !== undefined ? { payload: body.payload } : {}), ...(body.title !== undefined ? { title: body.title } : {}), ...(body.story_id !== undefined ? { story_id: body.story_id } : {}) },
  });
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
