/** 伏笔追踪 / 场景（自原 client.ts 拆分）。 */

import { apiFetch } from "./_base"

export interface ForeshadowingItem {
  name: string
  content: string
  status: string // pending(待回收) / paid_off(已回收) / dropped(已废弃)
  first_chapter: number
  last_chapter: number
  related: string[]
  chapter_count: number
}

export function fetchForeshadowing(
  novelId: string,
  chapterStart?: number,
  chapterEnd?: number,
): Promise<{ foreshadowing: ForeshadowingItem[]; total: number }> {
  const params: string[] = []
  if (chapterStart) params.push(`chapter_start=${chapterStart}`)
  if (chapterEnd) params.push(`chapter_end=${chapterEnd}`)
  const qs = params.length > 0 ? `?${params.join("&")}` : ""
  return apiFetch(`/novels/${novelId}/foreshadowing${qs}`)
}

// ── Scenes (Screenplay Mode) ─────────────────────

export function fetchChapterScenes(
  novelId: string,
  chapterNum: number,
): Promise<import("../types").ChapterScenesResponse> {
  return apiFetch(`/novels/${novelId}/scenes/${chapterNum}`)
}

// ── Analysis ──────────────────────────────────

export function fetchEntityScenes(
  novelId: string,
  name: string,
): Promise<{ chapter: number; index: number; title: string; location: string; emotional_tone: string; summary: string; role: string }[]> {
  return apiFetch(`/novels/${novelId}/encyclopedia/${encodeURIComponent(name)}/scenes`)
}
