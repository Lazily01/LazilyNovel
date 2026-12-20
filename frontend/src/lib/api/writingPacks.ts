/** 写作包 API：文风 / 平台 / 工作流（数据在 backend/app/data/writing_packs）。 */
import { request } from './client';

export interface WritingPackParams {
  chapter_words?: [number, number];
  hook_within_ratio?: number;
  conflict_in_first_chars?: number;
  payoff_every_chapters?: [number, number];
  chapter_end?: string;
  [key: string]: unknown;
}

export interface WritingPack {
  id: string;
  kind: 'styles' | 'platforms' | 'workflows';
  name: string;
  source_title?: string;
  desc?: string;
  forms?: string[];
  platform?: string | null;
  tags?: string[];
  aliases?: string[];
  /** 声音层/题材层/方法层/格式层/关系层/约束层 */
  layer?: 'voice' | 'genre' | 'method' | 'format' | 'relationship' | 'constraint';
  /** 声音家族 id；非声音包可为空 */
  voice_family?: string | null;
  voice_family_name?: string;
  featured?: boolean;
  featured_order?: number;
  sample_excerpt?: string;
  instructions?: string[];
  params?: WritingPackParams;
  steps?: { key: string; name: string; produces?: string; impl?: string }[];
  notes?: string[];
  paywall?: string;
  source?: string;
}

export interface WritingPackGroups {
  styles?: WritingPack[];
  platforms?: WritingPack[];
  workflows?: WritingPack[];
}

export interface StyleFamily {
  id: string;
  name: string;
  summary?: string;
  packs: string[];
  voice_vector: Record<string, [number, number]>;
}

/** 8 个声音家族：供文风选择器分组，不和题材包混在一起。 */
export function listStyleFamilies(): Promise<{ families: StyleFamily[] }> {
  return request('/api/writing-packs/style-families');
}

/** 拉取写作包。form: novel / short / script。 */
export function listWritingPacks(form?: string): Promise<WritingPackGroups> {
  const qs = form ? `?form=${encodeURIComponent(form)}` : '';
  return request(`/api/writing-packs${qs}`);
}
