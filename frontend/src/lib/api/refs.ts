/** 参考图 + 资产组 API。*/
import { request } from './client';

export interface RefImage {
  filename: string;
  image_path: string;
  size_kb: number;
}

export interface RefImagesResponse {
  images: RefImage[];
  source?: 'chapter' | 'asset_group' | 'story' | 'none';
  group_id?: number;
  group_name?: string;
  max: number;
}

/** 参考图来源（RefImagesResponse.source 的具名别名）。 */
export type RefSource = NonNullable<RefImagesResponse['source']>;

// ─── 故事级 ───────────────────────────────
export function listStoryRefs(storyId: number): Promise<RefImagesResponse> {
  return request(`/api/stories/${storyId}/ref-images`);
}

export function uploadStoryRef(storyId: number, base64Image: string): Promise<RefImagesResponse> {
  return request(`/api/stories/${storyId}/ref-images`, { method: 'POST', body: { image: base64Image } });
}

export function deleteStoryRef(storyId: number, filename: string): Promise<RefImagesResponse> {
  return request(`/api/stories/${storyId}/ref-images/${encodeURIComponent(filename)}`, {
    method: 'DELETE',
  });
}

// ─── 章节级 ────────────────────────────────
export function listChapterRefs(chapterId: number): Promise<RefImagesResponse> {
  return request(`/api/chapters/${chapterId}/ref-images`);
}

export function uploadChapterRef(chapterId: number, base64Image: string): Promise<RefImagesResponse> {
  return request(`/api/chapters/${chapterId}/ref-images`, { method: 'POST', body: { image: base64Image } });
}

export function deleteChapterRef(chapterId: number, filename: string): Promise<RefImagesResponse> {
  return request(`/api/chapters/${chapterId}/ref-images/${encodeURIComponent(filename)}`, {
    method: 'DELETE',
  });
}

// ─── 资产组 ──────────────────────────────
export interface AssetGroup {
  id: number | null;
  name: string;
  is_default: boolean;
  character_profiles: string;
  has_character_profiles: boolean;
  ref_images: RefImage[];
  ref_count: number;
}

export interface AssetGroupsResponse {
  groups: AssetGroup[];
  max: number;
}

export interface AssetGroupSelectionResponse extends AssetGroupsResponse {
  selected_group_id: number | null;
}

export function listAssetGroups(storyId: number): Promise<AssetGroupsResponse> {
  return request(`/api/stories/${storyId}/asset-groups`);
}

export function createAssetGroup(
  storyId: number,
  payload: { name?: string; characters?: string },
): Promise<{ group: AssetGroup; groups: AssetGroup[] }> {
  return request(`/api/stories/${storyId}/asset-groups`, { method: 'POST', body: payload });
}

export function updateAssetGroup(
  storyId: number,
  groupId: number,
  payload: { name?: string; characters?: string },
): Promise<{ group: AssetGroup; groups: AssetGroup[] }> {
  return request(`/api/stories/${storyId}/asset-groups/${groupId}`, { method: 'PUT', body: payload });
}

export function deleteAssetGroup(storyId: number, groupId: number): Promise<AssetGroupsResponse> {
  return request(`/api/stories/${storyId}/asset-groups/${groupId}`, { method: 'DELETE' });
}

export function listAssetGroupRefs(storyId: number, groupId: number): Promise<RefImagesResponse> {
  return request(`/api/stories/${storyId}/asset-groups/${groupId}/ref-images`);
}

export function uploadAssetGroupRef(
  storyId: number,
  groupId: number,
  base64Image: string,
): Promise<RefImagesResponse> {
  return request(`/api/stories/${storyId}/asset-groups/${groupId}/ref-images`, {
    method: 'POST',
    body: { image: base64Image },
  });
}

export function deleteAssetGroupRef(
  storyId: number,
  groupId: number,
  filename: string,
): Promise<RefImagesResponse> {
  return request(
    `/api/stories/${storyId}/asset-groups/${groupId}/ref-images/${encodeURIComponent(filename)}`,
    { method: 'DELETE' },
  );
}

export function getChapterAssetGroup(chapterId: number): Promise<AssetGroupSelectionResponse> {
  return request(`/api/chapters/${chapterId}/asset-group`);
}

export function setChapterAssetGroup(chapterId: number, groupId: number | null): Promise<AssetGroupSelectionResponse> {
  return request(`/api/chapters/${chapterId}/asset-group`, {
    method: 'PUT',
    body: { group_id: groupId },
  });
}
