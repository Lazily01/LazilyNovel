/** 提示词模板 API：风格层模板（官方预设 + 社区公开 + 自定义 + 收藏）。 */
import { request } from './client';

export interface PromptTemplateItem {
  id: number;
  name: string;
  description: string;
  content: string;
  tags: string;
  kind: 'official' | 'custom';
  creator_id: number | null;
  author_name: string;
  is_public: boolean;
  favorited: boolean;
  usage_count: number;
  created_at: string;
  updated_at: string;
}

export type TemplateScope = 'public' | 'favorites' | 'mine';

/** 模板列表（三栏目） */
export function listPromptTemplates(scope: TemplateScope = 'public'): Promise<PromptTemplateItem[]> {
  return request(`/api/prompt-templates?scope=${scope}`);
}

/** 创建自定义模板（is_public=true 直接公开） */
export function createPromptTemplate(body: {
  name: string;
  description?: string;
  content: string;
  tags?: string;
  is_public?: boolean;
}): Promise<PromptTemplateItem> {
  return request('/api/prompt-templates', { method: 'POST', body });
}

/** 更新自己的自定义模板 */
export function updatePromptTemplate(
  id: number,
  body: Partial<{ name: string; description: string; content: string; tags: string; is_public: boolean }>,
): Promise<PromptTemplateItem> {
  return request(`/api/prompt-templates/${id}`, { method: 'PUT', body });
}

/** 删除自己的自定义模板 */
export function deletePromptTemplate(id: number): Promise<{ ok: true }> {
  return request(`/api/prompt-templates/${id}`, { method: 'DELETE' });
}

/** 公开 / 下架自己的模板 */
export function publishPromptTemplate(id: number, isPublic: boolean): Promise<PromptTemplateItem> {
  return request(`/api/prompt-templates/${id}/publish`, { method: 'POST', body: { is_public: isPublic } });
}

/** 收藏 / 取消收藏 */
export function favoritePromptTemplate(id: number, favorited: boolean): Promise<PromptTemplateItem> {
  return request(`/api/prompt-templates/${id}/favorite`, { method: 'POST', body: { favorited } });
}

/** 为作品选择风格模板（null=取消） */
export function applyStoryStyleTemplate(storyId: number, templateId: number | null): Promise<{ ok: true }> {
  return request(`/api/stories/${storyId}/style-template`, { method: 'POST', body: { template_id: templateId } });
}
