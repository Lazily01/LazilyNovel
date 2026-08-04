/** 通用写作草稿 API。*/
import { request } from './client';

export interface GeneralDraft {
  id: number;
  template_key: string;
  title: string;
  content_html: string;
  word_count: number;
  created_at: string;
  updated_at: string;
}

/** 列出当前用户所有草稿（按 updated_at 降序）。*/
export function listGeneralDrafts(): Promise<GeneralDraft[]> {
  return request('/api/general-drafts');
}

/** 获取单条草稿。*/
export function getGeneralDraft(id: number): Promise<GeneralDraft> {
  return request(`/api/general-drafts/${id}`);
}

/** 创建或更新草稿（按 template_key upsert）。*/
export function upsertGeneralDraft(
  templateKey: string,
  payload: { content_html: string; title?: string },
): Promise<GeneralDraft> {
  return request(`/api/general-drafts/${templateKey}`, {
    method: 'PUT',
    body: payload,
  });
}

/** 删除草稿。*/
export function deleteGeneralDraft(id: number): Promise<{ ok: boolean }> {
  return request(`/api/general-drafts/${id}`, { method: 'DELETE' });
}
