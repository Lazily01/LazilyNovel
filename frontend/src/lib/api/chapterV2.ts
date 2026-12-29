/** v2 写章流程 API：短细纲 / 走向推演 / 单次流式直出 / 举证式审稿 / 版本化豁免 / 邻段与字数 Diff。 */
import { request, streamSse } from './client';

export type ShortOutlineTag =
  | '原目标'
  | '前文完成'
  | '时点约束'
  | '行动转折'
  | '结尾状态'
  | '避让提示';

export interface ShortOutlineItem {
  id: string;
  tag: ShortOutlineTag;
  text: string;
}

export interface HygieneWarning {
  code: string;
  message: string;
}

export interface EvidenceFinding {
  id: string;
  category: 'continuity' | 'character' | 'blueprint' | 'recap' | 'logic' | 'pass';
  severity: 'error' | 'warning' | 'pass';
  title: string;
  quote: string;
  description: string;
  suggestion: string;
  verified: boolean;
  start: number;
  end: number;
  exemption_key?: string;
  exempted?: boolean;
  exempted_stale?: boolean;
  exempted_prev_version?: string;
  exemption_reason?: string;
}

export interface EvidenceReviewResponse {
  chapter: number;
  summary: string;
  findings: EvidenceFinding[];
  dropped_unverified: number;
  hygiene: HygieneWarning[];
  rule_version?: string;
  prose_sha256?: string;
  reviewer_model?: string;
  reviewer_name?: string;
  writer_model?: string;
  same_as_writer?: boolean | null;
}

export interface EvidenceRefineResponse {
  paragraph_index: number;
  span_paragraphs?: number;
  include_prev?: boolean;
  include_next?: boolean;
  start_offset: number;
  end_offset: number;
  quote: string;
  before: string;
  after: string;
}

export interface ShortOutlineResponse {
  chapter: number;
  title: string;
  items: ShortOutlineItem[];
  has_card: boolean;
  upcoming_preview: string;
  prev_chapter_sha256?: string;
}

export interface BranchCard {
  id: string;
  label: string;
  summary: string;
  twist: string;
  ending_hook: string;
  risk: string;
  bullets: ShortOutlineItem[];
}

export interface BranchesResponse {
  chapter: number;
  prev_chapter_sha256: string;
  branches: BranchCard[];
}

export interface LengthAdjustResponse {
  direction: 'expand' | 'trim';
  current_words: number;
  target_words: number;
  before: string;
  after: string;
  note: string;
}

export interface ExemptionEntry {
  key: string;
  category: string;
  title: string;
  quote: string;
  reason?: string;
  rule_version?: string;
}

export type ReadingReport = {
  start: number;
  end: number;
  sections: { title: string; lines: string[] }[];
};

export interface V2StateResponse {
  reading_report?: ReadingReport | null;
  chapter: number;
  chapter_id?: number | null;
  source_digest?: string;
  canon_names?: string[];
  short_outline: ShortOutlineItem[];
  plan_signature?: string;
  stale_items?: ShortOutlineItem[];
  stale_guidance?: string;
  guidance: string;
  upcoming_preview: string;
  review: EvidenceReviewResponse | null;
  exemptions: ExemptionEntry[];
}

export const SHORT_OUTLINE_TAGS: ShortOutlineTag[] = [
  '原目标',
  '前文完成',
  '时点约束',
  '行动转折',
  '结尾状态',
  '避让提示',
];

export function getV2ChapterState(
  storyId: number,
  chapterNumber: number,
): Promise<V2StateResponse> {
  return request<V2StateResponse>(`/api/stories/${storyId}/chapters/${chapterNumber}/v2-state`);
}

export function saveShortOutline(
  storyId: number,
  chapterNumber: number,
  payload: { plan_signature?: string; items: ShortOutlineItem[]; guidance?: string; upcoming_preview?: string },
): Promise<{ ok: boolean; chapter: number; items: ShortOutlineItem[]; guidance: string; upcoming_preview: string }> {
  return request(`/api/stories/${storyId}/chapters/${chapterNumber}/short-outline`, {
    method: 'PUT',
    body: payload,
  });
}

