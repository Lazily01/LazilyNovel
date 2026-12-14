/**
 * 大纲相关 API。
 * - 获取/保存大纲
 * - 大纲自动生成
 */
import { request } from './client';

export interface OutlineNode {
  id: string;
  text: string;
  order: number;
  parentId: string | null;
}

export interface OutlineResponse {
  story_id: number;
  nodes: OutlineNode[];
}

export interface OutlineGenerateRequest {
  title: string;
  description: string;
  genre: string;
  era: string;
}

export interface OutlineGenerateResponse {
  nodes: OutlineNode[];
}

export function getOutline(storyId: number): Promise<OutlineResponse> {
  return request(`/api/stories/${storyId}/outline`);
}

export function saveOutline(storyId: number, nodes: OutlineNode[]): Promise<OutlineResponse> {
  return request(`/api/stories/${storyId}/outline`, {
    method: 'PUT',
    body: { nodes },
  });
}

export function generateOutline(storyId: number, info: OutlineGenerateRequest): Promise<OutlineGenerateResponse> {
  return request(`/api/stories/${storyId}/outline/generate`, {
    method: 'POST',
    body: info,
  });
}

// ─── 任意格式大纲解析（LLM 结构化，无正则） ──

export interface ParsedOutlineVolume {
  volume: string;
  chapters: { name: string; summary: string }[];
}

export interface ParsedOutlineResult {
  volumes: ParsedOutlineVolume[];
  volume_count: number;
  chapter_count: number;
}

/** 把任意格式的大纲文本解析成卷章结构（导入落库用 JSON 序列化传 outline 字段） */
export function parseOutlineText(rawText: string): Promise<ParsedOutlineResult> {
  return request('/api/ai/parse-outline', {
    method: 'POST',
    body: { raw_text: rawText },
    timeoutMs: 180_000,
  });
}

// ─── 设定材料 → 故事圣经（LLM 结构化） ──

export interface ParsedBibleResult {
  bible: Record<string, unknown>;
  protagonist: boolean;
  world_rules_count: number;
  cast_count: number;
  foreshadowing_count: number;
}

/** 把任意格式的设定材料（宪章/角色/伏笔）整理成故事圣经 */
export function parseBibleText(rawText: string): Promise<ParsedBibleResult> {
  return request('/api/ai/parse-bible', {
    method: 'POST',
    body: { raw_text: rawText },
    timeoutMs: 180_000,
  });
}

/** AI 按作者意见修订大纲（不落库，返回新节点） */
export function reviseOutline(storyId: number, instruction: string): Promise<OutlineGenerateResponse> {
  return request(`/api/stories/${storyId}/outline/revise`, {
    method: 'POST',
    body: { instruction },
    timeoutMs: 180_000,
  });
}

export interface OutlineCheckIssue {
  outline_node: string;
  chapter_number: number | null;
  issue: string;
}

export interface OutlineCheckResponse {
  summary: string;
  issues: OutlineCheckIssue[];
}

/** 比对大纲计划与已写章节，报告偏差 */
export function checkOutline(storyId: number): Promise<OutlineCheckResponse> {
  return request(`/api/stories/${storyId}/outline/check`, {
    method: 'POST',
    body: {},
    timeoutMs: 180_000,
  });
}

// ─── 写满前 3~5 章后的「读后访谈 -> 定/改大纲」 ──

export interface PostInterviewStatus {
  story_id: number;
  written_count: number;
  written_chars: number;
  has_outline: boolean;
  outline_count: number;
  has_blueprint: boolean;
  post_interview_done: boolean;
  dismissed_threshold: number;
  recommended_threshold: number;
  mode: 'generate' | 'revise';
}

export interface PostInterviewOption {
  text: string;
  hint: string;
}

export interface PostInterviewQuestion {
  field: string;
  focus_label: string;
  why_ask?: string;
  ask: string;
  options: PostInterviewOption[];
}

export interface PostInterviewAnalysis {
  written_count: number;
  written_chars: number;
  latest_chapter_number: number;
  mode: 'generate' | 'revise';
  world_tone: string;
  protagonist_fact: string;
  cast_facts: string[];
  hooks_and_clues: string[];
  solid_pillars?: string[];
  weakest_pillar?: string;
  pillars_ready?: boolean;
  chapter_summaries: { chapter_number: number; title: string; summary: string }[];
  drift_notes: string[];
  existing_outline_lines?: string[];
}

export interface PostInterviewPrepareResult {
  analysis: PostInterviewAnalysis;
  opening_note: string;
  question: PostInterviewQuestion;
  step_index: number;
  total_planned_steps: number;
}

export interface PostInterviewTurnResult {
  ack: string;
  ready_for_draft: boolean;
  question: PostInterviewQuestion | null;
  step_index: number;
}

export interface PostInterviewDraftChapter {
  chapter_number: number;
  title: string;
  summary: string;
  status: 'written' | 'new' | 'revised' | 'kept';
  reason: string;
}

export interface PostInterviewDraft {
  volume_title: string;
  full_story_note: string;
  chapters: PostInterviewDraftChapter[];
  cast_updates: { name: string; role: string; state: string }[];
  new_foreshadowing: {
    seed: string;
    setup_chapter: number | null;
    payoff: string;
    payoff_chapter: number | null;
    owner: string;
  }[];
}

export function getPostInterviewStatus(storyId: number): Promise<PostInterviewStatus> {
  return request(`/api/stories/${storyId}/outline/post-interview/status`);
}

export function savePostInterviewPreference(
  storyId: number,
  body: { threshold?: number; dismissed_threshold?: number },
): Promise<{ threshold: number; dismissed_threshold: number; completed: boolean }> {
  return request(`/api/stories/${storyId}/outline/post-interview/preference`, {
    method: 'POST',
    body,
  });
}

export function preparePostInterview(storyId: number): Promise<PostInterviewPrepareResult> {
  return request(`/api/stories/${storyId}/outline/post-interview/prepare`, {
    method: 'POST',
    body: {},
    timeoutMs: 120_000,
  });
}

export function turnPostInterview(
  storyId: number,
  payload: { analysis: PostInterviewAnalysis; qa_history: { question?: string; answer: string }[]; answer: string },
): Promise<PostInterviewTurnResult> {
  return request(`/api/stories/${storyId}/outline/post-interview/turn`, {
    method: 'POST',
    body: payload,
    timeoutMs: 90_000,
  });
}

export function draftPostInterview(
  storyId: number,
  payload: {
    analysis: PostInterviewAnalysis;
    qa_history: { question?: string; answer: string }[];
    revision_note?: string;
    direct_plan?: string;
    current_draft?: PostInterviewDraft | null;
  },
): Promise<PostInterviewDraft> {
  return request(`/api/stories/${storyId}/outline/post-interview/draft`, {
    method: 'POST',
    body: payload,
    timeoutMs: 150_000,
  });
}

export function commitPostInterview(
  storyId: number,
  payload: {
    volume_title: string;
    chapters: PostInterviewDraftChapter[];
    full_story_note: string;
    protagonist_fact: string;
    world_tone: string;
    cast_updates: { name: string; role: string; state: string }[];
    new_foreshadowing: PostInterviewDraft['new_foreshadowing'];
    written_count: number;
    mode: 'generate' | 'revise';
  },
): Promise<OutlineResponse> {
  return request(`/api/stories/${storyId}/outline/post-interview/commit`, {
    method: 'POST',
    body: payload,
    timeoutMs: 60_000,
  });
}
