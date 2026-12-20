/**
 * 市场扫榜 API。
 */
import { request } from './client';
import type { AsyncTask } from './graph';
import type { Story } from './stories';

// ─── 类型 ──────────────────────────────────────────────

export type MarketPlatform = 'qimao' | 'fanqie' | 'qidian';

export interface RankBook {
  rank: number;
  title: string;
  author: string;
  category: string;
  category1: string;
  words: string;
  heat: string;
  status: string;
  latest_chapter: string;
  book_id: string;
  intro: string;
  /** 当前榜单指标名，例如热度、在读、月票。平台未公开时为“—”。 */
  metric_label?: string;
  /** 七猫封面图 URL，旧缓存可能为空。 */
  cover?: string;
}

export interface RankCategory {
  id: string;
  name: string;
}

export interface RankResponse {
  label: string;
  date: string;
  books: RankBook[];
  categories?: RankCategory[];
  active_category?: string;
  /** 平台是否提供真正的全站榜；番茄必须先选分类。 */
  supports_all?: boolean;
}

export interface BookChapterText {
  n: number;
  title: string;
  text: string;
}

export interface BookDetail {
  /** 抓取来源；旧存档没有该字段时按七猫处理。 */
  platform?: MarketPlatform;
  title: string;
  author: string;
  book_id: string;
  intro: string;
  /** 详情页 readerCover（按 book_id 锁定），旧缓存可能为空。 */
  cover?: string;
  date: string;
  chapters: BookChapterText[];
}

export interface DissectItem {
  key: string;
  label: string;
  passed: boolean;
  conclusion: string;
  detail: string;
}

export interface Dissection {
  items: DissectItem[];
  skeleton: string;
  avoid: string;
}

export interface Candidate {
  genre: string;
  title: string;
  hook: string;
  hero: string;
  golden_finger: string;
  supporting: string;
  chapters: string[];
  /** 展示级防抄袭相似度（候选 vs 标杆，0~1）。embedding 不可用/失败时为空。 */
  similarity?: number | null;
}

export interface CandidatesResponse {
  candidates: Candidate[];
  reasoning: string;
}

// ─── 接口 ──────────────────────────────────────────────

export function fetchMarketRank(params: {
  platform: MarketPlatform;
  sex: string;
  type: string;
  time: string;
  top: number;
  category?: string;
  force?: boolean;
}): Promise<RankResponse> {
  return request('/api/market/rank', { query: params, timeoutMs: 150_000 });
}

export function fetchMarketBook(
  bookId: string,
  chapters = 3,
  platform: MarketPlatform = 'qimao',
): Promise<BookDetail> {
  return request(`/api/market/book/${bookId}`, {
    query: { chapters, platform },
    timeoutMs: 120_000,
  });
}

/** 提交标杆书拆解（后台任务）：立即返回 task_id，结果在任务 result.dissection。 */
export function submitMarketDissect(book: BookDetail): Promise<{ task_id: string; status: string }> {
  return request('/api/market/dissect', {
    method: 'POST',
    body: {
      title: book.title,
      author: book.author,
      intro: book.intro,
      chapters: book.chapters,
    },
  });
}

/** 提交新书候选生成（后台任务）：立即返回 task_id，结果在任务 result.candidates。 */
export function submitMarketCandidates(body: {
  book_title: string;
  book_author: string;
  book_intro?: string;
  dissection: Dissection;
  candidate_count?: number;
}): Promise<{ task_id: string; status: string }> {
  return request('/api/market/candidates', { method: 'POST', body });
}

/** 查询后台任务状态（拆解/候选共用）。signal 用于组件卸载时中止轮询。 */
export function getMarketTask(taskId: string, signal?: AbortSignal): Promise<AsyncTask> {
  return request(`/api/tasks/${taskId}`, { signal });
}

export function createStoryFromCandidate(payload: {
  title: string;
  genre: string;
  description: string;
  outline: string;
}): Promise<Story> {
  return request('/api/market/create-story', { method: 'POST', body: payload });
}