export function generateShortOutline(
  storyId: number,
  chapterNumber: number,
  guidance = '',
): Promise<ShortOutlineResponse> {
  return request(`/api/stories/${storyId}/chapters/${chapterNumber}/short-outline`, {
    method: 'POST',
    body: { guidance },
    timeoutMs: 180_000,
  });
}

export function generateStoryBranches(
  storyId: number,
  chapterNumber: number,
  payload: { guidance?: string; avoid_labels?: string[] } = {},
): Promise<BranchesResponse> {
  return request<BranchesResponse>(`/api/stories/${storyId}/chapters/${chapterNumber}/branches`, {
    method: 'POST',
    body: {
      guidance: payload.guidance ?? '',
      avoid_labels: payload.avoid_labels ?? [],
    },
    timeoutMs: 180_000,
  });
}

export async function streamV2Draft(
  storyId: number,
  chapterNumber: number,
  opts: {
    shortOutline?: ShortOutlineItem[];
    planSignature?: string;
    guidance?: string;
    targetWords?: number;
    signal?: AbortSignal;
    onMeta?: (meta: { chapter: number; title: string; target_words: number }) => void;
    onDelta?: (text: string) => void;
    onDone?: (done: { chapter: number; text: string; hygiene: HygieneWarning[] }) => void;
  },
): Promise<{ text: string; hygiene: HygieneWarning[] }> {
  for await (const ev of streamSse(`/api/stories/${storyId}/chapters/${chapterNumber}/v2-draft`, {
    method: 'POST',
    body: {
      plan_signature: opts.planSignature,
      short_outline: opts.shortOutline ?? [],
      guidance: opts.guidance ?? '',
      target_words: opts.targetWords,
    },
    signal: opts.signal,
    timeoutMs: 300_000,
  })) {
    const parsed = ev.data ? JSON.parse(ev.data) : {};
    if (ev.event === 'meta') {
      opts.onMeta?.(parsed);
    } else if (ev.event === 'delta') {
      const text = String(parsed.text ?? '');
      if (text) {
        opts.onDelta?.(text);
      }
    } else if (ev.event === 'done') {
      if (opts.signal?.aborted || (parsed.chapter != null && parsed.chapter !== chapterNumber)
          || typeof parsed.text !== 'string' || !parsed.text.trim()) {
        throw new Error('未收到完整的本章正文，已保留原稿');
      }
      const finalText = parsed.text;
      const hygiene = Array.isArray(parsed.hygiene) ? parsed.hygiene : [];
      opts.onDone?.({ chapter: chapterNumber, text: finalText, hygiene });
      return { text: finalText, hygiene };
    } else if (ev.event === 'error') {
      throw new Error(String(parsed.error || '直出正文失败'));
    }
  }
  throw new Error('生成流提前结束，未保存不完整的正文');
}

export function reviewChapterEvidence(
  storyId: number,
  chapterNumber: number,
  content?: string,
  reviewerEndpointId?: number | null,
): Promise<EvidenceReviewResponse> {
  const body: Record<string, unknown> = {};
  if (content !== undefined) body.content = content;
  if (reviewerEndpointId != null) body.reviewer_endpoint_id = reviewerEndpointId;
  return request(`/api/stories/${storyId}/chapters/${chapterNumber}/evidence-review`, {
    method: 'POST',
    body,
    timeoutMs: 240_000,
  });
}

export function refineParagraphForFinding(
  storyId: number,
  chapterNumber: number,
  payload: { content: string; quote: string; description: string; suggestion?: string },
): Promise<EvidenceRefineResponse> {
  return request(`/api/stories/${storyId}/chapters/${chapterNumber}/evidence-refine`, {
    method: 'POST',
    body: payload,
    timeoutMs: 180_000,
  });
}

