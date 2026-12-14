/** 文风样章 API：样章提取 → 存 style_constraint（含 recipe + 统计指纹）。 */
import { request } from './client';

export interface StyleFingerprint {
  char_count: number;
  avg_sentence_len: number;
  sentence_len_std: number;
  short_sentence_ratio: number;
  long_sentence_ratio: number;
  comma_density: number;
  exclam_density: number;
  question_density: number;
  para_len_avg: number;
  dialogue_ratio: number;
  han_ttr: number;
}

export interface StyleProfile {
  recipe: string;
  fingerprint: StyleFingerprint;
}

export interface StyleConstraint {
  tone?: string;
  style_profile?: StyleProfile;
  [key: string]: unknown;
}

export function extractStoryStyle(storyId: number, sampleText: string): Promise<{ ok: true; constraint: StyleConstraint }> {
  return request(`/api/stories/${storyId}/style-extract`, {
    method: 'POST',
    body: { sample_text: sampleText },
    timeoutMs: 120_000,
  });
}

export type StyleTunePresetKey =
  | 'more_colloquial'
  | 'faster_conflict'
  | 'more_subtext'
  | 'trim_wordiness'
  | 'confirm_good'
  | 'custom';

export interface ChapterBeatsPreview {
  ok: boolean;
  chapter_number: number;
  chapter_title: string;
  cast_boundary: string;
  conflict_turn: string;
  ending_hook: string;
  raw_beats: string;
}

export function getStoryStyle(storyId: number): Promise<{ constraint: StyleConstraint }> {
  return request(`/api/stories/${storyId}/style`);
}

export function tuneStoryStyle(
  storyId: number,
  payload: { preset_key: StyleTunePresetKey; note?: string },
): Promise<{ ok: boolean; constraint: StyleConstraint; added_rule: string }> {
  return request(`/api/stories/${storyId}/style-tune`, {
    method: 'POST',
    body: payload,
  });
}

export function previewChapterBeats(
  storyId: number,
  chapterNumber: number,
  guidance = '',
): Promise<ChapterBeatsPreview> {
  return request(`/api/ai/stories/${storyId}/chapters/${chapterNumber}/beats-preview`, {
    method: 'POST',
    body: { guidance },
    timeoutMs: 120_000,
  });
}
