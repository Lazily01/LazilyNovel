/** 知识图谱 API：构建/检索/实体/关系/伏笔/任务。*/
import { request } from './client';
import type { GraphCharacter } from './types';

export type { GraphCharacter } from './types';

export interface GraphBuildResult {
  story_id: number;
  chapters_ingested: number;
  total_entities: number;
  total_edges: number;
}

export interface GraphBuildTaskStarted {
  task_id?: string | null;
  status?: string;
  message?: string;
}

export interface GraphStatus {
  built: boolean;
  character_count: number;
  foreshadowing_count: number;
  total_entities: number;
  edge_count: number;
  synced_chapter_numbers: number[];
}

export interface GraphRelationship {
  source: string;
  target: string;
  relation_type: string;
  fact: string;
  description?: string;
  source_type?: string;
  target_type?: string;
  mode?: 'direct' | 'cooccurrence';
  chapter_count?: number;
  chapters?: number[];
  is_valid?: boolean;
}

export interface EntityDetail {
  entity: GraphCharacter | null;
  relationships: {
    target_name: string;
    target_type?: string;
    relation_type?: string;
    fact: string;
    description?: string;
    mode?: 'direct' | 'cooccurrence';
  }[];
  events: { name: string; summary: string; chapter: string }[];
  total_relationships: number;
  total_events: number;
}

export interface InsightForgeResult {
  query: string;
  sub_queries: string[];
  all_facts: string[];
  all_entities: GraphCharacter[];
  total_facts: number;
  total_entities: number;
  total_relationships: number;
  text: string;
}

export interface ForeshadowingTransition {
  id: number;
  foreshadowing_uuid: string;
  summary: string;
  old_status: string;
  new_status: string;
  triggered_by: string;
  chapter_number: number | null;
  transition_reason: string;
  created_at: string;
}

export interface AsyncTask {
  task_id: string;
  task_type: string;
  status: 'pending' | 'processing' | 'completed' | 'failed';
  progress: number;
  message: string;
  result?: Record<string, unknown>;
  error?: string;
  progress_detail?: Record<string, unknown>;
}

// ─── 构建 ──────────────────────────────────────────

export function buildStoryGraph(storyId: number, parallelBatch?: number): Promise<GraphBuildTaskStarted> {
  const query = parallelBatch ? `?parallel_batch=${parallelBatch}` : '';
  return request(`/api/stories/${storyId}/build-graph${query}`, { method: 'POST' });
}

export function buildChapterGraph(storyId: number, chapterId: number, parallelBatch?: number): Promise<GraphBuildTaskStarted> {
  const query = parallelBatch ? `?parallel_batch=${parallelBatch}` : '';
  return request(`/api/stories/${storyId}/chapters/${chapterId}/build-graph${query}`, { method: 'POST' });
}

export function buildVolumeGraph(storyId: number, volumeId: number, parallelBatch?: number): Promise<GraphBuildTaskStarted> {
  const query = parallelBatch ? `?parallel_batch=${parallelBatch}` : '';
  return request(`/api/stories/${storyId}/volumes/${volumeId}/build-graph${query}`, { method: 'POST' });
}

export function getActiveBuildTask(
  storyId: number,
): Promise<{ task_id?: string | null; progress?: number; message?: string; status?: string }> {
  return request(`/api/stories/${storyId}/build-graph-active`);
}

export function cancelGraphBuild(storyId: number): Promise<{ ok: boolean }> {
  return request(`/api/stories/${storyId}/cancel-graph-build`, { method: 'POST' });
}

export function resetGraph(storyId: number): Promise<{ ok: boolean; message: string }> {
  return request(`/api/stories/${storyId}/reset-graph`, { method: 'POST' });
}

// ─── 状态 / 洞察 / 路径 ─────────────────────────────

export function getGraphStatus(storyId: number): Promise<GraphStatus> {
  return request(`/api/stories/${storyId}/graph-status`);
}

export function getGraphInsight(
  storyId: number,
): Promise<{ degrees: Record<string, number>; top: { name: string; degree: number }[] }> {
  return request(`/api/stories/${storyId}/graph-insight`);
}

export function getGraphPath(
  storyId: number,
  source: string,
  target: string,
): Promise<{ found: boolean; path: string[]; edges: { type: string; fact: string }[] }> {
  const query = new URLSearchParams({ source, target });
  return request(`/api/stories/${storyId}/graph-path?${query.toString()}`);
}

// ─── 实体 / 关系 ────────────────────────────────────

export function listGraphCharacters(storyId: number): Promise<{ characters: GraphCharacter[] }> {
  return request(`/api/stories/${storyId}/graph-characters`);
}

export function listGraphEntities(storyId: number): Promise<Record<string, GraphCharacter[]>> {
  return request(`/api/stories/${storyId}/entities`);
}

export function listGraphRelationships(
  storyId: number,
): Promise<{ relationships: GraphRelationship[]; total: number; source?: 'direct' | 'cooccurrence' | 'unavailable' }> {
  return request(`/api/stories/${storyId}/graph-relationships`);
}

export function deleteGraphRelationship(
  storyId: number,
  params: { source: string; target: string; relation_type?: string; fact?: string },
): Promise<{ deleted: number; ok: boolean }> {
  const query = new URLSearchParams();
  query.set('source', params.source);
  query.set('target', params.target);
  if (params.relation_type) query.set('relation_type', params.relation_type);
  if (params.fact) query.set('fact', params.fact);
  return request(`/api/stories/${storyId}/graph-relationship?${query.toString()}`, { method: 'DELETE' });
}

export function getEntityDetail(storyId: number, entityName: string): Promise<EntityDetail> {
  return request(`/api/stories/${storyId}/entity/${encodeURIComponent(entityName)}`);
}

export function searchStoryGraph(storyId: number, query: string): Promise<unknown> {
  return request(`/api/stories/${storyId}/graph-search`, { method: 'POST', body: JSON.stringify({ query }) });
}

// ─── 伏笔 ──────────────────────────────────────────

export function listForeshadowing(storyId: number): Promise<{ foreshadowing: GraphCharacter[] }> {
  return request(`/api/stories/${storyId}/foreshadowing`);
}

export function listForeshadowingTransitions(storyId: number): Promise<{ transitions: ForeshadowingTransition[] }> {
  return request(`/api/stories/${storyId}/foreshadowing/transitions`);
}

export function updateForeshadowingStatus(
  storyId: number,
  foreshadowingUuid: string,
  status: string,
): Promise<{ ok: boolean; old_status?: string; new_status?: string }> {
  return request(`/api/stories/${storyId}/foreshadowing/${foreshadowingUuid}/status`, { method: 'PUT', body: { status } });
}

// ─── 深度检索 ────────────────────────────────────────

export function insightForge(storyId: number, query: string, context?: string): Promise<InsightForgeResult> {
  return request(`/api/stories/${storyId}/insight-forge`, { method: 'POST', body: { query, context: context || '' }, timeoutMs: 60_000 });
}

export function panoramaSearch(storyId: number, query: string): Promise<{
  nodes: GraphCharacter[];
  edges: { uuid: string; name: string; fact: string }[];
  total_nodes: number;
  total_edges: number;
  active_facts: string[];
}> {
  return request(`/api/stories/${storyId}/panorama-search`, { method: 'POST', body: { query }, timeoutMs: 30_000 });
}

// ─── 异步任务 ────────────────────────────────────────

export function getTaskStatus(taskId: string): Promise<AsyncTask> {
  return request(`/api/tasks/${taskId}`);
}
