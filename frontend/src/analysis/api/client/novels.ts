/** 书目 / 简介 / 统计 / 风格抽取（自原 client.ts 拆分）。 */

import type {
  Novel,
  NovelsListResponse,
} from "../types"
import { apiFetch } from "./_base"

export function fetchNovels(): Promise<NovelsListResponse> {
  return apiFetch<NovelsListResponse>("/novels")
}

export function fetchNovel(novelId: string): Promise<Novel> {
  return apiFetch<Novel>(`/novels/${novelId}`)
}

/** 人物列表（人物页一级页面）。 */

export function deleteNovel(novelId: string): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(`/novels/${novelId}`, { method: "DELETE" })
}

export interface NovelStats {
  novel_id: string
  chapters: { total: number; analyzed: number; excluded: number }
  entities: { person: number; location: number; item: number; org: number; concept: number; total: number }
  llm_models: string[]
  total_extraction_ms: number
  synopsis: string | null
}

export function fetchNovelStats(novelId: string): Promise<NovelStats> {
  return apiFetch<NovelStats>(`/novels/${novelId}/stats`)
}

export function fetchSynopsis(novelId: string): Promise<{ synopsis: string | null }> {
  return apiFetch(`/novels/${novelId}/synopsis`)
}

export function updateSynopsis(novelId: string, synopsis: string): Promise<{ synopsis: string | null }> {
  return apiFetch(`/novels/${novelId}/synopsis`, {
    method: "PUT",
    body: JSON.stringify({ synopsis }),
  })
}

export function generateSynopsis(novelId: string): Promise<{ synopsis: string | null }> {
  return apiFetch(`/novels/${novelId}/synopsis/generate`, { method: "POST" })
}

// ── Entities ─────────────────────────────────────

export interface StyleProfile {
  tone?: string
  pacing?: string
  pov?: string
  dialogue_style?: string
  description_density?: string
  sentence_rhythm?: string
  taboos?: string[]
}

export function extractStyle(novelId: string): Promise<{ style: StyleProfile }> {
  return apiFetch(`/novels/${novelId}/style-extract`, { method: "POST" })
}
