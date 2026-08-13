/** 开写状态卡 / 角色快照 / 一致性检查 / 修稿 / 文风 / 剧本 / 分镜 / 分析结果。*/
import { request, streamSse } from './client';

// ─── 开写状态卡 ──────────────────────────────────────

export interface RecentChapter {
  chapter_number: number;
  title: string;
  word_count: number;
  summary: string;
}

export interface CurrentCharacter {
  name: string;
  summary: string;
}

export interface PendingForeshadowing {
  name: string;
  summary: string;
  uuid: string;
  appeared_chapter: number | null;
  age_chapters: number | null;
}

export interface WritingContext {
  chapter_id: number;
  chapter_title: string;
  recent_chapters: RecentChapter[];
  current_characters: CurrentCharacter[];
  pending_foreshadowing: PendingForeshadowing[];
}

export function getWritingContext(chapterId: number): Promise<WritingContext> {
  return request(`/api/chapters/${chapterId}/writing-context`);
}

export function summarizeRecentChapters(
  chapterId: number,
  chapterIds: number[],
): Promise<{ summaries: RecentChapter[] }> {
  return request(`/api/chapters/${chapterId}/writing-context/summarize`, {
    method: 'POST',
    body: { chapter_ids: chapterIds },
    timeoutMs: 120_000,
  });
}

// ─── 角色现状快照 ────────────────────────────────────

export interface CharacterSnapshot {
  name: string;
  last_chapter: number | null;
  last_appearance: string;
  relationships: { target_name: string; fact: string }[];
  key_events: string[];
  pending_foreshadowing: string[];
}

export function getCharacterSnapshot(storyId: number, name: string): Promise<CharacterSnapshot> {
  return request(`/api/stories/${storyId}/character-snapshot?name=${encodeURIComponent(name)}`);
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

// ─── 一致性检查 ────────────────────────────────────────

export interface ConsistencyFinding {
  sentence: string;
  issue: string;
  severity: 'high' | 'medium' | 'low';
  evidence?: string;
}

export interface ConsistencyResponse {
  findings: ConsistencyFinding[];
  chapter_id: number;
  chapter_title: string;
  has_world_state: boolean;
  can_check: boolean;
  skipped_reason?: string | null;
}

export function consistencyCheck(chapterId: number): Promise<ConsistencyResponse> {
  return request(`/api/chapters/${chapterId}/consistency-check`, { method: 'POST' });
}

// ─── 修稿建议 ────────────────────────────────────────

export interface RevisePayload {
  sentence: string;
  issue: string;
  context_before?: string;
  context_after?: string;
}

export interface ReviseResult {
  original: string;
  suggestion: string;
  explanation: string;
}

export function reviseSentence(chapterId: number, payload: RevisePayload): Promise<ReviseResult> {
  return request(`/api/chapters/${chapterId}/revise`, { method: 'POST', body: payload });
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

// ─── 短剧剧本转换 ──────────────────────────────────────

export function convertScript(
  storyId: number,
  payload: { chapter_ids: number[]; style?: string; max_episodes?: number },
  onDelta: (delta: string) => void,
  onDone: () => void,
  onError: (err: string) => void,
): AbortController {
  const ctrl = new AbortController();
  (async () => {
    try {
      for await (const ev of streamSse(`/api/stories/${storyId}/convert-script`, {
        body: payload,
        signal: ctrl.signal,
      })) {
        if (ev.event === 'delta') {
          onDelta(ev.data);
        } else if (ev.event === 'done') {
          onDone();
          return;
        } else if (ev.event === 'error') {
          let msg = ev.data;
          try { msg = JSON.parse(ev.data)?.error || ev.data; } catch { /* keep raw */ }
          onError(msg);
          return;
        }
      }
      onDone();
    } catch (e) {
      if (!ctrl.signal.aborted) onError(e instanceof Error ? e.message : String(e));
    }
  })();
  return ctrl;
}

// ─── 分镜脚本导出 ──────────────────────────────────────

export interface StoryboardShot {
  scene: number;
  shot: number;
  scene_description: string;
  camera: string;
  action: string;
  dialogue: string;
  speaker: string;
  emotion: string;
  duration_sec: number;
  image_prompt: string;
  video_prompt: string;
  sfx: string;
}

export interface StoryboardResult {
  shots: StoryboardShot[];
  markdown: string;
  total_duration_sec: number;
}

export function generateStoryboardScript(
  chapterId: number,
  payload: { style?: string; shots_per_scene?: number },
): Promise<StoryboardResult> {
  return request(`/api/chapters/${chapterId}/storyboard-script`, { method: 'POST', body: payload, timeoutMs: 120_000 });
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
