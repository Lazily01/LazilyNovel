/** 开写状态卡 / 角色快照 / 文风 / 剧本 / 分镜 / 分析结果。*/
import { request } from './client';

// ─── 开写状态卡 ──────────────────────────────────────

export interface RecentChapter {
  chapter_number: number;
  title: string;
  word_count: number;
  summary: string;
}

export interface CharacterObservation {
  label: string;
  evidence: string;
  basis: 'explicit' | 'behavior' | 'author';
  target?: string | null;
  author_note?: string;
}

export interface CurrentCharacter {
  name: string;
  summary: string;
  role_tag?: string;
  display_summary?: string;
  profile_tags?: string[];
  emotions?: CharacterObservation[];
  attitudes?: CharacterObservation[];
  observations_known?: boolean;
  observations_review_needed?: boolean;
  is_local_unresolved?: boolean;
  display_name?: string;
  local_evidence?: string;
  local_aliases?: string[];
  author_settings?: string[];
  state_source?: string;
  author_observation_corrected?: boolean;
  author_observation_notes?: string[];
}

export interface PendingForeshadowing {
  name: string;
  summary: string;
  uuid: string;
  appeared_chapter: number | null;
  age_chapters: number | null;
}

export interface ChapterScene {
  time: string;
  location: string;
  environment: string;
  time_evidence: string;
  location_evidence: string;
  environment_evidence: string;
}

export interface WritingContext {
  chapter_id: number;
  chapter_title: string;
  recent_chapters: RecentChapter[];
  current_characters: CurrentCharacter[];
  current_characters_known?: boolean;
  presence_review_needed?: boolean;
  pending_foreshadowing: PendingForeshadowing[];
  chapter_setting?: { time: string; location: string; environment: string; source: string; scenes?: ChapterScene[] };
  source_digest?: string;
  memory_status?: 'missing' | 'legacy' | 'current' | 'light' | 'source_changed' | 'review_pending' | 'unreadable';
  semantic_review_counts?: Record<string, number>;
}

export function getWritingContext(chapterId: number): Promise<WritingContext> {
  return request(`/api/chapters/${chapterId}/writing-context`);
}

// ─── 角色现状快照 ────────────────────────────────────

export interface CharacterSnapshot {
  name: string;
  last_chapter: number | null;
  last_appearance: string;
  relationships: { target_name: string; fact: string }[];
  key_events: string[];
  pending_foreshadowing: string[];
  author_settings?: string[];
  author_current_state?: string;
  chapter_observations?: { emotions?: CharacterObservation[]; attitudes?: CharacterObservation[] };
  chapter_end?: number | null;
}

export function getCharacterSnapshot(storyId: number, name: string, chapter?: number | null): Promise<CharacterSnapshot> {
  return request(`/api/stories/${storyId}/character-snapshot?name=${encodeURIComponent(name)}${chapter ? `&chapter=${chapter}` : ''}`);
}

// ─── 角色出场（批量） ────────────────────────────────

export interface CharacterPresence {
  name: string;
  last_chapter: number | null;
}

export function getCharacterPresence(
  storyId: number,
): Promise<{ characters: CharacterPresence[]; current_chapter: number | null }> {
  return request(`/api/stories/${storyId}/character-presence`);
}

// ─── 文风约束 ────────────────────────────────────────

export interface StyleConstraint {
  tone?: string;
  pacing?: string;
  pov?: string;
  dialogue_style?: string;
  description_density?: string;
  sentence_rhythm?: string;
  taboos?: string[];
  [key: string]: unknown;
}

export function getStyleConstraint(storyId: number): Promise<{ constraint: StyleConstraint | null }> {
  return request(`/api/stories/${storyId}/style-constraint`);
}

export function setStyleConstraint(
  storyId: number,
  payload: { text?: string; constraint?: StyleConstraint },
): Promise<{ ok: boolean; constraint?: StyleConstraint; error?: string }> {
  return request(`/api/stories/${storyId}/style-constraint`, { method: 'PUT', body: payload, timeoutMs: 60_000 });
}

export function deleteStyleConstraint(storyId: number): Promise<{ ok: boolean }> {
  return request(`/api/stories/${storyId}/style-constraint`, { method: 'DELETE' });
}

/** 纯文风提取，不写库（H13：避免借作品做载体污染其 style_constraint）。 */
export function extractStyle(text: string): Promise<{ ok: boolean; constraint?: StyleConstraint; error?: string }> {
  return request(`/api/stories/extract-style`, { method: 'POST', body: { text }, timeoutMs: 60_000 });
}

export interface StyleProbeCandidate {
  style_pack_id: string;
  style_name: string;
  /** 是否为作品当前声线（贴样章/自定义配方时用占位 id，不可被“采用”覆盖） */
  is_current?: boolean;
  text: string;
  chars: number;
  error?: string;
}

/** 一键采用指定文风声线（重建 style_constraint 快照，旧贴样章归档，下一章生效）。 */
export function applyStylePack(
  storyId: number,
  stylePackId: string,
): Promise<{ ok: boolean; constraint: StyleConstraint }> {
  return request(`/api/stories/${storyId}/style-pack`, {
    method: 'POST',
    body: { style_pack_id: stylePackId },
  });
}

/** 300 字试笔：同一作品/章纲用指定声线并行生成开头，不落库；先验声线再写全章。 */
export function probeStyles(
  storyId: number,
  payload: { style_pack_ids?: string[]; words?: number } = {},
): Promise<{ ok: boolean; candidates: StyleProbeCandidate[]; error?: string }> {
  return request(`/api/stories/${storyId}/style-probe`, { method: 'POST', body: payload, timeoutMs: 120_000 });
}

// ─── 分析结果持久化 ────────────────────────────────────

export type AnalysisType = 'consistency' | 'foreshadowing' | 'outline' | 'timeline' | 'mindmap' | 'graph';

export interface AnalysisResult {
  id: number;
  analysis_type: AnalysisType;
  chapter_id: number | null;
  chapter_title: string;
  summary: string;
  findings_count: number;
  created_at: string;
}

export interface AnalysisResultDetail extends AnalysisResult {
  payload: unknown;
}

export function listAnalysisResults(
  storyId: number,
  limit = 20,
): Promise<{ results: AnalysisResult[] }> {
  return request(`/api/stories/${storyId}/analysis-results?limit=${limit}`);
}

export function getAnalysisResult(
  storyId: number,
  resultId: number,
): Promise<AnalysisResultDetail> {
  return request(`/api/stories/${storyId}/analysis-results/${resultId}`);
}

export function saveAnalysisResult(
  storyId: number,
  payload: {
    analysis_type: AnalysisType;
    chapter_id?: number | null;
    summary?: string;
    payload?: unknown;
    findings_count?: number;
  },
): Promise<AnalysisResult> {
  return request(`/api/stories/${storyId}/analysis-results`, { method: 'POST', body: payload });
}
