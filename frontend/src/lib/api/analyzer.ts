/**
 * analyzer（AI Reader）小说分析 API。后端挂在 /analyzer/api/*（FastAPI 子应用）。
 * 走主应用统一 request()，Vite 已把 /analyzer 代理到 8000。
 *
 * Phase A 范围：书架列表 + 章节列表 + 触发分析 + 任务进度。
 * 可视化（实体/图/地图/时间线/百科）端点在 Phase B 补。
 */
import { request } from './client';

const BASE = '/analyzer/api';

// ─── 类型 ────────────────────────────────────────────

export interface AnalyzerNovel {
  id: string;
  title: string;
  author: string | null;
  total_chapters: number;
  total_words: number;
  is_sample: number;
  analysis_progress: number; // 0..1
  failed_count: number;
  reading_progress: number;
  last_opened: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface AnalyzerChapter {
  id: number | null;
  novel_id: string;
  chapter_num: number;
  volume_num: number | null;
  volume_title: string | null;
  title: string;
  word_count: number;
  analysis_status: string; // pending | running | completed | failed
  analyzed_at: string | null;
  is_excluded: number;
}

export type AnalysisStatus =
  | 'pending'
  | 'running'
  | 'paused'
  | 'completed'
  | 'completed_with_errors'
  | 'cancelled';

export interface AnalysisTask {
  id: string;
  novel_id: string;
  status: AnalysisStatus | string;
  chapter_start: number;
  chapter_end: number;
  current_chapter: number | null;
  created_at?: string;
  updated_at?: string;
  timing_summary?: unknown;
}

export interface ActiveAnalysisItem {
  novel_id: string;
  status: string;
}

export interface AnalyzeEstimate {
  is_cloud: boolean;
  novel_title: string;
  chapter_range: [number, number];
  chapter_count: number;
  total_words: number;
  provider: string;
  model: string;
  estimated_total_tokens: number;
  estimated_cost_usd: number;
  estimated_cost_cny: number;
}

// ─── 调用 ────────────────────────────────────────────

export function listNovels(): Promise<AnalyzerNovel[]> {
  return request<{ novels: AnalyzerNovel[] }>(`${BASE}/novels`).then((r) => r.novels);
}

export function getNovel(novelId: string | number): Promise<AnalyzerNovel> {
  return request<AnalyzerNovel>(`${BASE}/novels/${novelId}`);
}

export function listChapters(novelId: string | number): Promise<AnalyzerChapter[]> {
  return request<{ chapters: AnalyzerChapter[] }>(`${BASE}/novels/${novelId}/chapters`).then(
    (r) => r.chapters,
  );
}

export function startAnalysis(
  novelId: string | number,
  opts: { chapter_start?: number; chapter_end?: number; force?: boolean } = {},
): Promise<{ task_id: string; status: string }> {
  return request(`${BASE}/novels/${novelId}/analyze`, { method: 'POST', body: opts });
}

export function getAnalysisTask(taskId: string): Promise<AnalysisTask> {
  return request<AnalysisTask>(`${BASE}/analysis/${taskId}`);
}

export function getLatestTask(
  novelId: string | number,
): Promise<{ task: AnalysisTask | null; stats: unknown }> {
  return request(`${BASE}/novels/${novelId}/analysis/latest`);
}

export function getActiveAnalyses(): Promise<{ items: ActiveAnalysisItem[] }> {
  return request(`${BASE}/analysis/active`);
}

export function patchAnalysisTask(
  taskId: string,
  status: 'paused' | 'running' | 'cancelled',
): Promise<{ task_id: string; status: string }> {
  return request(`${BASE}/analysis/${taskId}`, { method: 'PATCH', body: { status } });
}

export function estimateAnalysis(
  novelId: string | number,
  range?: { chapter_start?: number; chapter_end?: number },
): Promise<AnalyzeEstimate> {
  return request<AnalyzeEstimate>(`${BASE}/novels/${novelId}/analyze/estimate`, { query: range });
}
