/** 作品记忆 API：构建（事实抽取）/ 状态 / 伏笔 / 任务。*/
import { request } from './client';
import type { GraphCharacter } from './types';

export type { GraphCharacter } from './types';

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
  /** Current source-validated fact payload, including same-chapter corrections. */
  memory_revision?: string;
  /** 分析引擎正在抽取（世界观/记忆同步进行中；仅真 running，暂停不算） */
  analyzing: boolean;
  /** 当前任务状态：running / paused / null */
  task_status?: string | null;
  /** 最近一次任务终态：completed / completed_with_errors / paused / cancelled */
  last_status?: string | null;
}

export interface ForeshadowingItem {
  uuid: string;
  name: string;
  summary: string;
  latest_status: string;
  age_chapters?: number | null;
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
  metadata?: Record<string, unknown>;
}

const graphStatusInflight = new Map<number, Promise<GraphStatus>>();

// ─── 构建（记忆同步 = 事实抽取分析任务） ─────────────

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

export function getMemoryChain(storyId: number): Promise<{
  written_chapters: number;
  extracted_chapters: number;
  missing_chapters: number[];
  missing_count: number;
  latest_written: number;
  latest_extracted: number;
  active_task?: { task_id?: string; status?: string; current_chapter?: number; stage?: string | null } | null;
  healthy: boolean;
}> {
  return request(`/api/stories/${storyId}/memory-chain`);
}

export function backfillMemoryChain(storyId: number): Promise<{ started: boolean; missing?: number; message?: string }> {
  return request(`/api/stories/${storyId}/memory-chain/backfill`, { method: 'POST' });
}

export function cancelGraphBuild(storyId: number): Promise<{ ok: boolean }> {
  return request(`/api/stories/${storyId}/cancel-graph-build`, { method: 'POST' });
}

// ─── 状态 ──────────────────────────────────────────

export function getGraphStatus(storyId: number): Promise<GraphStatus> {
  const current = graphStatusInflight.get(storyId);
  if (current) return current;
  const pending = request<GraphStatus>(`/api/stories/${storyId}/graph-status`)
    .finally(() => graphStatusInflight.delete(storyId));
  graphStatusInflight.set(storyId, pending);
  return pending;
}

export function listGraphCharacters(storyId: number): Promise<{ characters: GraphCharacter[] }> {
  return request(`/api/stories/${storyId}/graph-characters`);
}

// ─── 伏笔 ──────────────────────────────────────────

export function listForeshadowing(storyId: number): Promise<{ foreshadowing: ForeshadowingItem[] }> {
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

// ─── 记忆勘误 ──────────────────────────────────────

export interface MemoryFact {
  name: string;
  summary: string;
  corrected?: boolean;
  correction_id?: number | null;
}

export interface MemoryFactCorrection {
  id: number;
  kind: string;
  key: string;
  corrected_text: string;
  scope?: 'legacy' | 'chapter' | 'story';
  field?: 'state' | 'profile' | 'emotion' | 'attitude' | 'foreshadowing';
  target?: string;
  operation?: 'replace' | 'clear';
  chapter_id?: number;
  chapter_number?: number;
  source_digest?: string;
  status?: 'active' | 'source_changed';
  author_note?: string;
}

export function listMemoryFacts(storyId: number, chapter?: number | null): Promise<{
  characters: MemoryFact[];
  foreshadowing: (MemoryFact & { uuid: string; status: string })[];
  corrections: MemoryFactCorrection[];
}> {
  return request(`/api/stories/${storyId}/memory-facts${chapter ? `?chapter=${chapter}` : ''}`);
}

export interface MemoryCorrectionOptions {
  scope: 'chapter' | 'story';
  field: 'state' | 'profile' | 'emotion' | 'attitude' | 'foreshadowing';
  chapter_id?: number;
  target?: string;
  operation?: 'replace' | 'clear';
  author_note?: string;
  expected_source_digest?: string;
  supersedes_id?: number;
}

export function saveMemoryCorrection(
  storyId: number,
  kind: 'character' | 'foreshadowing',
  key: string,
  correctedText: string,
  options?: MemoryCorrectionOptions,
): Promise<{ ok?: boolean; override_id?: number; correction_id?: number }> {
  return request(`/api/stories/${storyId}/memory-corrections`, {
    method: 'PUT',
    body: { kind, key, corrected_text: correctedText, ...options },
  });
}

export function deleteMemoryCorrection(storyId: number, overrideId: number): Promise<{ ok: boolean }> {
  return request(`/api/stories/${storyId}/memory-corrections/${overrideId}`, { method: 'DELETE' });
}

export interface MemoryUpgradePlan {
  chapters: { chapter_id: number; chapter_number: number; title: string; status: string; needs_upgrade: boolean; source_digest: string }[];
  upgrade_count: number;
  active_task: { task_id: string; status: string; current_chapter: number } | null;
}
export interface MemoryRevision {
  id: number;
  kind: 'backup' | 'candidate';
  source_digest: string;
  created_at: string;
  origin_task_id?: string;
}
export function getMemoryUpgradePlan(storyId: number): Promise<MemoryUpgradePlan> {
  return request(`/api/stories/${storyId}/memory-upgrade`);
}
export function startMemoryUpgrade(storyId: number, chapterIds?: number[]): Promise<{ started: boolean; task_id?: string; total: number; message?: string }> {
  return request(`/api/stories/${storyId}/memory-upgrade`, { method: 'POST', body: { chapter_ids: chapterIds ?? null } });
}
export function getMemoryUpgradeTask(taskId: string): Promise<{ id: string; status: string; current_chapter: number; chapter_start: number; chapter_end: number; timing_summary?: { target_chapters?: number[]; errors?: unknown[] } }> {
  return request(`/api/analysis/tasks/${taskId}`);
}
export function listMemoryRevisions(storyId: number, chapter: number): Promise<{ revisions: MemoryRevision[] }> {
  return request(`/api/stories/${storyId}/memory-revisions?chapter=${chapter}`);
}
export function getMemoryRevision(storyId: number, revisionId: number): Promise<{ snapshot_json: { fact_json: unknown; llm_model?: string }; source_digest: string; kind: string }> {
  return request(`/api/stories/${storyId}/memory-revisions/${revisionId}`);
}
export function restoreMemoryRevision(storyId: number, revisionId: number): Promise<{ restored: boolean; legacy: boolean }> {
  return request(`/api/stories/${storyId}/memory-revisions/${revisionId}/restore`, { method: 'POST' });
}
export function resumeMemoryUpgrade(storyId: number): Promise<{ ok?: boolean; message?: string }> {
  return request(`/api/stories/${storyId}/resume-graph-build`, { method: 'POST' });
}

// ─── 异步任务 ────────────────────────────────────────

export function getTaskStatus(taskId: string): Promise<AsyncTask> {
  return request(`/api/tasks/${taskId}`);
}

export function listTasks(taskType = '', limit = 50): Promise<{ tasks: AsyncTask[]; count: number }> {
  const params = new URLSearchParams();
  if (taskType) params.set('task_type', taskType);
  if (limit) params.set('limit', String(limit));
  const qs = params.toString();
  return request(`/api/tasks${qs ? `?${qs}` : ''}`);
}

export function cancelTask(taskId: string): Promise<{ task_id: string; status: string; cancelled: boolean }> {
  return request(`/api/tasks/${taskId}/cancel`, { method: 'POST' });
}
