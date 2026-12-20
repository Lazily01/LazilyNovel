/** v2 写章流程 API：写前短细纲 / 单次流式直出 / 举证式审稿 / 单段 Diff 候选。 */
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
}

export interface EvidenceReviewResponse {
  chapter: number;
  summary: string;
  findings: EvidenceFinding[];
  dropped_unverified: number;
  hygiene: HygieneWarning[];
}

export interface EvidenceRefineResponse {
  paragraph_index: number;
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
}

export const SHORT_OUTLINE_TAGS: ShortOutlineTag[] = [
  '原目标',
  '前文完成',
  '时点约束',
  '行动转折',
  '结尾状态',
  '避让提示',
];

export function generateShortOutline(
  storyId: number,
  chapterNumber: number,
  guidance = '',
): Promise<ShortOutlineResponse> {
  return request(`/api/stories/${storyId}/chapters/${chapterNumber}/short-outline`, {
    method: 'POST',
    body: { guidance },
    timeoutMs: 120_000,
  });
}

export async function streamV2Draft(
  storyId: number,
  chapterNumber: number,
  opts: {
    shortOutline?: ShortOutlineItem[];
    guidance?: string;
    targetWords?: number;
    signal?: AbortSignal;
    onMeta?: (meta: { chapter: number; title: string; target_words: number }) => void;
    onDelta?: (text: string) => void;
    onDone?: (done: { chapter: number; text: string; hygiene: HygieneWarning[] }) => void;
  },
): Promise<{ text: string; hygiene: HygieneWarning[] }> {
  let finalText = '';
  let hygiene: HygieneWarning[] = [];
  for await (const ev of streamSse(`/api/stories/${storyId}/chapters/${chapterNumber}/v2-draft`, {
    method: 'POST',
    body: {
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
        finalText += text;
        opts.onDelta?.(text);
      }
    } else if (ev.event === 'done') {
      finalText = String(parsed.text ?? finalText);
      hygiene = Array.isArray(parsed.hygiene) ? parsed.hygiene : [];
      opts.onDone?.({ chapter: chapterNumber, text: finalText, hygiene });
    } else if (ev.event === 'error') {
      throw new Error(String(parsed.error || '直出正文失败'));
    }
  }
  return { text: finalText, hygiene };
}

export function reviewChapterEvidence(
  storyId: number,
  chapterNumber: number,
  content?: string,
): Promise<EvidenceReviewResponse> {
  return request(`/api/stories/${storyId}/chapters/${chapterNumber}/evidence-review`, {
    method: 'POST',
    body: content !== undefined ? { content } : {},
    timeoutMs: 150_000,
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
    timeoutMs: 120_000,
  });
}
