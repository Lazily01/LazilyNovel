/** 创作蓝图 API：作品级「写作操作系统」。*/
import { request } from './client';

// ─── 蓝图结构（与后端 empty_blueprint 对齐） ──
export interface BlueprintSpec {
  genre?: string;
  total_chapters?: number;
  target_words?: number;
  pov?: string;
  core_experience?: string;
  profile_id?: string;
}

export interface BlueprintChapter {
  chapter_id?: string;
  number?: number;
  name?: string;
  summary?: string;
  /** 「这章要讲什么故事」LLM 生成后缓存 */
  story?: string;
  beat_ids?: string[];
  cause?: string;
  goal?: string;
  choice?: string;
  cost?: string;
  effect?: string;
  complication?: string;
  /** 结构化章节设计卡（8 个可选字段，向后兼容旧蓝图） */
  role?: string;
  purpose?: string;
  start_state?: string;
  end_state?: string;
  key_events?: string[];
  must_avoid?: string[];
  suspense_hook?: string;
  pov_character?: string;
}

export interface ChapterCard {
  role: string;
  purpose: string;
  start_state: string;
  end_state: string;
  key_events: string[];
  must_avoid: string[];
  suspense_hook: string;
  pov_character: string;
}

export interface BlueprintVolume {
  volume_id?: string;
  name?: string;
  range?: [number, number];
  goal?: string;
  climax?: string;
  next_entry?: string;
  chapters?: BlueprintChapter[];
}

export interface BlueprintAct {
  name?: string;
  volume_id?: string;
  range?: [number, number];
  line?: string;
  theme?: string;
  opponents?: string;
  cost?: string;
  climax?: string;
  goal?: string;
  volumes?: BlueprintVolume[];
  chapters?: BlueprintChapter[];
}

export interface BlueprintForeshadowing {
  foreshadow_id?: string;
  seed?: string;
  scope?: string;
  setup_chapter?: number | null;
  setup_chapter_id?: string;
  echo_chapters?: number[];
  echo_chapter_ids?: string[];
  payoff?: string;
  payoff_chapter?: number | null;
  payoff_chapter_id?: string;
  owner?: string;
  owner_character_id?: string;
  status?: 'unset' | 'planned' | 'pending' | 'live' | 'active' | 'dormant' | 'resolved' | 'dropped';
}

export interface BlueprintProgress {
  written_chapters?: number;
  latest_chapter?: number;
  next_chapter?: number;
  current_act?: string;
  current_volume?: string;
  next_entry?: string;
  next_goals?: string[];
  forbidden?: string[];
}

export interface BlueprintBeatSegment {
  range?: string;
  start?: number;
  end?: number;
  emotion?: string;
  turn?: string;
  cost?: string;
}

export interface BlueprintBeat {
  volume?: string;
  segments?: BlueprintBeatSegment[];
}

export interface Blueprint {
  version?: number;
  length_type?: 'long' | 'medium' | 'short' | 'script';
  spec?: BlueprintSpec;
  premise?: string;
  full_story?: string;
  story_ref?: string;
  value_tracks?: Array<{name: string; goal?: string; signals?: string[]; setbacks?: string[]}>;
  mysteries?: string[];
  rules?: string[];
  acts?: BlueprintAct[];
  beats?: BlueprintBeat[];
  foreshadowing?: BlueprintForeshadowing[];
  characters_state?: {
    character_id?: string;
    name?: string;
    role?: string;
    role_type?: string;
    aliases?: string[];
    state?: string;
    status?: string;
  }[];
  aliases?: Record<string, string[]>;
  ability_state?: { ability?: string; limit?: string; cost?: string; status?: string }[];
  progress?: BlueprintProgress;
  discipline?: string[];
  drifts?: { rule?: string; actual?: string; chapter?: number; severity?: string }[];
}

export interface BlueprintResponse {
  blueprint: Blueprint;
  bible?: import('./stories').StoryBible | null;
  chapter_states?: ChapterState[];
  total_words: number;
  length_type: 'long' | 'medium' | 'short' | 'script';
}

export interface ChapterState {
  state?: 'empty' | 'draft' | 'written';
  number: number;
  title: string;
  words: number;
  version: number;
}

export function getBlueprint(storyId: number, desk = false): Promise<BlueprintResponse> {
  return request(`/api/stories/${storyId}/blueprint` + (desk ? '?desk=true' : ''));
}

/** 短篇 → 长篇：蓝图自动分卷（章节正文零改动） */
export function upgradeLength(storyId: number): Promise<{ ok: true; length_type: string }> {
  return request(`/api/stories/${storyId}/length-upgrade`, { method: 'POST' });
}

/** 长篇 → 短篇：卷章折叠回平铺（章节正文零改动） */
export function downgradeLength(storyId: number): Promise<{ ok: true; length_type: string }> {
  return request(`/api/stories/${storyId}/length-downgrade`, { method: 'POST' });
}

