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
