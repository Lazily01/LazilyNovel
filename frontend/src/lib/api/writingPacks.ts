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

/** 拉取写作包。form: novel / short / script。 */
export function listWritingPacks(form?: string): Promise<WritingPackGroups> {
  const qs = form ? `?form=${encodeURIComponent(form)}` : '';
  return request(`/api/writing-packs${qs}`);
}
