/**
 * 章节分析 API：时间线 + 情节脑图。
 */
import { request } from './client';

export interface TimelineEvent {
  id: string;
  time_label: string;
  description: string;
  characters: string[];
  chapter_index: number;
}

export interface TimelineResponse {
  events: TimelineEvent[];
  time_span: string;
}

export interface MindmapNode {
  id: string;
  type: 'foreshadow' | 'conflict' | 'turning_point' | 'motivation';
  label: string;
  description: string;
  characters: string[];
  chapter_index: number;
  connections: string[];
}

export interface MindmapResponse {
  nodes: MindmapNode[];
  summary: string;
}

export interface AnalysisRequest {
  chapter_ids?: number[];
}

export function analyzeTimeline(storyId: number, body: AnalysisRequest = {}): Promise<TimelineResponse> {
  return request(`/api/stories/${storyId}/analysis/timeline`, {
    method: 'POST',
    body,
  });
}

export function analyzeMindmap(storyId: number, body: AnalysisRequest = {}): Promise<MindmapResponse> {
  return request(`/api/stories/${storyId}/analysis/mindmap`, {
    method: 'POST',
    body,
  });
}
