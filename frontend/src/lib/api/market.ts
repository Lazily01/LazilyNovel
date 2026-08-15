/**
 * 市场扫榜 + 章节体检 API。
 */
import { request } from './client';
import type { Story } from './stories';

// ─── 类型 ──────────────────────────────────────────────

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
}

export interface RankResponse {
  label: string;
  date: string;
  books: RankBook[];
}

export interface BookChapterText {
  n: number;
  title: string;
  text: string;
}

export interface BookDetail {
  title: string;
  author: string;
  book_id: string;
  intro: string;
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
}

export interface CandidatesResponse {
  candidates: Candidate[];
  reasoning: string;
}

export interface CheckupRule {
  label: string;
  value: number;
  limit: string;
  passed: boolean;
}

export interface CheckupResponse {
  passed: boolean;
  metrics: {
    word_count: number;
    hero_perception: number | null;
    repeated_units: string[];
    opening_800_has_body: boolean;
    template_hits: { text: string; snippet: string }[];
    posture_hits: { text: string; snippet: string }[];
    [key: string]: unknown;
  };
  rules: CheckupRule[];
  failures: string[];
}

// ─── 接口 ──────────────────────────────────────────────

export function fetchMarketRank(params: {
  sex: string;
  type: string;
  time: string;
  top: number;
  force?: boolean;
}): Promise<RankResponse> {
  return request('/api/market/rank', { query: params, timeoutMs: 150_000 });
}

export function fetchMarketBook(bookId: string, chapters = 3): Promise<BookDetail> {
  return request(`/api/market/book/${bookId}`, { query: { chapters }, timeoutMs: 120_000 });
}

export function dissectMarketBook(book: BookDetail): Promise<Dissection> {
  return request('/api/market/dissect', {
    method: 'POST',
    body: {
      title: book.title,
      author: book.author,
      intro: book.intro,
      chapters: book.chapters,
    },
    timeoutMs: 300_000,
  });
}

export function generateMarketCandidates(body: {
  book_title: string;
  book_author: string;
  dissection: Dissection;
  candidate_count?: number;
}): Promise<CandidatesResponse> {
  return request('/api/market/candidates', {
    method: 'POST',
    body,
    timeoutMs: 300_000,
  });
}

export function createStoryFromCandidate(payload: {
  title: string;
  genre: string;
  description: string;
  outline: string;
}): Promise<Story> {
  return request('/api/market/create-story', { method: 'POST', body: payload });
}

export function runChapterCheckup(payload: {
  html: string;
  target?: number | null;
  hero?: string;
}): Promise<CheckupResponse> {
  return request('/api/checkup', { method: 'POST', body: payload, timeoutMs: 60_000 });
}
