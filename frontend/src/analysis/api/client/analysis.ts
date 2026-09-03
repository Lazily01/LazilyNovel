/** 抽取任务 / 成本 / 预扫描 / 实体词典（自原 client.ts 拆分）。 */

import type {
  AnalysisStats,
  AnalysisTask,
  AnalyzeRequest,
  EntityDictionaryResponse,
  PrescanStatusResponse,
} from "../types"
import { apiFetch, getBase } from "./_base"

export function startAnalysis(
  novelId: string,
  req?: AnalyzeRequest,
): Promise<{ task_id: string; status: string }> {
  return apiFetch(`/novels/${novelId}/analyze`, {
    method: "POST",
    body: JSON.stringify(req ?? {}),
  })
}

export function patchAnalysisTask(
  taskId: string,
  status: "paused" | "running" | "cancelled",
): Promise<{ task_id: string; status: string }> {
  return apiFetch(`/tasks/${taskId}`, {
    method: "PATCH",
    body: JSON.stringify({ status }),
  })
}

export function getAnalysisTask(taskId: string): Promise<AnalysisTask> {
  return apiFetch<AnalysisTask>(`/tasks/${taskId}`)
}

export function getLatestAnalysisTask(
  novelId: string,
): Promise<{
  task: AnalysisTask | null
  stats: AnalysisStats | null
  quality: import("../types").AnalysisQualitySummary | null
  timing: import("../types").AnalysisTimingStats | null
  failed_chapters: import("../types").FailedChapter[]
  retry_progress: { total: number; done: number; current_chapter: number } | null
}> {
  return apiFetch(`/novels/${novelId}/analysis/latest`)
}

export function clearAnalysisData(
  novelId: string,
): Promise<{ ok: boolean; message: string }> {
  return apiFetch(`/novels/${novelId}/analysis`, { method: "DELETE" })
}

export function retryFailedChapters(
  novelId: string,
): Promise<{ retried: number; succeeded: number; failed: number }> {
  return apiFetch(`/novels/${novelId}/analysis/retry-failed`, { method: "POST" })
}

export function fetchActiveAnalyses(): Promise<{
  items: { novel_id: string; status: "running" | "paused" }[]
}> {
  return apiFetch(`/active`)
}

export function fetchCostDetail(
  novelId: string,
): Promise<import("../types").CostDetailResponse> {
  return apiFetch(`/novels/${novelId}/analysis/cost-detail`)
}

export function costDetailCsvUrl(novelId: string): string {
  return `${getBase()}/novels/${novelId}/analysis/cost-detail/csv`
}

export function fetchAnalysisRecords(): Promise<{
  records: import("../types").AnalysisRecord[]
}> {
  return apiFetch(`/settings/analysis-records`)
}

// ── Prescan Dictionary ──────────────────────────

export function fetchPrescanStatus(
  novelId: string,
): Promise<PrescanStatusResponse> {
  return apiFetch<PrescanStatusResponse>(`/novels/${novelId}/prescan`)
}

export function triggerPrescan(
  novelId: string,
): Promise<{ status: string }> {
  return apiFetch(`/novels/${novelId}/prescan`, { method: "POST" })
}

export function fetchEntityDictionary(
  novelId: string,
  type?: string,
  limit?: number,
): Promise<EntityDictionaryResponse> {
  const parts: string[] = []
  if (type) parts.push(`type=${encodeURIComponent(type)}`)
  if (limit != null) parts.push(`limit=${limit}`)
  const qs = parts.length > 0 ? `?${parts.join("&")}` : ""
  return apiFetch<EntityDictionaryResponse>(`/novels/${novelId}/entity-dictionary${qs}`)
}

// ── Chat / Conversations ─────────────────────
