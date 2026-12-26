/** 伏笔追踪 / 场景（自原 client.ts 拆分）。 */

import { apiFetch } from "./_base"

export interface TrailPoint {
  chapter: number
  kind: "planted" | "advanced" | "paid_off" | "review"
  summary: string
  quote: string
}

export interface ForeshadowingItem {
  canonical_id?: string
  resolution?: string
  payoff_evidence?: string
  last_payoff_chapter?: number | null
  review_reasons?: string[]
  status_source?: string
  trail?: TrailPoint[]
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
  const params: string[] = ["include_trail=true"]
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

/**
 * 用 LLM 精修单章场景 —— **按需触发，会产生 LLM 费用**。
 *
 * 2026-09-15 起分析主链路不再每章预抽场景（它只服务本页与编辑世界的地点详情，
 * 却要每章一次独立 LLM 调用）。默认走规则版，想看更细的场景边界时用户点按钮。
 * 结果写回 chapter_facts.scenes_json，之后 GET 同章返回 source="llm"。
 */
export function extractChapterScenesLLM(
  novelId: string,
  chapterNum: number,
): Promise<import("../types").ChapterScenesResponse> {
  return apiFetch(`/novels/${novelId}/scenes/${chapterNum}/extract`, {
    method: "POST",
  })
}

// ── Analysis ──────────────────────────────────

export function fetchEntityScenes(
  novelId: string,
  name: string,
): Promise<{ chapter: number; index: number; title: string; location: string; emotional_tone: string; summary: string; role: string }[]> {
  return apiFetch(`/novels/${novelId}/encyclopedia/${encodeURIComponent(name)}/scenes`)
}
