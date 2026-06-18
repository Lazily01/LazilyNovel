/**
 * 大纲相关 API。
 * - 获取/保存大纲
 * - 大纲偏离检测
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

export interface DeviationResult {
  score: number;
  status: 'on_track' | 'slight_deviation' | 'major_deviation';
  summary: string;
  affected_outline_points: string[];
  suggestion: string;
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

export function checkDeviation(storyId: number, chapterContent: string): Promise<DeviationResult> {
  return request(`/api/stories/${storyId}/outline/check`, {
    method: 'POST',
    body: { chapter_content: chapterContent },
  });
}

export function generateOutline(storyId: number, info: OutlineGenerateRequest): Promise<OutlineGenerateResponse> {
  return request(`/api/stories/${storyId}/outline/generate`, {
    method: 'POST',
    body: info,
  });
}