export function saveBlueprint(
  storyId: number,
  blueprint: Blueprint,
  baseVersion?: number,
  desk?: boolean,
): Promise<{ ok: true; version?: number }> {
  return request(`/api/stories/${storyId}/blueprint`, {
    method: 'PUT',
    // 不带 baseVersion = 无条件覆盖（规划页直接编辑就是「以我手里这份为准」）；
    // 回填草案那种「基于某版生成、过一会儿才应用」的场景必须带上，中间被改过就 409。
    body: { blueprint, base_version: baseVersion, desk },
  });
}

/** AI 三源合一生成蓝图（圣经+大纲+已写事实），一次 LLM 调用 */
export function generateBlueprint(storyId: number): Promise<{ blueprint: Blueprint }> {
  return request(`/api/stories/${storyId}/blueprint/generate`, {
    method: 'POST',
    timeoutMs: 300_000,
  });
}

/** 增量补全缺失章纲：只对无章级/空占位的卷生成章名+概要（不覆盖已有区块） */
export function completeChapters(storyId: number): Promise<{ blueprint: Blueprint }> {
  return request(`/api/stories/${storyId}/blueprint/complete-chapters`, {
    method: 'POST',
    timeoutMs: 300_000,
  });
}

/** 多份创作材料 → 完整蓝图 JSON（零正则，AI 解析） */
export function parseBlueprintMaterials(
  materials: Record<string, string>,
  lengthType?: string,
): Promise<{ blueprint: Blueprint; stats: Record<string, number> }> {
  return request(`/api/ai/parse-blueprint`, {
    method: 'POST',
    body: { materials, length_type: lengthType ?? 'long' },
    timeoutMs: 300_000,
  });
}

/** 确定性滚动（零 LLM）：写完章后刷新进度/当前卷/伏笔状态 */
export function rollBlueprint(storyId: number): Promise<{ ok: true; blueprint?: Blueprint; skipped?: boolean }> {
  return request(`/api/stories/${storyId}/blueprint/roll`, { method: 'POST' });
}

/** 写章前「本场戏」预览：写第N章将注入的锚点全文（零LLM，可解释注入） */
export function previewAnchors(storyId: number, chapter: number): Promise<{ chapter: number; summary: string; anchors: string }> {
  return request(`/api/stories/${storyId}/anchors-preview?chapter=${chapter}`);
}

/** 生成第N章「要讲什么故事」（LLM 2~4句，缓存进蓝图；force=重新生成覆盖缓存） */
export function generateChapterStory(storyId: number, chapter: number, force = false): Promise<{ chapter: number; story: string; version?: number }> {
  return request(`/api/stories/${storyId}/blueprint/chapter-story`, {
    method: 'POST',
    body: { chapter, force },
    timeoutMs: 120_000,
  });
}

/** 保存作者编辑的单章故事（蓝图 chapter.story，服务端截断 600 字） */
export function saveChapterStory(storyId: number, chapter: number, story: string, baseVersion?: number): Promise<{ ok: true; version: number }> {
  return request(`/api/stories/${storyId}/blueprint/chapter-story`, {
    method: 'PUT',
    body: { chapter, story, base_version: baseVersion },
  });
}

/** AI 生成或补全单章 8 字段结构化设计卡（默认只补空字段） */
export function generateChapterCard(
  storyId: number,
  chapter: number,
  fillMissingOnly = true,
): Promise<{ chapter: number; card: ChapterCard; version?: number; filled_fields: string[] }> {
  return request(`/api/stories/${storyId}/blueprint/chapter-card`, {
    method: 'POST',
    body: { chapter, fill_missing_only: fillMissingOnly },
    timeoutMs: 120_000,
  });
}

/** 保存作者编辑的单章 8 字段设计卡（带 base_version 乐观锁） */
export function saveChapterCard(
  storyId: number,
  chapter: number,
  card: Partial<ChapterCard>,
  baseVersion?: number,
): Promise<{ ok: true; version: number; card: ChapterCard }> {
  return request(`/api/stories/${storyId}/blueprint/chapter-card`, {
    method: 'PUT',
    body: { chapter, card, base_version: baseVersion },
  });
}

/** 卷末 AI 回填：生成草案 + 漂移检测（不落库，作者过目后 PUT 落库）。
 *  base_version 是草案基于的蓝图版本，应用时要原样回传（见 commitAbsorb）。 */
export function absorbBlueprint(
  storyId: number,
): Promise<{ ok: true; draft: Blueprint; drifts: Blueprint['drifts']; base_version?: number }> {
  return request(`/api/stories/${storyId}/blueprint/absorb`, {
    method: 'POST',
    timeoutMs: 300_000,
  });
}
