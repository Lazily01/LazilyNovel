/**
 * 作品规划材料只读 API（角色 DNA / 节拍 / 确认表 / 连续性账本）。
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
