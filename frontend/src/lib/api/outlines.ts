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