export function adjustChapterLength(
  storyId: number,
  chapterNumber: number,
  payload: { content: string; target_words?: number; direction?: 'expand' | 'trim' },
): Promise<LengthAdjustResponse> {
  return request<LengthAdjustResponse>(`/api/stories/${storyId}/chapters/${chapterNumber}/adjust-length`, {
    method: 'POST',
    body: payload,
    timeoutMs: 180_000,
  });
}

export function addChapterExemption(
  storyId: number,
  chapterNumber: number,
  payload: { category: string; quote: string; title: string; reason?: string },
): Promise<{ ok: boolean; key: string; items: ExemptionEntry[] }> {
  return request(`/api/stories/${storyId}/chapters/${chapterNumber}/exemptions`, {
    method: 'POST',
    body: payload,
  });
}

export function removeChapterExemption(
  storyId: number,
  chapterNumber: number,
  exemptionKey: string,
): Promise<{ ok: boolean; items: ExemptionEntry[] }> {
  return request(`/api/stories/${storyId}/chapters/${chapterNumber}/exemptions/${encodeURIComponent(exemptionKey)}`, {
    method: 'DELETE',
  });
}

export interface ProseLintFinding {
  id: string;
  category: 'repeat_simile' | 'simile_density' | 'neg_parallel' | 'tic_repeat' | 'closing_echo' | 'avoid_term';
  severity: 'warning' | 'info';
  title: string;
  quote: string;
  reason: string;
  count: number;
}

export interface VoiceDriftInfo {
  source: 'sample_baseline' | 'voice_family' | 'none';
  distance: number | null;
  label: string;
  deltas: Record<string, {
    label: string;
    value: number;
    baseline?: number;
    delta?: number;
    range?: [number, number];
    status?: 'ok' | 'low' | 'high';
  }>;
}

export interface ProseLintResponse {
  chapter: number;
  findings: ProseLintFinding[];
  summary: string;
  simile_count: number;
  neg_parallel_count: number;
  ai_voice_score?: number;
  current?: {
    char_count: number;
    avg_sentence_len: number;
    para_len_avg: number;
    dialogue_ratio: number;
    simile_per_1000: number;
    simile_count: number;
  };
  drift?: VoiceDriftInfo;
  avoid_term_hits?: { term: string; count: number }[];
}

export interface ProsePolishDiffResponse {
  paragraph_index: number;
  span_paragraphs: number;
  quote: string;
  before: string;
  after: string;
  note: string;
}

export interface CharacterVoiceItem {
  name: string;
  role?: string;
  speech_habit: string;
  voice_sample: string;
}

export function lintProseHygiene(
  storyId: number,
  chapterNumber: number,
  content?: string,
): Promise<ProseLintResponse> {
  return request<ProseLintResponse>(`/api/stories/${storyId}/chapters/${chapterNumber}/prose-lint`, {
    method: 'POST',
    body: content !== undefined ? { content } : {},
  });
}

export function polishParagraphForSlop(
  storyId: number,
  chapterNumber: number,
  payload: { content: string; quote: string; reason: string },
): Promise<ProsePolishDiffResponse> {
  return request<ProsePolishDiffResponse>(`/api/stories/${storyId}/chapters/${chapterNumber}/prose-polish-diff`, {
    method: 'POST',
    body: payload,
    timeoutMs: 90_000,
  });
}

export function getCharacterVoices(
  storyId: number,
): Promise<{ story_id: number; voices: CharacterVoiceItem[] }> {
  return request(`/api/stories/${storyId}/character-voices`);
}

export function saveCharacterVoices(
  storyId: number,
  voices: { name: string; speech_habit: string; voice_sample: string }[],
): Promise<{ ok: boolean; version: number }> {
  return request(`/api/stories/${storyId}/character-voices`, {
    method: 'PUT',
    body: { voices },
  });
}
